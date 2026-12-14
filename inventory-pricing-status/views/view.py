"""One view process: it reads one partition of its topic and keeps the latest value of every key.

  storefront   catalog: latest stock and price per store+SKU (what the product page shows)
  pricing      catalog: the same keys, kept separately by the pricing service
  tracker      orders:  latest status per order (what the order page shows)

  python view.py --view storefront --partition 0 --incarnation 0

For every change it applies, it records the time from the change being made to the view holding it
(both stamps from this VM's clock), checks the key's version is exactly one more than the version it
holds (an older or equal version is a change out of order or repeated and is not applied; a larger
jump is a skipped change), and counts every change once by writer sequence number.

A view whose process is killed (chaos.py) is started again with an empty state and rebuilt from the
stream with page reads, either from the first stored offset (mode `offset`) or from the first change
stored at or after a point in time (mode `timestamp`, here the run's start, standing in for "the last
3 days"; the server finds that offset in its time index).
It is caught up when it applies, within the latency budget, a change made after it restarted.
At the end the final process saves its state, which report.py compares with the writers' truth.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import sys
import time
from array import array

import laser_sdk as ls

import common as c
import schema as s
from hist import Hist

TEST = "views"
REBUILD_RATE = float(__import__("os").environ.get("VIEWS_REBUILD_RATE") or "0")


class View:
    def __init__(self, view: str, partition: int, incarnation: int, rebuild: str | None):
        self.view, self.partition, self.incarnation, self.rebuild = view, partition, incarnation, rebuild
        self.topic = s.VIEWS[view]
        self.role = f"view-{view}-p{partition}"
        self.writer = s.lanes().index((self.topic, partition))
        n = s.keys_of(self.topic)
        self.ver = array("I", bytes(4 * n))
        self.v1 = array("i", bytes(4 * n)) if self.topic == s.CATALOG else None   # stock
        self.v2 = array("i", bytes(4 * n)) if self.topic == s.CATALOG else None   # price
        self.tracker = c.BitTracker(s.expected_per_lane(self.topic))
        self.t0 = s.start_ns()
        self.ph = s.phases()
        self.restart_ns = time.time_ns() if incarnation else 0
        self.caught_up_ns = 0
        self.history = 0          # changes made before this process started (re-read while rebuilding)
        self.applied = 0
        self.older = 0            # version <= held version: out of order or repeated, not applied
        self.gaps = 0             # version > held + 1: a change was skipped
        self.phases: dict[str, Hist] = {}
        self.catching_up = Hist()  # changes made after the restart, applied before the view caught up
        self.seconds: dict[int, Hist] = {}
        self.slow: list = []
        self.errors: dict[str, int] = {}
        self.rebuild_read_s = None
        self.cursor_records = 0
        self.seek_offset = None

    def apply(self, payload: bytes) -> None:
        kind, writer, seq, created, key, version, value, _store = s.decode(payload)
        self.tracker.add(seq)
        held = self.ver[key]
        if version <= held:
            self.older += 1
            return
        if version != held + 1:
            self.gaps += 1
        self.ver[key] = version
        if kind == 1:
            self.v1[key] = value
        elif kind == 2:
            self.v2[key] = value
        self.applied += 1
        now = time.time_ns()
        ms = (now - created) / 1e6
        if self.incarnation and created < self.restart_ns:
            self.history += 1
            return
        if self.incarnation and not self.caught_up_ns:
            if ms <= s.BUDGET_MS:
                self.caught_up_ns = now
                c.event(TEST, "view_caught_up", view=self.view, partition=self.partition, incarnation=self.incarnation,
                        seconds=round((now - self.restart_ns) / 1e9, 2), history=self.history, mode=self.rebuild)
            else:
                self.catching_up.add(ms)
                return
        rel = (created - self.t0) / 1e9
        self.phases.setdefault(s.phase_at(self.ph, rel), Hist()).add(ms)
        self.seconds.setdefault(int(rel), Hist()).add(ms)
        if ms > s.BUDGET_MS and len(self.slow) < 5000:
            self.slow.append([round(rel, 3), round(ms, 1)])

    def stats(self, final: bool) -> dict:
        return {
            "view": self.view, "topic": self.topic, "partition": self.partition, "incarnation": self.incarnation,
            "rebuild": self.rebuild, "final": final, "writer": self.writer,
            "restart_s": round((self.restart_ns - self.t0) / 1e9, 2) if self.restart_ns else None,
            "caught_up_s": round((self.caught_up_ns - self.restart_ns) / 1e9, 2) if self.caught_up_ns else None,
            "rebuild_read_s": self.rebuild_read_s, "cursor_records": self.cursor_records, "seek_offset": self.seek_offset,
            "history": self.history, "applied": self.applied, "older": self.older, "gaps": self.gaps,
            "unique": self.tracker.unique, "duplicates": self.tracker.duplicates, "out_of_range": self.tracker.out_of_range,
            "errors": self.errors, "slow": self.slow,
            "catching_up": self.catching_up.to_json(),
            "phases": {p: h.to_json() for p, h in self.phases.items()},
            "seconds": {str(k): h.to_json() for k, h in self.seconds.items()},
        }

    def checkpoint(self, final: bool = False) -> None:
        f = c.OUT / f"{self.role}-i{self.incarnation}.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.stats(final)))
        tmp.replace(f)

    def save_state(self) -> None:
        body = self.ver.tobytes() + (self.v1.tobytes() + self.v2.tobytes() if self.v1 is not None else b"")
        (c.OUT / f"state-{self.view}-p{self.partition}.bin").write_bytes(body)
        (c.OUT / f"bits-{self.view}-p{self.partition}.bin").write_bytes(bytes(self.tracker.bits))


async def rebuild_pages(laser, v: View, offset: int) -> int:
    """Page reads of this partition from `offset` until caught up with the head; returns the offset to
    continue from with the live reader. VIEWS_REBUILD_RATE caps the records read per second (0 = no cap)."""
    parts = s.PARTITIONS[v.topic]
    cursor = laser.stream(s.STREAM).topic(v.topic).replay(
        from_offsets=[offset if q == v.partition else 2 ** 62 for q in range(parts)])
    t = time.perf_counter()
    while True:
        page = await cursor.poll()
        if not page:
            break
        for m in page:
            v.apply(m.payload)
        v.cursor_records += len(page)
        if REBUILD_RATE:
            ahead = v.cursor_records / REBUILD_RATE - (time.perf_counter() - t)
            if ahead > 0:
                await asyncio.sleep(ahead)
    v.rebuild_read_s = round(time.perf_counter() - t, 2)
    return cursor.offsets[v.partition]


async def offset_at(laser, v: View, timestamp_micros: int) -> int | None:
    """The offset of the first change stored at or after `timestamp_micros` (the server's time index)."""
    probe = laser.stream(s.STREAM).topic(v.topic).consumer(
        f"{v.view}-{v.partition}-{v.incarnation}-seek", partition=v.partition, polling="timestamp",
        timestamp_micros=timestamp_micros, batch_length=1, max_wait_ms=0, auto_commit="disabled")
    await probe.init()
    try:
        m = await probe.next_within(5000)
        return m.position.offset
    except ls.TimeoutError:
        return None
    finally:
        await probe.shutdown()


async def run(view: str, partition: int, incarnation: int) -> int:
    rebuild = None
    if incarnation:
        f = c.OUT / f"restart-{view}"
        rebuild = f.read_text().strip() if f.exists() else "timestamp"
    v = View(view, partition, incarnation, rebuild)
    c.register_client(v.role)
    stop = lambda: (c.OUT / "stop_views").exists()
    gc.freeze()
    if incarnation:
        c.event(TEST, "view_restarted", view=view, partition=partition, incarnation=incarnation, mode=rebuild)
    laser = await c.connect()
    topic = laser.stream(s.STREAM).topic(v.topic)
    common = dict(batch_length=1000, max_bytes=4 * 1024 * 1024, max_wait_ms=s.MAX_WAIT_MS, min_count=s.MIN_COUNT,
                  auto_commit="disabled")
    name = f"{view}-{partition}-{incarnation}"
    if not incarnation:
        consumer = topic.consumer(name, partition=partition, polling="first", **common)
    else:
        # Rebuild: from the first stored offset, or from the first change stored at or after a point in
        # time (here the run's start, standing in for "the last 3 days"); then page reads to the head.
        first = 0
        if rebuild == "timestamp":
            first = await offset_at(laser, v, s.start_ns() // 1000 - 60_000_000) or 0
            v.seek_offset = first
        offset = await rebuild_pages(laser, v, first)
        consumer = topic.consumer(name, partition=partition, polling="offset", offset=offset, **common)
    await consumer.init()

    async def checkpoints():
        while True:
            await asyncio.sleep(1)
            v.checkpoint()

    async def guard():
        """Ramp guard: stop the writers when p99 over the last window passes ABORT_P99_MS."""
        while not stop():
            await asyncio.sleep(1)
            sec = int((time.time_ns() - v.t0) / 1e9) - 3
            if sec < 30:
                continue
            win = Hist()
            for k in range(sec - s.ABORT_WINDOW_S + 1, sec + 1):
                if k in v.seconds:
                    win.merge(v.seconds[k])
            if win.n >= 200 and win.pct(0.99) > s.ABORT_P99_MS:
                s.abort(f"{v.role}: {s.ABORT_WINDOW_S} s p99 {win.pct(0.99):.1f} ms over {s.ABORT_P99_MS:g} ms at second {sec}")
                return

    ck = asyncio.create_task(checkpoints())
    g = asyncio.create_task(guard()) if s.ABORT_P99_MS else None
    idle_since = None
    try:
        while True:
            try:
                m = await consumer.next_within(1000)
            except ls.TimeoutError:
                if stop():
                    idle_since = idle_since or time.monotonic()
                    if time.monotonic() - idle_since > 3:
                        break
                continue
            except Exception as error:
                key = f"{type(error).__name__}: {str(error)[:140]}"
                if key not in v.errors:
                    c.event(TEST, "view_read_error", view=view, partition=partition, error=key)
                v.errors[key] = v.errors.get(key, 0) + 1
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            v.apply(m.payload)
    finally:
        ck.cancel()
        if g:
            g.cancel()
        await consumer.shutdown()
        await laser.close()
    v.save_state()
    v.checkpoint(final=True)
    c.unregister_client(v.role)
    print({k: x for k, x in v.stats(True).items() if k not in ("phases", "seconds", "slow", "catching_up")}, flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--view", required=True, choices=sorted(s.VIEWS))
    p.add_argument("--partition", type=int, required=True)
    p.add_argument("--incarnation", type=int, default=0)
    a = p.parse_args()
    return asyncio.run(run(a.view, a.partition, a.incarnation))


if __name__ == "__main__":
    sys.exit(main())
