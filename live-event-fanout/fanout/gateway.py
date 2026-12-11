"""A gateway process: K fan-out readers, each standing for one gateway server that pushes the feed to
its screens. Every reader reads EVERY update: each has its own Laser connection and its own consumer
name (gw-<reader id>) and reads every partition directly, so the cluster keeps each reader's position
separately and a reader that reconnects never waits for a group to hand it partitions.

  python gateway.py --index G --readers K [--start first|now]

Per reader and per partition, updates must arrive with consecutive pseq (nothing missing, nothing
repeated, nothing out of order), and each match's versions must arrive in order. A reader that comes
back after a crash resumes after its group's stored offset; the updates it reads again (pseq below
what it had already handled, before it is back to new updates) are dropped and counted as re-read,
the way a gateway drops an update whose version it has already pushed. A repeat after that point,
a gap, or a version out of order fails the run.

The reader's state (next pseq per partition, last version per match, counters) is saved to
state/r-<id>.json every second, so a killed process resumes its checks where it stopped.
Latency (update created -> read by this reader, same VM clock) goes into 1%-wide histograms per
creation second, appended every second to lat-g<G>.jsonl; updates created before a reader came back
are kept apart as "catchup".
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import os
import sys
import time

import laser_sdk as ls

import feed as f
from feed import c
from hist import Hist

TEST = "fanout"
COMMIT_MS = float(os.environ.get("FANOUT_COMMIT_MS", "2000"))
MAX_WAIT_MS = float(os.environ.get("FANOUT_MAX_WAIT_MS", "1000"))
ABORT_P99_MS = float(os.environ.get("FANOUT_ABORT_P99_MS") or "0")  # ramp guard; 0 = none
ABORT_SECONDS = int(os.environ.get("FANOUT_ABORT_SECONDS") or "5")  # consecutive seconds over the limit
DRAIN_TIMEOUT_S = 60
# "direct": each partition read on its own under the reader's consumer name; "group": one consumer group per reader
READ_MODE = os.environ.get("FANOUT_READ_MODE") or "direct"


class Reader:
    def __init__(self, rid: int, start: str):
        self.rid, self.start = rid, start
        self.path = c.OUT / "state" / f"r-{rid}.json"
        s = json.loads(self.path.read_text()) if self.path.exists() else None
        self.resumed = s is not None
        self.expected: list = s["expected"] if s else [None] * f.PARTITIONS
        self.first: list = s["first"] if s else [None] * f.PARTITIONS
        self.versions: list = s["versions"] if s else [0] * f.MATCHES
        self.n: dict = s["n"] if s else {"delivered": 0, "reread": 0, "unexpected_repeat": 0, "missing": 0,
                                        "version_out_of_order": 0, "errors": 0, "rebuilds": 0}
        self.incarnations = (s["incarnations"] if s else 0) + 1
        self.back_live_s: list = s["back_live_s"] if s else []
        self.resume_ns = time.time_ns() if self.resumed else 0
        # a reader that joins a running feed counts updates created before it joined as catch-up
        self.catchup_before = self.resume_ns or (time.time_ns() if start == "now" else 0)
        self.caught_up = [not self.resumed] * f.PARTITIONS
        self.back_live = not self.resumed
        self.done = False

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"expected": self.expected, "first": self.first, "versions": self.versions,
                                   "n": self.n, "incarnations": self.incarnations, "back_live_s": self.back_live_s}))
        tmp.replace(self.path)

    def finished(self, final: list | None) -> bool:
        return final is not None and all(e is not None and e >= t for e, t in zip(self.expected, final) if t)


class Proc:
    def __init__(self, g: int):
        self.g = g
        self.hists: dict[tuple[int, str], Hist] = {}  # (creation second, live|catchup) -> this second's adds
        self.per_rs = 0
        self.over = 0
        self._t_zero = 0.0

    @property
    def t_zero(self) -> float:
        if not self._t_zero:  # run.sh writes time zero once every reader is connected
            self._t_zero = f.start_ns() / 1e9
        return self._t_zero or time.time()

    def add(self, created_ns: int, now_ns: int, kind: str) -> None:
        cs = int(created_ns / 1e9 - self.t_zero)
        h = self.hists.get((cs, kind))
        if h is None:
            h = self.hists[(cs, kind)] = Hist()
        h.add((now_ns - created_ns) / 1e6)
        self.per_rs += 1

    def flush(self, out) -> None:
        rs = int(time.time() - self.t_zero)
        live = Hist()
        for (cs, kind), h in self.hists.items():
            out.write(json.dumps({"g": self.g, "rs": rs, "cs": cs, "k": kind, "c": h.counts, "mx": round(h.max, 3)}) + "\n")
            if kind == "live":
                live.merge(h)
        out.write(json.dumps({"g": self.g, "rs": rs, "delivered": self.per_rs}) + "\n")
        out.flush()
        self.hists, self.per_rs = {}, 0
        if ABORT_P99_MS and live.n > 20:
            self.over = self.over + 1 if (live.pct(0.99) or 0) > ABORT_P99_MS else 0
            if self.over >= ABORT_SECONDS:
                f.abort(f"gateway {self.g}: p99 over {ABORT_P99_MS:g} ms for {ABORT_SECONDS} s in a row")


async def read(r: Reader, proc: Proc, stop, final) -> None:
    laser = await c.connect()
    topic = laser.stream(f.STREAM).topic(f.TOPIC)
    try:
        if READ_MODE == "group":
            await read_loop(r, proc, stop, final, lambda **kw: topic.consumer_group(f"gw-{r.rid}").consumer(**kw), "all")
        else:  # one direct reader per partition, all under the reader's own consumer name
            await asyncio.gather(*(read_loop(r, proc, stop, final,
                                             lambda p=p, **kw: topic.consumer(f"gw-{r.rid}", partition=p, **kw), p)
                                   for p in range(f.PARTITIONS)))
    finally:
        await laser.close()
        r.save()


async def read_loop(r: Reader, proc: Proc, stop, final, make, label) -> None:
    async def build():
        # "next" starts after the offset stored for this reader's name, or at the first update if none is stored
        kw = ({"polling": "timestamp", "timestamp_micros": time.time_ns() // 1000} if r.start == "now" and not r.resumed
              else {"polling": "next"})
        # positions are stored only for updates the reader has handled (commit after handle)
        con = make(auto_commit="disabled", max_wait_ms=MAX_WAIT_MS,
                   min_count=1, batch_length=1000, **kw)
        await con.init()
        return con

    con = await build()
    if r.start == "now" and not r.resumed:  # joined a running feed: live latency counts from here
        r.catchup_before = max(r.catchup_before, time.time_ns())
    (c.OUT / "ready" / f"r-{r.rid}-{label}").touch()
    c.event(TEST, "reader_start", reader=r.rid, part=label, resumed=r.resumed, incarnation=r.incarnations)
    last_rx, stop_seen = time.monotonic(), None
    handled: dict = {}  # partition -> last handled message, stored on the cluster every COMMIT_MS
    last_commit = time.monotonic()

    async def commit_handled():
        # the checker's state is saved first, so the cluster never holds a position past what it recorded
        if handled:
            r.save()
        for msg in list(handled.values()):
            try:
                await con.commit(msg)
            except Exception as e:
                r.n["errors"] += 1
                if r.n["errors"] <= 5:
                    c.event(TEST, "commit_error", reader=r.rid, error=f"{type(e).__name__}: {str(e)[:160]}")
        handled.clear()

    try:
        while True:
            try:
                m = await con.next_within(1000)
            except ls.TimeoutError:
                m = None
            except Exception as e:
                r.n["errors"] += 1
                if r.n["errors"] <= 5:
                    c.event(TEST, "read_error", reader=r.rid, error=f"{type(e).__name__}: {str(e)[:160]}")
                await asyncio.sleep(0.2)
                m = None
            if handled and time.monotonic() - last_commit >= COMMIT_MS / 1000:
                last_commit = time.monotonic()
                await commit_handled()
            if m is None:
                if stop():
                    stop_seen = stop_seen or time.monotonic()
                    if r.finished(final()) or time.monotonic() - stop_seen > DRAIN_TIMEOUT_S:
                        break
                if time.monotonic() - last_rx > 20 and not stop():  # silent for 20 s (this also fires before the feed starts)
                    r.n["rebuilds"] += 1
                    c.event(TEST, "reader_rebuilt", reader=r.rid, part=label)
                    try:
                        await con.shutdown()
                    except Exception:
                        pass
                    con = await build()
                    last_rx = time.monotonic()
                continue
            now = time.time_ns()
            last_rx = time.monotonic()
            match, version, p, pseq, created, _kind = f.decode(m.payload)
            exp = r.expected[p]
            if exp is None:
                r.first[p] = r.expected[p] = exp = pseq
            handled[p] = m
            if pseq < exp:  # already handled: re-read after a resume, or a repeat
                if r.caught_up[p]:
                    r.n["unexpected_repeat"] += 1
                else:
                    r.n["reread"] += 1
                continue
            if pseq > exp:
                r.n["missing"] += pseq - exp
                c.event(TEST, "gap", reader=r.rid, partition=p, expected=exp, got=pseq)
            r.expected[p] = pseq + 1
            r.caught_up[p] = True
            last_v = r.versions[match]
            if last_v and version != last_v + 1:
                r.n["version_out_of_order"] += 1
            r.versions[match] = version
            r.n["delivered"] += 1
            if created < r.catchup_before:
                proc.add(created, now, "catchup")
            else:
                if not r.back_live:
                    r.back_live = True
                    r.back_live_s.append(round((now - r.resume_ns) / 1e9, 3))
                proc.add(created, now, "live")
            if stop() and r.finished(final()):
                break
    finally:
        try:
            await commit_handled()
            await con.shutdown()
        except Exception:
            pass


async def run(g: int, k: int, start: str) -> int:
    role = f"gateway-{g}"
    c.register_client(role)
    (c.OUT / "state").mkdir(parents=True, exist_ok=True)
    (c.OUT / "ready").mkdir(parents=True, exist_ok=True)
    readers = [Reader(g * k + i, start) for i in range(k)]
    proc = Proc(g)
    stop = lambda: (c.OUT / "stop_readers").exists() or (c.OUT / "producer.json").exists()
    cache: dict = {}

    def final():
        if "v" not in cache and (c.OUT / "producer.json").exists():
            cache["v"] = json.loads((c.OUT / "producer.json").read_text())["per_partition"]
        return cache.get("v")

    gc.freeze()
    out = open(c.OUT / f"lat-g{g}.jsonl", "a")
    tasks = [asyncio.create_task(read(r, proc, stop, final)) for r in readers]

    async def ticker():
        while not all(t.done() for t in tasks):
            await asyncio.sleep(1)
            proc.flush(out)
            for r in readers:
                r.save()

    tick = asyncio.create_task(ticker())
    res = await asyncio.gather(*tasks, return_exceptions=True)
    await tick
    proc.flush(out)
    out.close()
    errs = [f"{type(x).__name__}: {x}" for x in res if isinstance(x, BaseException)]
    for e in errs:
        c.event(TEST, "reader_crashed", gateway=g, error=e[:200])
    c.write_result(role, {"gateway": g, "readers": [r.rid for r in readers], "task_errors": errs})
    c.unregister_client(role)
    return 1 if errs else 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--readers", type=int, default=4)
    p.add_argument("--start", choices=["first", "now"], default="first")
    a = p.parse_args()
    return asyncio.run(run(a.index, a.readers, a.start))


if __name__ == "__main__":
    sys.exit(main())
