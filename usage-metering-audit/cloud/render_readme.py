"""Fills README.md from README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below, which come from
<figures dir>/numbers.json (written by metering_figures.py), the results folders and
analysis/github_classified_v3.json. Nothing is typed in by hand.

Usage: python3 cloud/render_readme.py results/cloud-metering/figures
"""
from __future__ import annotations

import glob
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WORDS = {1: "once", 2: "twice", 3: "three times", 4: "four times", 5: "five times", 6: "six times"}


def n0(x) -> str:
    return f"{x:,.0f}"


def gib(mib) -> str:
    return f"{mib / 1024:.1f} GiB"


def fault_counts(run: Path) -> dict[str, int]:
    """What actually happened in a billing run, from its events.jsonl."""
    out = {"meter_killed": 0, "emitter_killed": 0, "network_cut": 0}
    for line in (run / "events.jsonl").read_text().splitlines():
        if line.strip() and (e := json.loads(line)["event"]) in out:
            out[e] += 1
    return out


def main() -> None:
    figs = Path(sys.argv[1])
    root = figs.parent
    n = json.loads((figs / "numbers.json").read_text())
    gh = json.loads((HERE / "analysis" / "github_classified_v3.json").read_text())
    b1, b2 = n["billing_1"], n["billing_2"]
    v, a, env, con = b1["verify"], b1["audit"], b1["env"], b1["console"]
    emit = [json.loads(Path(f).read_text()) for f in sorted(glob.glob(str(root / "rep-1-billing" / "emitter-*.json")))]
    d2 = {int(k): x["2"] for k, x in n["delay"].items()}
    delay_env = json.loads((root / "rep-2-delay" / "env.json").read_text())
    delay_secs = json.loads((root / "rep-2-delay" / "rate-1000" / "emitter.jsonl").read_text().splitlines()[0])["planned_seconds"]
    faults = n["faults"]
    kills = sum(1 for f in faults if f["kind"] == "meter_killed")
    cuts = [f for f in faults if f["kind"] == "network_cut"]
    meter_down = max(f["to_s"] - f["from_s"] for f in faults if f["kind"] == "meter_killed")
    steps = n["ramp"]["steps"]
    rates = sorted(d2)
    ns = {
        "n0": n0, "gib": gib, "W": WORDS, "v": v, "a": a, "env": env, "con": con, "c": n["claims"], "d2": d2,
        "gh": gh["on_topic"], "gh_dup": gh["duplicates_on_topic"], "gh_replay": gh["replay_on_topic"],
        "gh_matched": gh["title_matches_deduped"], "gh_p": gh["counts"]["P"], "gh_c": gh["counts"]["C"],
        "gh_d": gh["counts"]["D"], "b2v": b2["verify"], "b2a": b2["audit"], "b2first": b2["audit_first_full"],
        "a1full": a["full"],
        "events": v["events_expected"], "events_m": f"{v['events_expected'] / 1e6:.1f}",
        "tenants": env["tenants"], "parts": env["partitions"], "rate": env["rate"],
        "minutes": round(env["run_seconds"] * env["scale"] / 60),
        "resend_pct": f"{env['resend_rate'] * 100:.0f}%", "cut_s": round(env["cut_seconds"]),
        "kills": kills, "cuts": len(cuts), "emitter_kills": env["emitter_kills"],
        "meter_down_s": round(meter_down),
        "resent": v["resent_events_on_purpose"], "rest": v["repeats_dropped"] - v["resent_events_on_purpose"],
        "both_pass": n["claims"]["all_billing_pass"] and n["claims"]["all_delay_pass"] and n["claims"]["all_audits_zero"],
        "send_fail_all": b1["verify"]["send_failures"] + b2["verify"]["send_failures"],
        "rates": rates, "rates_txt": ", ".join(n0(r) for r in rates[:-1]) + f" and {n0(rates[-1])}",
        "delay_min": round(delay_secs / 60), "flush_ms": 100,
        "ramp_lo": steps[0]["target"], "ramp_hi": steps[-1]["target"],
        "ramp_err": sum(s["errors"] for s in steps),
        "delay_runs": 2 * len(rates),
        "client_mem_max": max(b1["emitter_mem_peak_mib"], b1["meter_mem_peak_mib"]),
        "window_min": a["window"]["minutes"],
        "srv": json.loads((figs / "blog-metering-server-rep1.json").read_text()),
        "srv2": json.loads((figs / "blog-metering-server-rep2.json").read_text()),
        "delay_cpu_peak": max(x["server_cpu_peak_pct"] for x in n["delay_console"].values()),
        "b2_faults": fault_counts(root / "rep-2-billing"),
    }
    assert ns["both_pass"], "a check failed; the template's claims would not hold"
    assert ns["send_fail_all"] == 0 and ns["ramp_err"] == 0
    # Wording in the template that depends on these: run 1 had no re-reads after a restart, run 2 had some;
    # run 1's stored extra copies equal the repeats its meter dropped.
    assert v["repeats_reread_after_restart"] == 0 < b2["verify"]["repeats_reread_after_restart"]
    assert v["repeats_extra_copies_in_log"] == v["repeats_dropped"] == a["full"]["extra_copies_in_log"]
    assert b2["audit_first_full"]["mismatches_vs_billed"] > 0 and b2["audit"]["full"]["mismatches_vs_billed"] == 0
    assert all(x["under_replicated_max"] == 0 and x["below_quorum_max"] == 0 and x["restarts"] == 0 for x in (ns["srv"], ns["srv2"]))
    # The headline says both billing runs went through the same faults and matched the bill.
    assert ns["b2_faults"] == {"meter_killed": kills, "emitter_killed": env["emitter_kills"], "network_cut": len(cuts)}
    assert b2["verify"]["pass"] and b2["verify"]["tenant_minute_mismatches"] == 0
    assert b2["verify"]["events_recorded"] == v["events_recorded"]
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
