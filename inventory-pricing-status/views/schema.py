"""Change records, keys, the traffic schedule and the run's phases.

Every process runs on the same application VM, so one clock (time.time_ns) stamps a change when it
is created and again when a view has applied it: change-to-view time needs no clock sync.

Two topics in the stream `commerce`, both kept for 3 days:
  catalog   stock and price changes, keyed by store + SKU (STORES x SKUS keys)
  orders    order-status changes, keyed by order id (placed, paid, picked, shipped, delivered)

A key always maps to the same partition, and each partition has one writer that sends its changes
in the order they were made, so every key's changes are stored in order. Every change carries the
key's version (1, 2, 3, ... per key), so a view can check that it applied each key's changes in
order with none skipped, and the writer keeps the true latest value of every key to compare the
views against at the end.

Change record (256 B): kind (1 stock, 2 price, 3 order status), writer index, sequence number within
that writer, created_ns, key, version, value (stock units, price in cents, or status 1-5), store,
padding.
"""
from __future__ import annotations

import os
import struct
import zlib

import common as c

STREAM = os.environ.get("VIEWS_STREAM", "commerce")
CATALOG, ORDERS = "catalog", "orders"
CATALOG_PARTITIONS = int(os.environ.get("VIEWS_CATALOG_PARTITIONS", "2"))
ORDER_PARTITIONS = int(os.environ.get("VIEWS_ORDER_PARTITIONS", "1"))
PARTITIONS = {CATALOG: CATALOG_PARTITIONS, ORDERS: ORDER_PARTITIONS}
# Hot changes are kept 3 days: views rebuild from them and support can look back at a disputed price.
RETENTION_MS = float(os.environ.get("VIEWS_RETENTION_MS", str(3 * 24 * 3600 * 1000)))
STORES = int(os.environ.get("VIEWS_STORES", "200"))
SKUS = int(os.environ.get("VIEWS_SKUS", "5000"))
CATALOG_KEYS = STORES * SKUS
HOT_KEYS = int(os.environ.get("VIEWS_HOT_KEYS", "10000"))  # sale items: a small set that changes often
HOT_SHARE = 0.3          # share of catalog changes that hit the hot keys
STOCK_SHARE, PRICE_SHARE, ORDER_SHARE = 0.6, 0.2, 0.2   # of all changes
STATUSES = ("placed", "paid", "picked", "shipped", "delivered")
RECORD_BYTES = 256
KINDS = {1: "stock", 2: "price", 3: "status"}

# Writers send like a service using the SDK: a send goes out when MAX_BATCH changes are queued or the
# oldest queued change has waited LINGER_MS, whichever comes first.
LINGER_MS = float(os.environ.get("VIEWS_LINGER_MS", "20"))
MAX_BATCH = int(os.environ.get("VIEWS_MAX_BATCH", "100"))
# How long the server may hold a read that finds nothing new, before answering empty.
MAX_WAIT_MS = float(os.environ.get("VIEWS_MAX_WAIT_MS", "1000"))
MIN_COUNT = int(os.environ.get("VIEWS_MIN_COUNT", "1"))
# Ramp guard: stop the writers when p99 over ABORT_WINDOW_S passes this (0 = no guard).
ABORT_P99_MS = float(os.environ.get("VIEWS_ABORT_P99_MS") or "0")
ABORT_WINDOW_S = int(os.environ.get("VIEWS_ABORT_WINDOW_S") or "10")
BUDGET_MS = float(os.environ.get("VIEWS_BUDGET_MS", "100"))

# The views: name -> topic. Each view runs one process per partition of its topic and keeps the
# latest value of every key it reads.
VIEWS = {"storefront": CATALOG, "pricing": CATALOG, "tracker": ORDERS}

_REC = struct.Struct("<BHQqIIiH")
_PAD = os.urandom(RECORD_BYTES - _REC.size)


def lanes() -> list[tuple[str, int]]:
    """One writer per partition: (topic, partition). Writer index = position in this list."""
    return [(CATALOG, p) for p in range(CATALOG_PARTITIONS)] + [(ORDERS, p) for p in range(ORDER_PARTITIONS)]


def catalog_partition(key: int) -> int:
    return zlib.crc32(key.to_bytes(4, "little")) % CATALOG_PARTITIONS


def order_partition(order_id: int) -> int:
    """Order ids are handed out per writer (id % ORDER_PARTITIONS is the writer's partition)."""
    return order_id % ORDER_PARTITIONS


def store_of(key: int) -> int:
    return key // SKUS


def encode(kind: int, writer: int, seq: int, created_ns: int, key: int, version: int, value: int, store: int) -> bytes:
    return _REC.pack(kind, writer, seq, created_ns, key, version, value, store) + _PAD


def decode(b: bytes) -> tuple:
    return _REC.unpack_from(b)


def _pairs(spec: str) -> list[tuple[float, str]]:
    out = []
    for part in spec.split(","):
        a, b = part.split(":", 1)
        out.append((float(a) * c.SCALE, b))
    return out


def schedule() -> tuple[list[tuple[float, float]], float]:
    """VIEWS_SCHEDULE "0:3000,300:15000,420:3000" = changes/s from each second offset on;
    VIEWS_DURATION seconds in all. FOOTPRINT_SCALE shortens every time (0.1 = a 10% run)."""
    steps = [(t, float(r)) for t, r in _pairs(os.environ.get("VIEWS_SCHEDULE", "0:3000,300:15000,420:3000"))]
    return steps, float(os.environ.get("VIEWS_DURATION", "1200")) * c.SCALE


def rate_at(steps: list[tuple[float, float]], t: float) -> float:
    rate = steps[0][1]
    for start, r in steps:
        if t >= start:
            rate = r
    return rate


def phases() -> list[tuple[float, str]]:
    """VIEWS_PHASES "0:warmup,60:steady,300:spike,...": the phase a change belongs to, by when it was created."""
    return _pairs(os.environ.get("VIEWS_PHASES", "0:warmup,60:steady,300:spike,420:after-spike"))


def phase_at(ph: list[tuple[float, str]], t: float) -> str:
    name = ph[0][1]
    for start, n in ph:
        if t >= start:
            name = n
    return name


def restarts() -> list[tuple[str, str, float]]:
    """VIEWS_RESTARTS "storefront:offset:600,pricing:timestamp:840": kill every process of that view at
    that second (scaled), restart it with an empty state, and rebuild it from the stream from the first
    stored offset or from a point in time."""
    out = []
    spec = os.environ.get("VIEWS_RESTARTS", "")
    for part in filter(None, spec.split(",")):
        view, mode, at = part.split(":")
        out.append((view, mode, float(at) * c.SCALE))
    return out


def start_ns() -> int:
    """The run's time zero, written once by run.sh so every process shares it."""
    p = c.OUT / "start_ns"
    return int(p.read_text()) if p.exists() else 0


def lane_share(topic: str) -> float:
    """Share of all changes one writer of `topic` makes."""
    if topic == CATALOG:
        return (STOCK_SHARE + PRICE_SHARE) / CATALOG_PARTITIONS
    return ORDER_SHARE / ORDER_PARTITIONS


def expected_per_lane(topic: str) -> int:
    """An upper bound on changes one writer makes, to size the bitmaps."""
    steps, duration = schedule()
    total, prev_t, prev_r = 0.0, 0.0, steps[0][1]
    for t, r in steps[1:] + [(duration, 0.0)]:
        total += (min(t, duration) - prev_t) * prev_r
        prev_t, prev_r = min(t, duration), r
    return int(total * lane_share(topic) * 1.2) + 100_000


def max_orders() -> int:
    """Order ids are numbered from 0; an upper bound on how many orders a run opens."""
    return int(expected_per_lane(ORDERS) * ORDER_PARTITIONS / len(STATUSES) * 1.2) + 10_000


def keys_of(topic: str) -> int:
    return CATALOG_KEYS if topic == CATALOG else max_orders()


def abort(reason: str) -> None:
    import time
    if time.time_ns() < start_ns():
        c.event("views", "error_before_start", reason=reason)
        return
    p = c.OUT / "abort"
    if not p.exists():
        p.write_text(reason)
        c.event("views", "abort", reason=reason)


def aborted() -> bool:
    return (c.OUT / "abort").exists()


async def linger_batch(queue: list, wake, done) -> int:
    """Wait until the queue holds MAX_BATCH records or its oldest record has waited LINGER_MS.
    Returns how many records to take (0 = nothing queued and done)."""
    import asyncio
    import time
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
