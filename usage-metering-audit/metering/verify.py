"""Checks the bill against the ground truth and measures how fast usage reached the meter.

  python verify.py

Pass/fail (the run fails on any of them):
  * every event id 0..N-1 is in the meter's store once (none missing, none out of range)
  * units per (tenant, minute) in the meter's totals equal the ground truth exactly, for every
    tenant and minute, and so do the totals per tenant
  * the totals table equals a recount of the stored events (the meter never added a repeat)

Reported: repeats the meter dropped, split into re-reads after a meter restart (same log
position) and extra copies in the log (a retried or re-sent batch stored twice); delay from
send to delivered to the meter and to recorded in the totals, as p50 / p99 / max, overall and
outside the fault windows (from 2 s before a fault until the meter has caught up again).
Writes verify.json and totals.csv (the billed units per tenant and minute).
"""
from __future__ import annotations

import csv
import json
import sqlite3
import sys

import usage as u
from usage import c


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * p))], 1)


def fault_windows() -> list[tuple[int, int]]:
    """(start_us, end_us) around each fault, to separate steady running from recovery."""
    out, pending = [], None
    path = c.OUT / "events.jsonl"
    for line in (path.read_text().splitlines() if path.exists() else []):
        e = json.loads(line)
        t = int(e["t"] * 1e6)
        if e["event"] in ("meter_killed", "emitter_killed", "network_cut"):
            pending = t - 2_000_000
        elif pending is not None and e["event"] in ("meter_start", "emitter_start", "network_restored"):
            out.append((pending, t + 30_000_000))  # 30 s for the meter to catch up afterwards
            pending = None
    if pending is not None:
        out.append((pending, pending + 120_000_000))
    return out


def main() -> int:
    total = int((c.OUT / "emit_total").read_text())
    db = sqlite3.connect(c.OUT / "meter.db")
    n_events, lo, hi = db.execute("SELECT COUNT(*), MIN(seq), MAX(seq) FROM events").fetchone()
    out_of_range = db.execute("SELECT COUNT(*) FROM events WHERE seq < 0 OR seq >= ?", (total,)).fetchone()[0]
    missing = total - (n_events - out_of_range)

    truth = u.ground_truth(c.OUT, total)
    not_in_outbox = truth.pop((-1, -1), 0)
    billed = {(t, m): units for t, m, units in db.execute("SELECT tenant, minute, units FROM totals")}
    recount = {(t, m): units for t, m, units in db.execute(
        "SELECT tenant, minute, SUM(units) FROM events GROUP BY tenant, minute")}
    minute_mismatch = [{"tenant": k[0], "minute": k[1], "billed": billed.get(k, 0), "truth": truth.get(k, 0)}
                       for k in set(truth) | set(billed) if billed.get(k, 0) != truth.get(k, 0)]
    per_tenant_truth, per_tenant_billed = {}, {}
    for (t, _m), v in truth.items():
        per_tenant_truth[t] = per_tenant_truth.get(t, 0) + v
    for (t, _m), v in billed.items():
        per_tenant_billed[t] = per_tenant_billed.get(t, 0) + v
    tenant_mismatch = sorted(t for t in set(per_tenant_truth) | set(per_tenant_billed)
                             if per_tenant_truth.get(t, 0) != per_tenant_billed.get(t, 0))
    recount_mismatch = sum(1 for k in set(recount) | set(billed) if recount.get(k, 0) != billed.get(k, 0))

    rereads, log_copies = db.execute("SELECT SUM(reread), SUM(1 - reread) FROM repeats").fetchone()
    windows = fault_windows()

    def steady(us: int) -> bool:
        return not any(a <= us <= b for a, b in windows)

    delivered, recorded, delivered_steady, recorded_steady = [], [], [], []
    for event_us, recv_us, rec_us in db.execute("SELECT event_us, recv_us, rec_us FROM events"):
        d, r = (recv_us - event_us) / 1000, (rec_us - event_us) / 1000
        delivered.append(d)
        recorded.append(r)
        if steady(event_us):
            delivered_steady.append(d)
            recorded_steady.append(r)

    # Per-second series for the charts: events recorded, repeats dropped, delay p50/p99 by send second.
    per_s: dict[int, list] = {}
    for rec_us, in db.execute("SELECT rec_us FROM events"):
        per_s.setdefault(rec_us // 1_000_000, [0, 0])[0] += 1
    for recv_us, in db.execute("SELECT recv_us FROM repeats"):
        per_s.setdefault(recv_us // 1_000_000, [0, 0])[1] += 1
    lat: dict[int, list] = {}
    for event_us, recv_us, rec_us in db.execute("SELECT event_us, recv_us, rec_us FROM events"):
        lat.setdefault(event_us // 10_000_000, []).append(((recv_us - event_us) / 1000, (rec_us - event_us) / 1000))
    with open(c.OUT / "series.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "recorded", "repeats"])
        for t in sorted(per_s):
            w.writerow([t, *per_s[t]])
    with open(c.OUT / "delay-10s.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "events", "delivered_p50_ms", "delivered_p99_ms", "recorded_p50_ms", "recorded_p99_ms"])
        for t in sorted(lat):
            d = [x[0] for x in lat[t]]
            r = [x[1] for x in lat[t]]
            w.writerow([t * 10, len(d), pct(d, .5), pct(d, .99), pct(r, .5), pct(r, .99)])

    with open(c.OUT / "totals.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["tenant", "minute", "units"])
        for (t, m), v in sorted(billed.items()):
            w.writerow([t, m, v])

    emitter = [json.loads(f.read_text()) for f in sorted(c.OUT.glob("emitter-*.json"))]  # every life, killed ones too
    starts = [json.loads(l)["event"] for l in (c.OUT / "events.jsonl").read_text().splitlines()] \
        if (c.OUT / "events.jsonl").exists() else []
    meter = [json.loads(l) for l in (c.OUT / "meter.jsonl").read_text().splitlines()] \
        if (c.OUT / "meter.jsonl").exists() else []
    result = {
        "events_expected": total, "events_recorded": n_events, "missing": missing,
        "out_of_range": out_of_range, "not_in_outbox": not_in_outbox,
        "tenants": len(per_tenant_truth), "tenant_minutes": len(truth),
        "units_truth": sum(truth.values()), "units_billed": sum(billed.values()),
        "tenant_minute_mismatches": len(minute_mismatch), "mismatch_examples": minute_mismatch[:10],
        "tenant_mismatches": len(tenant_mismatch), "totals_vs_recount_mismatches": recount_mismatch,
        "repeats_dropped": (rereads or 0) + (log_copies or 0),
        "repeats_reread_after_restart": rereads or 0, "repeats_extra_copies_in_log": log_copies or 0,
        "resent_events_on_purpose": sum(e.get("resent_events", 0) for e in emitter),
        "retried_batches": sum(e.get("retried_batches", 0) for e in emitter),
        "emitter_lives": starts.count("emitter_start"), "meter_lives": starts.count("meter_start"),
        "send_failures": sum(e.get("send_failures", 0) for e in emitter),
        "meter_rebuilt": sum(m.get("rebuilt", 0) for m in meter),
        "fault_windows": len(windows),
        "delivered_ms": {"p50": pct(delivered, .5), "p99": pct(delivered, .99), "max": pct(delivered, 1)},
        "recorded_ms": {"p50": pct(recorded, .5), "p99": pct(recorded, .99), "max": pct(recorded, 1)},
        "delivered_ms_steady": {"p50": pct(delivered_steady, .5), "p99": pct(delivered_steady, .99),
                                "max": pct(delivered_steady, 1), "events": len(delivered_steady)},
        "recorded_ms_steady": {"p50": pct(recorded_steady, .5), "p99": pct(recorded_steady, .99),
                               "max": pct(recorded_steady, 1)},
    }
    ok = (missing == 0 and out_of_range == 0 and not minute_mismatch and not tenant_mismatch
          and recount_mismatch == 0 and not_in_outbox == 0)
    result["pass"] = ok
    c.write_result("verify", result)
    print(json.dumps(result, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
