"""The feature service: reads every payment, updates the card's velocity features, decides, and
writes the decision to the `decisions` topic.

  python features.py --index W     one worker; it owns partitions p % WORKERS == W

Each owned partition is read directly (not through a consumer group) on its own connection, with
the server holding a read until a payment arrives (max_wait_ms), and its decisions are written to
the same partition number of `decisions`, also on its own connection.

Features per card, over sliding windows on the payment's own time (so a replay gives the same
values): payments in the last minute, payments and amount in the last hour, distinct merchants in
the last 10 minutes, distinct devices in the last hour. Because a card's payments are read in
order from one partition, each payment is counted before the next one from that card is decided.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import sys
import time
from collections import deque

import laser_sdk as ls

import common as c
import schema as s

TEST = "fraud"
HOUR_NS, MIN_NS, TEN_MIN_NS = 3600 * 10**9, 60 * 10**9, 600 * 10**9


class Cards:
    def __init__(self):
        self.history: dict[int, deque] = {}

    def update(self, card: int, t: int, cents: int, merchant: int, device: int) -> tuple:
        h = self.history.get(card)
        if h is None:
            h = self.history[card] = deque()
        while h and t - h[0][0] > HOUR_NS:
            h.popleft()
        h.append((t, cents, merchant, device))
        n1m = amount = 0
        merchants, devices = set(), set()
        for et, ec, em, ed in reversed(h):
            age = t - et
            if age <= MIN_NS:
                n1m += 1
            if age <= TEN_MIN_NS:
                merchants.add(em)
            amount += ec
            devices.add(ed)
        return n1m, len(h), amount, len(merchants), len(devices)


class Out:
    """The decisions writer for one partition: sends whatever is queued as one batch."""

    def __init__(self, partition: int):
        self.partition = partition
        self.queue: list[bytes] = []
        self.wake = asyncio.Event()
        self.done = False
        self.failed = 0

    async def run(self) -> None:
        laser = await c.connect()
        producer = laser.stream(s.STREAM).topic(s.DECISIONS).producer(batch_length=1000, create_topic=False)
        await producer.init()
        try:
            while True:
                n = await s.linger_batch(self.queue, self.wake, lambda: self.done)
                if n == 0:
                    break
                batch, self.queue = self.queue[:n], self.queue[n:]
                groups: dict[int, list[bytes]] = {}
                for p, rec in batch:
                    groups.setdefault(p, []).append(rec)
                try:
                    for p, recs in groups.items():  # a decision goes to its payment's partition number
                        await producer.send_batch(recs, partition=p)
                except Exception as error:
                    self.failed += len(batch)
                    s.abort(f"decision send error on partition {self.partition}")
                    c.event(TEST, "decision_send_error", partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
        finally:
            await producer.shutdown()
            await laser.close()


async def read_partition(partition: int, cards: Cards, out: Out, stats: dict, stop) -> None:
    laser = await c.connect()
    consumer = s.make_consumer(laser, s.PAYMENTS, "features", partition)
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
                if key not in stats["errors"]:
                    c.event(TEST, "features_read_error", partition=partition, error=key)
                stats["errors"][key] = stats["errors"].get(key, 0) + 1
                s.abort(f"features read error: {key}")
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            received = time.time_ns()
            producer, seq, created, card, merchant, device, cents, drain = s.decode_payment(m.payload)
            n1m, n1h, amount, merchants, devices = cards.update(card, created, cents, merchant, device)
            approve = n1m <= s.CARD_1M_LIMIT and merchants <= s.MERCHANTS_10M_LIMIT
            out.queue.append((m.partition_id, s.encode_decision(producer, seq, created, received, time.time_ns(),
                                               n1m, n1h, amount, merchants, devices, approve, drain)))
            out.wake.set()
            stats["payments"] += 1
    finally:
        await consumer.shutdown()
        await laser.close()


async def run(index: int) -> int:
    role = f"features-{index}"
    c.register_client(role)
    owned = [p for p in range(s.PARTITIONS) if p % s.WORKERS == index]
    cards = Cards()  # partitions never share a card, so one table per worker is safe
    outs = {p: Out(p) for p in owned}
    stats = {"payments": 0, "errors": {}}
    stop = lambda: (c.OUT / "stop_features").exists()
    out_tasks = [asyncio.create_task(o.run()) for o in outs.values()]
    gc.freeze()
    c.event(TEST, "features_start", index=index, partitions=owned)
    await asyncio.gather(*(read_partition(p, cards, outs[p], stats, stop) for p in owned))
    for o in outs.values():
        o.done = True
        o.wake.set()
    await asyncio.gather(*out_tasks)
    result = {"index": index, "partitions": owned, "payments": stats["payments"], "errors": stats["errors"],
              "decision_send_failed": sum(o.failed for o in outs.values()), "cards": len(cards.history)}
    c.write_result(role, result)
    c.unregister_client(role)
    print(result, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--index", type=int, default=0)
    return asyncio.run(run(p.parse_args().index))


if __name__ == "__main__":
    sys.exit(main())
