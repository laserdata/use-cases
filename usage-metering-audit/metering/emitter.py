"""The API gateway side: sends every usage event, retries, and re-sends on purpose.

  python emitter.py --rate 2000 --seconds 3600 --resend-rate 0.02

Events 0..rate*seconds-1 are sent in 100 ms ticks. Each tick's events are grouped by partition
(a tenant always maps to one partition, so its usage stays in order) and sent as one batch per
partition with the Laser SDK. Before each send the batch is appended to ledger.bin (the
gateway's outbox: first seq of the tick, tick length, partition, send time).

Duplicates are produced the three ways a real gateway produces them:
  * a send that fails (network cut, node restart) is retried with the same events until it is
    confirmed; a batch that reached the cluster before the failure is then stored twice
  * --resend-rate: a fraction of confirmed batches is sent again, as a client that never saw
    the confirmation would
  * a killed emitter restarts from its last checkpoint (every 5 s) and re-sends what it had
    already sent after it, with the original event times from the ledger
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time

import usage as u
from usage import c

TEST = "billing"
TICK_S = 0.1
CHECKPOINT_S = 5.0


def load_checkpoint() -> int:
    path = c.OUT / "emit_checkpoint"
    return int(path.read_text()) if path.exists() else 0


def save_checkpoint(seq: int) -> None:
    tmp = c.OUT / "emit_checkpoint.tmp"
    tmp.write_text(str(seq))
    tmp.replace(c.OUT / "emit_checkpoint")


def known_send_times(start: int) -> dict[tuple[int, int], int]:
    """Send time of every (tick first seq, partition) already in the outbox from `start` on."""
    out = {}
    for first, _count, part, us in u.read_ledger(c.OUT / "ledger.bin"):
        if first >= start:
            out.setdefault((first, part), us)
    return out


async def emit(rate: int, seconds: int, resend_rate: float, test: str) -> int:
    c.register_client("emitter")
    total = rate * seconds
    start_seq = load_checkpoint()
    restarted = start_seq > 0 or (c.OUT / "ledger.bin").exists()
    reuse = known_send_times(start_seq) if restarted else {}
    rng = random.Random(start_seq + os.getpid())
    per_tick = max(1, int(rate * TICK_S))
    stats = {"pid": os.getpid(), "start_seq": start_seq, "restarted": restarted, "sends": 0,
             "send_failures": 0, "retried_batches": 0, "resent_batches": 0, "resent_events": 0,
             "errors": {}, "max_behind_schedule_s": 0.0, "send_ms": []}
    c.event(test, "emitter_start", start_seq=start_seq, restarted=restarted)
    laser = await c.connect()
    ledger = open(c.OUT / "ledger.bin", "ab", buffering=0)
    try:
        producer = laser.stream(u.STREAM).topic(u.TOPIC).producer(
            partitions=u.PARTITIONS, create_stream=True, expire_after_ms=u.RETENTION_MS)
        await producer.init()
        t0 = time.perf_counter()
        sent_in_life = 0
        last_ckpt = time.monotonic()
        seq = start_seq - start_seq % per_tick  # ticks are aligned, so the ledger keys match on restart
        while seq < total:
            n = min(per_tick, total - seq)
            groups: dict[int, list[int]] = {}
            for s in range(seq, seq + n):
                groups.setdefault(u.partition_of(u.tenant_of(s)), []).append(s)
            for part, seqs in groups.items():
                us = reuse.get((seq, part)) or time.time_ns() // 1000
                payloads = [u.encode(s, us) for s in seqs]
                ledger.write(u.LEDGER.pack(seq, n, part, us))
                attempt = 0
                while True:
                    t_send = time.perf_counter()
                    try:
                        await producer.send_batch(payloads, partition=part)
                        stats["sends"] += 1
                        if len(stats["send_ms"]) < 200_000:
                            stats["send_ms"].append(round((time.perf_counter() - t_send) * 1000, 2))
                        break
                    except Exception as error:  # retried with the same events until confirmed
                        attempt += 1
                        stats["send_failures"] += 1
                        key = f"{type(error).__name__}: {str(error)[:120]}"
                        if key not in stats["errors"]:
                            c.event(test, "send_error", error=key)
                        stats["errors"][key] = stats["errors"].get(key, 0) + 1
                        if attempt == 1:
                            stats["retried_batches"] += 1
                        await asyncio.sleep(min(2.0, 0.2 * attempt))
                if resend_rate and rng.random() < resend_rate:
                    try:
                        await producer.send_batch(payloads, partition=part)
                        stats["resent_batches"] += 1
                        stats["resent_events"] += len(payloads)
                    except Exception:
                        pass  # the original is confirmed; a failed extra copy changes nothing
            seq += n
            sent_in_life += n
            if time.monotonic() - last_ckpt >= CHECKPOINT_S:
                save_checkpoint(seq)
                last_ckpt = time.monotonic()
                snap = {k: v for k, v in stats.items() if k != "send_ms"}
                (c.OUT / f"emitter-{os.getpid()}.json").write_text(json.dumps(snap))  # survives a kill
            ahead = t0 + (seq - start_seq) / rate - time.perf_counter()
            if ahead > 0:
                await asyncio.sleep(ahead)
            else:
                stats["max_behind_schedule_s"] = max(stats["max_behind_schedule_s"], round(-ahead, 2))
        save_checkpoint(total)
        await producer.shutdown()
        stats["seconds"] = round(time.perf_counter() - t0, 1)
        stats["achieved_rate"] = round(sent_in_life / max(stats["seconds"], 0.001))
    finally:
        ledger.close()
        await laser.close()
        c.unregister_client("emitter")
    ms = sorted(stats.pop("send_ms"))
    if ms:
        stats["send_p50_ms"] = ms[len(ms) // 2]
        stats["send_p99_ms"] = ms[int(len(ms) * 0.99) - 1]
    stats.update({"events_total": total, "rate": rate, "planned_seconds": seconds,
                  "resend_rate": resend_rate, "partitions": u.PARTITIONS, "tenants": u.TENANTS,
                  "retention_ms": u.RETENTION_MS})
    (c.OUT / f"emitter-{os.getpid()}.json").write_text(json.dumps(stats))
    with open(c.OUT / "emitter.jsonl", "a") as f:
        f.write(json.dumps(stats) + "\n")
    (c.OUT / "emit_total").write_text(str(total))
    c.event(test, "emitter_done", **{k: v for k, v in stats.items() if k != "errors"})
    print(stats, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--rate", type=int, default=2000)
    p.add_argument("--seconds", type=int, default=3600)
    p.add_argument("--resend-rate", type=float, default=0.0)
    p.add_argument("--test", default=TEST)
    a = p.parse_args()
    return asyncio.run(emit(a.rate, c.scaled(a.seconds), a.resend_rate, a.test))


if __name__ == "__main__":
    sys.exit(main())
