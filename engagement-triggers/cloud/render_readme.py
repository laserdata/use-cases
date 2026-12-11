"""Fills README.md from cloud/README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below. They come from the two
blog full runs (full.json, env.json, samples.csv, latency-partition-seconds.csv), the ramp (ramp.json),
the server chart's numbers (figures/blog-triggers-server.json, from cloud/server_figures.py) and
analysis/issue_classified.json (deduplicated, relevance-checked counts; method in analysis/README.md).
The earlier run rep-1-full is read only for the sentence that says why it is not used. Claims use the worse of the two runs, so every number holds in both.
Nothing is typed in by hand. The values are also written to <results set>/figures/numbers.json.

Usage: python3 cloud/render_readme.py results/<cloud set> <run A label> <run B label> <ramp label>
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
# The server version is not in the run files: it is the version the LaserData Cloud console showed for
# this deployment on 2026-12-03.
SERVER_VERSION = "0.10.4"


def code_const(path: str, pattern: str) -> int:
    m = re.search(pattern, (HERE / path).read_text())
    return int(m.group(1))


def n0(x) -> str:
    return f"{x:,.0f}"


def ms(x) -> str:
    return f"{x:.0f} ms" if x >= 10 else f"{x:.1f} ms"


def load(p: Path) -> dict:
    return json.loads(p.read_text())


def others_p99(d: Path, r: dict, span: int = 60) -> float:
    """Worst per-second p99 of the partitions not being restarted, in the minute after each kill."""
    rows = list(csv.DictReader(open(d / "latency-partition-seconds.csv")))
    worst = 0.0
    for k in r["restarts"]:
        ks = int(k["killed_at_s"])
        for x in rows:
            if int(x["partition"]) != k["partition"] and x["catch_up"] == "0" and ks <= int(x["second"]) < ks + span and x["p99_ms"]:
                worst = max(worst, float(x["p99_ms"]))
    return worst


def trigger_usage(d: Path) -> tuple[float, float]:
    rss = cpu = 0.0
    for x in csv.DictReader(open(d / "samples.csv")):
        if x["target"].startswith("trigger-"):
            rss = max(rss, float(x["rss_mib"] or 0))
            cpu = max(cpu, float(x["cpu_pct"] or 0))
    return rss, cpu


def main() -> None:
    root, la, lb, lr = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    figs = root / "figures"
    figs.mkdir(parents=True, exist_ok=True)
    dirs = [root / la, root / lb]
    runs = [load(d / "full.json") for d in dirs]
    envs = [load(d / "env.json") for d in dirs]
    ramp = load(root / lr / "ramp.json")
    server = load(figs / "blog-triggers-server.json")  # run A's chart
    servers = [server] + ([load(figs / "blog-triggers-server-rep3.json")] if (figs / "blog-triggers-server-rep3.json").exists() else [])
    issues = load(HERE / "analysis" / "issue_classified.json")
    rep1 = root / "rep-1-full" / "full.json"
    rep1_back = " s and ".join(str(x["back_in_budget_after_s"]) for x in load(rep1)["restarts"]) if rep1.exists() else "?"
    restarted = [load(t) for d in dirs for t in sorted(d.glob("trigger-*-*.json")) if load(t)["restart"]]
    skips = [t["last_action_source_offset_at_start"] - t["stored_offset_at_start"] for t in restarted]

    def worst(phase, q, hop="end_to_end"):
        return max(r["phases"][phase][hop][q] for r in runs)

    restarts = [x for r in runs for x in r["restarts"]]
    if len(restarted) != len(restarts):
        sys.exit("restart files and kill events disagree: check the run folders")
    usage = [trigger_usage(d) for d in dirs]
    by_rule = {k: sum(r["expected_by_rule"].get(k, 0) for r in runs) for k in ("offer", "push", "segment")}
    c = {
        "all_pass": all(r["pass"] for r in runs),
        "events_total": sum(r["events_sent"] for r in runs),
        "actions_total": sum(r["expected_actions"] for r in runs), "by_rule": by_rule,
        "missing": sum(r["missing_actions"] for r in runs),
        "spurious": sum(r["spurious_actions"] + r["wrong_rule"] for r in runs),
        "duplicates": sum(r["duplicate_actions"] for r in runs),
        "steady_p50": worst("steady", "p50"), "steady_p99": worst("steady", "p99"),
        "burst_p50": worst("burst", "p50"), "burst_p99": worst("burst", "p99"),
        "after_p99": worst("after-burst", "p99"),
        "burst_p999": worst("burst", "p999"),
        "other_p999": max(worst(p, "p999") for p in ("steady", "after-burst")),
        "hop_trigger_p99": worst("burst", "p99", "to_trigger"), "hop_app_p99": worst("burst", "p99", "to_app"),
        "p999_max": max(r["phases"][p]["end_to_end"]["p999"] for r in runs for p in r["phases"] if p != "warmup"),
        "max_max": max(r["phases"][p]["end_to_end"]["max"] for r in runs for p in r["phases"] if p != "warmup"),
        "back_in_budget_max_s": max(x["back_in_budget_after_s"] for x in restarts),
        "rebuild_max_s": max(x["rebuild_seconds"] for x in restarts),
        "replayed_max": max(x["replayed_events"] for x in restarts),
        "users_rebuilt_max": max(x["users_rebuilt"] for x in restarts),
        "restarts": len(restarts),
        "others_p99_max": max(others_p99(d, r) for d, r in zip(dirs, runs)),
        "trigger_rss_max": max(u[0] for u in usage), "trigger_cpu_max": max(u[1] for u in usage),
    }
    if not all(sv["under_replicated_max"] == 0 and sv["below_quorum_max"] == 0 and sv["restarts"] == 0 for sv in servers):
        sys.exit("replication health was not clean in a blog run: rewrite the server section by hand from the json")
    if c["missing"] or c["spurious"] or c["duplicates"] or not c["all_pass"]:
        sys.exit("a run failed a check: the page's claims do not hold")
    # Issue counts (analysis/classify.py, method in analysis/README.md): every deduplicated item read in each
    # source, and the on-topic count from the hand-classified sample scaled to it. The post states the totals
    # only: analysed = sum of deduplicated items, found = sum of the on-topic counts.
    sources = [("github", "GitHub issues"), ("hackernews", "Hacker News comments")]
    if any(not isinstance(issues.get(k), dict) for k, _ in sources):
        sys.exit("issue sources changed: rewrite the issue sentences for the sources counted")
    analysed = {k: issues[k]["unique_hits"] for k, _ in sources}
    issues_total = sum(issues[k]["relevant_estimate"] for k, _ in sources)
    issue_subtitle = (f"LaserData analysed {n0(sum(analysed.values()))} public issues from "
                      f"other open-source streaming projects and found about {n0(issues_total)} where")
    issue_problem = (f"LaserData analysed {n0(analysed['github'])} GitHub issues and {n0(analysed['hackernews'])} Hacker News "
                     f"comments about consumer lag and latency spikes, duplicated or lost records, and state lost or slow to "
                     f"rebuild after a restart in other open-source streaming projects; about {n0(issues_total)} of them "
                     f"describe these problems.")
    if not ramp.get("pass", False):
        sys.exit("the ramp failed a check: section 4's claims do not hold")
    steps = [(int(k.split("-")[1]), v["end_to_end"]) for k, v in ramp["phases"].items()]
    assert max(v["p99"] for _, v in steps) < runs[0]["budget_ms"] / 2, "section 4 says p99 stayed far inside the budget at every step"
    env = envs[0]
    agree = abs(runs[0]["phases"]["burst"]["end_to_end"]["p99"] - runs[1]["phases"]["burst"]["end_to_end"]["p99"])
    ns = {
        "n0": n0, "ms": ms, "c": c, "env": env, "server": server,
        "issues_total": issues_total,
        "issue_subtitle": issue_subtitle, "issue_problem": issue_problem,
        "server_version": SERVER_VERSION, "label_r": lr, "rep1_back": rep1_back,
        "normal_ms": code_const("triggers/report.py", r'TRIG_NORMAL_MS", "(\d+)"'),
        "rebuild_page": n0(code_const("triggers/trigger.py", r"REBUILD_BATCH = (\d+)")),
        "suppressed": sum(t["suppressed"] for t in restarted), "skip_lo": min(skips), "skip_hi": max(skips),
        "server_cpu_max": max(sv["cpu_max_pct"] for sv in servers),
        "label_a": f"`{la}`", "label_b": f"`{lb}`", "agree_ms": max(1, round(agree + 0.5)),
        "rate": env["rate"], "burst_x": env["burst_x"], "burst_rate": env["rate"] * env["burst_x"],
        "burst_s": env["burst_for"], "burst_min": round(env["burst_at"] / 60),
        "minutes": round(runs[0]["duration_s"] / 60), "parts": env["partitions"], "users": env["users"],
        "window_min": round(runs[0]["window_s"] / 60), "budget": runs[0]["budget_ms"],
        "linger": env["linger_ms"], "batch": env["max_batch"], "restart_delay": env["restart_delay_s"],
        "kill_minutes": " and ".join(str(round(float(k.split(":")[0]) / 60)) for k in env["kills"].split(",")),
        "ramp_lo": steps[0][0], "ramp_top": steps[-1][0], "ramp_top_p99": steps[-1][1]["p99"],
        "ramp_share": round(100 * env["rate"] / steps[-1][0]),
        "ramp_p99_max": max(v["p99"] for _, v in steps),
        "ramp_x": round(steps[-1][0] / env["rate"]),
        "event_batches": round(min(e["measured"]["event_batches_per_s"] for e in envs)),
        "mean_batch": min(e["measured"]["mean_event_batch"] for e in envs),
        "server_burst_cpu": max(v for sv in servers for k, v in sv.get("cpu_max_pct_in", {}).items() if "burst" in k),
        "server_ok": all(sv["under_replicated_max"] == 0 and sv["below_quorum_max"] == 0 and sv["restarts"] == 0 for sv in servers),
    }
    (figs / "numbers.json").write_text(json.dumps({k: v for k, v in ns.items() if not callable(v)}, indent=2, default=str))
    tpl = (HERE / "cloud" / "README.template.md").read_text()
    out = re.sub(r"\{\{(.+?)\}\}", lambda m: str(eval(m.group(1), {}, ns)), tpl)
    (HERE / "README.md").write_text(out)
    print(f"README.md written from {la} and {lb}; p99.9 at most {c['p999_max']} ms, max {c['max_max']} ms (findings only)")


if __name__ == "__main__":
    main()
