"""One bidder: reads every bid request, prices it and writes one reply (a bid or a no-bid) to the
bid-replies partition of the exchange shard that sent it, keyed by auction id.

  python bidder.py --proc P    one bidder process; it hosts bidders b with b % BID_BIDDER_PROCS == P

Each bid-requests partition is read directly on its own connection, with the server holding a
read until a request arrives. The bidder's own work per request (pricing, targeting, budget) is
simulated as a wait of BID_THINK_MIN_MS..BID_THINK_MAX_MS that does not block other requests. The
bidder checks it read every request once and in order within each partition.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import sys
import time

import laser_sdk as ls

import common as c
import schema as s
from lane import Lane

TEST = "bid"
SEQ_MASK = (1 << 40) - 1


async def read_shard(index: int, shard: int, outs: dict[int, Lane], tracker: c.BitTracker, st: dict, stop) -> None:
    laser = await c.connect()
    consumer = s.make_consumer(laser, s.REQUESTS, f"bidder{index}", shard)
    await consumer.init()
    loop = asyncio.get_running_loop()
    last_seq = -1
    idle_since = None

    def reply(seq: int, created: int, received: int, price: int) -> None:
        outs[s.reply_partition(shard, seq)].put((index << 40) | seq, s.encode_reply(index, shard, seq, created, received, time.time_ns(), price))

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
                    c.event(TEST, "bidder_read_error", bidder=index, shard=shard, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                s.abort(f"bidder read error: {key}")
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            received = time.time_ns()
            rshard, seq, created, floor = s.decode_request(m.payload)
            tracker.add(seq)
            if seq <= last_seq:
                st["out_of_order"] += 1
            last_seq = max(last_seq, seq)
            st["requests"] += 1
            price = s.bid_of(index, shard, seq, floor)
            st["bids"] += 1 if price else 0
            loop.call_later(s.think_ms(index, shard, seq) / 1000, reply, seq, created, received, price)
    finally:
        await consumer.shutdown()
        await laser.close()


async def run(proc: int) -> int:
    """One bidder process hosts the bidders b with b % BID_BIDDER_PROCS == proc. Each bidder reads on
    its own connections at its own position; the bidders of one process share its reply writer."""
    bidders = [b for b in range(s.BIDDERS) if b % s.BIDDER_PROCS == proc]
    role = f"bidders-{proc}"
    c.register_client(role)
    cap = s.expected_per_shard()
    outs = {k: Lane(s.REPLIES, k, s.LINGER_REPLY_MS) for k in range(s.REPLY_PARTITIONS)}
    trackers = {(b, k): c.BitTracker(cap) for b in bidders for k in range(s.SHARDS)}
    sts = {b: {"requests": 0, "bids": 0, "out_of_order": 0, "errors": {}} for b in bidders}
    stop = lambda: (c.OUT / "stop_bidders").exists()
    out_tasks = [asyncio.create_task(o.run()) for o in outs.values()]
    gc.freeze()
    c.event(TEST, "bidder_start", bidders=bidders)
    t0 = time.monotonic()
    await asyncio.gather(*(read_shard(b, k, outs, trackers[(b, k)], sts[b], stop) for b in bidders for k in range(s.SHARDS)))
    await asyncio.sleep(s.THINK_MAX_MS / 1000 + 0.05)  # replies still being priced
    for o in outs.values():
        o.close()
    await asyncio.gather(*out_tasks)
    secs = time.monotonic() - t0
    for i, b in enumerate(bidders):
        for k in range(s.SHARDS):
            (c.OUT / f"bits-bidder{b}-s{k}.bin").write_bytes(bytes(trackers[(b, k)].bits))
        tr = [trackers[(b, k)] for k in range(s.SHARDS)]
        result = {"bidder": b, "process": proc, **sts[b], "duplicates": sum(t.duplicates for t in tr),
                  "out_of_range": sum(t.out_of_range for t in tr),
                  "reply_send_failed": {str(k): [x & SEQ_MASK for x in o.failed if x >> 40 == b] for k, o in outs.items()},
                  # the process's shared reply lanes are reported once, with its first bidder
                  "reply_lanes": [o.summary(secs) for o in outs.values()] if i == 0 else []}
        c.write_result(f"bidder-{b}", result)
        print({k: v for k, v in result.items() if k != "reply_send_failed"}, flush=True)
    c.unregister_client(role)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--proc", type=int, default=0)
    return asyncio.run(run(p.parse_args().proc))


if __name__ == "__main__":
    sys.exit(main())
