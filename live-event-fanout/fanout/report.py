"""Checks every reader and summarises one run: writes <test>.json and latency-seconds.csv.

  python report.py --test live|ramp

Checks (all must hold for "pass"):
  * every update the producer confirmed reached every reader: none missing
  * none repeated once a reader was back on new updates, and no match's versions out of order
  * readers of a live run started at the first update (they joined before it was sent)
Latency percentiles (p50/p90/p99/p99.9/max) per phase, from the merged per-second histograms.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from pathlib import Path

import feed as f
from feed import c
from hist import Hist


def pcts(h: Hist) -> dict:
    r = lambda v: None if v is None else round(v, 2)
    return {"n": h.n, "p50": r(h.pct(0.5)), "p90": r(h.pct(0.9)), "p99": r(h.pct(0.99)),
            "p999": r(h.pct(0.999)), "max": r(h.max)}


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--test", default="live")
    test = a.parse_args().test
    out = c.OUT
    prod = json.loads((out / "producer.json").read_text())
    final = prod["per_partition"]
    states = {int(Path(p).stem[2:]): json.loads(Path(p).read_text()) for p in glob.glob(str(out / "state" / "r-*.json"))}
    events = [json.loads(x) for x in (out / "events.jsonl").read_text().splitlines() if x.strip()]

    tot = {"delivered": 0, "reread": 0, "unexpected_repeat": 0, "missing": 0, "version_out_of_order": 0,
           "errors": 0, "rebuilds": 0}
    not_from_first, unfinished, expected_deliveries = [], [], 0
    back_live = []
    for rid, s in sorted(states.items()):
        for k in tot:
            tot[k] += s["n"].get(k, 0)
        back_live += s.get("back_live_s", [])
        for p, t in enumerate(final):
            first = s["first"][p]
            if first is None:
                if t:
                    unfinished.append(rid)
                    tot["missing"] += t if test == "live" else 0
                continue
            expected_deliveries += t - first
            if s["expected"][p] < t:
                tot["missing"] += t - s["expected"][p]
                unfinished.append(rid)
            if test == "live" and first != 0:
                not_from_first.append(rid)

    ph = f.phases()
    events = [json.loads(x) for x in (out / "events.jsonl").read_text().splitlines() if x.strip()]
    # ramp: the JOIN_S seconds after each wave of readers joins are kept apart ("join"), so a step's
    # numbers describe it once the new readers are reading; the join seconds are reported on their own
    joins = [int(e["t"] - f.start_ns() / 1e9) for e in events if e.get("event") == "readers_step"] if test == "ramp" else []
    join_s = 10
    by_phase: dict[str, Hist] = {}
    catchup, allh = Hist(), Hist()
    per_cs: dict[int, Hist] = {}
    per_rs: dict[int, int] = {}
    for p in glob.glob(str(out / "lat-g*.jsonl")):
        for line in open(p):
            d = json.loads(line)
            if "delivered" in d:
                per_rs[d["rs"]] = per_rs.get(d["rs"], 0) + d["delivered"]
                continue
            h = Hist(d["c"], d["mx"])
            if d["k"] == "catchup":
                catchup.merge(h)
                continue
            if any(j < d["cs"] <= j + join_s for j in joins if j > 0):
                by_phase.setdefault("join", Hist()).merge(h)
                per_cs.setdefault(d["cs"], Hist()).merge(h)
                continue
            allh.merge(h)
            by_phase.setdefault(f.phase_at(ph, d["cs"]), Hist()).merge(h)
            per_cs.setdefault(d["cs"], Hist()).merge(h)

    # client CPU per second (every gateway and the producer, % of one core) from the sampler
    cpu: dict[int, float] = {}
    cores = json.loads((out / "env.json").read_text()).get("client_cores") or 1
    t_zero = f.start_ns() / 1e9
    if (out / "samples.csv").exists():
        for row in csv.DictReader(open(out / "samples.csv")):
            if row.get("cpu_pct") and row["target"].startswith(("gateway", "producer")):
                k = int(float(row["t"]) - t_zero)
                cpu[k] = cpu.get(k, 0.0) + float(row["cpu_pct"])
    with open(out / "latency-seconds.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["second", "phase", "rate", "delivered_per_s", "n", "p50_ms", "p99_ms", "max_ms",
                    "client_cpu_pct_of_vm"])
        steps, _ = f.schedule()
        for s in sorted(set(per_cs) | set(per_rs)):
            h = per_cs.get(s, Hist())
            w.writerow([s, f.phase_at(ph, s), f.rate_at(steps, s), per_rs.get(s, 0), h.n,
                        h.pct(0.5) and round(h.pct(0.5), 2), h.pct(0.99) and round(h.pct(0.99), 2), round(h.max, 2),
                        round(cpu[s] / cores, 1) if s in cpu else ""])

    vm_cpu = [v / cores for v in cpu.values()]
    wave = [e for e in events if e.get("event") in ("wave_kill", "wave_restart")]
    readers = len(states)
    checks = {
        "none_missing": tot["missing"] == 0 and not unfinished,
        "none_repeated_after_catch_up": tot["unexpected_repeat"] == 0,
        "match_versions_in_order": tot["version_out_of_order"] == 0,
        "readers_started_at_first_update": not not_from_first,
        "no_send_errors": not prod["send_errors"],
        "not_aborted": not prod.get("aborted"),
    }
    if test == "ramp":
        checks.pop("readers_started_at_first_update")
        checks.pop("not_aborted")
    res = {
        "test": test, "pass": all(checks.values()), "checks": checks,
        "updates": prod["records"], "readers": readers, "deliveries_expected": expected_deliveries,
        "deliveries": tot["delivered"], "counts": tot, "unfinished_readers": sorted(set(unfinished))[:20],
        "not_from_first": not_from_first[:20],
        "producer": {k: prod[k] for k in ("batches", "batches_per_s", "send_p50_ms", "send_p99_ms", "send_max_ms",
                                          "max_behind_schedule_s", "partitions", "matches", "tick_ms", "seconds")},
        "latency_ms": {"all_live": pcts(allh), "phases": {k: pcts(v) for k, v in by_phase.items()},
                       "catchup": pcts(catchup)},
        "reconnect": {"events": wave, "readers_resumed": len(back_live),
                      "back_on_live_updates_s_max": max(back_live) if back_live else None,
                      "back_on_live_updates_s": sorted(back_live)},
        "client_cpu_pct_of_vm_max": round(max(vm_cpu), 1) if vm_cpu else None,
        "client_cpu_pct_of_vm_by_phase": {k: round(max([cpu[sec] / cores for sec in cpu if f.phase_at(ph, sec) == k] or [0]), 1)
                                          for k in by_phase},
        "abort": (out / "abort").read_text() if (out / "abort").exists() else None,
    }
    c.write_result(test, res)
    print(json.dumps({k: v for k, v in res.items() if k != "reconnect"} | {"reconnect_max_s": res["reconnect"]["back_on_live_updates_s_max"]}, indent=1))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
