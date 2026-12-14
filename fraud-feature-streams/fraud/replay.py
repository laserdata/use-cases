"""Replay for retraining and backtests: reads the `payments` topic back from the run's first
second, by timestamp, as fast as it can, while live payments keep flowing and being decided.

It reads every partition directly on its own connection: first the payments stored before it
started, then the payments that arrive after, until the run ends, so it must see every payment
exactly once. `catch_up_seconds` is the time until every partition had read the payments stored
when it started (the first payment created after the start), not the time to reach the moving
live head. It also reports how many stored payments it read per second.

  python replay.py
"""
from __future__ import annotations

import asyncio
import gc
import json
import sys
import time

import laser_sdk as ls

import common as c
import schema as s

TEST = "fraud"
# Records/s the backfill may read in total (0 = as fast as it can).
RATE = float(__import__("os").environ.get("FRAUD_REPLAY_RATE", "0"))


async def read_partition(partition: int, st: dict, started_ns: int, stop) -> None:
    laser = await c.connect()
    consumer = laser.stream(s.STREAM).topic(s.PAYMENTS).consumer(
        f"replay-{partition}", partition=partition, batch_length=1000, max_bytes=4 * 1024 * 1024,
        polling="timestamp", timestamp_micros=s.start_ns() // 1000, max_wait_ms=s.MAX_WAIT_MS,
        min_count=1, auto_commit="disabled")
    await consumer.init()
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
                    c.event(TEST, "replay_read_error", partition=partition, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            producer, seq, created = s.decode_payment(m.payload)[:3]
            st["trackers"][producer].add(seq)
            st["read"] += 1
            if RATE:  # throttled backfill: at most RATE records/s across all partitions
                due = st["t0"] + st["read"] / RATE
                ahead = due - time.monotonic()
                if ahead > 0.002:
                    await asyncio.sleep(ahead)
            if created < started_ns:
                st["history"] += 1
            elif partition not in st["caught_up"]:
                st["caught_up"][partition] = time.time_ns()
    finally:
        await consumer.shutdown()
        await laser.close()


async def run() -> int:
    role = "replay"
    c.register_client(role)
    cap = s.expected_per_producer()
    st = {"trackers": {k: c.BitTracker(cap) for k in range(s.PRODUCERS)}, "read": 0, "history": 0,
          "caught_up": {}, "errors": {}, "t0": time.monotonic()}
    started_ns = time.time_ns()
    stop = lambda: (c.OUT / "stop_replay").exists()
    gc.freeze()
    c.set_phase(TEST, "replay")
    await asyncio.gather(*(read_partition(p, st, started_ns, stop) for p in range(s.PARTITIONS)))
    for k, tr in st["trackers"].items():
        (c.OUT / f"bits-replay-p{k}.bin").write_bytes(bytes(tr.bits))
    caught = max(st["caught_up"].values()) if len(st["caught_up"]) == s.PARTITIONS else None
    catch_s = (caught - started_ns) / 1e9 if caught else None
    result = {
        "rate_limit": RATE, "started_s": round((started_ns - s.start_ns()) / 1e9, 1), "read": st["read"],
        "history_records": st["history"],
        "catch_up_seconds": round(catch_s, 1) if catch_s else None,
        "history_records_per_s": round(st["history"] / catch_s) if catch_s else None,
        "duplicates": sum(t.duplicates for t in st["trackers"].values()), "errors": st["errors"],
    }
    c.write_result(role, result)
    c.unregister_client(role)
    print(result, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
