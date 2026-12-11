"""Renders README.md from README.template.md and the results files. No number in the README is typed by hand.

Inputs:
  results/cloud-3node/figures-rep-1/numbers.json, figures-rep-2/numbers.json   (cloud/stopped_figures.py)
  results/cloud-3node/rep-*-stopped/env.json                                     (versions)
  analysis/issue_counts_classified.json                                         (analysis/classify_issues.py)

Setup facts that are not measured (deployment size, drive size, server version shown by the console) are the
constants below, each with where it comes from.

Usage: python3 cloud/render_readme.py
"""
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVE_GB = 100            # LaserData Cloud Large node: 100 GB network drive per node (deployment page)
SERVER_VERSION = "0.10.4"  # Apache Iggy server version the LaserData Cloud console reported for the deployment
GiB = 1024.0


def fmt_int(v):
    return f"{int(v):,}"


def rng(a, b, nd=1, unit=""):
    a, b = round(a, nd), round(b, nd)
    lo, hi = min(a, b), max(a, b)
    s = (lambda x: f"{x:.{nd}f}") if nd else (lambda x: f"{int(x)}")
    return f"{s(lo)}{unit}" if lo == hi else f"{s(lo)} to {s(hi)}{unit}"


def main():
    n1 = json.loads((ROOT / "results/cloud-3node/figures-rep-1/numbers.json").read_text())
    n2 = json.loads((ROOT / "results/cloud-3node/figures-rep-2/numbers.json").read_text())
    env = [json.loads((ROOT / f"results/cloud-3node/rep-{r}-stopped/env.json").read_text()) for r in (1, 2)]
    iss = json.loads((ROOT / "analysis/issue_counts_classified.json").read_text())
    s1, s2, ret = n1["stopped"], n2["stopped"], n1["retention"]
    both = (s1, s2)
    assert all(s["missing"] == 0 and s["duplicates"] == 0 and s["all_resumed_exactly"] for s in both), "a run failed its checks"
    assert all(s["received_unique"] == s["records"] for s in both)
    assert not any(s["log_start_passed_stored_offset"] for s in both)
    assert all(s["server"]["under_replicated_max"] == 0 and s["server"]["below_quorum_max"] == 0 for s in both)
    assert env[0]["laser_sdk"] == env[1]["laser_sdk"]
    lim_gib = s1["disk_limit_with_active_mib"] / GiB
    growth = [s["disk_growth_gib_per_hour"] for s in both]
    # Hours of stop a drive absorbs at this write rate: free space after the starting level and the topic's
    # own limit, over the faster measured growth. Rounded down.
    drive_gib = DRIVE_GB * 1e9 / 2**30
    base_gib = max(s["disk_base_abs_mib"] for s in both) / GiB
    hours_fill = math.floor((drive_gib - base_gib - lim_gib) / max(growth))
    v = {
        "issues_total": fmt_int(iss["deduplicated"]),
        "issues_relevant": fmt_int(iss["estimated_relevant"]),
        "issues_sampled": fmt_int(iss["sampled"]),
        "partitions": s1["partitions"],
        "expiry_min": f"{s1['expiry_min']:g}",
        "max_topic_gib": f"{s1['max_topic_gib']:g}",
        "rate": fmt_int(s1["rate"]),
        "before_min": f"{s1['before_min']:g}",
        "stop_hours": f"{s1['stopped_min'] / 60:g}",
        "records": fmt_int(s1["records"]),
        "records_m": f"{s1['records'] / 1e6:.1f}",
        "during_stop_m": f"{min(s['records_during_stop'] for s in both) / 1e6:.1f}",
        "before_stop_m": f"{s1['received_before_stop'] / 1e6:.1f}",
        "r1_stored_0": fmt_int(s1["resume_position"]["0"]["stored"]),
        "r1_stored_1": fmt_int(s1["resume_position"]["1"]["stored"]),
        "r1_first_0": fmt_int(s1["resume_position"]["0"]["first_after_resume"]),
        "r1_first_1": fmt_int(s1["resume_position"]["1"]["first_after_resume"]),
        "r2_stored_0": fmt_int(s2["resume_position"]["0"]["stored"]),
        "r2_stored_1": fmt_int(s2["resume_position"]["1"]["stored"]),
        "r2_first_0": fmt_int(s2["resume_position"]["0"]["first_after_resume"]),
        "r2_first_1": fmt_int(s2["resume_position"]["1"]["first_after_resume"]),
        "catch_up_min": rng(*(s["catch_up_seconds"] / 60 for s in both), nd=0),
        "consumer_peak": f"{max(s['consumer_peak_run_mib'] for s in both):.1f}",
        "disk_resume": rng(*(s["disk_at_resume_mib"] / GiB for s in both)),
        "disk_ratio": rng(*(s["disk_ratio_at_resume"] for s in both), nd=2),
        "growth": rng(*growth),
        "back_min": f"{max(s['minutes_back_within_limit'] for s in both):.1f}",
        "cpu_max": f"{max(s['server']['cpu_max_pct'] for s in both):.1f}",
        "restarts": sum(s["server"]["restarts"] for s in both),
        "ret_minutes": f"{ret['minutes']:.0f}",
        "ret_peak": f"{ret['disk']['all']['max_mib'] / GiB:.1f}",
        "ret_low": f"{ret['disk']['last_30_min']['min_mib'] / GiB:.1f}",
        "ret_log_start": fmt_int(ret["log_start_end"]),
        "drive_gb": DRIVE_GB,
        "hours_fill": hours_fill,
        "server_version": SERVER_VERSION,
        "laser_sdk": env[0]["laser_sdk"],
        "python": env[0]["python"],
        "client_machine": env[0]["client_machine"],
    }
    assert v["restarts"] == 0
    tpl = (ROOT / "README.template.md").read_text()
    missing = set(re.findall(r"\{\{(\w+)\}\}", tpl)) - set(v)
    assert not missing, missing
    out = re.sub(r"\{\{(\w+)\}\}", lambda m: str(v[m.group(1)]), tpl)
    (ROOT / "README.md").write_text(out)
    print(json.dumps(v, indent=1))


if __name__ == "__main__":
    main()
