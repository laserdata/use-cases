"""The services that change stock, prices and order status, writing each change to the stream.

  python changes.py setup              create the stream and both topics (3-day message expiry)
  python changes.py produce --index K  one writer: it owns lane K (one partition of one topic)
  python changes.py cleanup            delete the stream

Catalog writers change stock (75%) and prices (25%) across STORES x SKUS store+SKU keys; 30% of the
changes hit the sale items (the first HOT_KEYS / STORES SKUs of every store), so those keys change
many times a minute. Order writers open orders and move each one through placed -> paid -> picked ->
shipped -> delivered over the next seconds to minutes. Every change carries its key's next version.

Each writer sends its partition's queued changes as one batch when MAX_BATCH are queued or the oldest
has waited LINGER_MS, and waits for the cluster's acknowledgement before the next send, so a key's
changes are stored in the order they were made. The rate follows VIEWS_SCHEDULE.

At the end each writer saves the true latest version and value of every key it owns
(truth-<index>.bin), which report.py compares against every view.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import heapq
import random
import sys
import time
from array import array

import common as c
import schema as s

TEST = "views"


async def setup() -> int:
    """The topics are created by a producer, so the 3-day expiry is applied when each topic is made.
    Nothing else may create them first (the Laser SDK ignores expire_after_ms for an existing topic)."""
    laser = await c.connect()
    try:
        for topic, parts in s.PARTITIONS.items():
            p = laser.stream(s.STREAM).topic(topic).producer(
                partitions=parts, create_stream=True, create_topic=True, expire_after_ms=s.RETENTION_MS)
            await p.init()
            await p.shutdown()
        c.event(TEST, "setup", stream=s.STREAM, partitions=s.PARTITIONS, retention_ms=s.RETENTION_MS)
        print(f"created {s.STREAM}: {s.CATALOG} ({s.CATALOG_PARTITIONS} partitions) and {s.ORDERS} "
              f"({s.ORDER_PARTITIONS}), message expiry {s.RETENTION_MS / 86_400_000:g} days")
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
    """The partition's send queue and its own connection."""

    def __init__(self, topic: str, partition: int):
        self.topic, self.partition = topic, partition
        self.queue: list[tuple[int, bytes]] = []
        self.wake = asyncio.Event()
        self.done = False
        self.acked = 0
        self.failed: list[int] = []
        self.send_ms: list[float] = []
        self.batch_sizes: list[int] = []
        self.batch_times: list[float] = []

    async def run(self) -> None:
        laser = await c.connect()
        producer = laser.stream(s.STREAM).topic(self.topic).producer(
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
                    self.batch_times.append(time.time())
                except Exception as error:  # reported, never silently dropped
                    self.failed.extend(q for q, _ in batch)
                    s.abort(f"send error on {self.topic} partition {self.partition}")
                    c.event(TEST, "send_error", topic=self.topic, partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
        finally:
            await producer.shutdown()
            await laser.close()


class Catalog:
    """Stock and price changes for the store+SKU keys of one partition."""

    def __init__(self, partition: int, rng: random.Random):
        self.rng = rng
        owned = [k for k in range(s.CATALOG_KEYS) if s.catalog_partition(k) == partition]
        hot_skus = max(1, s.HOT_KEYS // s.STORES)
        self.hot = [k for k in owned if k % s.SKUS < hot_skus]
        self.keys = owned
        self.ver = array("I", bytes(4 * s.CATALOG_KEYS))
        self.stock = array("i", bytes(4 * s.CATALOG_KEYS))
        self.price = array("i", bytes(4 * s.CATALOG_KEYS))

    def next(self) -> tuple[int, int, int]:
        rng = self.rng
        k = rng.choice(self.hot) if rng.random() < s.HOT_SHARE else rng.choice(self.keys)
        self.ver[k] += 1
        if rng.random() < s.STOCK_SHARE / (s.STOCK_SHARE + s.PRICE_SHARE):
            v = rng.randrange(0, 500)
            self.stock[k] = v
            return 1, k, v
        v = rng.randrange(199, 99_999)
        self.price[k] = v
        return 2, k, v

    def truth(self) -> bytes:
        return self.ver.tobytes() + self.stock.tobytes() + self.price.tobytes()


class Orders:
    """Orders of one partition, each moving through the five statuses."""

    def __init__(self, partition: int, rng: random.Random):
        self.rng, self.partition = rng, partition
        self.next_id = partition
        self.pending: list[tuple[float, int, int]] = []  # (due second, order id, next status)
        self.ver = array("I", bytes(4 * s.max_orders()))
        self.opened = 0
        # seconds after the previous status (placed is immediate)
        self.gaps = ((0.5, 3.0), (5.0, 30.0), (10.0, 60.0), (10.0, 60.0))

    def open(self, t: float) -> tuple[int, int, int]:
        oid = self.next_id
        self.next_id += s.ORDER_PARTITIONS
        if oid >= len(self.ver):
            raise RuntimeError("more orders than max_orders(); raise the bound")
        self.opened += 1
        self.ver[oid] = 1
        heapq.heappush(self.pending, (t + self.rng.uniform(*self.gaps[0]), oid, 2))
        return 3, oid, 1

    def due(self, t: float):
        while self.pending and self.pending[0][0] <= t:
            _, oid, status = heapq.heappop(self.pending)
            self.ver[oid] = status
            if status < len(s.STATUSES):
                heapq.heappush(self.pending, (t + self.rng.uniform(*self.gaps[status - 1]), oid, status + 1))
            yield 3, oid, status

    def truth(self) -> bytes:
        return self.ver.tobytes()


async def produce(index: int) -> int:
    topic, partition = s.lanes()[index]
    role = f"writer-{index}"
    c.register_client(role)
    rng = random.Random(7000 + index)
    lane = Lane(topic, partition)
    model = Catalog(partition, rng) if topic == s.CATALOG else Orders(partition, rng)
    task = asyncio.create_task(lane.run())
    steps, duration = s.schedule()
    share = s.lane_share(topic)
    t_zero_ns = s.start_ns() or time.time_ns()
    seq, owed, max_lag = 0, 0.0, 0.0
    tick = 0.002
    gc.freeze()
    await asyncio.sleep(max(0.0, (t_zero_ns - time.time_ns()) / 1e9))
    start = last = next_t = time.monotonic()
    c.event(TEST, "writer_start", index=index, topic=topic, partition=partition)

    def emit(kind: int, key: int, value: int) -> None:
        nonlocal seq
        ver = model.ver[key]
        lane.queue.append((seq, s.encode(kind, index, seq, time.time_ns(), key, ver, value,
                                         s.store_of(key) if kind != 3 else 0)))
        seq += 1

    queue_cap = 20_000  # past this the writer waits instead of buffering without limit
    backpressure_s = 0.0
    while True:
        now = time.monotonic()
        t = now - start
        if t >= duration or s.aborted():
            break
        if len(lane.queue) > queue_cap:
            await asyncio.sleep(0.01)
            backpressure_s += 0.01
            last = next_t = time.monotonic()  # changes not made while blocked are not made up later
            continue
        rate = s.rate_at(steps, t) * share
        if topic == s.ORDERS:
            rate /= len(s.STATUSES)  # each order makes five status changes
        owed += rate * (now - last)
        last = now
        n = int(owed)
        owed -= n
        for _ in range(n):
            if topic == s.CATALOG:
                emit(*model.next())
            else:
                emit(*model.open(t))
        if topic == s.ORDERS:
            for change in model.due(t):
                emit(*change)
        if lane.queue:
            lane.wake.set()
        next_t += tick
        lag = time.monotonic() - next_t
        max_lag = max(max_lag, lag)
        await asyncio.sleep(max(0.0, -lag))
    lane.done = True
    lane.wake.set()
    await task
    (c.OUT / f"truth-{index}.bin").write_bytes(model.truth())
    send_ms = sorted(lane.send_ms)
    sizes = lane.batch_sizes
    pick = lambda q: round(send_ms[min(len(send_ms) - 1, int(q * len(send_ms)))], 2) if send_ms else None
    busy = (lane.batch_times[-1] - lane.batch_times[0]) if len(lane.batch_times) > 1 else 0
    result = {
        "index": index, "topic": topic, "partition": partition, "sent": seq, "acked": lane.acked,
        "failed": sorted(lane.failed), "seconds": round(time.monotonic() - start, 1),
        "backpressure_s": round(backpressure_s, 2), "max_schedule_lag_ms": round(max_lag * 1000, 1),
        "send_ack_ms": {"p50": pick(0.5), "p99": pick(0.99), "p999": pick(0.999), "max": pick(1.0)},
        "batches": len(sizes), "mean_batch": round(sum(sizes) / len(sizes), 2) if sizes else 0,
        "batches_per_s": round(len(sizes) / busy, 1) if busy else None,
        "batches_per_s_peak": max_per_second(lane.batch_times),
        "orders_opened": getattr(model, "opened", None),
    }
    c.write_result(role, result)
    c.unregister_client(role)
    print(result, flush=True)
    return 0 if not result["failed"] else 1


def max_per_second(times: list[float]) -> int:
    per: dict[int, int] = {}
    for x in times:
        per[int(x)] = per.get(int(x), 0) + 1
    return max(per.values()) if per else 0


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
