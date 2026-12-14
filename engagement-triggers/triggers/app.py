"""The push/offer service that acts on triggers. It reads the `actions` topic and, for every action,
measures:

  end_to_end    event created in the app -> its action read here (both stamps from this VM's clock)
  to_trigger    event created -> the trigger service read it
  to_app        action written -> read here

per partition and per second (so the report can cut a restarted partition's catch-up out of the
steady numbers and measure it on its own), and records which event fired which rule, for the
comparison with the offline ground truth.

  python app.py --index R    one reader; it owns partitions p % READERS == R
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import sys
import time

import laser_sdk as ls

import common as c
import schema as s
from hist import Hist

TEST = "triggers"


async def read_partition(partition: int, st: dict, stop) -> None:
    laser = await c.connect()
    consumer = laser.stream(s.STREAM).topic(s.ACTIONS).consumer(
        f"app-{partition}", partition=partition, batch_length=1000, polling="first", max_wait_ms=s.MAX_WAIT_MS,
        min_count=s.MIN_COUNT, auto_commit="interval", commit_interval_ms=5000)
    await consumer.init()
    t0 = s.start_ns()
    idle_since = None
    try:
        while True:
            try:
                m = await consumer.next_within(1000)
            except ls.TimeoutError:
                if stop():
                    idle_since = idle_since or time.monotonic()
                    if time.monotonic() - idle_since > 3:
                        break
                continue
            except Exception as error:
                key = f"{type(error).__name__}: {str(error)[:140]}"
                if key not in st["errors"]:
                    c.event(TEST, "app_read_error", partition=partition, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                s.abort(f"app read error: {key}")
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            now = time.time_ns()
            producer, seq, created, read_ns, fired_ns, offset, user, rule, product, part = s.decode_action(m.payload)
            seen = st["rules"][producer]
            if seq >= len(seen):
                st["out_of_range"] += 1
            elif seen[seq]:
                st["duplicates"] += 1
                if len(st["duplicate_examples"]) < 50:
                    st["duplicate_examples"].append([producer, seq, rule, part, offset, round((now - t0) / 1e9, 2)])
            else:
                seen[seq] = rule
            sec = int((created - t0) / 1e9)
            e2e = (now - created) / 1e6
            d = st["seconds"].setdefault(f"{part}:{sec}", {})
            for name, value in (("end_to_end", e2e), ("to_trigger", (read_ns - created) / 1e6),
                                ("to_app", (now - fired_ns) / 1e6)):
                h = d.get(name)
                if h is None:
                    h = d[name] = Hist()
                h.add(value)
            st["actions"] += 1
            st["by_rule"][rule] = st["by_rule"].get(rule, 0) + 1
    finally:
        await consumer.shutdown()
        await laser.close()


async def run(index: int) -> int:
    role = f"app-{index}"
    c.register_client(role)
    owned = [p for p in range(s.PARTITIONS) if p % s.READERS == index]
    cap = s.expected_per_producer()
    st = {"rules": {k: bytearray(cap) for k in range(s.PRODUCERS)}, "seconds": {}, "errors": {},
          "actions": 0, "duplicates": 0, "out_of_range": 0, "duplicate_examples": [], "by_rule": {}}
    stop = lambda: (c.OUT / "stop_app").exists()
    gc.freeze()
    c.event(TEST, "app_start", index=index, partitions=owned)

    async def guard():
        """Ramp guard: stop the events when p99 over the last ABORT_WINDOW_S seconds of this reader's
        actions passes ABORT_P99_MS (a sustained slowdown, not one slow second)."""
        t0 = s.start_ns()
        while not stop():
            await asyncio.sleep(1)
            sec = int((time.time_ns() - t0) / 1e9) - 3
            if sec < 20:
                continue
            win = Hist()
            for k in range(sec - s.ABORT_WINDOW_S + 1, sec + 1):
                for p in owned:
                    d = st["seconds"].get(f"{p}:{k}")
                    if d:
                        win.merge(d["end_to_end"])
            if win.n < 200:
                continue
            p99 = win.pct(0.99)
            if p99 > s.ABORT_P99_MS:
                s.abort(f"{s.ABORT_WINDOW_S} s p99 {p99:.1f} ms over {s.ABORT_P99_MS:g} ms ending at second {sec}")
                return

    g = asyncio.create_task(guard()) if s.ABORT_P99_MS else None
    await asyncio.gather(*(read_partition(p, st, stop) for p in owned))
    if g:
        g.cancel()
    for k, arr in st["rules"].items():
        (c.OUT / f"rules-app-{index}-p{k}.bin").write_bytes(bytes(arr))
    result = {
        "index": index, "partitions": owned, "actions": st["actions"], "duplicates": st["duplicates"],
        "duplicate_examples": st["duplicate_examples"], "out_of_range": st["out_of_range"],
        "by_rule": {s.RULES.get(k, str(k)): v for k, v in st["by_rule"].items()}, "errors": st["errors"],
        "seconds": {k: {n: h.to_json() for n, h in d.items()} for k, d in st["seconds"].items()},
    }
    (c.OUT / f"{role}.json").write_text(json.dumps(result))
    c.unregister_client(role)
    print({k: v for k, v in result.items() if k != "seconds"}, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--index", type=int, default=0)
    return asyncio.run(run(p.parse_args().index))


if __name__ == "__main__":
    sys.exit(main())
