"""App events: what a mobile/web app's backend writes to the `app-events` topic.

  python events.py setup               create the stream and both topics (24-hour retention)
  python events.py produce --index K   one event producer; it owns partitions p % PRODUCERS == K
  python events.py cleanup             delete the stream

Traffic is session-shaped: SESSIONS live sessions are spread over the producers; each event goes to a
random live session, which emits a session start, then views (mostly of 1-3 products it is interested
in), add-to-carts and the odd purchase, and ends after about 15 events, when a new session of a random
user replaces it. A user's events always go to the same partition (keyed by user id). The rate follows
TRIG_SCHEDULE.

Each partition has its own connection and send queue; a send goes out when TRIG_MAX_BATCH events are
queued or the oldest has waited TRIG_LINGER_MS. Every acknowledged event is also appended to a local
log (events-log-K.bin), the input for the offline ground truth in report.py.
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

TEST = "triggers"


async def setup() -> int:
    laser = await c.connect()
    try:
        for topic in (s.EVENTS, s.ACTIONS):
            # The producer creates the topic, so expire_after_ms is applied (the SDK applies it only then).
            p = laser.stream(s.STREAM).topic(topic).producer(
                partitions=s.PARTITIONS, create_stream=True, create_topic=True, expire_after_ms=s.RETENTION_MS)
            await p.init()
            await p.shutdown()
        c.event(TEST, "setup", stream=s.STREAM, partitions=s.PARTITIONS, retention_ms=s.RETENTION_MS)
        print(f"created {s.STREAM}: {s.EVENTS} and {s.ACTIONS}, {s.PARTITIONS} partitions, "
              f"retention {s.RETENTION_MS / 3_600_000:g} h")
    finally:
        await laser.close()
    return 0


async def cleanup() -> int:
    laser = await c.connect()
    try:
        await laser.stream(s.STREAM).delete()
    except Exception as error:
        print(f"cleanup: {type(error).__name__}: {str(error)[:120]}")
    finally:
        await laser.close()
    return 0


class Lane:
    """One partition's send queue and its own connection."""

    def __init__(self, partition: int, log):
        self.partition = partition
        self.log = log
        self.queue: list[tuple[bytes, bytes]] = []  # (log record, event)
        self.wake = asyncio.Event()
        self.done = False
        self.acked = 0
        self.failed = 0
        self.send_ms: list[float] = []
        self.batches = 0

    async def run(self) -> None:
        laser = await c.connect()
        producer = laser.stream(s.STREAM).topic(s.EVENTS).producer(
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
                    await producer.send_batch([e for _, e in batch])
                    self.acked += len(batch)
                    self.batches += 1
                    self.send_ms.append((time.perf_counter() - t0) * 1000)
                    self.log.write(b"".join(r for r, _ in batch))  # acknowledged: part of the ground truth
                except Exception as error:  # reported, never silently dropped
                    self.failed += len(batch)
                    s.abort(f"event send error on partition {self.partition}")
                    c.event(TEST, "send_error", partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
        finally:
            await producer.shutdown()
            await laser.close()


class Session:
    __slots__ = ("user", "interest", "left")

    def __init__(self, rng: random.Random, owned: set[int]):
        while True:
            self.user = rng.randrange(s.USERS)
            if s.partition_of_user(self.user) in owned:
                break
        self.interest = [rng.randrange(s.PRODUCTS) for _ in range(rng.randint(1, 3))]
        self.left = max(3, int(rng.expovariate(1 / 15)))


async def produce(index: int) -> int:
    role = f"producer-{index}"
    c.register_client(role)
    rng = random.Random(7000 + index)
    owned = {p for p in range(s.PARTITIONS) if p % s.PRODUCERS == index}
    share = len(owned) / s.PARTITIONS
    log = open(c.OUT / f"events-log-{index}.bin", "wb", buffering=1 << 20)
    lanes = {p: Lane(p, log) for p in owned}
    tasks = [asyncio.create_task(lane.run()) for lane in lanes.values()]
    sessions = [Session(rng, owned) for _ in range(max(10, int(s.SESSIONS * share)))]
    fresh = [True] * len(sessions)
    steps, duration = s.schedule()
    t_zero_ns = s.start_ns() or time.time_ns()
    seq, owed, max_lag = 0, 0.0, 0.0
    tick = 0.005
    gc.freeze()
    await asyncio.sleep(max(0.0, (t_zero_ns - time.time_ns()) / 1e9))
    start = last = next_t = time.monotonic()
    c.event(TEST, "producer_start", index=index, partitions=sorted(owned))
    queue_cap = 50_000  # per partition; past this the producer waits instead of buffering without limit
    backpressure_s = 0.0
    counts = [0, 0, 0, 0]
    while True:
        now = time.monotonic()
        t = now - start
        if t >= duration or s.aborted():
            break
        if any(len(l.queue) > queue_cap for l in lanes.values()):
            await asyncio.sleep(0.01)
            backpressure_s += 0.01
            last = next_t = time.monotonic()  # events not generated while blocked are not made up later
            continue
        owed += s.rate_at(steps, t) * share * (now - last)
        last = now
        n = int(owed)
        owed -= n
        for _ in range(n):
            i = rng.randrange(len(sessions))
            ss = sessions[i]
            if fresh[i]:
                kind, product, cents = s.SESSION_START, 0, 0
                fresh[i] = False
            else:
                r = rng.random()
                product = rng.choice(ss.interest) if rng.random() < 0.8 else rng.randrange(s.PRODUCTS)
                if r < 0.78:
                    kind, cents = s.VIEW, 0
                elif r < 0.95:
                    kind, cents = s.CART, 0
                else:
                    kind, cents = s.PURCHASE, int(rng.lognormvariate(8.6, 0.7))
            created = time.time_ns()
            lane = lanes[s.partition_of_user(ss.user)]
            lane.queue.append((s.LOG.pack(seq, created, ss.user, kind, product, cents),
                               s.encode_event(index, seq, created, ss.user, kind, product, cents)))
            lane.wake.set()
            counts[kind] += 1
            seq += 1
            ss.left -= 1
            if ss.left <= 0:
                sessions[i] = Session(rng, owned)
                fresh[i] = True
        next_t += tick
        lag = time.monotonic() - next_t
        max_lag = max(max_lag, lag)
        await asyncio.sleep(max(0.0, -lag))
    for lane in lanes.values():
        lane.done = True
        lane.wake.set()
    await asyncio.gather(*tasks)
    log.close()
    send_ms = sorted(x for lane in lanes.values() for x in lane.send_ms)
    pick = lambda q: round(send_ms[min(len(send_ms) - 1, int(q * len(send_ms)))], 2) if send_ms else None
    seconds = time.monotonic() - start
    batches = sum(l.batches for l in lanes.values())
    result = {
        "index": index, "partitions": sorted(owned), "sent": seq,
        "acked": sum(l.acked for l in lanes.values()), "failed": sum(l.failed for l in lanes.values()),
        "kinds": dict(zip(["session_start", "view", "cart", "purchase"], counts)),
        "seconds": round(seconds, 1), "backpressure_s": round(backpressure_s, 2),
        "max_schedule_lag_ms": round(max_lag * 1000, 1),
        "send_ack_ms": {"p50": pick(0.5), "p99": pick(0.99), "p999": pick(0.999), "max": pick(1.0)},
        "batches": batches, "batches_per_s": round(batches / seconds, 1) if seconds else 0,
        "mean_batch": round(sum(l.acked for l in lanes.values()) / batches, 2) if batches else 0,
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
