"""Replay for ETA model checks: reads a past window of pings back by timestamp while live pings keep
flowing to dispatch, and checks that every ping in the window was read exactly once.

  python replay.py --from-s 600 --to-s 900     (seconds after the run's start, scaled by FOOTPRINT_SCALE)

For each partition it finds the first ping at or after (from - 2 s) by timestamp, then reads every
partition from there in pages (a replay cursor) until it is past (to + 2 s). For each gateway, every
sequence number between its first and last ping inside the window must have been read exactly once
(a gateway numbers its pings in the order it creates them), so no ping inside the window can be missing. It reports pings in the window, seconds taken and pings read per second.

LOC_REPLAY_RATE caps the pings read per second (0 = as fast as it can).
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

TEST = "dispatch"
RATE = float(os.environ.get("LOC_REPLAY_RATE", "0"))
MARGIN_S = 2.0


async def run(from_s: float, to_s: float) -> int:
    role = "replay"
    c.register_client(role)
    t0 = s.start_ns()
    a_ns = t0 + int(from_s * c.SCALE * 1e9)
    b_ns = t0 + int(to_s * c.SCALE * 1e9)
    laser = await c.connect()
    topic = laser.stream(s.STREAM).topic(s.TOPIC)
    started = time.time_ns()
    c.set_phase(TEST, "replay")
    offsets = []
    for p in range(s.PARTITIONS):
        cons = topic.consumer(f"replay-seek-{p}", partition=p, polling="timestamp",
                              timestamp_micros=(a_ns - int(MARGIN_S * 1e9)) // 1000, auto_commit="disabled",
                              batch_length=1, max_wait_ms=1000)
        await cons.init()
        m = await cons.next_within(10_000)
        offsets.append(m.position.offset)
        await cons.shutdown()
    seek_s = (time.time_ns() - started) / 1e9
    cursor = topic.replay(batch=1000, from_offsets=offsets)
    cap = s.expected_per_gateway()
    bits = {g: bytearray((cap + 7) // 8) for g in range(s.GATEWAYS)}
    lo = {g: None for g in range(s.GATEWAYS)}
    hi = {g: -1 for g in range(s.GATEWAYS)}
    past = set()
    read = in_window = dup = 0
    gc.freeze()
    t_read = time.monotonic()
    while len(past) < s.PARTITIONS:
        page = await cursor.poll()  # pages: `async for` over a cursor is far slower per record
        if not page:
            await asyncio.sleep(0.2)
            continue
        for m in page:
            g, gseq, _d, _n, created = s.decode(m.payload)[:5]
            read += 1
            if created > b_ns + MARGIN_S * 1e9:
                past.add(m.id.partition_id)
                continue
            i, mask = gseq >> 3, 1 << (gseq & 7)
            if bits[g][i] & mask:
                dup += 1
            bits[g][i] |= mask
            if a_ns <= created < b_ns:  # every sequence number between the window's first and last must be read
                in_window += 1
                lo[g] = gseq if lo[g] is None else min(lo[g], gseq)
                hi[g] = max(hi[g], gseq)
            if RATE:
                ahead = t_read + read / RATE - time.monotonic()
                if ahead > 0.002:
                    await asyncio.sleep(ahead)
            if len(past) >= s.PARTITIONS:
                break
    seconds = time.monotonic() - t_read
    missing = 0
    for g in range(s.GATEWAYS):
        if lo[g] is None:
            continue
        for q in range(lo[g], hi[g] + 1):
            if not bits[g][q >> 3] & (1 << (q & 7)):
                missing += 1
    await laser.close()
    result = {"from_s": from_s * c.SCALE, "to_s": to_s * c.SCALE, "rate_limit": RATE,
              "started_s": round((started - t0) / 1e9, 1), "seek_seconds": round(seek_s, 2),
              "read": read, "in_window": in_window, "seconds": round(seconds, 1),
              "per_s": round(read / seconds) if seconds else None,
              "missing": missing, "duplicates": dup}
    c.write_result(role, result)
    c.event(TEST, "replay_done", **{k: v for k, v in result.items()})
    c.unregister_client(role)
    print(json.dumps(result), flush=True)
    return 0 if missing == 0 and dup == 0 else 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--from-s", type=float, required=True)
    p.add_argument("--to-s", type=float, required=True)
    a = p.parse_args()
    return asyncio.run(run(a.from_s, a.to_s))


if __name__ == "__main__":
    sys.exit(main())
