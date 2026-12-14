"""The dispatch / ETA service: reads every driver ping, keeps each driver's latest position in a
grid, and matches ride requests to the nearest driver with an ETA.

  python dispatch.py --index K    one dispatch process; it owns partitions p % DISPATCHERS == K

Each owned partition is read directly on its own connection, with the server holding a read until
a ping arrives. The service stores its position on the server every COMMIT_MS, after a checkpoint
of what it has applied. run.sh starts it again if it is killed.

On a restart the in-memory positions are gone. The service rebuilds them by reading the last
REBUILD_S seconds of pings back by timestamp (several pings per driver), applying the ones up to
its stored position to the state only, and then carries on live from there. It reports how long
the rebuild took and how many drivers it restored.

Measured for every ping: ping created on the driver side -> applied by dispatch (one clock, this VM).
Checked for every ping: applied at least once (bitmap per gateway, kept across restarts through
the checkpoint), never twice outside a restart's re-read, and per driver in order with no gap.
"""
from __future__ import annotations

import argparse
import array
import asyncio
import gc
import json
import math
import os
import random
import sys
import time

import laser_sdk as ls

import common as c
import schema as s
from hist import Hist

TEST = "dispatch"


class State:
    """Latest position per driver plus a grid of which drivers are in which ~1 km cell."""

    def __init__(self, n: int):
        self.n = array.array("i", [-1]) * n          # last ping number applied
        self.lat = array.array("f", bytes(4 * n))
        self.lon = array.array("f", bytes(4 * n))
        self.created = array.array("q", bytes(8 * n))
        self.cell: dict[int, int] = {}
        self.grid: dict[tuple[int, int], set] = {}
        self.known = 0
        self.order_violations = 0   # a ping older than or equal to one already applied
        self.gaps = 0               # a ping number skipped
        self.examples: list = []

    def apply(self, driver: int, n: int, lat: float, lon: float, created: int, check: bool) -> None:
        last = self.n[driver]
        if last < 0:
            self.known += 1
            if check and n != 0:
                self.gaps += 1
                self._ex("first ping not 0", driver, last, n)
        elif check and n != last + 1:
            if n <= last:
                self.order_violations += 1
                self._ex("older or repeated ping", driver, last, n)
                return
            self.gaps += 1
            self._ex("ping number skipped", driver, last, n)
        elif n <= last:  # rebuild: never move a driver backwards
            return
        self.n[driver] = n
        self.lat[driver] = lat
        self.lon[driver] = lon
        self.created[driver] = created
        key = (int((lat - s.LAT0) / s.CELL), int((lon - s.LON0) / s.CELL))
        old = self.cell.get(driver)
        if old != key:
            if old is not None:
                self.grid[old].discard(driver)
            self.grid.setdefault(key, set()).add(driver)
            self.cell[driver] = key

    def _ex(self, what, driver, last, n):
        if len(self.examples) < 20:
            self.examples.append([what, driver, last, n])

    def nearest(self, lat: float, lon: float):
        cx, cy = int((lat - s.LAT0) / s.CELL), int((lon - s.LON0) / s.CELL)
        best, bd = None, 1e9
        for r in (1, 2, 3):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r and r > 1:
                        continue
                    for d in self.grid.get((cx + dx, cy + dy), ()):
                        dist = math.hypot(self.lat[d] - lat, (self.lon[d] - lon) * 0.76)
                        if dist < bd:
                            best, bd = d, dist
            if best is not None:
                return best, bd * 111.0
        return None, None


def load_bits(path, size: int) -> bytearray:
    try:
        b = bytearray(path.read_bytes())
        return b if len(b) == size else bytearray(size)
    except FileNotFoundError:
        return bytearray(size)


async def run(index: int) -> int:
    role = f"dispatch-{index}"
    c.register_client(role)
    owned = [p for p in range(s.PARTITIONS) if p % s.DISPATCHERS == index]
    life_file = c.OUT / f"{role}.lives"
    life = int(life_file.read_text()) + 1 if life_file.exists() else 1
    life_file.write_text(str(life))
    life_ns = time.time_ns()
    cap = s.expected_per_gateway()
    size = (cap + 7) // 8
    # The verifier's record of applied pings, carried across restarts through the checkpoint.
    # Only the gateways that write to this process's partitions.
    bits = {g: load_bits(c.OUT / f"bits-{role}-g{g}.bin", size) for g in sorted({p % s.GATEWAYS for p in owned})}
    state = State(s.max_drivers())
    t0 = s.start_ns()
    ph = s.phases()
    st = {"applied": 0, "rebuild_applied": 0, "duplicates": 0, "reread": 0, "out_of_range": 0, "errors": {},
          "phases": {}, "seconds": {}, "backlog": Hist(), "head_reached": {}, "stored_at_start": {},
          "window_gap": {}, "rides": 0, "unmatched": 0, "age": Hist(), "eta_min": Hist(), "slow": []}
    hw_file = c.OUT / f"hw-{role}.json"
    prev_hw = json.loads(hw_file.read_text()) if (life > 1 and hw_file.exists()) else {}
    hw: dict[str, int] = dict(prev_hw)
    ckpt_file = c.OUT / f"ckpt-{role}.json"  # the offsets the saved bitmaps cover
    prev_ckpt = json.loads(ckpt_file.read_text()) if (life > 1 and ckpt_file.exists()) else {}
    stop = lambda: (c.OUT / "stop_dispatch").exists()
    gc.freeze()
    c.event(TEST, "dispatch_start", index=index, life=life, partitions=owned)
    consumers = {}

    stored: dict[int, int] = {}
    start_at: dict[int, int] = {}   # where each owned partition's live reader starts
    ready = {"live": life == 1}     # checkpoints only once the live readers exist

    def handle(p: int, off: int, payload: bytes, from_live_reader: bool) -> None:
        """Apply one ping and check it. Pings at or before the stored position were applied before the
        restart: they rebuild the state only."""
        g, gseq, driver, n, created, lat, lon, _h, _v = s.decode(payload)
        if off <= stored.get(p, -1):
            state.apply(driver, n, lat, lon, created, check=False)
            st["rebuild_applied"] += 1
            return
        state.apply(driver, n, lat, lon, created, check=True)
        now = time.time_ns()
        live = p in st["head_reached"]
        if not live and from_live_reader and created >= life_ns and (now - created) / 1e6 <= s.LIVE_MS:
            st["head_reached"][p] = now  # back to live: a ping sent after the restart, applied within LIVE_MS
            live = True
        hw[str(p)] = off
        b = bits.get(g)
        if b is None or gseq >= cap:
            st["out_of_range"] += 1
            return
        i, mask = gseq >> 3, 1 << (gseq & 7)
        if b[i] & mask:
            if off <= prev_ckpt.get(str(p), -1):
                # In the last checkpoint's record, but after the position the server had stored when the
                # process was killed (the kill landed between saving the record and storing the offset).
                st["reread"] += 1
            else:
                st["duplicates"] += 1
            return
        b[i] |= mask
        st["applied"] += 1
        if off <= prev_hw.get(str(p), -1):
            # Applied before the kill, after the last checkpoint: applied again now. Its first
            # latency was not saved, so it is counted as applied but not timed.
            st["reread"] += 1
            return
        ms = (now - created) / 1e6
        rel = (created - t0) / 1e9
        if life > 1 and not live:
            st["backlog"].add(ms)  # sent before dispatch was back to live: reported on its own
        else:
            st["phases"].setdefault(s.phase_at(ph, rel), Hist()).add(ms)
        st["seconds"].setdefault(int(rel), Hist()).add(ms)
        if ms > 100 and len(st["slow"]) < 20000:
            st["slow"].append([round(rel, 3), round(ms, 1), p])

    async def catch_up() -> None:
        """After a restart: read the stored position from the server, find the first ping of the last
        REBUILD_S seconds by timestamp on every partition, then read from there to the head in pages
        (a replay cursor), rebuilding the state and applying what arrived while the service was down.
        Page reads keep the catch-up fast; the live readers take over from where it stopped."""
        laser = await c.connect()
        topic = laser.stream(s.STREAM).topic(s.TOPIC)
        try:
            offs = []
            for p in range(s.PARTITIONS):
                probe = topic.consumer(f"dispatch-{p}" if p in owned else f"rebuild-seek-{index}-{p}", partition=p,
                                       polling="timestamp", timestamp_micros=life_ns // 1000 - int(s.REBUILD_S * 1e6),
                                       batch_length=1, max_wait_ms=1000, auto_commit="disabled")
                await probe.init()
                if p in owned:
                    so = await probe.stored_offset(p)  # asks the server (last_stored_offset would not)
                    stored[p] = -1 if so is None else so.stored_offset
                    st["stored_at_start"][p] = stored[p]
                try:
                    first = (await probe.next_within(5000)).position.offset
                except ls.TimeoutError:
                    first = None
                await probe.shutdown()
                if p in owned and (first is None or first > stored[p] + 1):
                    st["window_gap"][p] = [stored[p], first]  # window starts after the stored position
                    c.event(TEST, "rebuild_window_gap", partition=p, stored=stored[p], first=first)
                    first = stored[p] + 1
                offs.append(first if first is not None else 0)
            c.event(TEST, "dispatch_rebuild_seek", index=index, life=life, seconds=round((time.time_ns() - life_ns) / 1e9, 2))
            cursor = topic.replay(batch=1000, from_offsets=offs)
            mine = set(owned)
            while True:  # poll() hands back pages; `async for` over a cursor is far slower per record
                page = await cursor.poll()
                if not page:
                    break
                for m in page:
                    mid = m.id
                    if mid.partition_id in mine:
                        handle(mid.partition_id, mid.offset, m.payload, False)
            for p in owned:
                start_at[p] = cursor.offsets[p]
            c.event(TEST, "dispatch_caught_up", index=index, life=life,
                    seconds=round((time.time_ns() - life_ns) / 1e9, 2), drivers=state.known,
                    rebuild_pings=st["rebuild_applied"], backlog_pings=st["backlog"].n)
        finally:
            await laser.close()

    async def read_partition(p: int) -> None:
        laser = await c.connect()
        topic = laser.stream(s.STREAM).topic(s.TOPIC)
        args = dict(partition=p, batch_length=1000, max_wait_ms=s.MAX_WAIT_MS, min_count=s.MIN_COUNT,
                    auto_commit="disabled")
        if p in start_at:
            consumer = topic.consumer(f"dispatch-{p}", polling="offset", offset=start_at[p], **args)
        else:
            consumer = topic.consumer(f"dispatch-{p}", polling="first", **args)
        await consumer.init()
        consumers[p] = consumer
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
                    if key not in st["errors"]:
                        c.event(TEST, "dispatch_read_error", partition=p, error=key)
                    st["errors"][key] = st["errors"].get(key, 0) + 1
                    await asyncio.sleep(0.05)
                    continue
                idle_since = None
                pos = m.position
                handle(p, pos.offset, m.payload, True)
        finally:
            consumers.pop(p, None)
            try:
                await consumer.shutdown()
            except Exception:
                pass
            await laser.close()

    def save_bits(offs: dict | None = None) -> None:
        """Applied-ping bitmaps, the offsets they cover and this life's numbers, in one synchronous step
        (no await), so they match each other and the offsets stored right after."""
        tmp = c.OUT / f"ckpt-{role}.tmp"
        tmp.write_text(json.dumps({str(k): v for k, v in (offs if offs is not None else hw).items()}))
        tmp.replace(ckpt_file)
        for g, b in bits.items():
            tmp = c.OUT / f"bits-{role}-g{g}.tmp"
            tmp.write_bytes(bytes(b))
            tmp.replace(c.OUT / f"bits-{role}-g{g}.bin")
        tmp = c.OUT / f"{role}-life{life}.tmp"
        tmp.write_text(json.dumps(life_result()))
        tmp.replace(c.OUT / f"{role}-life{life}.json")

    def life_result() -> dict:
        rebuilt = ((max(st["head_reached"].values()) - life_ns) / 1e9
                   if (life > 1 and len(st["head_reached"]) == len(owned)) else None)
        return {
            "index": index, "life": life, "life_start_ns": life_ns, "partitions": owned,
            "applied": st["applied"], "rebuild_applied": st["rebuild_applied"],
            "rebuild_seconds": round(rebuilt, 2) if rebuilt else None, "drivers_at_head": st.get("drivers_at_head"),
            "stored_at_start": st["stored_at_start"], "window_gap": st["window_gap"],
            "duplicates": st["duplicates"], "reread": st["reread"], "out_of_range": st["out_of_range"],
            "order_violations": state.order_violations, "gaps": state.gaps, "order_examples": state.examples,
            "drivers": state.known, "errors": st["errors"], "rides": st["rides"], "unmatched": st["unmatched"],
            "position_age": st["age"].to_json(), "eta_min": st["eta_min"].to_json(),
            "backlog": st["backlog"].to_json(),
            "phases": {k: h.to_json() for k, h in st["phases"].items()},
            "seconds": {str(k): h.to_json() for k, h in st["seconds"].items()},
            "slow": st["slow"],
        }

    async def checkpoint() -> None:
        """Every COMMIT_MS: save what was applied, then store the position on the server. The high-water
        offsets are written every 100 ms so a restart can tell a re-read from a duplicate."""
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.1)
            tmp = c.OUT / f"hw-{role}.tmp"
            tmp.write_text(json.dumps(hw))
            tmp.replace(hw_file)
            if time.monotonic() - last < s.COMMIT_MS / 1000:
                continue
            last = time.monotonic()
            if not ready["live"]:
                continue
            offs = {int(k): v for k, v in hw.items()}
            save_bits(offs)
            for p, off in offs.items():
                cons = consumers.get(p)
                if cons is not None:
                    try:
                        await cons.store_offset(off, partition=p)
                    except Exception as error:
                        key = f"commit {type(error).__name__}: {str(error)[:120]}"
                        st["errors"][key] = st["errors"].get(key, 0) + 1

    async def rides() -> None:
        """Ride requests at random points: nearest driver within ~3 km and an ETA at its speed."""
        rng = random.Random(7 + index * 1000 + life)
        rate = s.RIDES_PER_S / s.DISPATCHERS
        while True:
            await asyncio.sleep(0.1)
            now = time.time_ns()
            if now < t0:
                continue
            for _ in range(max(1, int(rate / 10))):
                lat = s.LAT0 + rng.random() * s.SPAN
                lon = s.LON0 + rng.random() * s.SPAN
                d, km = state.nearest(lat, lon)
                st["rides"] += 1
                if d is None:
                    st["unmatched"] += 1
                    continue
                st["age"].add((now - state.created[d]) / 1e6)
                st["eta_min"].add(km / 30 * 60)  # 30 km/h city speed

    async def head_watch() -> None:
        while life > 1 and len(st["head_reached"]) < len(owned):
            await asyncio.sleep(0.05)
        if life > 1:
            done = max(st["head_reached"].values())
            st["drivers_at_head"] = state.known
            c.event(TEST, "dispatch_rebuilt", index=index, life=life, seconds=round((done - life_ns) / 1e9, 2),
                    drivers=state.known, rebuild_pings=st["rebuild_applied"])

    bg = [asyncio.create_task(checkpoint()), asyncio.create_task(rides()), asyncio.create_task(head_watch())]
    if life > 1:
        await catch_up()
    readers = [asyncio.create_task(read_partition(p)) for p in owned]
    while len(consumers) < len(owned) and not all(t.done() for t in readers):
        await asyncio.sleep(0.01)
    ready["live"] = True
    await asyncio.gather(*readers)
    for t in bg:
        t.cancel()
    save_bits()
    hw_file.write_text(json.dumps(hw))
    # Final state, for the exact check against the last ping each driver sent.
    (c.OUT / f"state-{role}.bin").write_bytes(state.n.tobytes())
    (c.OUT / f"state-{role}-lat.bin").write_bytes(state.lat.tobytes())
    (c.OUT / f"state-{role}-lon.bin").write_bytes(state.lon.tobytes())
    result = life_result()
    (c.OUT / f"{role}.finished").touch()
    c.unregister_client(role)
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("phases", "seconds", "slow", "backlog", "position_age", "eta_min")}), flush=True)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--index", type=int, default=0)
    index = p.parse_args().index
    if os.environ.get("LOC_PROFILE"):  # diagnostics only: where a dispatch process spends its CPU
        import cProfile
        import pstats
        prof = cProfile.Profile()
        rc = prof.runcall(lambda: asyncio.run(run(index)))
        with open(c.OUT / f"profile-dispatch-{index}.txt", "w") as f:
            pstats.Stats(prof, stream=f).sort_stats("tottime").print_stats(25)
        return rc
    return asyncio.run(run(index))


if __name__ == "__main__":
    sys.exit(main())
