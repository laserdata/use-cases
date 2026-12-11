"""Fills README.md from README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below, which come from
<figures dir>/numbers.json (written by edge_figures.py), analysis/issue_counts.json and
analysis/classify_summary.json. Nothing is
typed in by hand.

Usage: python3 cloud/render_readme.py <figures dir>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
# The LaserData Cloud server version is not in the run files: it is the version the LaserData Cloud console
# showed for the deployment during the runs. The edge version comes from env.json.
CLOUD_VERSION = "0.10.4"


def fmt_s(s: float) -> str:
    return f"{s:.0f} seconds" if s < 120 else f"{s / 60:.1f} minutes"


def main() -> None:
    figs = Path(sys.argv[1])
    runs = json.loads((figs / "numbers.json").read_text())
    issues = json.loads((HERE / "analysis" / "issue_counts.json").read_text())
    cls = json.loads((HERE / "analysis" / "classify_summary.json").read_text())  # hand-classified sample
    assert cls["keyword_hits_unique"] == issues["totals"]["github_issues_unique"]
    o10 = [r for r in runs if round(r["outage_s"] / 60) == 10]
    o30 = [r for r in runs if round(r["outage_s"] / 60) == 30]
    prim = o30[0]  # charts come from one run only: the first 30-minute run
    server_rss = lambda rs: max(max(v.get("rss_peak_mib", 0) for v in r["proc"]["server"].values()) for r in rs)
    ns = {
        "runs": runs, "o10": o10, "o30": o30, "prim": prim, "fmt_s": fmt_s,
        "gh": issues["totals"]["github_issues_unique"], "themes": issues["github"], "cls": cls,
        "gh_rel": cls["estimated_relevant"], "gh_share": round(100 * cls["relevant_share"]),
        "total": sum(r["records"] for r in runs), "nruns": len(runs),
        "lost": sum(r["missing"] for r in runs), "dup": sum(r["duplicates"] for r in runs),
        "ooo": sum(r["out_of_order"] for r in runs), "dev_err": sum(r["device_send_errors"] for r in runs),
        "rate": prim["rate"], "env": prim["env"], "cloud_version": CLOUD_VERSION,
        "edge_ver": prim["env"]["edge_server"].split(":")[-1],
        "ack_before": max(r["acks"]["before"]["p50_ms_median"] for r in runs),
        "ack_out": max(r["acks"]["outage"]["p50_ms_median"] for r in runs),
        "ack_out_p99": max(r["acks"]["outage"]["p99_ms_median"] for r in runs),
        "rss_all": server_rss(runs),
        "srv_cpu_out": max(r["proc"]["server"]["outage"]["cpu_median_pct"] for r in runs),
        "srv_cpu_catch": max(r["proc"]["server"]["catch-up"]["cpu_p95_pct"] for r in runs),
        "fwd_mem": max(max(v["mem_peak_mib"] for v in r["proc"]["forwarder"].values()) for r in runs),
        "fwd_cpu_catch": max(r["proc"]["forwarder"]["catch-up"]["cpu_median_pct"] for r in runs),
        "dev_mem": max(max(v["mem_peak_mib"] for v in r["proc"]["devices"].values()) for r in runs),
        "o30_backlog": max(r["peak_backlog_records"] for r in o30), "o10_backlog": max(r["peak_backlog_records"] for r in o10),
        "o30_catch": [r["catch_up_s"] for r in o30], "o10_catch": [r["catch_up_s"] for r in o10],
        "o30_rate_peak": max(r["forward_rate_peak"] for r in o30),
        "disk_per_data": max(r["backlog_disk_per_data"] for r in o30),
        "o30_disk_gib": max(r["disk_at_restore_mib"] - r["disk_at_cut_mib"] for r in o30) / 1024,
        "o30_records": max(r["records"] for r in o30),
        "failed_sends": sum(r["failed_sends"] for r in runs), "already": sum(r["already_in_cloud"] for r in runs),
    }
    tpl = (HERE / "cloud" / "README.template.md").read_text()
    out = re.sub(r"\{\{(.+?)\}\}", lambda m: str(eval(m.group(1), dict(ns))), tpl)
    (HERE / "README.md").write_text(out)
    left = re.findall(r"\{\{", out)
    print(f"README.md written, {len(left)} placeholders left")


if __name__ == "__main__":
    main()
