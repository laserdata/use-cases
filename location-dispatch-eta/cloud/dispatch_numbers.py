"""Collects every number the blog quotes into <figures dir>/numbers.json, from the results only.

Reads the ramp and the two full runs, the server chart numbers (cloud/server_figures.py output) and
analysis/issue_counts.json. A claim is computed as the value that holds in BOTH runs (the higher
latency, the lower count of drivers restored, and so on), so the README never quotes a number only
one run reached.

Every ramp step is reported (ramp.steps), with the step's dispatch-process CPU on the application VM
(samples.csv) and the server's CPU (console.csv), so the limit is stated with its cause. Disk sizing for
the topic's 6-hour retention is computed from the runs' disk growth per node (server_figures output).

Usage: python3 cloud/dispatch_numbers.py <results set dir> <ramp run> <run 1> <run 2>
   e.g. python3 cloud/dispatch_numbers.py results/cloud-dispatch ramp run-1 run-2
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def load(d: Path, name: str) -> dict:
    return json.loads((d / name).read_text())


def ramp_steps(d: Path, ramp: dict, budget: float) -> list[dict]:
    """Every step of the ramp: latency, and CPU on both sides during the step."""
    start = int((d / "start_ns").read_text()) / 1e9
    sched = ramp["schedule"]
    disp = [(float(r["t"]) - start, float(r["cpu_pct"])) for r in csv.DictReader(open(d / "samples.csv"))
            if r["target"].startswith("dispatch-") and r["cpu_pct"]]
    cons = [(float(r["t"]) - start, float(r["iggy_cpu"])) for r in csv.DictReader(open(d / "console.csv"))]
    out = []
    for i, (a, drivers) in enumerate(sched):
        b = sched[i + 1][0] if i + 1 < len(sched) else ramp["duration_s"]
        ph = ramp["phases"][f"drivers-{drivers}"]
        dc = [v for t, v in disp if a + 10 <= t < b]  # skip the first 10 s of a step
        sc = [v for t, v in cons if a <= t < b]
        out.append({"drivers": drivers, "pings_per_s": round(drivers / ramp["ping_interval_s"]), **ph,
                    "within_budget": ph["p99"] <= budget,
                    "dispatch_cpu_mean_pct": round(statistics.mean(dc), 1),
                    "server_cpu_max_pct": max(sc)})
    return out


def main() -> None:
    root = Path(sys.argv[1])
    ramp_d, r1_d, r2_d = (root / x for x in sys.argv[2:5])
    figs = root / "figures"
    figs.mkdir(parents=True, exist_ok=True)
    ramp, r1, r2 = load(ramp_d, "ramp.json"), load(r1_d, "run.json"), load(r2_d, "run.json")
    env1 = load(r1_d, "env.json")
    runs = [r1, r2]
    assert all(r["pass"] for r in runs), "a run failed a check; nothing in the template would hold"
    phases = [p for p in r1["phases"] if p != "warmup"]
    worst = lambda key, ph: max(r["phases"][ph][key] for r in runs)
    srv = [json.loads((figs / f"blog-dispatch-server-run{i}.json").read_text()) for i in (1, 2)]
    issues = json.loads((HERE / "analysis" / "issue_counts_classified.json").read_text())
    dep = json.loads((root / "deployment.json").read_text())
    budget = env1["budget_ms"]
    steps = ramp_steps(ramp_d, ramp, budget)
    held = [x for x in steps if x["within_budget"]]
    over = [x for x in steps if not x["within_budget"]]
    assert held and all(x["drivers"] < over[0]["drivers"] for x in held) if over else True
    # Disk: the most any node grew in either run, per ping stored, scaled to the topic's retention.
    growth = max(v["disk_growth_gib"] for x in srv for v in x["per_node"].values())
    pings_max = max(r["pings_sent"] for r in runs)
    bytes_per_ping = growth * 2**30 / pings_max
    ret_h = r1["retention_ms"] / 3_600_000
    gib_at = lambda drivers: drivers / r1["ping_interval_s"] * ret_h * 3600 * bytes_per_ping / 2**30
    n = {
        "env": env1,
        "deployment": dep,
        "issues": issues["post"],
        "pings_per_run": [r["pings_sent"] for r in runs],
        "pings_total": sum(r["pings_sent"] for r in runs),
        "drivers_base": r1["schedule"][0][1], "drivers_rush": max(x[1] for x in r1["schedule"]),
        "minutes": round(r1["duration_s"] / 60), "ping_interval_s": r1["ping_interval_s"],
        "phase_p50_max": {ph: worst("p50", ph) for ph in phases},
        "phase_p99_max": {ph: worst("p99", ph) for ph in phases},
        "phase_p999_max": {ph: worst("p999", ph) for ph in phases},
        "phase_max_max": {ph: worst("max", ph) for ph in phases},
        "live_max_ms": max(worst("max", ph) for ph in phases),
        "p99_max_all": max(worst("p99", ph) for ph in phases),
        "missing": sum(r["missing"] for r in runs), "duplicates": sum(r["duplicates"] for r in runs),
        "wrong_position": sum(r["wrong_position"] + r["wrong_last_ping"] for r in runs),
        "drivers_checked_min": min(r["drivers_checked"] for r in runs),
        "restart": {
            "down_s_max": max(r["restart"]["down_seconds_max"] for r in runs),
            "live_s_max": max(r["restart"]["rebuild_seconds_max"] for r in runs),
            "drivers_online_min": min(r["restart"]["drivers_online"] for r in runs),
            "drivers_restored_min": min(r["restart"]["drivers_restored"] for r in runs),
            "rebuild_pings_min": min(r["restart"]["rebuild_pings"] for r in runs),
            "backlog_max_s": max(r["restart"]["backlog"]["max"] for r in runs) / 1000,
            "reread_max": max(r["restart"]["reread_after_restart"] for r in runs),
            "reread_per_run": [r["restart"]["reread_after_restart"] for r in runs],
            "drivers_offline_not_held": [r.get("drivers_offline_before_restart_not_held", 0) for r in runs],
        },
        "replay": {
            "in_window_min": min(r["replay"]["in_window"] for r in runs),
            "seconds_max": max(r["replay"]["seconds"] for r in runs),
            "per_s_min": min(r["replay"]["per_s"] for r in runs),
            "window_min": round((r1["replay"]["to_s"] - r1["replay"]["from_s"]) / 60),
        },
        "batches_per_s_max": max(r["batches_per_s"] for r in runs),
        "ramp": {"phases": ramp["phases"], "aborted": ramp["aborted"], "steps": steps,
                 "held_max_drivers": held[-1]["drivers"], "held_max_pings_per_s": held[-1]["pings_per_s"],
                 "held_p99_max": max(x["p99"] for x in held),
                 "over": over, "server_cpu_max_pct": max(x["server_cpu_max_pct"] for x in steps),
                 "missing": ramp["missing"], "duplicates": ramp["duplicates"]},
        "disk": {"growth_gib_max_per_node": growth, "bytes_per_ping_per_node": round(bytes_per_ping),
                 "retention_h": ret_h, "node_disk_gb": dep["node_disk_gb"],
                 "gib_at_base_full_retention": round(gib_at(r1["schedule"][0][1]), 1),
                 "gib_at_rush_full_retention": round(gib_at(max(x[1] for x in r1["schedule"])), 1)},
        "server": srv,
        "per_run": [{"phases": {k: {q: v[q] for q in ("p50", "p99", "p999", "max")} for k, v in r["phases"].items()},
                     "replay": r["replay"], "down_s": r["restart"]["down_seconds_max"],
                     "live_s": r["restart"]["rebuild_seconds_max"], "drivers_online": r["restart"]["drivers_online"],
                     "drivers_restored": r["restart"]["drivers_restored"], "pings_sent": r["pings_sent"]} for r in runs],
        "issue_sources": {k: {"unique": v["unique_hits"], "relevant": v["estimated_relevant"]}
                          for k, v in issues["sources"].items()},
    }
    (figs / "numbers.json").write_text(json.dumps(n, indent=2))
    print(f"wrote {figs / 'numbers.json'}")


if __name__ == "__main__":
    main()
