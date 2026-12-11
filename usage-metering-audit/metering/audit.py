"""Audit: rebuild part of the bill from the raw usage kept on the cluster, and compare.

  python audit.py window --from-minute 20 --to-minute 30    replay by timestamp
  python audit.py full                                      replay the whole topic from the first offset
  python audit.py dispute [--tenant T --minute M]           one tenant-minute, replayed from its offsets

`window` starts every partition at a timestamp (Laser SDK polling="timestamp", the cluster's
append time) a minute before the window and reads until records are a minute past it, then keeps
events whose own time falls in the window. `full` reads, in every partition, the offsets between
the lowest and highest offset this run's meter stored (from offset 0 when there is no meter store),
and also counts how many copies of each event the log holds. run.sh starts each billing run on a
fresh stream, so both scopes give the same records. `dispute` takes one tenant-minute, finds the
first and last offset of its events in the meter's store and reads exactly that range with
polling="offset", the way a billing dispute is answered.

Each audit recounts with the same rule as the meter (an event id counts once) and compares with
the meter's billed totals (totals.csv) and with the ground truth. Any difference fails.
Minutes are relative to the run's first event. Writes audit-<mode>.json.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sqlite3
import sys
import time

import laser_sdk as ls
import usage as u
from usage import c

MARGIN_US = 60_000_000


def billed_totals() -> dict[tuple[int, int], int]:
    with open(c.OUT / "totals.csv") as f:
        return {(int(r["tenant"]), int(r["minute"])): int(r["units"]) for r in csv.DictReader(f)}


def first_minute() -> int:
    for first, _n, _p, us in u.read_ledger(c.OUT / "ledger.bin"):
        return u.minute_of(us)
    raise SystemExit("no ledger")


def run_offsets() -> dict[int, tuple[int, int]]:
    """Per partition, the lowest and highest offset this run's meter stored (events and repeats)."""
    path = c.OUT / "meter.db"
    if not path.exists():
        return {}
    db = sqlite3.connect(path)
    out = {}
    for part, lo, hi in db.execute(
            "SELECT part, MIN(lo), MAX(hi) FROM (SELECT part, MIN(off) lo, MAX(off) hi FROM events GROUP BY part "
            "UNION ALL SELECT part, MIN(off), MAX(off) FROM repeats GROUP BY part) GROUP BY part"):
        out[part] = (lo, hi)
    return out


async def read_partition(topic, part: int, name: str, *, polling: str, start: int | None,
                         stop_ts_us: int | None, stop_offset: int | None, sink) -> int:
    kwargs = {"offset": start} if polling == "offset" else {"timestamp_micros": start} if polling == "timestamp" else {}
    consumer = topic.consumer(name, partition=part, polling=polling, auto_commit="disabled",
                              batch_length=1000, max_wait_ms=200, **kwargs)
    await consumer.init()
    read, idle = 0, 0
    try:
        while True:
            try:
                msg = await consumer.next_within(1000)
            except ls.TimeoutError:
                idle += 1
                if idle >= 3:  # end of the partition
                    break
                continue
            idle = 0
            read += 1
            off = msg.position.offset
            sink(msg, part, off)
            if stop_offset is not None and off >= stop_offset:
                break
            if stop_ts_us is not None and msg.timestamp_micros > stop_ts_us:
                break
    finally:
        await consumer.shutdown()
    return read


async def audit(mode: str, a) -> int:
    t0_min = first_minute()
    billed = billed_totals()
    total = int((c.OUT / "emit_total").read_text())
    truth = u.ground_truth(c.OUT, total)
    truth.pop((-1, -1), None)
    name = f"audit-{mode}-{int(time.time())}"
    seen: set[int] = set()
    copies = 0
    recount: dict[tuple[int, int], int] = {}

    if mode == "window":
        lo_min, hi_min = t0_min + a.from_minute, t0_min + a.to_minute
    elif mode == "dispute":
        db = sqlite3.connect(c.OUT / "meter.db")
        if a.tenant is None:  # the busiest tenant-minute in the middle of the run
            mid = t0_min + (u.minute_of(max(us for *_x, us in u.read_ledger(c.OUT / "ledger.bin"))) - t0_min) // 2
            a.tenant, m = db.execute("SELECT tenant, minute FROM totals WHERE minute=? ORDER BY units DESC LIMIT 1",
                                     (mid,)).fetchone()
            a.minute = m - t0_min
        lo_min = hi_min = t0_min + a.minute
        hi_min += 1
        part = u.partition_of(a.tenant)
        first_off, last_off = db.execute("SELECT MIN(off), MAX(off) FROM events WHERE tenant=? AND minute=?",
                                         (a.tenant, lo_min)).fetchone()
    else:
        lo_min, hi_min = -1, 1 << 40

    def keep(seq, tenant, units, event_us) -> bool:
        m = u.minute_of(event_us)
        if not lo_min <= m < hi_min:
            return False
        return mode != "dispute" or tenant == a.tenant

    def sink(msg, part, off):
        nonlocal copies
        seq, tenant, units, _k, event_us = u.decode(msg.payload)
        if not keep(seq, tenant, units, event_us):
            return
        copies += 1
        if seq in seen:
            return
        seen.add(seq)
        key = (tenant, u.minute_of(event_us))
        recount[key] = recount.get(key, 0) + units

    laser = await c.connect()
    started = time.perf_counter()
    read = 0
    try:
        topic = laser.stream(u.STREAM).topic(u.TOPIC)
        if mode == "window":
            start_us = lo_min * 60_000_000 - MARGIN_US
            stop_us = hi_min * 60_000_000 + MARGIN_US
            read += sum(await asyncio.gather(*[
                read_partition(topic, p, name, polling="timestamp", start=start_us, stop_ts_us=stop_us,
                               stop_offset=None, sink=sink) for p in range(u.PARTITIONS)]))
        elif mode == "dispute":
            read += await read_partition(topic, part, name, polling="offset", start=first_off,
                                         stop_ts_us=None, stop_offset=last_off, sink=sink)
        else:
            # Scoped to this run: each partition from the first to the last offset the run's meter
            # saw (first copies and repeats), so records of earlier or later runs on the same
            # stream are not counted. Without a meter store, the whole partition.
            ranges = run_offsets()
            read += sum(await asyncio.gather(*[
                read_partition(topic, p, name, polling="offset" if p in ranges else "first",
                               start=ranges[p][0] if p in ranges else None, stop_ts_us=None,
                               stop_offset=ranges[p][1] if p in ranges else None, sink=sink)
                for p in range(u.PARTITIONS)]))
    finally:
        await laser.close()
    took = time.perf_counter() - started

    def in_scope(k):
        return lo_min <= k[1] < hi_min and (mode != "dispute" or k[0] == a.tenant)

    keys = {k for k in set(truth) | set(billed) | set(recount) if in_scope(k)}
    vs_billed = sum(1 for k in keys if recount.get(k, 0) != billed.get(k, 0))
    vs_truth = sum(1 for k in keys if recount.get(k, 0) != truth.get(k, 0))
    result = {"mode": mode, "minutes": [lo_min - t0_min, hi_min - t0_min] if mode != "full" else "all",
              "records_read": read, "copies_in_scope": copies, "events_in_scope": len(seen),
              "extra_copies_in_log": copies - len(seen), "tenant_minutes": len(keys),
              "units": sum(recount.values()), "mismatches_vs_billed": vs_billed,
              "mismatches_vs_truth": vs_truth, "seconds": round(took, 2),
              "records_per_s": round(read / took) if took else None,
              "scope": "offsets this run's meter stored, per partition" if mode == "full" and (c.OUT / "meter.db").exists() else None}
    if mode == "dispute":
        result.update({"tenant": a.tenant, "partition": part, "offsets": [first_off, last_off]})
    if mode == "full":
        result["missing_events"] = total - len(seen)
    c.write_result(f"audit-{mode}", result)
    print(json.dumps(result, indent=2))
    return 0 if vs_billed == 0 and vs_truth == 0 and result.get("missing_events", 0) == 0 else 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["window", "full", "dispute"])
    p.add_argument("--from-minute", type=int, default=20)
    p.add_argument("--to-minute", type=int, default=30)
    p.add_argument("--tenant", type=int)
    p.add_argument("--minute", type=int)
    a = p.parse_args()
    return asyncio.run(audit(a.mode, a))


if __name__ == "__main__":
    sys.exit(main())
