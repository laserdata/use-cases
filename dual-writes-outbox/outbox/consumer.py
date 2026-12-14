"""The downstream service: one Laser SDK consumer reads every order event and checks it.

Each event carries its order id and the time the order was written. The consumer keeps one bit
per order id (duplicates counted, never folded), and the delay from the order's write to the
event's arrival. It stops once it has seen as many distinct orders as `committed_count` (written
by run.sh after the outbox has drained), or after 120 s without new events from then on.

Writes consumer.json and seen.bin (the bitmap, joined with PostgreSQL by verify.py).
"""
from __future__ import annotations

import asyncio
import os
import struct
import time

import laser_sdk as ls

import common as c

STREAM = os.environ.get("STREAM", "outbox-test")
TOPIC = os.environ.get("TOPIC", "orders")
ORDERS = c.scaled(float(os.environ.get("ORDERS", 7_000_000)))
HEAD = struct.Struct("<QQ")
# Delay histogram: 0.1 ms buckets up to 100 ms, then 10 ms buckets up to 10 min.
FINE, COARSE = 1000, 60_000


def committed_target() -> int | None:
    f = c.OUT / "committed_count"
    return int(f.read_text()) if f.exists() else None


def percentile(fine: list[int], coarse: list[int], total: int, q: float) -> float | None:
    if total == 0:
        return None
    rank, seen = q * total, 0
    for i, n in enumerate(fine):
        seen += n
        if seen >= rank:
            return (i + 1) * 0.1
    for i, n in enumerate(coarse):
        seen += n
        if seen >= rank:
            return 100 + (i + 1) * 10
    return None


async def main() -> int:
    c.register_client("consumer")
    tracker = c.BitTracker(ORDERS)
    fine, coarse = [0] * FINE, [0] * COARSE
    max_delay_ms = 0.0
    errors: dict[str, int] = {}
    recreations = 0
    recreated_at: list[float] = []
    repeat_seconds: dict[int, int] = {}
    laser = await c.connect()
    group = laser.stream(STREAM).topic(TOPIC).consumer_group("order-events")

    async def build():
        # Retried: during a network drop the group join itself can fail; count it, keep trying.
        while True:
            try:
                consumer = group.consumer(polling="first")
                await consumer.init()
                return consumer
            except Exception as error:
                key = f"init {type(error).__name__}: {str(error)[:120]}"
                errors[key] = errors.get(key, 0) + 1
                await asyncio.sleep(1)

    consumer = await build()
    last_new = time.time()
    while True:
        try:
            m = await consumer.next_within(2000)
        except ls.TimeoutError:
            m = None
        except Exception as error:  # recorded, then the consumer keeps going
            key = f"{type(error).__name__}: {str(error)[:140]}"
            if key not in errors:
                c.event("consumer", "consumer_error", error=key)
            errors[key] = errors.get(key, 0) + 1
            await asyncio.sleep(0.2)
            m = None
        now = time.time()
        if m is not None:
            order_id, created_us = HEAD.unpack_from(m.payload)
            before = tracker.unique
            tracker.add(order_id)
            if tracker.unique > before:
                last_new = now
            else:
                # A repeat: the handler skips an order id it has already processed. Record when,
                # so verify.py can tie repeats to consumer rebuilds (reads resume at the last
                # stored offset) rather than to the stream.
                repeat_seconds[int(now)] = repeat_seconds.get(int(now), 0) + 1
            delay_ms = max(0.0, (now * 1e6 - created_us) / 1000)
            max_delay_ms = max(max_delay_ms, delay_ms)
            if delay_ms < 100:
                fine[int(delay_ms * 10)] += 1
            else:
                coarse[min(COARSE - 1, int((delay_ms - 100) / 10))] += 1
            continue
        target = committed_target()
        if target is not None and (tracker.unique >= target or now - last_new > 120):
            break
        if now - last_new > 30 and target is None:
            # No events for 30 s while orders are still being written: rebuild, and count it.
            recreations += 1
            recreated_at.append(now)
            c.event("consumer", "consumer_recreated")
            try:
                await consumer.shutdown()
            except Exception:
                pass
            consumer = await build()
            last_new = now
    # A few more seconds, so a late duplicate would still be counted.
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            m = await consumer.next_within(1000)
            tracker.add(HEAD.unpack_from(m.payload)[0])
        except Exception:
            pass
    try:
        await consumer.shutdown()
    except Exception:
        pass
    total = sum(fine) + sum(coarse)
    (c.OUT / "seen.bin").write_bytes(bytes(tracker.bits))
    c.write_result("consumer", {
        "orders_planned": ORDERS, "events_received": tracker.unique + tracker.duplicates + tracker.out_of_range,
        "distinct_orders": tracker.unique, "duplicates": tracker.duplicates, "out_of_range": tracker.out_of_range,
        "end_to_end_delay_ms": {"p50": percentile(fine, coarse, total, 0.5), "p90": percentile(fine, coarse, total, 0.9),
                                "p99": percentile(fine, coarse, total, 0.99), "max": round(max_delay_ms, 1)},
        "errors": errors, "recreations": recreations, "recreated_at": recreated_at,
        "repeats_skipped": tracker.duplicates,
        "repeat_seconds": {str(k): v for k, v in sorted(repeat_seconds.items())},
    })
    c.unregister_client("consumer")
    await laser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
