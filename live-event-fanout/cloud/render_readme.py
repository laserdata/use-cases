"""Fills README.md from README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below, which come from
<figures dir>/numbers.json (written by fanout_figures.py), the server chart's JSON files
(server_figures.py) and analysis/issue_counts.json. Nothing is typed in by hand. The render stops if a
check failed in any live run, or the server lost replication or restarted, since the template's
claims would then not hold.

Usage: python3 cloud/render_readme.py results/<set>/figures
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
# The server version is not in the run files: it is the version the LaserData Cloud console showed for this
# deployment.
SERVER_VERSION = "0.10.4"
NODE_VCPU = 4  # a LaserData Cloud Large node


def n0(x) -> str:
    return f"{x:,.0f}"


def mil(x) -> str:
    return f"{x / 1e6:,.1f}"


def main() -> None:
    figs = Path(sys.argv[1])
    n = json.loads((figs / "numbers.json").read_text())
    issues = json.loads((HERE / "analysis" / "issue_counts.json").read_text())
    l1, cl = n["live"][0], n["claims"]
    env = l1["env"]
    srv = [json.loads(p.read_text()) for p in sorted(figs.glob("blog-fanout-server-rep*.json"))]
    ns = {
        "n0": n0, "mil": mil, "n": n, "c": cl, "l1": l1, "env": env, "srv": srv, "iss": issues,
        "readers": l1["readers"], "updates_m": mil(l1["updates"]), "deliveries_m": mil(l1["deliveries"]),
        "rate": env["rate"], "goal_rate": env["rate"] * env["goal_x"], "final_rate": env["rate"] * env["final_x"],
        "goal_x": env["goal_x"], "final_x": env["final_x"], "goal_s": env["goal_for"], "final_s": env["final_for"],
        "minutes": round(env["duration_s"] * env["scale"] / 60), "parts": env["partitions"], "matches": env["matches"],
        "linger": round(env["linger_ms"]), "wave_readers": l1["readers_reconnected"],
        "runs": len(n["live"]), "W2": {2: ("Two", "twice"), 3: ("Three", "three times")},
        # server numbers while the feed ran; a reading taken while the stream was set up is stated on its own
        "cpu_max": max(s["load_window"]["cpu_max_pct"] for s in srv),
        "setup_urp": [s.get("setup_window", {}).get("under_replicated_max", 0) for s in srv],
        "ramp": n.get("ramp"),
        "spike_rate": env["rate"] * env["goal_x"], "retention_h": round(env["retention_ms"] / 3_600_000),
        "steady_p99": max(cl["phase_worst"][k]["p99"] for k in ("steady", "steady-2")),
        "steady_p50": max(cl["phase_worst"][k]["p50"] for k in ("steady", "steady-2")),
        "ramp_first": int(n["ramp"]["steps"][0].split("-")[1]),
        "ramp_p99_first": n["ramp"]["phases"][n["ramp"]["steps"][0]]["p99"],
        "ramp_top": n["ramp"]["phases"][f"readers-{l1['readers']}"],
        "ramp_p99_top": n["ramp"]["phases"][f"readers-{l1['readers']}"]["p99"],
        "ramp_join": n["ramp"]["phases"].get("join"),
        "ramp_rates": [(int(k.split("-")[1]), n["ramp"]["phases"][k]) for k in n["ramp"]["steps"] if k.startswith("rate-")],
        "ramp_vm": [(int(k.split("-")[1]), n["ramp"]["phases"][k], n["ramp"]["cpu"][k],
                     n["ramp"].get("server_cpu_max_pct_by_rate_step", {}).get(f"{int(k.split('-')[1]):,}/s"))
                    for k in n["ramp"]["client_bound_steps"]],
        "w2": lambda xs: " and ".join(n0(x) for x in xs),
        "earlier": n.get("earlier_uncounted", []),
        "other_readers": l1["readers"] - l1["readers_reconnected"],
    }
    # Issue counts (method in analysis/README.md): every GitHub issue the searches found was read and classified
    # by hand, so "analysed" is all of them and "found" the on-topic ones. Other sources were not read item by
    # item, so they are not counted. The per-problem counts add up to the on-topic total.
    assert sum(x["issues"] for x in issues["problems"]) == issues["github_classified"], "problem counts must add up"
    ns["issue_subtitle"] = (f"LaserData analysed {n0(issues['github_keyword_matches'])} public issues from other "
                            f"open-source streaming projects and found {n0(issues['github_classified'])} where")
    ns["issue_problem"] = (f"LaserData analysed {n0(issues['github_keyword_matches'])} GitHub issues about bursts, reconnects "
                           f"and many readers on one feed in other open-source streaming projects; "
                           f"{n0(issues['github_classified'])} of them describe these problems.")
    ns["server_version"] = SERVER_VERSION
    # Large nodes have 4 vCPU (LaserData Cloud console); per-node CPU readings are % of one core.
    ns["vcpu"] = NODE_VCPU
    ns["node_pct"] = round(ns["cpu_max"] / NODE_VCPU)
    ns["ramp_node_pct"] = round(ns["ramp_vm"][0][3] / NODE_VCPU) if ns["ramp_vm"] and ns["ramp_vm"][0][3] is not None else None

    def ms(v):
        return f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms"

    rp = n["ramp"]
    held = [int(k.split("-")[1]) for k in rp["steps"] if k.startswith("rate-") and k not in rp["client_bound_steps"]]
    ns["ramp_held_max"] = max(held)
    assert ns["spike_rate"] == ns["ramp_held_max"], "the template says the spikes ran at the highest ramp step that held"
    assert all(rp["phases"][k]["p99"] <= 100 for k in rp["steps"] if k not in rp["client_bound_steps"]), \
        "the limit sentence says p99 stayed inside the budget at every step before the VM-bound one"
    runs_w = {1: "first", 2: "second"}
    notes = [f"In the {runs_w.get(i + 1, str(i + 1))} run, the leader reported {u} partitions under-replicated in one reading "
             "while the stream was being created and the readers were connecting, before the feed started; every reading "
             "while the feed ran was 0." for i, u in enumerate(ns["setup_urp"]) if u]
    ns["setup_note"] = (" " + " ".join(notes)) if notes else ""
    assert env["goal_x"] == env["final_x"], "the template describes both spikes at one rate"
    assert not cl["phases_client_bound"], f"client-bound phases {cl['phases_client_bound']}: leave them out of the claims first"
    assert all(n["ramp"]["counts"][k] == 0 for k in ("missing", "unexpected_repeat", "version_out_of_order"))
    assert len(ns["ramp_vm"]) <= 1 and (not ns["ramp_vm"] or n["ramp"]["steps"][-1] in n["ramp"]["client_bound_steps"]), \
        "the template describes one VM-bound step, the ramp's last"
    assert all(not e["pass"] for e in ns["earlier"]) and all(e["counts"]["unexpected_repeat"] == 0 for e in ns["earlier"]), \
        "the template describes the earlier runs as failed on skipped updates only"
    assert cl["all_pass"], "a check failed in a live run; the template's claims would not hold"
    assert cl["missing_total"] == 0 and cl["repeats_after_catch_up_total"] == 0 and cl["version_out_of_order_total"] == 0
    assert len(srv) == len(n["live"]), "one server chart JSON per live run"
    assert all(s["load_window"]["under_replicated_max"] == 0 and s["load_window"]["below_quorum_max"] == 0
               and s["restarts"] == 0 for s in srv), \
        "server lost replication or restarted; leave the claim out"
    tpl = (HERE / "cloud" / "README.template.md").read_text()

    def fill(m):  # {{expr}} or {{expr:format}}, e.g. {{x:.0f}}
        expr, fmt = m.group(1), ""
        spec = re.search(r":([<>^]?,?\.?\d*[fdg%]?)$", expr)
        if spec and spec.group(1):
            expr, fmt = expr[:spec.start()], spec.group(1)
        return format(eval(expr, dict(ns)), fmt)

    out = re.sub(r"\{\{(.+?)\}\}", fill, tpl)
    (HERE / "README.md").write_text(out)
    print(f"README.md written, {len(re.findall(r'{{', out))} placeholders left")


if __name__ == "__main__":
    main()
