"""Payment traffic: the authorizations a payment gateway writes to the `payments` topic.

  python payments.py setup               create the stream and both topics (7-day retention)
  python payments.py produce --index K   one gateway process; it owns partitions p % PRODUCERS == K
  python payments.py cleanup             delete the stream

Each payment is stamped with its creation time and a sequence number, keyed by card (a card's
payments always go to the same partition), and queued for its partition. Each partition has its
own connection and sends whatever is queued as one batch as soon as the previous send was
acknowledged, so a payment never waits for a batch to fill. The rate follows FRAUD_SCHEDULE.

Normal traffic: 80% of payments from 2M cards, 20% from 100k repeat customers. On top of that,
DRAINS_PER_MINUTE cards are drained: 30 small payments in about 3 seconds. The rules must
decline every one of those after the 10th, which they can only do if each payment is counted
before the next one from the same card is decided.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import random
import sys
import time

import common as c
import schema as s

TEST = "fraud"


async def setup() -> int:
    laser = await c.connect()
    try:
        for topic in (s.PAYMENTS, s.DECISIONS):
            p = laser.stream(s.STREAM).topic(topic).producer(
                partitions=s.PARTITIONS, create_stream=True, create_topic=True,
                expire_after_ms=s.RETENTION_MS)
            await p.init()
            await p.shutdown()
        c.event(TEST, "setup", stream=s.STREAM, partitions=s.PARTITIONS, retention_ms=s.RETENTION_MS)
        print(f"created {s.STREAM}: {s.PAYMENTS} and {s.DECISIONS}, {s.PARTITIONS} partitions, "
              f"retention {s.RETENTION_MS / 86_400_000:g} days")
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


class Lane:
    """One partition's send queue and its own connection."""

    def __init__(self, partition: int):
        self.partition = partition
        self.queue: list[tuple[int, bytes]] = []
        self.wake = asyncio.Event()
        self.done = False
        self.acked = 0
        self.failed: list[int] = []
        self.send_ms: list[float] = []
        self.batch_sizes: list[int] = []

    async def run(self) -> None:
        laser = await c.connect()
        producer = laser.stream(s.STREAM).topic(s.PAYMENTS).producer(
            partition=self.partition, batch_length=1000, create_topic=False)
        await producer.init()
        try:
            while True:
                n = await s.linger_batch(self.queue, self.wake, lambda: self.done)
                if n == 0:
                    break
                batch, self.queue = self.queue[:n], self.queue[n:]
                t0 = time.perf_counter()
                try:
                    await producer.send_batch([b for _, b in batch])
                    self.acked += len(batch)
                    self.send_ms.append((time.perf_counter() - t0) * 1000)
                    self.batch_sizes.append(len(batch))
                except Exception as error:  # reported, never silently dropped
                    self.failed.extend(q for q, _ in batch)
                    s.abort(f"payment send error on partition {self.partition}")
                    c.event(TEST, "send_error", partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
        finally:
            await producer.shutdown()
            await laser.close()


def pick_card(rng: random.Random, owned: set[int], hot: bool) -> int:
    while True:
        card = rng.randrange(100_000) if hot else 100_000 + rng.randrange(s.CARDS)
        if s.partition_of_card(card) in owned:
            return card


async def produce(index: int) -> int:
    role = f"producer-{index}"
    c.register_client(role)
    rng = random.Random(1000 + index)
    owned = {p for p in range(s.PARTITIONS) if p % s.PRODUCERS == index}
    lanes = {p: Lane(p) for p in owned}
    tasks = [asyncio.create_task(lane.run()) for lane in lanes.values()]
    steps, duration = s.schedule()
    share = 1.0 / s.PRODUCERS
    drain_every = 60.0 / (s.DRAINS_PER_MINUTE * share) if s.DRAINS_PER_MINUTE else float("inf")
    drains: list[list] = []  # [card, next index, next due time, merchant, device]
    t_zero_ns = s.start_ns() or time.time_ns()
    seq, owed, max_lag, next_drain = 0, 0.0, 0.0, drain_every
    tick = 0.002
    gc.freeze()
    await asyncio.sleep(max(0.0, (t_zero_ns - time.time_ns()) / 1e9))
    last = time.monotonic()
    start = last
    next_t = start
    c.event(TEST, "producer_start", index=index, partitions=sorted(owned))

    def emit(card: int, merchant: int, device: int, cents: int, drain: int) -> None:
        nonlocal seq
        now_ns = time.time_ns()
        lane = lanes[s.partition_of_card(card)]
        lane.queue.append((seq, s.encode_payment(index, seq, now_ns, card, merchant, device, cents, drain)))
        lane.wake.set()
        seq += 1

    queue_cap = 20_000  # per partition; past this the gateway waits instead of buffering without limit
    backpressure_s = 0.0
    while True:
        now = time.monotonic()
        t = now - start
        if t >= duration or s.aborted():
            break
        if any(len(l.queue) > queue_cap for l in lanes.values()):
            await asyncio.sleep(0.01)
            backpressure_s += 0.01
            last = time.monotonic()  # payments not generated while blocked are not made up later
            next_t = last
            continue
        owed += s.rate_at(steps, t) * share * (now - last)
        last = now
        n = int(owed)
        owed -= n
        for _ in range(n):
            hot = rng.random() < 0.2
            card = pick_card(rng, owned, hot)
            emit(card, rng.randrange(s.MERCHANTS), rng.randrange(1 << 30), int(rng.lognormvariate(8, 1)), 0)
        if t >= next_drain:
            next_drain += drain_every
            drains.append([pick_card(rng, owned, False), 1, t, rng.randrange(s.MERCHANTS), rng.randrange(1 << 30)])
        for d in drains:
            while d[1] <= s.DRAIN_LENGTH and d[2] <= t:
                emit(d[0], d[3], d[4], rng.randrange(100, 300), d[1])
                d[1] += 1
                d[2] += 0.1
        drains = [d for d in drains if d[1] <= s.DRAIN_LENGTH]
        next_t += tick
        lag = time.monotonic() - next_t
        max_lag = max(max_lag, lag)
        await asyncio.sleep(max(0.0, -lag))
    for lane in lanes.values():
        lane.done = True
        lane.wake.set()
    await asyncio.gather(*tasks)
    send_ms = sorted(x for lane in lanes.values() for x in lane.send_ms)
    sizes = [x for lane in lanes.values() for x in lane.batch_sizes]
    pick = lambda q: round(send_ms[min(len(send_ms) - 1, int(q * len(send_ms)))], 2) if send_ms else None
    result = {
        "index": index, "partitions": sorted(owned), "sent": seq,
        "acked": sum(l.acked for l in lanes.values()),
        "failed": sorted(x for l in lanes.values() for x in l.failed),
        "seconds": round(time.monotonic() - start, 1), "backpressure_s": round(backpressure_s, 2), "max_schedule_lag_ms": round(max_lag * 1000, 1),
        "send_ack_ms": {"p50": pick(0.5), "p99": pick(0.99), "p999": pick(0.999), "max": pick(1.0)},
        "batches": len(sizes), "mean_batch": round(sum(sizes) / len(sizes), 2) if sizes else 0,
    }
    c.write_result(role, result)
    c.unregister_client(role)
    print(result, flush=True)
    return 0 if not result["failed"] else 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["setup", "produce", "cleanup"])
    p.add_argument("--index", type=int, default=0)
    a = p.parse_args()
    if a.action == "setup":
        return asyncio.run(setup())
    if a.action == "cleanup":
        return asyncio.run(cleanup())
    return asyncio.run(produce(a.index))


if __name__ == "__main__":
    sys.exit(main())
