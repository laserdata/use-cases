"""Usage events, tenants and the ground truth they are billed against.

Every usage event has a sequence number `seq` (its event id). Its tenant and its units are
derived from `seq` alone, so the exact bill for any set of events can be recomputed without
storing a ledger of payloads. The emitter only records when each event was sent (ledger.bin),
which places it in a billing minute.

Payload (200 bytes, the size of a typical usage record with id, tenant, units, kind, time):
  seq u64 | tenant u32 | units u32 | kind u8 | event_us u64 | padding
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint"))
import common as c  # noqa: E402  shared helpers from the footprint tests

STREAM = os.environ.get("METER_STREAM", "usage-metering")
TOPIC = "usage"
PARTITIONS = int(os.environ.get("METER_PARTITIONS", "12"))
TENANTS = int(os.environ.get("METER_TENANTS", "1000"))
GROUP = "billing-meter"
EVENT_BYTES = 200
RETENTION_MS = int(os.environ.get("METER_RETENTION_MS", str(7 * 24 * 3600 * 1000)))  # 7 days on disk
KINDS = ("api_call", "tokens", "compute_ms", "storage_mb")

_HEAD = struct.Struct("<QIIBQ")
_PAD = bytes(EVENT_BYTES - _HEAD.size)
_GOLDEN = 0x9E3779B97F4A7C15
_MASK = (1 << 64) - 1

# ledger.bin: one record per send: first seq of the tick, tick length, partition, event_us
LEDGER = struct.Struct("<QIHQ")


def _mix(seq: int) -> int:
    x = (seq * _GOLDEN) & _MASK
    x ^= x >> 29
    x = (x * 0xBF58476D1CE4E5B9) & _MASK
    return x ^ (x >> 32)


def tenant_of(seq: int) -> int:
    """Skewed like real usage: a few tenants send most of the events."""
    u = (_mix(seq) & 0xFFFFFFFF) / 2**32
    return min(TENANTS - 1, int(TENANTS * u * u))


def units_of(seq: int) -> int:
    return 1 + (_mix(seq) >> 40) % 2000


def kind_of(seq: int) -> int:
    return (_mix(seq) >> 20) % len(KINDS)


def partition_of(tenant: int) -> int:
    """All of a tenant's usage goes to one partition, so it stays in order (partitions are 0-based)."""
    return tenant % PARTITIONS


def encode(seq: int, event_us: int) -> bytes:
    return _HEAD.pack(seq, tenant_of(seq), units_of(seq), kind_of(seq), event_us) + _PAD


def decode(data: bytes) -> tuple[int, int, int, int, int]:
    """seq, tenant, units, kind, event_us"""
    return _HEAD.unpack_from(data)


def minute_of(event_us: int) -> int:
    return event_us // 60_000_000


def read_ledger(path: Path):
    """Yields (first_seq, count, partition, event_us) for every send the emitter confirmed."""
    data = path.read_bytes() if path.exists() else b""
    for off in range(0, len(data) - LEDGER.size + 1, LEDGER.size):
        yield LEDGER.unpack_from(data, off)


def ground_truth(out: Path, total: int) -> dict[tuple[int, int], int]:
    """Exact units per (tenant, minute) for events 0..total-1, from the deterministic tenant and
    units and the emitter's send times. An event sent more than once keeps its first send time."""
    event_us: dict[int, int] = {}
    for first, count, part, us in read_ledger(out / "ledger.bin"):
        for s in range(first, first + count):
            if partition_of(tenant_of(s)) == part and s not in event_us:
                event_us[s] = us
    truth: dict[tuple[int, int], int] = {}
    missing = 0
    for s in range(total):
        us = event_us.get(s)
        if us is None:
            missing += 1
            continue
        key = (tenant_of(s), minute_of(us))
        truth[key] = truth.get(key, 0) + units_of(s)
    if missing:
        truth[(-1, -1)] = missing  # events the ledger never saw confirmed; verify reports them
    return truth
