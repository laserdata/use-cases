"""The ad exchange: writes bid requests, collects bidders' replies, closes each auction at its
deadline and writes the outcome to the ad-events topic.

  python exchange.py setup               create the stream and the three topics
  python exchange.py send --shard K      write shard K's bid requests to bid-requests partition K
  python exchange.py collect --shard K   collector K: read bid-replies partition K and close the auctions
                                         it owns (K // BID_COLLECTORS is the exchange shard)
  python exchange.py cleanup             delete the stream

The sender stamps each request with its creation time and a sequence number and follows
BID_SCHEDULE. The collector measures, for every reply:

  to-bidder     request created -> the bidder read it          (transport, hop 1)
  to-exchange   reply written   -> the exchange read it        (transport, hop 2)
  transport     to-bidder + to-exchange
  round trip    request created -> reply read here             (includes the bidder's own work)

and closes an auction when every bidder has replied or the deadline has passed, whichever comes
first. A reply read after its auction closed missed the auction. The highest on-time bid wins:
the collector writes a win+impression event, and a click event for a share of them.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import random
import sys
import time

import laser_sdk as ls

import common as c
import schema as s
from hist import Hist
from lane import Lane

TEST = "bid"


async def setup() -> int:
    laser = await c.connect()
    try:
        topics = ((s.REQUESTS, s.SHARDS, s.AUCTION_RETENTION_MS), (s.REPLIES, s.REPLY_PARTITIONS, s.AUCTION_RETENTION_MS),
                  (s.EVENTS, s.EVENT_PARTITIONS, s.EVENT_RETENTION_MS))
        for topic, parts, keep in topics:
            # The producer creates the topic, so its expiry is applied (the SDK applies
            # expire_after_ms only when it creates the topic itself).
            p = laser.stream(s.STREAM).topic(topic).producer(
                partitions=parts, create_stream=True, create_topic=True, expire_after_ms=keep)
            await p.init()
            await p.shutdown()
            c.event(TEST, "topic_created", topic=topic, partitions=parts, expire_after_ms=keep)
            print(f"created {s.STREAM}/{topic}: {parts} partitions, expiry {keep / 3_600_000:g} h")
    finally:
        await laser.close()
    return 0


async def cleanup() -> int:
    laser = await c.connect()
    try:
        await laser.stream(s.STREAM).delete()
    finally:
        await laser.close()
    return 0


async def send(shard: int) -> int:
    role = f"exchange-send-{shard}"
    c.register_client(role)
    rng = random.Random(7000 + shard)
    lane = Lane(s.REQUESTS, shard, s.LINGER_REQUEST_MS)
    task = asyncio.create_task(lane.run())
    steps, duration = s.schedule()
    share = 1.0 / s.SHARDS
    t_zero_ns = s.start_ns() or time.time_ns()
    seq, owed, max_lag, backpressure_s = 0, 0.0, 0.0, 0.0
    tick = 0.002
    gc.freeze()
    await asyncio.sleep(max(0.0, (t_zero_ns - time.time_ns()) / 1e9))
    start = last = next_t = time.monotonic()
    c.event(TEST, "sender_start", shard=shard)
    while True:
        now = time.monotonic()
        t = now - start
        if t >= duration or s.aborted():
            break
        if len(lane.queue) > s.QUEUE_CAP:
            await asyncio.sleep(0.01)
            backpressure_s += 0.01
            last = next_t = time.monotonic()  # requests not generated while blocked are not made up later
            continue
        owed += s.rate_at(steps, t) * share * (now - last)
        last = now
        n = int(owed)
        owed -= n
        for _ in range(n):
            lane.put(seq, s.encode_request(shard, seq, time.time_ns(), 100_000 + rng.randrange(900_000)))
            seq += 1
        next_t += tick
        lag = time.monotonic() - next_t
        max_lag = max(max_lag, lag)
        await asyncio.sleep(max(0.0, -lag))
    lane.close()
    await task
    secs = time.monotonic() - start
    result = {"shard": shard, "sent": seq, "failed": sorted(lane.failed), "seconds": round(secs, 1),
              "backpressure_s": round(backpressure_s, 2), "max_schedule_lag_ms": round(max_lag * 1000, 1),
              "lane": lane.summary(secs)}
    c.write_result(role, result)
    c.unregister_client(role)
    print({k: v for k, v in result.items() if k != "failed"}, flush=True)
    return 0 if not lane.failed else 1


class Auctions:
    """Open auctions of one shard, closed when every bidder replied or at the deadline."""

    def __init__(self, shard: int, lanes: dict[int, Lane], cap: int):
        self.shard, self.lanes = shard, lanes
        self.open: dict[int, list] = {}  # seq -> [created_ns, replies, best price, best bidder]
        self.closed = bytearray((cap + 7) // 8)
        self.cap = cap
        self.eseq = 0
        self.stats = {"auctions_closed": 0, "closed_all_replied": 0, "closed_at_deadline": 0, "auctions_won": 0,
                      "events_win": 0, "events_click": 0}

    def is_closed(self, seq: int) -> bool:
        return seq < self.cap and bool(self.closed[seq >> 3] & (1 << (seq & 7)))

    def close(self, seq: int, a: list, at_deadline: bool) -> None:
        del self.open[seq]
        if seq < self.cap:
            self.closed[seq >> 3] |= 1 << (seq & 7)
        self.stats["auctions_closed"] += 1
        self.stats["closed_at_deadline" if at_deadline else "closed_all_replied"] += 1
        created, _, price, bidder = a
        if price <= 0:
            return
        self.stats["auctions_won"] += 1
        now = time.time_ns()
        lane = self.lanes[s.event_partition(self.shard, seq)]
        lane.put(self.eseq, s.encode_event(self.shard, self.eseq, s.WIN, seq, bidder, price, created, now))
        self.eseq += 1
        self.stats["events_win"] += 1
        if s.clicked(self.shard, seq):
            lane.put(self.eseq, s.encode_event(self.shard, self.eseq, s.CLICK, seq, bidder, price, created, now))
            self.eseq += 1
            self.stats["events_click"] += 1

    def sweep(self) -> None:
        """Close every open auction whose deadline has passed."""
        limit = time.time_ns() - int(s.DEADLINE_MS * 1e6)
        for seq in [q for q, a in self.open.items() if a[0] <= limit]:
            self.close(seq, self.open[seq], True)


async def collect(collector: int) -> int:
    """Collector `collector` reads bid-replies partition `collector`. Its event sequence numbers are its
    own, so ad events are numbered per collector."""
    role = f"exchange-collect-{collector}"
    c.register_client(role)
    cap = s.expected_per_shard()
    lanes = {p: Lane(s.EVENTS, p, s.LINGER_EVENT_MS) for p in range(s.EVENT_PARTITIONS)}
    lane_tasks = [asyncio.create_task(l.run()) for l in lanes.values()]
    auctions = Auctions(collector, lanes, cap)
    trackers = {b: c.BitTracker(cap) for b in range(s.BIDDERS)}
    st = {"phases": {}, "seconds": {}, "errors": {}, "slow": [], "replies": 0, "late": 0, "late_by_phase": {},
          "replies_by_phase": {}}
    stop = lambda: (c.OUT / "stop_collect").exists()
    t0 = s.start_ns()
    ph = s.phases()
    deadline_ns = int(s.DEADLINE_MS * 1e6)
    laser = await c.connect()
    consumer = s.make_consumer(laser, s.REPLIES, "exchange", collector)
    await consumer.init()
    gc.freeze()
    c.event(TEST, "collector_start", collector=collector)

    async def sweeper():
        while not stop() or auctions.open:
            await asyncio.sleep(0.005)
            auctions.sweep()

    async def guard():
        """Ramp guard: stop the requests when the round-trip p99 over the last ABORT_WINDOW_S seconds
        passes ABORT_P99_MS (a sustained slowdown, not one slow second)."""
        while not stop():
            await asyncio.sleep(1)
            sec = int((time.time_ns() - t0) / 1e9) - 3
            if sec < 30:
                continue
            win = Hist()
            for k in range(sec - s.ABORT_WINDOW_S + 1, sec + 1):
                if k in st["seconds"]:
                    win.merge(st["seconds"][k])
            if win.n >= 500 and win.pct(0.99) > s.ABORT_P99_MS:
                s.abort(f"{s.ABORT_WINDOW_S} s round-trip p99 {win.pct(0.99):.1f} ms over {s.ABORT_P99_MS:g} ms at second {sec}")
                return

    sweep_task = asyncio.create_task(sweeper())
    guard_task = asyncio.create_task(guard()) if s.ABORT_P99_MS else None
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
                    c.event(TEST, "collector_read_error", collector=collector, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                s.abort(f"collector read error: {key}")
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            now = time.time_ns()
            bidder, rshard, seq, created, received, replied, price = s.decode_reply(m.payload)
            trackers[bidder].add(seq)
            rel = (created - t0) / 1e9
            phase = s.phase_at(ph, rel)
            rt = (now - created) / 1e6
            hop1, hop2 = (received - created) / 1e6, (now - replied) / 1e6
            d = st["phases"].setdefault(phase, {})
            for name, value in (("round_trip", rt), ("to_bidder", hop1), ("to_exchange", hop2),
                                ("transport", hop1 + hop2)):
                d.setdefault(name, Hist()).add(value)
            st["seconds"].setdefault(int(rel), Hist()).add(rt)
            st["replies"] += 1
            st["replies_by_phase"][phase] = st["replies_by_phase"].get(phase, 0) + 1
            if rt > s.DEADLINE_MS and len(st["slow"]) < 20000:  # every late reply, to study the pattern
                st["slow"].append([round(rel, 4), round(rt, 1), round(hop1, 1), round(hop2, 1), bidder])
            a = auctions.open.get(seq)
            if a is None:
                if auctions.is_closed(seq) or now - created > deadline_ns:
                    # missed its auction: either already closed, or its deadline passed before any reply came
                    st["late"] += 1
                    st["late_by_phase"][phase] = st["late_by_phase"].get(phase, 0) + 1
                    if not auctions.is_closed(seq):
                        auctions.open[seq] = [created, 1, 0, 0]
                        auctions.close(seq, auctions.open[seq], True)
                    continue
                a = auctions.open[seq] = [created, 0, 0, 0]
            a[1] += 1
            if price > a[2]:
                a[2], a[3] = price, bidder
            if a[1] >= s.BIDDERS:
                auctions.close(seq, a, False)
    finally:
        await consumer.shutdown()
        await laser.close()
    await sweep_task
    if guard_task:
        guard_task.cancel()
    for l in lanes.values():
        l.close()
    await asyncio.gather(*lane_tasks)
    for b, tr in trackers.items():
        (c.OUT / f"bits-replies-c{collector}-b{b}.bin").write_bytes(bytes(tr.bits))
    secs = max(1.0, (time.time_ns() - t0) / 1e9)
    result = {"collector": collector, "shard": collector // s.COLLECTORS, "replies": st["replies"], "late": st["late"], "late_by_phase": st["late_by_phase"],
              "replies_by_phase": st["replies_by_phase"], "events_sent": auctions.eseq,
              "event_send_failed": sorted(x for l in lanes.values() for x in l.failed),
              "event_lanes": [l.summary(secs) for l in lanes.values()],
              "duplicates": sum(t.duplicates for t in trackers.values()),
              "out_of_range": sum(t.out_of_range for t in trackers.values()),
              "errors": st["errors"], **auctions.stats,
              "phases": {p: {k: h.to_json() for k, h in d.items()} for p, d in st["phases"].items()},
              "seconds": {str(k): h.to_json() for k, h in st["seconds"].items()}, "slow": st["slow"]}
    (c.OUT / f"{role}.json").write_text(json.dumps(result))
    c.unregister_client(role)
    print({k: v for k, v in result.items() if k not in ("phases", "seconds", "slow", "event_send_failed")}, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["setup", "send", "collect", "cleanup"])
    p.add_argument("--shard", type=int, default=0)
    a = p.parse_args()
    if a.action == "setup":
        return asyncio.run(setup())
    if a.action == "cleanup":
        return asyncio.run(cleanup())
    if a.action == "send":
        return asyncio.run(send(a.shard))
    return asyncio.run(collect(a.shard))


if __name__ == "__main__":
    sys.exit(main())
