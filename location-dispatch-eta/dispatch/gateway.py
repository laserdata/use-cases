"""Location gateway: receives the driver apps' GPS pings and writes them to the `pings` topic.

  python gateway.py setup               create the stream and topic (6-hour retention)
  python gateway.py produce --index K   one gateway process; it owns partitions p % GATEWAYS == K
  python gateway.py cleanup             delete the stream

Each online driver sends a ping every PING_INTERVAL_S seconds, at its own offset inside the
interval, so pings arrive evenly rather than all at once. The number of drivers online follows
LOC_SCHEDULE (rush hour = more drivers). A ping is keyed by driver id: all pings of one driver go
to the same partition. Each partition has its own connection, and a batch goes out when MAX_BATCH
pings are queued or the oldest has waited LINGER_MS.
"""
from __future__ import annotations

import argparse
import array
import asyncio
import bisect
import gc
import json
import sys
import time

import common as c
import schema as s

TEST = "dispatch"
SLOTS = 5000  # the ping interval in 1 ms slots


async def setup() -> int:
    laser = await c.connect()
    try:
        p = laser.stream(s.STREAM).topic(s.TOPIC).producer(
            partitions=s.PARTITIONS, create_stream=True, create_topic=True, expire_after_ms=s.RETENTION_MS)
        await p.init()
        await p.shutdown()
        c.event(TEST, "setup", stream=s.STREAM, partitions=s.PARTITIONS, retention_ms=s.RETENTION_MS)
        print(f"created {s.STREAM}/{s.TOPIC}: {s.PARTITIONS} partitions, retention {s.RETENTION_MS / 3_600_000:g} h")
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
        producer = laser.stream(s.STREAM).topic(s.TOPIC).producer(
            partition=self.partition, batch_length=s.MAX_BATCH, create_topic=False)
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
                    s.abort(f"ping send error on partition {self.partition}")
                    c.event(TEST, "send_error", partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
        finally:
            await producer.shutdown()
            await laser.close()


async def produce(index: int) -> int:
    role = f"gateway-{index}"
    c.register_client(role)
    owned = {p for p in range(s.PARTITIONS) if p % s.GATEWAYS == index}
    lanes = {p: Lane(p) for p in owned}
    tasks = [asyncio.create_task(lane.run()) for lane in lanes.values()]
    steps, duration = s.schedule()
    top = s.max_drivers()
    # The drivers this gateway serves, by the 1 ms slot inside the interval where each one pings.
    wheel: list[list[int]] = [[] for _ in range(SLOTS)]
    mine = 0
    for d in range(top):
        p = s.partition_of_driver(d)
        if p in owned:
            wheel[int((d * 0.6180339887) % 1.0 * SLOTS)].append(d)
            mine += 1
    sent_n = array.array("I", bytes(4 * top))  # pings sent per driver (= the next ping number)
    gseq_at_second: list[int] = []
    gseq = 0
    t_zero_ns = s.start_ns() or time.time_ns()
    gc.freeze()
    await asyncio.sleep(max(0.0, (t_zero_ns - time.time_ns()) / 1e9))
    start = time.monotonic()
    slot_ms = 0  # next 1 ms slot (since start) not yet emitted
    max_lag = 0.0
    backpressure_s = 0.0
    queue_cap = 50_000
    c.event(TEST, "gateway_start", index=index, partitions=sorted(owned), drivers=mine)
    slot_len = s.PING_INTERVAL_S * 1000 / SLOTS  # ms per slot
    while True:
        now = time.monotonic()
        t = now - start
        if t >= duration or s.aborted():
            break
        while len(gseq_at_second) <= int(t):
            gseq_at_second.append(gseq)
        if any(len(l.queue) > queue_cap for l in lanes.values()):
            await asyncio.sleep(0.01)
            backpressure_s += 0.01
            continue
        upto = int(t * 1000 / slot_len)
        if upto - slot_ms > 1000:
            max_lag = max(max_lag, (upto - slot_ms) * slot_len / 1000)
        while slot_ms < upto:
            online = s.drivers_at(steps, slot_ms * slot_len / 1000)
            drivers = wheel[slot_ms % SLOTS]
            k = bisect.bisect_left(drivers, online)
            now_ns = time.time_ns()
            for d in drivers[:k]:
                n = sent_n[d]
                lane = lanes[s.partition_of_driver(d)]
                lane.queue.append((gseq, s.encode(index, gseq, d, n, now_ns)))
                sent_n[d] = n + 1
                gseq += 1
            slot_ms += 1
        for lane in lanes.values():
            if lane.queue:
                lane.wake.set()
        lag = time.monotonic() - now
        await asyncio.sleep(max(0.0, 0.002 - lag))
    for lane in lanes.values():
        lane.done = True
        lane.wake.set()
    await asyncio.gather(*tasks)
    gseq_at_second.append(gseq)
    (c.OUT / f"sent-{role}.bin").write_bytes(sent_n.tobytes())
    send_ms = sorted(x for lane in lanes.values() for x in lane.send_ms)
    sizes = [x for lane in lanes.values() for x in lane.batch_sizes]
    pick = lambda q: round(send_ms[min(len(send_ms) - 1, int(q * len(send_ms)))], 2) if send_ms else None
    seconds = time.monotonic() - start
    result = {
        "index": index, "partitions": sorted(owned), "drivers": mine, "sent": gseq,
        "acked": sum(l.acked for l in lanes.values()),
        "failed": sorted(x for l in lanes.values() for x in l.failed),
        "seconds": round(seconds, 1), "backpressure_s": round(backpressure_s, 2),
        "max_schedule_lag_s": round(max_lag, 2),
        "send_ack_ms": {"p50": pick(0.5), "p99": pick(0.99), "p999": pick(0.999), "max": pick(1.0)},
        "batches": len(sizes), "batches_per_s": round(len(sizes) / seconds, 1) if seconds else 0,
        "mean_batch": round(sum(sizes) / len(sizes), 2) if sizes else 0,
        "gseq_at_second": gseq_at_second,
    }
    c.write_result(role, result)
    c.unregister_client(role)
    print(json.dumps({k: v for k, v in result.items() if k != "gseq_at_second"}), flush=True)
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
