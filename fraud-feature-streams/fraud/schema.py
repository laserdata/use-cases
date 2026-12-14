"""Payment and decision records, the traffic schedule and the run's phases.

Every process runs on the same application VM, so one clock (time.time_ns) stamps a payment
when it is created and the decision when it arrives: end-to-end latency needs no clock sync.

Payment (1 KiB, the record size LaserData's own benchmark suite uses):
  producer index, sequence number within that producer, created_ns, card, merchant, device,
  amount in cents, drain index (0 for normal traffic, 1..N for the Nth payment of a card being
  drained), padding.
Decision (128 B):
  producer index, sequence, created_ns (copied from the payment), received_ns (feature service
  read it), decided_ns (decision handed to the producer), the five features, approve/decline,
  drain index.
"""
from __future__ import annotations

import os
import struct
import zlib

import common as c

STREAM = os.environ.get("FRAUD_STREAM", "fraud-features")
PAYMENTS, DECISIONS = "payments", "decisions"
PARTITIONS = int(os.environ.get("FRAUD_PARTITIONS", "12"))
PRODUCERS = int(os.environ.get("FRAUD_PRODUCERS", "4"))
WORKERS = int(os.environ.get("FRAUD_WORKERS", "4"))
READERS = int(os.environ.get("FRAUD_READERS", "2"))
# Payments and decisions are kept for 7 days, so models can be retrained and rules backtested on them.
RETENTION_MS = float(os.environ.get("FRAUD_RETENTION_MS", str(7 * 24 * 3600 * 1000)))
# How long the server may hold a read that finds nothing new, before answering empty.
MAX_WAIT_MS = float(os.environ.get("FRAUD_MAX_WAIT_MS", "1000"))
# Records the server waits for before answering a read (with MAX_WAIT_MS as the limit). 1 answers
# at the first record; a small wait with a larger count trades a little latency for client CPU.
MIN_COUNT = int(os.environ.get("FRAUD_MIN_COUNT", "1"))
# How long the client waits before reading again after an empty answer (matters when MAX_WAIT_MS is 0).
POLL_RETRY_MS = float(os.environ.get("FRAUD_POLL_RETRY_MS") or "1000")
# "direct": each partition read on its own (Topic.consumer); "group": consumer-group members
# (Topic.consumer_group(...).consumer) with the SDK's normal group polling, the server assigning partitions.
READ_MODE = os.environ.get("FRAUD_READ_MODE") or "direct"
# How often readers store their position on the server.
COMMIT_MS = float(os.environ.get("FRAUD_COMMIT_MS", "1000"))
# Producers send like a payment gateway using the SDK: a send goes out when MAX_BATCH records are
# queued or the oldest queued record has waited LINGER_MS, whichever comes first.
LINGER_MS = float(os.environ.get("FRAUD_LINGER_MS", "1"))
MAX_BATCH = int(os.environ.get("FRAUD_MAX_BATCH", "100"))
# Ramp guard: stop generating when a second's p99 passes this, or on any send/read error.
ABORT_P99_MS = float(os.environ.get("FRAUD_ABORT_P99_MS") or "0")  # 0 = no guard
ABORT_WINDOW_S = int(os.environ.get("FRAUD_ABORT_WINDOW_S") or "10")
CARDS = int(os.environ.get("FRAUD_CARDS", "2000000"))
MERCHANTS = 50_000
PAYMENT_BYTES = 1024
DECISION_BYTES = 128

# Rules the decision applies (illustrative; your models replace them).
CARD_1M_LIMIT = 10        # decline the 11th payment from one card within a minute
MERCHANTS_10M_LIMIT = 6   # decline a card paying more than 6 merchants within 10 minutes
DRAIN_LENGTH = 30         # a drained card makes 30 small payments in about 3 seconds
DRAINS_PER_MINUTE = 60    # how many cards are drained per minute, across the run

_PAY = struct.Struct("<HQqIIIIH")
_PAD = os.urandom(PAYMENT_BYTES - _PAY.size)
_DEC = struct.Struct("<HQqqqHHIHHBH")
_DPAD = bytes(DECISION_BYTES - _DEC.size)


def partition_of_card(card: int) -> int:
    """Payments and decisions for a card always use the same partition, so the card's payments
    are read in order and its counts always include every earlier payment."""
    return zlib.crc32(card.to_bytes(8, "little")) % PARTITIONS


def encode_payment(producer: int, seq: int, created_ns: int, card: int, merchant: int, device: int,
                   cents: int, drain: int) -> bytes:
    return _PAY.pack(producer, seq, created_ns, card, merchant, device, cents, drain) + _PAD


def decode_payment(b: bytes) -> tuple:
    return _PAY.unpack_from(b)


def encode_decision(producer: int, seq: int, created_ns: int, received_ns: int, decided_ns: int,
                    card_1m: int, card_1h: int, amount_1h: int, merchants_10m: int, devices_1h: int,
                    approve: bool, drain: int) -> bytes:
    return _DEC.pack(producer, seq, created_ns, received_ns, decided_ns, min(card_1m, 65535),
                     min(card_1h, 65535), min(amount_1h, 2**32 - 1), min(merchants_10m, 65535),
                     min(devices_1h, 65535), 1 if approve else 0, drain) + _DPAD


def decode_decision(b: bytes) -> tuple:
    return _DEC.unpack_from(b)


def _pairs(spec: str) -> list[tuple[float, str]]:
    out = []
    for part in spec.split(","):
        a, b = part.split(":")
        out.append((float(a) * c.SCALE, b))
    return out


def schedule() -> tuple[list[tuple[float, float]], float]:
    """FRAUD_SCHEDULE "0:5000,600:25000,660:5000" = payments/s from each second offset on;
    FRAUD_DURATION seconds in all. FOOTPRINT_SCALE shortens every time (0.1 = a 10% run)."""
    steps = [(t, float(r)) for t, r in _pairs(os.environ.get("FRAUD_SCHEDULE", "0:5000,600:25000,660:5000"))]
    return steps, float(os.environ.get("FRAUD_DURATION", "1200")) * c.SCALE


def rate_at(steps: list[tuple[float, float]], t: float) -> float:
    rate = steps[0][1]
    for start, r in steps:
        if t >= start:
            rate = r
    return rate


def phases() -> list[tuple[float, str]]:
    """FRAUD_PHASES "0:warmup,60:steady,600:burst,660:after-burst,840:replay": the phase a payment
    belongs to, by when it was created."""
    return [(t, name) for t, name in _pairs(os.environ.get(
        "FRAUD_PHASES", "0:warmup,60:steady,600:burst,660:after-burst,840:replay"))]


def phase_at(ph: list[tuple[float, str]], t: float) -> str:
    name = ph[0][1]
    for start, n in ph:
        if t >= start:
            name = n
    return name


def start_ns() -> int:
    """The run's time zero, written once by run.sh so every process shares it."""
    p = c.OUT / "start_ns"
    return int(p.read_text()) if p.exists() else 0


def expected_per_producer() -> int:
    """An upper bound on payments one producer sends, to size its bitmaps."""
    steps, duration = schedule()
    total, prev_t, prev_r = 0.0, 0.0, steps[0][1]
    for t, r in steps[1:] + [(duration, 0.0)]:
        total += (min(t, duration) - prev_t) * prev_r
        prev_t, prev_r = min(t, duration), r
    drains = DRAINS_PER_MINUTE * duration / 60 * DRAIN_LENGTH
    return int((total + drains) / PRODUCERS * 1.1) + 100_000


def abort(reason: str) -> None:
    import time
    if time.time_ns() < start_ns():  # a retry while connecting, before any payment, is not a failure
        c.event("fraud", "error_before_start", reason=reason)
        return
    p = c.OUT / "abort"
    if not p.exists():
        p.write_text(reason)
        c.event("fraud", "abort", reason=reason)


def aborted() -> bool:
    return (c.OUT / "abort").exists()


async def linger_batch(queue: list, wake, done) -> int:
    """Wait until the queue holds MAX_BATCH records or its oldest record has waited LINGER_MS.
    Returns how many records to take (0 = nothing queued and done)."""
    import asyncio, time
    while not queue:
        if done():
            return 0
        wake.clear()
        await wake.wait()
    first = time.monotonic()
    while len(queue) < MAX_BATCH and not done():
        left = LINGER_MS / 1000 - (time.monotonic() - first)
        if left <= 0:
            break
        await asyncio.sleep(left)
    return min(len(queue), MAX_BATCH)


def make_consumer(laser, topic: str, group: str, partition: int):
    """A reader for one partition (direct) or one member of `group` (group mode)."""
    t = laser.stream(STREAM).topic(topic)
    commit = dict(auto_commit="interval" if COMMIT_MS else "disabled", commit_interval_ms=COMMIT_MS)
    if READ_MODE == "group":
        return t.consumer_group(group).consumer(batch_length=1000, polling="first", **commit)
    return t.consumer(f"{group}-{partition}", partition=partition, batch_length=1000, polling="first",
                      max_wait_ms=MAX_WAIT_MS, min_count=MIN_COUNT, polling_retry_interval_ms=POLL_RETRY_MS, **commit)
