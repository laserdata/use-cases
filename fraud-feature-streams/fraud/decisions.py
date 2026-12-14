"""The application that acts on decisions (approves or declines the authorization). It reads the
`decisions` topic and measures, for every payment:

  end-to-end   payment created -> its decision read here (both stamps from this VM's clock)
  to-features  payment created -> the feature service read it
  to-app       decision written -> read here

and checks every payment got exactly one decision, and that every drained card's payments after
the 10th were declined.

  python decisions.py --index R    one reader; it owns partitions p % READERS == R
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

TEST = "fraud"


async def read_partition(partition: int, st: dict, stop) -> None:
    laser = await c.connect()
    consumer = s.make_consumer(laser, s.DECISIONS, "app", partition)
    await consumer.init()
    t0 = s.start_ns()
    ph = s.phases()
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
                    c.event(TEST, "decisions_read_error", partition=partition, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                s.abort(f"decisions read error: {key}")
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            now = time.time_ns()
            (producer, seq, created, received, decided, n1m, n1h, amount, merchants, devices,
             approve, drain) = s.decode_decision(m.payload)
            st["trackers"][producer].add(seq)
            rel = (created - t0) / 1e9
            phase = s.phase_at(ph, rel)
            e2e = (now - created) / 1e6
            for name, value in (("end_to_end", e2e), ("to_features", (received - created) / 1e6),
                                ("to_app", (now - decided) / 1e6)):
                st["phases"].setdefault(phase, {}).setdefault(name, Hist()).add(value)
            st["seconds"].setdefault(int(rel), Hist()).add(e2e)
            if e2e > 100 and len(st["slow"]) < 20000:  # every slow decision, to study the stall pattern
                st["slow"].append([round(rel, 4), round(e2e, 1), round((received - created) / 1e6, 1),
                                   round((now - decided) / 1e6, 1), partition])
            st["decisions"] += 1
            st["declined"] += 0 if approve else 1
            if drain:
                st["drain_payments"] += 1
                if drain > s.CARD_1M_LIMIT:
                    st["drain_past_limit"] += 1
                    if approve:
                        st["drain_approved_past_limit"] += 1
                if n1m < drain:  # the count missed an earlier payment from this card
                    st["drain_stale_counts"] += 1
    finally:
        await consumer.shutdown()
        await laser.close()


async def run(index: int) -> int:
    role = f"decisions-{index}"
    c.register_client(role)
    owned = [p for p in range(s.PARTITIONS) if p % s.READERS == index]
    cap = s.expected_per_producer()
    st = {"trackers": {k: c.BitTracker(cap) for k in range(s.PRODUCERS)}, "phases": {}, "seconds": {},
          "errors": {}, "slow": [], "decisions": 0, "declined": 0, "drain_payments": 0, "drain_past_limit": 0,
          "drain_approved_past_limit": 0, "drain_stale_counts": 0}
    stop = lambda: (c.OUT / "stop_decisions").exists()
    gc.freeze()
    c.event(TEST, "decisions_start", index=index, partitions=owned)
    async def guard():
        """Ramp guard: stop the payments when p99 over the last 10 seconds of this reader's decisions
        passes ABORT_P99_MS (sustained slowdown, not one isolated slow second)."""
        t0 = s.start_ns()
        while not stop():
            await asyncio.sleep(1)
            sec = int((time.time_ns() - t0) / 1e9) - 3  # a second whose decisions have all arrived
            if sec < 30:
                continue
            win = Hist()
            for k in range(sec - s.ABORT_WINDOW_S + 1, sec + 1):
                if k in st["seconds"]:
                    win.merge(st["seconds"][k])
            if win.n < 500:
                continue
            p99 = win.pct(0.99)
            if p99 > s.ABORT_P99_MS:
                s.abort(f"{s.ABORT_WINDOW_S} s p99 {p99:.1f} ms over {s.ABORT_P99_MS:g} ms ending at second {sec}")
                return

    tasks = [read_partition(p, st, stop) for p in owned]
    if s.ABORT_P99_MS:
        g = asyncio.create_task(guard())
    await asyncio.gather(*tasks)
    if s.ABORT_P99_MS:
        g.cancel()
    for k, tr in st["trackers"].items():
        (c.OUT / f"bits-decisions-{index}-p{k}.bin").write_bytes(bytes(tr.bits))
    result = {
        "index": index, "partitions": owned, "decisions": st["decisions"], "declined": st["declined"],
        "duplicates": sum(t.duplicates for t in st["trackers"].values()),
        "out_of_range": sum(t.out_of_range for t in st["trackers"].values()),
        "errors": st["errors"], "drain_payments": st["drain_payments"], "drain_past_limit": st["drain_past_limit"],
        "drain_approved_past_limit": st["drain_approved_past_limit"], "drain_stale_counts": st["drain_stale_counts"],
        "phases": {p: {k: h.to_json() for k, h in d.items()} for p, d in st["phases"].items()},
        "seconds": {str(sec): h.to_json() for sec, h in st["seconds"].items()},
        "slow": st["slow"],
    }
    (c.OUT / f"{role}.json").write_text(json.dumps(result))
    c.unregister_client(role)
    print({k: v for k, v in result.items() if k not in ("phases", "seconds", "slow")}, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--index", type=int, default=0)
    return asyncio.run(run(p.parse_args().index))


if __name__ == "__main__":
    sys.exit(main())
