"""Bid requests, bid replies, ad events, the traffic schedule and the run's phases.

Every process runs on the same application VM, so one clock (time.time_ns) stamps a bid request
when the exchange creates it and the reply when the exchange reads it: no clock sync is needed.

Topics (one stream):
  bid-requests   the exchange writes each auction's bid request (BID_REQUEST_BYTES, 1.5 KiB, the
                 size of an OpenRTB request with one impression, device, user and site objects).
                 Every bidder reads every request.
  bid-replies    each bidder writes one reply per request (a bid or a no-bid), keyed by auction id,
                 to one of the partitions of the exchange shard that ran the auction.
  ad-events      the exchange writes the outcome of every auction it won a bid for (a win and an
                 impression, plus a click for a share of them). Kept for EVENT_RETENTION_MS (hours),
                 read live by a reporting service and read back by timestamp for reporting jobs.

Request (1.5 KiB): shard, sequence within that shard, created_ns, floor price (micros), padding.
Reply (192 B): bidder, shard, sequence, created_ns (copied from the request), received_ns (bidder
read it), replied_ns (reply handed to the producer), bid price in micros (0 = no bid), padding.
Event (256 B): shard, event sequence within that shard, kind (1 win+impression, 2 click), auction
sequence, bidder, price, created_ns (auction created), closed_ns, padding.
"""
from __future__ import annotations

import os
import struct
import zlib

import common as c

STREAM = os.environ.get("BID_STREAM", "bid-stream")
REQUESTS, REPLIES, EVENTS = "bid-requests", "bid-replies", "ad-events"
# Exchange shards: one bid-requests partition and one bid-replies partition each.
SHARDS = int(os.environ.get("BID_SHARDS", "1"))
BIDDERS = int(os.environ.get("BID_BIDDERS", "3"))
# Bidder processes. Each bidder reads every request on its own connections at its own position; the
# bidders hosted by one process share that process's reply writer (fewer, larger reply batches).
BIDDER_PROCS = int(os.environ.get("BID_BIDDER_PROCS", "1"))
# Collector processes per exchange shard. bid-replies has SHARDS x COLLECTORS partitions; a reply is
# keyed by auction id, so all replies for one auction land on one partition and one collector.
COLLECTORS = int(os.environ.get("BID_COLLECTORS", "1"))
REPLY_PARTITIONS = SHARDS * COLLECTORS
EVENT_PARTITIONS = int(os.environ.get("BID_EVENT_PARTITIONS", "2"))
# The auction deadline: a reply read by the exchange more than this after the request was created
# misses the auction. OpenRTB exchanges set 80-120 ms (the request's `tmax`).
DEADLINE_MS = float(os.environ.get("BID_DEADLINE_MS", "100"))
# A bidder's own work per request (pricing, targeting, budget), drawn uniformly from this range.
THINK_MIN_MS = float(os.environ.get("BID_THINK_MIN_MS", "10"))
THINK_MAX_MS = float(os.environ.get("BID_THINK_MAX_MS", "30"))
BID_SHARE = float(os.environ.get("BID_BID_SHARE", "0.6"))      # share of requests a bidder bids on
CLICK_SHARE = float(os.environ.get("BID_CLICK_SHARE", "0.02"))  # share of impressions clicked
# Ad events are kept for hours ("hot"), so reporting, billing and attribution jobs can read them back.
EVENT_RETENTION_MS = float(os.environ.get("BID_EVENT_RETENTION_MS", str(6 * 3600 * 1000)))
# Requests and replies are only needed for the auction itself, so they are kept for an hour.
AUCTION_RETENTION_MS = float(os.environ.get("BID_AUCTION_RETENTION_MS", str(3600 * 1000)))
# How long the server may hold a read that finds nothing new before answering empty, and how many
# records it waits for (1 = answer at the first record).
MAX_WAIT_MS = float(os.environ.get("BID_MAX_WAIT_MS", "1000"))
MIN_COUNT = int(os.environ.get("BID_MIN_COUNT", "1"))
COMMIT_MS = float(os.environ.get("BID_COMMIT_MS", "5000"))
# Producers send a batch when MAX_BATCH records are queued or the oldest has waited the linger.
# Requests and replies are on the auction's clock, so they linger briefly; events can wait longer.
LINGER_REQUEST_MS = float(os.environ.get("BID_LINGER_REQUEST_MS", "5"))
LINGER_REPLY_MS = float(os.environ.get("BID_LINGER_REPLY_MS", "10"))
LINGER_EVENT_MS = float(os.environ.get("BID_LINGER_EVENT_MS", "50"))
MAX_BATCH = int(os.environ.get("BID_MAX_BATCH", "100"))
# Ramp guard: stop generating when p99 over ABORT_WINDOW_S seconds passes this (0 = no guard).
ABORT_P99_MS = float(os.environ.get("BID_ABORT_P99_MS") or "0")
ABORT_WINDOW_S = int(os.environ.get("BID_ABORT_WINDOW_S") or "10")
# Per-lane send queue cap: past this the exchange waits instead of buffering without limit.
QUEUE_CAP = int(os.environ.get("BID_QUEUE_CAP", "20000"))

REQUEST_BYTES = int(os.environ.get("BID_REQUEST_BYTES", "1536"))
REPLY_BYTES = 192
EVENT_BYTES = 256

_REQ = struct.Struct("<HQqI")
_RPAD = os.urandom(REQUEST_BYTES - _REQ.size)
_REP = struct.Struct("<HHQqqqI")
_PPAD = bytes(REPLY_BYTES - _REP.size)
_EVT = struct.Struct("<HQBQHIqq")
_EPAD = bytes(EVENT_BYTES - _EVT.size)
WIN, CLICK = 1, 2


def encode_request(shard: int, seq: int, created_ns: int, floor_micros: int) -> bytes:
    return _REQ.pack(shard, seq, created_ns, floor_micros) + _RPAD


def decode_request(b: bytes) -> tuple:
    return _REQ.unpack_from(b)


def encode_reply(bidder: int, shard: int, seq: int, created_ns: int, received_ns: int, replied_ns: int,
                 price_micros: int) -> bytes:
    return _REP.pack(bidder, shard, seq, created_ns, received_ns, replied_ns, price_micros) + _PPAD


def decode_reply(b: bytes) -> tuple:
    return _REP.unpack_from(b)


def encode_event(shard: int, eseq: int, kind: int, auction: int, bidder: int, price: int, created_ns: int,
                 closed_ns: int) -> bytes:
    return _EVT.pack(shard, eseq, kind, auction, bidder, price, created_ns, closed_ns) + _EPAD


def decode_event(b: bytes) -> tuple:
    return _EVT.unpack_from(b)


def reply_partition(shard: int, seq: int) -> int:
    """The bid-replies partition (= collector) that owns auction `seq` of `shard`."""
    if COLLECTORS == 1:
        return shard
    return shard * COLLECTORS + zlib.crc32(seq.to_bytes(8, "little")) % COLLECTORS


def event_partition(shard: int, auction: int) -> int:
    return zlib.crc32(shard.to_bytes(2, "little") + auction.to_bytes(8, "little")) % EVENT_PARTITIONS


def bid_of(bidder: int, shard: int, seq: int, floor: int) -> int:
    """A bidder's price for a request, decided by a hash, so the report can recompute every auction."""
    h = zlib.crc32(bytes((bidder, shard & 255)) + seq.to_bytes(8, "little"))
    if (h % 10_000) / 10_000 >= BID_SHARE:
        return 0
    return floor + (h >> 8) % 2_000_000


def think_ms(bidder: int, shard: int, seq: int) -> float:
    h = zlib.crc32(b"t" + bytes((bidder, shard & 255)) + seq.to_bytes(8, "little"))
    return THINK_MIN_MS + (THINK_MAX_MS - THINK_MIN_MS) * (h % 10_000) / 10_000


def clicked(shard: int, seq: int) -> bool:
    return (zlib.crc32(b"c" + shard.to_bytes(2, "little") + seq.to_bytes(8, "little")) % 10_000) / 10_000 < CLICK_SHARE


def _pairs(spec: str) -> list[tuple[float, str]]:
    out = []
    for part in spec.split(","):
        a, b = part.split(":")
        out.append((float(a) * c.SCALE, b))
    return out


def schedule() -> tuple[list[tuple[float, float]], float]:
    """BID_SCHEDULE "0:1500,420:4500,480:1500" = bid requests/s from each second offset on;
    BID_DURATION seconds in all. FOOTPRINT_SCALE shortens every time (0.1 = a 10% run)."""
    steps = [(t, float(r)) for t, r in _pairs(os.environ.get("BID_SCHEDULE", "0:1500,420:4500,480:1500"))]
    return steps, float(os.environ.get("BID_DURATION", "900")) * c.SCALE


def rate_at(steps: list[tuple[float, float]], t: float) -> float:
    rate = steps[0][1]
    for start, r in steps:
        if t >= start:
            rate = r
    return rate


def phases() -> list[tuple[float, str]]:
    """BID_PHASES "0:warmup,60:steady,420:peak,480:after-peak,600:replay": the phase an auction
    belongs to, by when its request was created."""
    return _pairs(os.environ.get("BID_PHASES", "0:warmup,60:steady,420:peak,480:after-peak,600:replay"))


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


def expected_per_shard() -> int:
    """An upper bound on requests one shard sends, to size the bitmaps."""
    steps, duration = schedule()
    total, prev_t, prev_r = 0.0, 0.0, steps[0][1]
    for t, r in steps[1:] + [(duration, 0.0)]:
        total += (min(t, duration) - prev_t) * prev_r
        prev_t, prev_r = min(t, duration), r
    return int(total / SHARDS * 1.1) + 100_000


def abort(reason: str) -> None:
    import time
    if time.time_ns() < start_ns():  # a retry while connecting, before any request, is not a failure
        c.event("bid", "error_before_start", reason=reason)
        return
    p = c.OUT / "abort"
    if not p.exists():
        p.write_text(reason)
        c.event("bid", "abort", reason=reason)


def aborted() -> bool:
    return (c.OUT / "abort").exists()


async def linger_batch(queue: list, wake, done, linger_ms: float) -> int:
    """Wait until the queue holds MAX_BATCH records or its oldest record has waited linger_ms.
    Returns how many records to take (0 = nothing queued and done)."""
    import asyncio, time
    while not queue:
        if done():
            return 0
        wake.clear()
        await wake.wait()
    first = time.monotonic()
    while len(queue) < MAX_BATCH and not done():
        left = linger_ms / 1000 - (time.monotonic() - first)
        if left <= 0:
            break
        await asyncio.sleep(left)
    return min(len(queue), MAX_BATCH)


def make_consumer(laser, topic: str, name: str, partition: int, **kw):
    """A direct reader for one partition, the server holding each read until a record arrives."""
    commit = dict(auto_commit="interval" if COMMIT_MS else "disabled", commit_interval_ms=COMMIT_MS)
    opts = dict(batch_length=1000, polling="first", max_wait_ms=MAX_WAIT_MS, min_count=MIN_COUNT, **commit)
    opts.update(kw)
    return laser.stream(STREAM).topic(topic).consumer(f"{name}-{partition}", partition=partition, **opts)
