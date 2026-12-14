"""A consumer group that stops for hours while producers keep writing, on a topic with retention.

The topic has message expiry and a topic size limit that are both far shorter/smaller than what
arrives while the consumer is away. Laser Streams keeps every record that a consumer group with a
stored offset has not read yet (retention stops at the lowest stored consumer offset), so the
consumer must resume at its exact stored offset and read every record, and the disk must come back
within the topic's limit once it has caught up.

Steps (run.sh runs them in order):
  setup     create the stream and topic with retention (EXPIRY_MS, MAX_TOPIC_BYTES, PARTITIONS)
  produce   one paced producer writes numbered 1 KiB records at RATE for the whole test; it writes
            produced.json (confirmed count) when done
  consume   one group consumer reads live with the standard Laser SDK settings (auto_commit="all"),
            until <out>/stop_consumer exists, then shuts down cleanly (stores its handled prefix) and
            saves which records it saw to seen-before.bin
  resume    a new process joins the same group, reads the server's stored offset per partition,
            checks the first record it gets on each partition is the one right after it, and reads
            until every record the producer confirmed has arrived; checks 0 missing, 0 duplicates
            across both lifetimes
  probe     every PROBE_S seconds, reads the first available record of each partition with a reader
            that stores no offset (so it holds nothing back), to record where retention has trimmed
            the log to; runs until <out>/stop exists
  cleanup   deletes the stream

Usage: python stopped.py <step> [--mode stopped|retention]
  stopped    the test above
  retention  the same producer and topic with no consumer group at all: retention alone bounds disk
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

import common as c

TEST = "stopped"
STREAM, TOPIC, GROUP = "p2-stopped", "events", "billing"
PARTITIONS = int(os.environ.get("PARTITIONS", "2"))
RATE = float(os.environ.get("SCALE_RATE", "2000"))  # records/s, steady
BEFORE_S = c.SCALE * float(os.environ.get("BEFORE_S", "600"))  # consumer reads live
STOPPED_S = c.SCALE * float(os.environ.get("STOPPED_S", "7200"))  # consumer is stopped
AFTER_S = c.SCALE * float(os.environ.get("AFTER_S", "3600"))  # producer keeps writing after resume
EXPIRY_MS = float(os.environ.get("EXPIRY_MS", str(10 * 60 * 1000)))
MAX_TOPIC_BYTES = int(os.environ.get("MAX_TOPIC_BYTES", str(2 * 1024**3)))  # at least one 1 GiB segment
PROBE_S = float(os.environ.get("PROBE_S", "30"))


def total_records() -> int:
    return int(RATE * (BEFORE_S + STOPPED_S + AFTER_S))


async def setup() -> int:
    laser = await c.connect()
    try:
        producer = laser.stream(STREAM).topic(TOPIC).producer(
            partitions=PARTITIONS, batch_length=c.BATCH, create_stream=True,
            expire_after_ms=EXPIRY_MS, max_topic_bytes=MAX_TOPIC_BYTES)
        await producer.init()
        await producer.shutdown()
    finally:
        await laser.close()
    c.event(TEST, "setup", partitions=PARTITIONS, expiry_ms=EXPIRY_MS, max_topic_bytes=MAX_TOPIC_BYTES,
            rate=RATE, before_s=BEFORE_S, stopped_s=STOPPED_S, after_s=AFTER_S, records=total_records())
    return 0


async def produce() -> int:
    total = total_records()
    c.register_client("producer")
    laser = await c.connect()
    sent, errors = 0, {}
    try:
        producer = laser.stream(STREAM).topic(TOPIC).producer(
            partitions=PARTITIONS, batch_length=c.BATCH, create_topic=False)
        await producer.init()
        start = time.perf_counter()
        for s in range(0, total, c.BATCH):
            batch = [c.payload(q) for q in range(s, min(s + c.BATCH, total))]
            try:
                await producer.send_batch(batch)
                sent = s + len(batch)
            except Exception as error:  # a failed send ends the run: later numbers would leave a gap
                key = f"{type(error).__name__}: {str(error)[:140]}"
                errors[key] = errors.get(key, 0) + 1
                c.event(TEST, "producer_error", error=key, at=s)
                break
            ahead = start + (s + c.BATCH) / RATE - time.perf_counter()
            if ahead > 0:
                await asyncio.sleep(ahead)
        await producer.shutdown()
    finally:
        await laser.close()
        c.unregister_client("producer")
    took = time.perf_counter() - start
    result = {"planned": total, "confirmed": sent, "seconds": round(took, 1),
              "records_per_second": round(sent / took) if took else 0, "errors": errors}
    c.write_result("produced", result)
    c.event(TEST, "produced", **result)
    print(result)
    return 0 if sent == total and not errors else 1


def _save_bits(tracker: c.BitTracker, name: str) -> None:
    (c.OUT / name).write_bytes(bytes(tracker.bits))


def _load_bits(tracker: c.BitTracker, name: str) -> None:
    data = (c.OUT / name).read_bytes()
    tracker.bits[: len(data)] = data
    tracker.unique = sum(bin(b).count("1") for b in data)


async def consume() -> int:
    """Reads live until told to stop, then stops cleanly, the way a service is stopped for a deploy."""
    total = total_records()
    c.register_client("consumer")
    c.set_phase(TEST, "consume-live")
    tracker = c.BitTracker(total)
    last_offset: dict[int, int] = {}
    laser = await c.connect()
    try:
        consumer = laser.stream(STREAM).topic(TOPIC).consumer_group(GROUP).consumer(polling="first")
        await consumer.init()
        while not (c.OUT / "stop_consumer").exists():
            try:
                message = await consumer.next_within(1000)
            except c.ls.TimeoutError:
                continue
            if message is None:
                break
            tracker.add(c.seq_of(message.payload))
            last_offset[message.partition_id] = message.position.offset
        await consumer.shutdown()  # stores the handled prefix on the server
    finally:
        await laser.close()
        c.unregister_client("consumer")
    _save_bits(tracker, "seen-before.bin")
    result = {"received_unique": tracker.unique, "duplicates": tracker.duplicates,
              "last_offset_per_partition": {str(k): v for k, v in sorted(last_offset.items())}}
    c.write_result("stopped-before", result)
    c.event(TEST, "consumer_stopped", **result)
    print(result)
    return 0 if tracker.duplicates == 0 else 1


async def resume() -> int:
    total = total_records()
    c.register_client("consumer")
    c.set_phase(TEST, "resume")
    tracker = c.BitTracker(total)
    _load_bits(tracker, "seen-before.bin")
    before_unique = tracker.unique
    before = c.load_result("stopped-before").get("last_offset_per_partition", {})
    laser = await c.connect()
    stored, first_after, head_at_resume = {}, {}, {}
    try:
        consumer = laser.stream(STREAM).topic(TOPIC).consumer_group(GROUP).consumer(polling="first")
        await consumer.init()
        for p in range(PARTITIONS):  # partition ids are 0-based
            so = await consumer.stored_offset(p)
            if so is not None:
                stored[p] = so.stored_offset
                head_at_resume[p] = so.current_offset
        start = time.perf_counter()
        caught_up_at = None
        produced = None
        while True:
            try:
                message = await consumer.next_within(60_000)
            except c.ls.TimeoutError:
                produced = c.load_result("produced") or None
                if produced:
                    break
                continue
            if message is None:
                break
            first_after.setdefault(message.partition_id, message.position.offset)
            tracker.add(c.seq_of(message.payload))
            if caught_up_at is None and _caught_up(head_at_resume, message):
                caught_up_at = time.perf_counter()
                c.event(TEST, "caught_up", seconds=round(caught_up_at - start, 1))
                c.set_phase(TEST, "caught-up")
            produced = c.load_result("produced") or None
            if produced and tracker.unique >= produced.get("confirmed", total):
                break
        await consumer.shutdown()
    finally:
        await laser.close()
        c.unregister_client("consumer")
    confirmed = (produced or {}).get("confirmed", total)
    missing, runs = c.missing_from_bits(tracker.bits, confirmed)
    exact = {str(p): {"stored": stored.get(p), "first_after_resume": first_after.get(p),
                      "exact": first_after.get(p) == (stored.get(p, -1) + 1),
                      "last_before_stop": before.get(str(p))}
             for p in sorted(set(stored) | set(first_after))}
    result = {"confirmed": confirmed, "received_unique": tracker.unique, "duplicates": tracker.duplicates,
              "out_of_range": tracker.out_of_range, "missing": missing, "missing_runs": runs,
              "received_before_stop": before_unique, "received_after_resume": tracker.unique - before_unique,
              "resume_position": exact, "all_resumed_exactly": all(v["exact"] for v in exact.values()),
              "catch_up_seconds": round(caught_up_at - start, 1) if caught_up_at else None}
    c.write_result("stopped-verify", result)
    c.event(TEST, "verified", **{k: v for k, v in result.items() if k != "missing_runs"})
    print(json.dumps(result, indent=2))
    ok = missing == 0 and tracker.duplicates == 0 and result["all_resumed_exactly"]
    return 0 if ok else 1


_heads: dict[int, int] = {}


def _caught_up(head_at_resume: dict, message) -> bool:
    """True once the consumer has reached, on every partition, the head it had when it resumed."""
    _heads[message.partition_id] = message.position.offset
    return bool(head_at_resume) and all(_heads.get(p, -1) >= h for p, h in head_at_resume.items())


async def probe() -> int:
    """Where each partition's log starts now. A reader with auto_commit disabled stores no offset,
    so it never holds retention back."""
    rows = c.OUT / "log-start.csv"
    with open(rows, "a") as f:
        if f.tell() == 0:
            f.write("t,partition,first_offset,first_seq\n")
    while not (c.OUT / "stop").exists():
        laser = await c.connect()
        try:
            topic = laser.stream(STREAM).topic(TOPIC)
            for p in range(PARTITIONS):
                try:
                    reader = topic.consumer("probe", partition=p, polling="first", auto_commit="disabled",
                                            batch_length=1, max_wait_ms=0)
                    await reader.init()
                    m = await reader.next_within(3000)
                    with open(rows, "a") as f:
                        f.write(f"{time.time():.1f},{m.partition_id},{m.position.offset},{c.seq_of(m.payload)}\n")
                    await reader.shutdown()
                except Exception as error:
                    c.event(TEST, "probe_error", partition=p, error=f"{type(error).__name__}: {str(error)[:120]}")
        finally:
            await laser.close()
        for _ in range(int(PROBE_S)):
            if (c.OUT / "stop").exists():
                break
            await asyncio.sleep(1)
    return 0


async def cleanup() -> int:
    laser = await c.connect()
    try:
        await laser.stream(STREAM).delete()
    finally:
        await laser.close()
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["setup", "produce", "consume", "resume", "probe", "cleanup"])
    args = p.parse_args()
    return asyncio.run(globals()[args.step]())


if __name__ == "__main__":
    sys.exit(main())
