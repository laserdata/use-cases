"""Fills README.md from cloud/README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against <figures dir>/numbers.json (written by
cloud/dispatch_numbers.py) plus a few formatting helpers. Nothing is typed in by hand. Fails if a
check failed in either run or if the server showed under-replication, loss of quorum or a restart,
because the template's claims would then not hold.

Usage: python3 cloud/render_readme.py results/cloud-dispatch/figures
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def n0(x) -> str:
    return f"{x:,.0f}"


def ms(x) -> str:
    return f"{x:.0f} ms" if x >= 10 else f"{x:.1f} ms"


def main() -> None:
    figs = Path(sys.argv[1])
    n = json.loads((figs / "numbers.json").read_text())
    for s in n["server"]:
        assert s["under_replicated_max"] == 0 and s["below_quorum_max"] == 0 and s["restarts"] == 0, s
    assert n["missing"] == 0 and n["duplicates"] == 0 and n["wrong_position"] == 0
    assert n["restart"]["drivers_restored_min"] >= n["restart"]["drivers_online_min"]
    ns = {"n": n, "n0": n0, "ms": ms, "env": n["env"], "r": n["restart"], "rp": n["replay"],
          "p50": n["phase_p50_max"], "p99": n["phase_p99_max"], "srv": n["server"], "dep": n["deployment"],
          "rmp": n["ramp"], "dsk": n["disk"],
          "pings_m": f"{n['pings_total'] / 1e6:.1f}", "rush_x": n["drivers_rush"] / n["drivers_base"]}
    # Issue counts (analysis/): every de-duplicated item that was read and classified per source ("analysed"),
    # and the on-topic estimate per source; the subtitle and the problem section use the same two totals.
    names = {"github": "GitHub issues", "stackoverflow": "Stack Overflow questions", "hackernews": "Hacker News comments"}
    src = [(k, n["issue_sources"][k]) for k in names if k in n["issue_sources"]]
    join = lambda xs: xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
    analysed = sum(v["unique"] for _, v in src)
    on_topic = sum(v["relevant"] for _, v in src)
    ns["issues_sub"] = (f"{analysed:,} public issues from other open-source streaming projects "
                        f"and found about {on_topic:,}")
    ns["issues_body"] = join([f"{v['unique']:,} {names[k]}" for k, v in src])
    ns["issues_on_topic"] = f"{on_topic:,}"
    rmp = n["ramp"]
    over = rmp["over"]
    assert over and all(x["dispatch_cpu_mean_pct"] >= 100 for x in over), "the limit sentence says dispatch was at a full core"
    assert rmp["missing"] == 0 and rmp["duplicates"] == 0
    over_d = " and ".join(f"{x['drivers']:,}" for x in over)
    ns["ramp_line"] = (
        f"**p99 stayed inside the {n0(n['env']['budget_ms'])} ms budget up to {rmp['held_max_drivers']:,} drivers online "
        f"({rmp['held_max_pings_per_s']:,} pings/s), while server CPU stayed at or under {rmp['server_cpu_max_pct']:.0f}% of "
        f"one core per node through the whole ramp.** At {over_d} drivers the {n['env']['dispatchers']} Python dispatch "
        f"processes on the application VM were each at a full core and p99 went over the budget, so the ceiling in this setup "
        f"was the application's processes, not the cluster. No ping went missing or was repeated at any step.")
    b = n["env"]["budget_ms"]
    ns.update({
        "alt_glance": (f"Five panels, one per test: p99 ping-to-dispatch latency by phase against the {b:g} ms budget; seconds "
                       f"from the dispatch kill to applying new pings again; the rush hour read back in seconds; p99 at each "
                       f"ramp step against the budget; server CPU per node as a share of one core"),
        "cap_glance": (f"Read each panel against its target: latency bars under the dashed line are within the {b:g} ms budget "
                       f"(the higher of the two runs); red ramp bars are steps over it; server CPU is drawn on a scale of one "
                       f"full core."),
        "alt_phases": (f"Median, p99 and p99.9 from ping to dispatch in each phase of both runs, as labelled bars, all under "
                       f"the {b:g} ms budget; rush hour shaded"),
        "cap_phases": (f"One panel per run; each phase has three bars, median, p99 and p99.9, in milliseconds. The dashed line "
                       f"is the {b:g} ms budget; the shaded row is rush hour."),
        "alt_replay": (f"For each run, the {n['replay']['window_min']}-minute rush hour as it happened against the seconds it "
                       f"took to read back by timestamp, with 0 missing and 0 repeated, and live p99 to dispatch before rush "
                       f"hour and during the replay against the {b:g} ms budget"),
        "cap_replay": (f"Left: the grey bar is the rush hour as it happened, the blue bar the time to read it back. Right: live "
                       f"pings' p99 to dispatch before rush hour and while the replay ran, against the dashed {b:g} ms budget."),
    })
    tpl = (HERE / "cloud" / "README.template.md").read_text()

    def fill(m):  # {{expr}} or {{expr:format}}
        expr, fmt = m.group(1), ""
        spec = re.search(r":([<>^]?,?\.?\d*[fdg%]?)$", expr)
        if spec and spec.group(1):
            expr, fmt = expr[:spec.start()], spec.group(1)
        return format(eval(expr, dict(ns)), fmt)

    out = re.sub(r"\{\{(.+?)\}\}", fill, tpl)
    for word in ("default", "exactly-once", "exactly once"):
        assert word not in out.lower(), f"banned word in README: {word}"
    (HERE / "README.md").write_text(out)
    print(f"README.md written, {len(re.findall(r'{{', out))} placeholders left")


if __name__ == "__main__":
    main()
