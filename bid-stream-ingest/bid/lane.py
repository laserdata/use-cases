"""One partition's send queue on its own connection, sending the way a service using the Laser SDK
does: a batch goes out when MAX_BATCH records are queued or the oldest has waited the linger,
and the next batch waits for the previous one's acknowledgement. Every failed record is kept, so
the report can tell a lost record from one that was never acknowledged."""
from __future__ import annotations

import asyncio
import time

import common as c
import schema as s


class Lane:
    def __init__(self, topic: str, partition: int, linger_ms: float, test: str = "bid"):
        self.topic, self.partition, self.linger_ms, self.test = topic, partition, linger_ms, test
        self.queue: list[tuple[int, bytes]] = []  # (id for the report, record)
        self.wake = asyncio.Event()
        self.done = False
        self.acked = 0
        self.failed: list[int] = []
        self.send_ms: list[float] = []
        self.batches = 0
        self.records = 0
        self.per_second: dict[int, int] = {}  # batches sent per second of the run (from start_ns)

    def put(self, ident: int, record: bytes) -> None:
        self.queue.append((ident, record))
        self.wake.set()

    def close(self) -> None:
        self.done = True
        self.wake.set()

    async def run(self) -> None:
        laser = await c.connect()
        producer = laser.stream(s.STREAM).topic(self.topic).producer(
            partition=self.partition, batch_length=1000, create_topic=False)
        await producer.init()
        try:
            while True:
                n = await s.linger_batch(self.queue, self.wake, lambda: self.done, self.linger_ms)
                if n == 0:
                    break
                batch, self.queue = self.queue[:n], self.queue[n:]
                t0 = time.perf_counter()
                try:
                    await producer.send_batch([r for _, r in batch])
                    self.acked += len(batch)
                    self.send_ms.append((time.perf_counter() - t0) * 1000)
                    self.batches += 1
                    self.records += len(batch)
                    sec = int((time.time_ns() - s.start_ns()) / 1e9)
                    self.per_second[sec] = self.per_second.get(sec, 0) + 1
                except Exception as error:  # reported, never silently dropped
                    self.failed.extend(i for i, _ in batch)
                    s.abort(f"{self.topic} send error on partition {self.partition}")
                    c.event(self.test, "send_error", topic=self.topic, partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
        finally:
            await producer.shutdown()
            await laser.close()

    def summary(self, seconds: float) -> dict:
        ms = sorted(self.send_ms)
        pick = lambda q: round(ms[min(len(ms) - 1, int(q * len(ms)))], 2) if ms else None
        return {"topic": self.topic, "partition": self.partition, "linger_ms": self.linger_ms,
                "acked": self.acked, "failed": len(self.failed), "batches": self.batches,
                "batches_per_s": round(self.batches / seconds, 1) if seconds else None,
                "per_second": {str(k): v for k, v in sorted(self.per_second.items())},
                "mean_batch": round(self.records / self.batches, 2) if self.batches else 0,
                "send_ack_ms": {"p50": pick(0.5), "p99": pick(0.99), "p999": pick(0.999), "max": pick(1.0)}}
