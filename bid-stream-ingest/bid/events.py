"""The ad-event side: wins, impressions and clicks the exchange writes after each auction.

  python events.py live      the reporting service: reads every event as it arrives and measures
                             auction closed -> event read
  python events.py replay    a reporting job started mid-run: reads every event back from the
                             run's first second, by timestamp, while live traffic continues, until
                             the run ends (catch_up_seconds = time to read the events
                             stored when it started, not to reach the moving live head)

Both read every ad-events partition directly and check every event once (by shard and event
sequence), so a lost or repeated impression or click is caught.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import os
import sys
import time

import laser_sdk as ls

import common as c
import schema as s
from hist import Hist

TEST = "bid"
# Records/s the replay may read in total (0 = as fast as it can).
REPLAY_RATE = float(os.environ.get("BID_REPLAY_RATE", "0"))


async def read_partition(mode: str, partition: int, st: dict, started_ns: int, stop) -> None:
    laser = await c.connect()
    if mode == "replay":
        consumer = s.make_consumer(laser, s.EVENTS, "replay", partition, polling="timestamp",
                                   timestamp_micros=s.start_ns() // 1000, max_bytes=4 * 1024 * 1024,
                                   auto_commit="disabled")
    else:
        consumer = s.make_consumer(laser, s.EVENTS, "reporting", partition)
    await consumer.init()
    ph = s.phases()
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
                    c.event(TEST, f"events_{mode}_read_error", partition=partition, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            now = time.time_ns()
            shard, eseq, kind, auction, bidder, price, created, closed = s.decode_event(m.payload)
            st["trackers"][shard].add(eseq)
            st["read"] += 1
            st["kinds"][kind] = st["kinds"].get(kind, 0) + 1
            if mode == "live":
                phase = s.phase_at(ph, (created - t0) / 1e9)
                st["phases"].setdefault(phase, Hist()).add((now - closed) / 1e6)
            else:
                if REPLAY_RATE:
                    due = st["t0"] + st["read"] / REPLAY_RATE
                    ahead = due - time.monotonic()
                    if ahead > 0.002:
                        await asyncio.sleep(ahead)
                if closed < started_ns:
                    st["history"] += 1
                elif partition not in st["caught_up"]:
                    st["caught_up"][partition] = now
    finally:
        await consumer.shutdown()
        await laser.close()


async def run(mode: str) -> int:
    role = f"events-{mode}"
    c.register_client(role)
    cap = s.expected_per_shard() * 2  # events per collector: at most one win and one click per auction
    st = {"trackers": {k: c.BitTracker(cap) for k in range(s.REPLY_PARTITIONS)}, "read": 0, "history": 0, "kinds": {},
          "caught_up": {}, "errors": {}, "phases": {}, "t0": time.monotonic()}
    started_ns = time.time_ns()
    stop = lambda: (c.OUT / "stop_events").exists()
    gc.freeze()
    if mode == "replay":
        c.set_phase(TEST, "replay")
    c.event(TEST, f"events_{mode}_start")
    await asyncio.gather(*(read_partition(mode, p, st, started_ns, stop) for p in range(s.EVENT_PARTITIONS)))
    for k, tr in st["trackers"].items():
        (c.OUT / f"bits-events-{mode}-s{k}.bin").write_bytes(bytes(tr.bits))
    result = {"mode": mode, "read": st["read"], "kinds": {("win" if k == s.WIN else "click"): v for k, v in st["kinds"].items()},
              "duplicates": sum(t.duplicates for t in st["trackers"].values()),
              "out_of_range": sum(t.out_of_range for t in st["trackers"].values()), "errors": st["errors"]}
    if mode == "live":
        result["closed_to_read_ms"] = {p: h.summary() for p, h in st["phases"].items()}
    else:
        caught = max(st["caught_up"].values()) if len(st["caught_up"]) == s.EVENT_PARTITIONS else None
        catch_s = (caught - started_ns) / 1e9 if caught else None
        result.update({"rate_limit": REPLAY_RATE, "started_s": round((started_ns - s.start_ns()) / 1e9, 1),
                       "history_records": st["history"], "catch_up_seconds": round(catch_s, 1) if catch_s else None,
                       "history_records_per_s": round(st["history"] / catch_s) if catch_s else None})
    c.write_result(role, result)
    c.unregister_client(role)
    print(result if mode == "replay" else {k: v for k, v in result.items() if k != "closed_to_read_ms"}, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["live", "replay"])
    return asyncio.run(run(p.parse_args().mode))


if __name__ == "__main__":
    sys.exit(main())
