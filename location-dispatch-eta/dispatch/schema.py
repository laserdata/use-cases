"""Driver pings, the fleet schedule and the run's phases.

Every process runs on the same application VM, so one clock (time.time_ns) stamps a ping when the
driver app creates it and again when the dispatch service has applied it: ping-to-dispatch latency
needs no clock sync.

Ping (128 B, a GPS fix with heading and speed plus room for app fields):
  gateway index, sequence number within that gateway, driver id, the driver's own ping number,
  created_ns, latitude, longitude, heading (degrees), speed (km/h), padding.

Each driver's position is a pure function of (driver id, ping number), so the latest position the
dispatch service holds for every driver can be checked exactly against the last ping sent.
"""
from __future__ import annotations

import math
import os
import struct
import zlib

import common as c

STREAM = os.environ.get("LOC_STREAM", "mobility")
TOPIC = "pings"
PARTITIONS = int(os.environ.get("LOC_PARTITIONS", "4"))
GATEWAYS = int(os.environ.get("LOC_GATEWAYS", "4"))
DISPATCHERS = int(os.environ.get("LOC_DISPATCHERS", "4"))
PING_INTERVAL_S = float(os.environ.get("LOC_PING_INTERVAL_S", "5"))
# Pings are kept for 6 hours: long enough to rebuild state, replay a rush hour for ETA checks,
# and investigate a trip, without keeping location history for days.
RETENTION_MS = float(os.environ.get("LOC_RETENTION_MS", str(6 * 3600 * 1000)))
# Location gateways send a batch when MAX_BATCH pings are queued for a partition or the oldest has
# waited LINGER_MS, whichever comes first.
LINGER_MS = float(os.environ.get("LOC_LINGER_MS", "20"))
MAX_BATCH = int(os.environ.get("LOC_MAX_BATCH", "1000"))
# The server holds a read until MIN_COUNT records are there or MAX_WAIT_MS has passed.
MAX_WAIT_MS = float(os.environ.get("LOC_MAX_WAIT_MS", "1000"))
MIN_COUNT = int(os.environ.get("LOC_MIN_COUNT", "1"))
# The dispatch service stores its position on the server this often (after a checkpoint).
COMMIT_MS = float(os.environ.get("LOC_COMMIT_MS", "1000"))
# After a restart, the dispatch service rebuilds every driver's position by reading this many
# seconds of pings back by timestamp (several pings per driver at one every 5 s).
REBUILD_S = float(os.environ.get("LOC_REBUILD_S", "30"))
# Ride requests the dispatch service matches per second (nearest driver and an ETA), in total.
RIDES_PER_S = float(os.environ.get("LOC_RIDES_PER_S", "200"))
# After a restart, dispatch counts as back to live at the first ping sent after the restart that it
# applies within LIVE_MS; pings applied before that are the restart backlog, reported on their own.
LIVE_MS = float(os.environ.get("LOC_LIVE_MS", "100"))
BUDGET_MS = float(os.environ.get("LOC_BUDGET_MS", "500"))
PING_BYTES = 128

# City box (about 40 x 40 km) and a 0.01-degree grid (about 1 km) for nearest-driver search.
LAT0, LON0, SPAN = 40.55, -74.10, 0.36
CELL = 0.01

_PING = struct.Struct("<HQIIqffHH")
_PAD = bytes(PING_BYTES - _PING.size)


def partition_of_driver(driver: int) -> int:
    """A driver's pings always use the same partition, so they are stored and read in order."""
    return zlib.crc32(driver.to_bytes(4, "little")) % PARTITIONS


def position(driver: int, n: int) -> tuple[float, float, int, int]:
    """Where driver `driver` is at its n-th ping: a straight drive along its own heading, bouncing
    inside the city box. Returns (lat, lon, heading, speed_kmh)."""
    h = zlib.crc32(b"d" + driver.to_bytes(4, "little"))
    heading = h % 360
    speed = 15 + (h >> 9) % 40
    step = speed / 3600 * PING_INTERVAL_S / 111.0  # degrees per ping
    a = math.radians(heading)
    lat = ((h >> 3) % 10_000) / 10_000 * SPAN + n * step * math.cos(a)
    lon = ((h >> 13) % 10_000) / 10_000 * SPAN + n * step * math.sin(a)
    lat, lon = abs(lat) % (2 * SPAN), abs(lon) % (2 * SPAN)
    lat = lat if lat <= SPAN else 2 * SPAN - lat
    lon = lon if lon <= SPAN else 2 * SPAN - lon
    return LAT0 + lat, LON0 + lon, heading, speed


def encode(gateway: int, gseq: int, driver: int, n: int, created_ns: int) -> bytes:
    lat, lon, heading, speed = position(driver, n)
    return _PING.pack(gateway, gseq, driver, n, created_ns, lat, lon, heading, speed) + _PAD


def decode(b: bytes) -> tuple:
    """(gateway, gseq, driver, n, created_ns, lat, lon, heading, speed)"""
    return _PING.unpack_from(b)


def _pairs(spec: str) -> list[tuple[float, str]]:
    out = []
    for part in spec.split(","):
        a, b = part.split(":")
        out.append((float(a) * c.SCALE, b))
    return out


DRIVERS_X = float(os.environ.get("LOC_DRIVERS_X", "1"))  # e.g. 0.2 for a laptop run


def schedule() -> tuple[list[tuple[float, int]], float]:
    """LOC_SCHEDULE "0:50000,600:125000,900:50000" = drivers online from each second offset on;
    LOC_DURATION seconds in all. FOOTPRINT_SCALE shortens every time (0.1 = a 10% run)."""
    steps = [(t, int(float(n) * DRIVERS_X)) for t, n in _pairs(os.environ.get(
        "LOC_SCHEDULE", "0:50000,600:125000,900:50000"))]
    return steps, float(os.environ.get("LOC_DURATION", "1500")) * c.SCALE


def drivers_at(steps, t: float) -> int:
    n = steps[0][1]
    for start, v in steps:
        if t >= start:
            n = v
    return n


def max_drivers() -> int:
    return max(n for _, n in schedule()[0])


def phases() -> list[tuple[float, str]]:
    return _pairs(os.environ.get("LOC_PHASES",
                                 "0:warmup,60:steady,600:rush-hour,900:after-rush,1080:after-restart,1200:replay"))


def phase_at(ph, t: float) -> str:
    name = ph[0][1]
    for start, n in ph:
        if t >= start:
            name = n
    return name


def start_ns() -> int:
    """The run's time zero, written once by run.sh so every process shares it."""
    p = c.OUT / "start_ns"
    return int(p.read_text()) if p.exists() else 0


def expected_per_gateway() -> int:
    """An upper bound on pings one gateway sends, to size the bitmaps."""
    steps, duration = schedule()
    total, prev_t, prev_n = 0.0, 0.0, steps[0][1]
    for t, n in steps[1:] + [(duration, 0)]:
        total += (min(t, duration) - prev_t) * prev_n / PING_INTERVAL_S
        prev_t, prev_n = min(t, duration), n
    return int(total / GATEWAYS * 1.1) + 100_000


def abort(reason: str) -> None:
    import time
    if time.time_ns() < start_ns():
        c.event("dispatch", "error_before_start", reason=reason)
        return
    p = c.OUT / "abort"
    if not p.exists():
        p.write_text(reason)
        c.event("dispatch", "abort", reason=reason)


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
