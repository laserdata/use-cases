"""The live-event feed: the update record, the traffic schedule, and the one producer.

  python feed.py setup        create the stream and topic (partitions, retention)
  python feed.py produce      send every update on the schedule, then write producer.json
  python feed.py cleanup      delete the stream

One producer stands for the upstream data feed (scores, odds, chat and poll results). Updates are
made in 20 ms ticks; each tick's updates are sent as one batch per partition, so produced batches/s
stay at PARTITIONS x 50 whatever the rate (a spike makes batches larger, not more numerous).

Update record (256 B, a typical score/odds message with ids, version and a small body):
  match u32 | match_version u32 | partition u16 | pseq u64 (per-partition sequence) |
  created_ns u64 | kind u8 | padding
Every update of a match goes to partition match % PARTITIONS, so a match's updates stay in order.
A reader checks pseq (nothing missing, nothing repeated or out of order on its partition) and
match_version (each match's updates arrive in version order). Every process runs on the same
application VM, so created_ns and the reader's receive time share one clock.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint"))
import common as c  # noqa: E402  shared helpers from the footprint tests

STREAM = os.environ.get("FANOUT_STREAM", "live-events")
TOPIC = "updates"
PARTITIONS = int(os.environ.get("FANOUT_PARTITIONS", "2"))
MATCHES = int(os.environ.get("FANOUT_MATCHES", "200"))
TICK_MS = float(os.environ.get("FANOUT_LINGER_MS", "20"))
# Updates stay on the cluster for hours, so a gateway that comes back can catch up from its position.
RETENTION_MS = int(os.environ.get("FANOUT_RETENTION_MS", str(6 * 3600 * 1000)))
RECORD_BYTES = 256
KINDS = ("score", "odds", "chat", "poll")

_REC = struct.Struct("<IIHQQB")
_PAD = bytes(RECORD_BYTES - _REC.size)


def encode(match: int, version: int, part: int, pseq: int, created_ns: int, kind: int) -> bytes:
    return _REC.pack(match, version, part, pseq, created_ns, kind) + _PAD


def decode(b: bytes) -> tuple[int, int, int, int, int, int]:
    """match, version, partition, pseq, created_ns, kind"""
    return _REC.unpack_from(b)


def partition_of(match: int) -> int:
    return match % PARTITIONS


# ---- schedule and phases (seconds from time zero, scaled by FOOTPRINT_SCALE) -------------------

def _pairs(spec: str) -> list[tuple[float, str]]:
    return [(float(a) * c.SCALE, b) for a, b in (p.split(":") for p in spec.split(","))]


def schedule() -> tuple[list[tuple[float, float]], float]:
    """FANOUT_SCHEDULE "0:500,600:5000,610:500" = updates/s from each offset on; FANOUT_DURATION in all."""
    steps = [(t, float(r)) for t, r in _pairs(os.environ.get("FANOUT_SCHEDULE", "0:500"))]
    return steps, float(os.environ.get("FANOUT_DURATION", "1800")) * c.SCALE


def rate_at(steps, t: float) -> float:
    rate = steps[0][1]
    for start, r in steps:
        if t >= start:
            rate = r
    return rate


def phases() -> list[tuple[float, str]]:
    return _pairs(os.environ.get("FANOUT_PHASES", "0:live"))


def phase_at(ph, t: float) -> str:
    name = ph[0][1]
    for start, n in ph:
        if t >= start:
            name = n
    return name


def start_ns() -> int:
    p = c.OUT / "start_ns"
    return int(p.read_text()) if p.exists() else 0


def abort(reason: str) -> None:
    """Ramp guard: the first process that sees the limit passed writes the reason; the producer stops."""
    p = c.OUT / "abort"
    if not p.exists():
        p.write_text(reason)
        c.event("fanout", "abort", reason=reason)


def aborted() -> bool:
    return (c.OUT / "abort").exists()


# ---- commands ------------------------------------------------------------------------------------

async def setup() -> int:
    laser = await c.connect()
    try:
        p = laser.stream(STREAM).topic(TOPIC).producer(partitions=PARTITIONS, create_stream=True,
                                                     expire_after_ms=RETENTION_MS)
        await p.init()  # the producer creates the topic, so the retention is applied
        await p.shutdown()
    finally:
        await laser.close()
    c.event("fanout", "setup", partitions=PARTITIONS, retention_ms=RETENTION_MS)
    return 0


async def cleanup() -> int:
    laser = await c.connect()
    try:
        await laser.stream(STREAM).delete()
    except Exception as e:
        print(f"cleanup: {type(e).__name__}: {e}")
    finally:
        await laser.close()
    return 0


async def produce() -> int:
    c.register_client("producer")
    steps, duration = schedule()
    t_zero = start_ns() or time.time_ns()
    rng = random.Random(7)
    versions = [0] * MATCHES
    pseq = [0] * PARTITIONS
    tick = TICK_MS / 1000
    stats = {"sends": 0, "send_errors": {}, "records": 0, "batches": 0, "max_behind_schedule_s": 0.0}
    send_ms: list[float] = []
    laser = await c.connect()
    producer = laser.stream(STREAM).topic(TOPIC).producer(batch_length=10_000, create_topic=False)
    await producer.init()
    delay = t_zero / 1e9 - time.time()
    if delay > 0:
        await asyncio.sleep(delay)
    c.event("fanout", "producer_start")
    t0 = time.perf_counter()
    owed = 0.0
    k = 0
    try:
        while True:
            t_rel = k * tick
            if t_rel >= duration or aborted():
                break
            owed += rate_at(steps, t_rel) * tick
            n = int(owed)
            owed -= n
            now = time.time_ns()
            groups: dict[int, list[bytes]] = {}
            for _ in range(n):
                m = rng.randrange(MATCHES)
                versions[m] += 1
                p = partition_of(m)
                groups.setdefault(p, []).append(encode(m, versions[m], p, pseq[p], now, rng.randrange(4)))
                pseq[p] += 1
            for p, recs in groups.items():
                attempt = 0
                while True:
                    ts = time.perf_counter()
                    try:
                        await producer.send_batch(recs, partition=p)
                        break
                    except Exception as e:  # retried with the same records until confirmed
                        attempt += 1
                        key = f"{type(e).__name__}: {str(e)[:140]}"
                        if key not in stats["send_errors"]:
                            c.event("fanout", "send_error", error=key)
                        stats["send_errors"][key] = stats["send_errors"].get(key, 0) + 1
                        await asyncio.sleep(min(1.0, 0.05 * attempt))
                if len(send_ms) < 500_000:
                    send_ms.append((time.perf_counter() - ts) * 1000)
                stats["batches"] += 1
                stats["records"] += len(recs)
            k += 1
            ahead = t0 + k * tick - time.perf_counter()
            if ahead > 0:
                await asyncio.sleep(ahead)
            else:
                stats["max_behind_schedule_s"] = max(stats["max_behind_schedule_s"], round(-ahead, 3))
    finally:
        await producer.shutdown()
        await laser.close()
        c.unregister_client("producer")
    secs = time.perf_counter() - t0
    send_ms.sort()
    q = lambda x: round(send_ms[min(len(send_ms) - 1, int(len(send_ms) * x))], 2) if send_ms else None
    stats.update({"seconds": round(secs, 1), "per_partition": pseq, "matches": MATCHES, "partitions": PARTITIONS,
                  "tick_ms": TICK_MS, "batches_per_s": round(stats["batches"] / max(secs, 1e-3), 1),
                  "send_p50_ms": q(0.5), "send_p99_ms": q(0.99), "send_max_ms": q(1.0),
                  "aborted": aborted(), "schedule": steps, "duration_s": duration})
    c.write_result("producer", stats)
    c.event("fanout", "producer_done", records=stats["records"], batches=stats["batches"])
    print(json.dumps({k: v for k, v in stats.items() if k != "schedule"}), flush=True)
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "produce"
    return asyncio.run({"setup": setup, "produce": produce, "cleanup": cleanup}[cmd]())


if __name__ == "__main__":
    sys.exit(main())
