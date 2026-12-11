"""App events, actions, the traffic schedule and the run's phases.

Every process runs on the same application VM, so one clock (time.time_ns) stamps an event when the
app creates it and the action when the push/offer service reads it: event-to-action time needs no
clock sync.

Event (200 B): producer index, sequence number within that producer, created_ns, user, kind
(0 session start, 1 product view, 2 add to cart, 3 purchase), product, amount in cents, padding.
Action (64 B): producer index and sequence of the event that fired it, that event's created_ns,
read_ns (trigger service read the event), fired_ns (action handed to the producer), the event's
offset in its partition, user, rule (1 offer, 2 push, 3 segment update), product, partition.
"""
from __future__ import annotations

import os
import struct
import time
import zlib

import common as c

STREAM = os.environ.get("TRIG_STREAM", "engagement")
EVENTS, ACTIONS = "app-events", "actions"
PARTITIONS = int(os.environ.get("TRIG_PARTITIONS", "6"))
PRODUCERS = int(os.environ.get("TRIG_PRODUCERS", "3"))
READERS = int(os.environ.get("TRIG_READERS", "2"))
# One trigger-service process per partition, so a restart takes out exactly one partition's users.
WORKERS = PARTITIONS
# Events and actions are kept for 24 hours: the hot window this use case reads back.
RETENTION_MS = float(os.environ.get("TRIG_RETENTION_MS", str(24 * 3600 * 1000)))
MAX_WAIT_MS = float(os.environ.get("TRIG_MAX_WAIT_MS", "1000"))
MIN_COUNT = int(os.environ.get("TRIG_MIN_COUNT", "1"))
# Sends go out when MAX_BATCH records are queued or the oldest has waited LINGER_MS. Production-sized
# batches keep the number of write batches per second moderate.
LINGER_MS = float(os.environ.get("TRIG_LINGER_MS", "50"))
MAX_BATCH = int(os.environ.get("TRIG_MAX_BATCH", "100"))
# How often the trigger service stores its offset (only up to events whose actions are acknowledged).
COMMIT_MS = float(os.environ.get("TRIG_COMMIT_MS", "1000"))
# Latency budget, event created -> action read by the push/offer service.
BUDGET_MS = float(os.environ.get("TRIG_BUDGET_MS", "1000"))
# Ramp guard: stop generating when p99 over ABORT_WINDOW_S passes this (0 = off).
ABORT_P99_MS = float(os.environ.get("TRIG_ABORT_P99_MS") or "0")
ABORT_WINDOW_S = int(os.environ.get("TRIG_ABORT_WINDOW_S") or "10")
USERS = int(os.environ.get("TRIG_USERS", "1000000"))
PRODUCTS = 20_000
# Concurrent sessions across all producers; each event goes to a random live session.
SESSIONS = int(os.environ.get("TRIG_SESSIONS", "6000"))
EVENT_BYTES, ACTION_BYTES = 200, 64

SESSION_START, VIEW, CART, PURCHASE = 0, 1, 2, 3
OFFER, PUSH, SEGMENT = 1, 2, 3
RULES = {OFFER: "offer", PUSH: "push", SEGMENT: "segment"}

_EV = struct.Struct("<HQqIBII")
_EPAD = os.urandom(EVENT_BYTES - _EV.size)
_AC = struct.Struct("<HQqqqQIBIH")
_APAD = bytes(ACTION_BYTES - _AC.size)
# What the producer logs locally for each acknowledged event (the ground truth input).
LOG = struct.Struct("<QqIBII")


def partition_of_user(user: int) -> int:
    """A user's events always go to the same partition, so they are read in order."""
    return zlib.crc32(user.to_bytes(4, "little")) % PARTITIONS


def encode_event(producer: int, seq: int, created_ns: int, user: int, kind: int, product: int, cents: int) -> bytes:
    return _EV.pack(producer, seq, created_ns, user, kind, product, cents) + _EPAD


def decode_event(b: bytes) -> tuple:
    return _EV.unpack_from(b)


def encode_action(producer: int, seq: int, created_ns: int, read_ns: int, fired_ns: int, offset: int,
                  user: int, rule: int, product: int, partition: int) -> bytes:
    return _AC.pack(producer, seq, created_ns, read_ns, fired_ns, offset, user, rule, product, partition) + _APAD


def decode_action(b: bytes) -> tuple:
    return _AC.unpack_from(b)


def _pairs(spec: str) -> list[tuple[float, str]]:
    out = []
    for part in spec.split(","):
        a, b = part.split(":")
        out.append((float(a) * c.SCALE, b))
    return out


def schedule() -> tuple[list[tuple[float, float]], float]:
    """TRIG_SCHEDULE "0:4000,360:12000,480:4000" = events/s from each second offset on;
    TRIG_DURATION seconds in all. FOOTPRINT_SCALE shortens every time (0.1 = a 10% run)."""
    steps = [(t, float(r)) for t, r in _pairs(os.environ.get("TRIG_SCHEDULE") or "0:4000,360:12000,480:4000")]
    return steps, float(os.environ.get("TRIG_DURATION") or "1200") * c.SCALE


def rate_at(steps: list[tuple[float, float]], t: float) -> float:
    rate = steps[0][1]
    for start, r in steps:
        if t >= start:
            rate = r
    return rate


def phases() -> list[tuple[float, str]]:
    """TRIG_PHASES "0:warmup,60:steady,360:burst,480:after-burst": the phase an event belongs to, by
    when it was created. Restarts are not phases: they are cut out per partition in the report."""
    return _pairs(os.environ.get("TRIG_PHASES") or "0:warmup,60:steady,360:burst,480:after-burst")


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
    """An upper bound on events one producer sends, to size its bitmaps."""
    steps, duration = schedule()
    total, prev_t, prev_r = 0.0, 0.0, steps[0][1]
    for t, r in steps[1:] + [(duration, 0.0)]:
        total += (min(t, duration) - prev_t) * prev_r
        prev_t, prev_r = min(t, duration), r
    return int(total / PRODUCERS * 1.1) + 100_000


def abort(reason: str) -> None:
    if time.time_ns() < start_ns():  # a retry while connecting, before any event, is not a failure
        c.event("triggers", "error_before_start", reason=reason)
        return
    p = c.OUT / "abort"
    if not p.exists():
        p.write_text(reason)
        c.event("triggers", "abort", reason=reason)


def aborted() -> bool:
    return (c.OUT / "abort").exists()


async def linger_batch(queue: list, wake, done) -> int:
    """Wait until the queue holds MAX_BATCH records or its oldest record has waited LINGER_MS.
    Returns how many records to take (0 = nothing queued and done)."""
    import asyncio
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
