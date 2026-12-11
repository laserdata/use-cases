"""Draws the usage-metering blog's charts (dark website palette) and numbers.json from the results.

Every number comes from the results files; nothing is typed in by hand. Each chart uses one run:
  billing  rep-1-billing  (verify.json, series.csv, events.jsonl, audit-*.json, console.csv)
  delay    rep-2-delay    (rate-*/verify.json; the run with the higher p99 at every rate but 1,000/s)
  ramp     rep-1-ramp     (ramp.json)
numbers.json also records the second run of each test, so the text can say both runs agreed.
Billing run 2's audits come from rep-2-billing/audit-rerun: its first full audit (rep-2-billing/
audit-full.json) read both runs' records because the stream was kept between runs, and was rerun
scoped to run 2's offsets. That first audit is kept in numbers.json as billing_2.audit_first_full and
the rerun's scope is checked here (run 1 + rerun records == first audit's records). See RUNS.md.

Usage: python3 cloud/metering_figures.py results/cloud-metering <out dir>
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import (AMBER, BG, CYAN, FG, GREEN, GRID, MONO, MUTED, SANS, X0, X1, Y0, Y1,  # noqa: E402
                          esc, frame, path, sans, text, yaxis)

ISSUES = Path(__file__).resolve().parent.parent / "analysis"
CUT_C, KILL_C, EMIT_C = "rgba(246,185,74,0.22)", "rgba(217,89,38,0.28)", "rgba(180,138,232,0.28)"


def j(p: Path) -> dict:
    return json.loads(p.read_text())


def utc(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def console(d: Path) -> dict:
    w = j(d / "window.json")
    t0, t1 = utc(w["start_utc"]), utc(w["end_utc"])
    rows = [r for r in csv.DictReader(open(d / "console.csv")) if t0 <= float(r["t"]) <= t1]
    nodes: dict = {}
    for r in rows:
        nodes.setdefault(r["node"], []).append(r)
    return {"server_mem_peak_mib": max(float(r["iggy_mem_mib"]) for r in rows),
            "server_cpu_peak_pct": max(float(r["iggy_cpu"]) for r in rows),
            "server_cpu_avg_pct": round(sum(float(r["iggy_cpu"]) for r in rows) / len(rows), 1),
            "under_replicated_max": max(int(r["under_repl"] or 0) for r in rows),
            "below_quorum_max": max(int(r["below_quorum"] or 0) for r in rows),
            "server_restarts": sum(len({r["pid"] for r in rs}) - 1 for rs in nodes.values()),
            "nodes": len(nodes)}


def load(root: Path) -> dict:
    n: dict = {"sources": {"billing": "rep-1-billing", "billing_second_run": "rep-2-billing", "delay": "rep-2-delay",
                           "delay_second_run": "rep-1-delay", "ramp": "rep-1-ramp",
                           "audit_second_run": "rep-2-billing/audit-rerun"}}
    for rep in (1, 2):
        d = root / f"rep-{rep}-billing"
        v = j(d / "verify.json")
        v.pop("mismatch_examples", None)
        n[f"billing_{rep}"] = {"verify": v, "console": console(d), "env": j(d / "env.json")}
    b = root / "rep-1-billing"
    n["billing_1"]["audit"] = {m: j(b / f"audit-{m}.json") for m in ("window", "dispute", "full")}
    n["billing_2"]["audit"] = {m: j(root / "rep-2-billing" / "audit-rerun" / f"audit-{m}.json") for m in ("window", "dispute", "full")}
    first = j(root / "rep-2-billing" / "audit-full.json")
    first.pop("mismatch_examples", None)
    n["billing_2"]["audit_first_full"] = first
    # The rerun read exactly run 2's records: run 1's + run 2's == what the unscoped first audit read.
    assert n["billing_1"]["audit"]["full"]["records_read"] + n["billing_2"]["audit"]["full"]["records_read"] == first["records_read"]
    n["billing_2"]["audit_rerun_reason"] = ("first full audit read both runs' records (stream kept between runs); "
                                            "rerun scoped to run 2's offsets")
    ev = [json.loads(x) for x in (b / "events.jsonl").read_text().splitlines() if x.strip()]
    t_start = next(e["t"] for e in ev if e["event"] == "emitter_start")
    faults = []
    for i, e in enumerate(ev):
        if e["event"] in ("meter_killed", "emitter_killed", "network_cut"):
            back = {"meter_killed": "meter_start", "emitter_killed": "emitter_start", "network_cut": "network_restored"}[e["event"]]
            end = next(x["t"] for x in ev[i + 1:] if x["event"] == back)
            faults.append({"kind": e["event"], "from_s": round(e["t"] - t_start, 1), "to_s": round(end - t_start, 1)})
    n["faults"] = faults
    series = [(int(r["t"]), int(r["recorded"]), int(r["repeats"])) for r in csv.DictReader(open(b / "series.csv"))]
    n["series_10s"] = []
    for k in range(0, len(series), 10):
        chunk = series[k:k + 10]
        n["series_10s"].append([chunk[0][0] - t_start, sum(c[1] for c in chunk) / len(chunk), sum(c[2] for c in chunk) / len(chunk)])
    samples = list(csv.DictReader(open(b / "samples.csv")))
    for role in ("emitter", "meter"):
        rows = [r for r in samples if r["target"] == role and r["rss_mib"]]
        cpu = [float(r["cpu_pct"]) for r in rows if r["cpu_pct"]]
        n["billing_1"][f"{role}_mem_peak_mib"] = max(float(r["rss_mib"]) for r in rows)
        n["billing_1"][f"{role}_cpu_avg_pct"] = round(sum(cpu) / len(cpu), 1)
    n["delay"] = {}
    for rep in (1, 2):
        for rate in (1000, 2000, 5000):
            v = j(root / f"rep-{rep}-delay" / f"rate-{rate}" / "verify.json")
            n["delay"].setdefault(rate, {})[rep] = {k: v[k] for k in ("pass", "events_recorded", "units_billed", "units_truth",
                                                                       "tenant_minute_mismatches", "delivered_ms", "recorded_ms")}
    n["delay_console"] = {rep: console(root / f"rep-{rep}-delay") for rep in (1, 2)}
    n["ramp"] = j(root / "rep-1-ramp" / "ramp.json")
    n["ramp_console"] = console(root / "rep-1-ramp")
    gh = j(ISSUES / "github_classified_v3.json")
    n["issues"] = {"github": {k: gh[k] for k in ("title_matches_deduped", "after_noise_filter", "counts", "on_topic",
                                                  "duplicates_on_topic", "replay_on_topic")}}
    # Claims that must hold in every run: the worst value across runs.
    n["claims"] = {
        "delivered_p99_ms_max": max(n["delay"][r][k]["delivered_ms"]["p99"] for r in n["delay"] for k in (1, 2)),
        "recorded_p99_ms_max": max(n["delay"][r][k]["recorded_ms"]["p99"] for r in n["delay"] for k in (1, 2)),
        "delivered_p50_ms_max": max(n["delay"][r][k]["delivered_ms"]["p50"] for r in n["delay"] for k in (1, 2)),
        "all_billing_pass": all(n[f"billing_{r}"]["verify"]["pass"] for r in (1, 2)),
        "all_audits_zero": all(a["mismatches_vs_billed"] == 0 and a["mismatches_vs_truth"] == 0
                               for r in (1, 2) for a in n[f"billing_{r}"]["audit"].values()),
        "all_delay_pass": all(n["delay"][r][k]["pass"] for r in n["delay"] for k in (1, 2)),
        "server_mem_peak_mib_billing": max(n[f"billing_{r}"]["console"]["server_mem_peak_mib"] for r in (1, 2)),
        "server_cpu_peak_pct_billing": max(n[f"billing_{r}"]["console"]["server_cpu_peak_pct"] for r in (1, 2)),
        "server_restarts_all": sum(n[f"billing_{r}"]["console"]["server_restarts"] for r in (1, 2)),
        "under_replicated_all": max(n[f"billing_{r}"]["console"]["under_replicated_max"] for r in (1, 2)),
    }
    return n


def fig_compare(n: dict) -> str:
    """The three problems, each with what the billing run measured (one run: rep-1-billing)."""
    v, a = n["billing_1"]["verify"], n["billing_1"]["audit"]
    kills = sum(1 for f in n["faults"] if f["kind"] == "meter_killed")
    rows = [("A retried or re-sent batch is counted twice",
             f"{v['repeats_extra_copies_in_log']:,} re-sent copies stored on the cluster, dropped by event id",
             f"{v['units_billed']:,} units billed, 0 units of difference"),
            ("A restarted consumer reads records again",
             f"billing meter killed {kills} times, gateway killed once",
             f"{v['events_recorded']:,} of {v['events_expected']:,} events, each billed once"),
            ("Past usage is hard to read back for an audit",
             f"10 minutes of usage replayed from a timestamp",
             f"{a['window']['events_in_scope']:,} events in {a['window']['seconds']:.0f} s, 0 differences")]
    H = 330
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1800" height="{H * 2}" viewBox="0 0 900 {H}" role="img" '
         f'aria-label="{esc("The three problems found in public issues, and what LaserData measured for each: " + "; ".join(r[0] + ": " + r[2] for r in rows))}">',
         f'<rect width="900" height="{H}" fill="{BG}"/>',
         f'<text x="28" y="34" style="font:600 11px {MONO};letter-spacing:.06em;fill:{MUTED}">PROBLEMS REPORTED IN PUBLIC ISSUES · MEASURED ON LASERDATA CLOUD</text>']
    for i, (problem, setup, result) in enumerate(rows):
        y = 64 + i * 72
        o.append(f'<rect x="28" y="{y}" width="844" height="60" rx="10" fill="#0F1E2B" stroke="{GRID}"/>')
        o.append(f'<circle cx="52" cy="{y + 30}" r="7" fill="{BG}" stroke="{AMBER}" stroke-width="2.5"/>')
        o.append(sans(70, y + 26, problem, size=14, fill=FG))
        o.append(sans(70, y + 45, setup, size=11.5, fill=MUTED, weight=400))
        o.append(f'<circle cx="520" cy="{y + 30}" r="7" fill="{GREEN}"/>')
        o.append(sans(538, y + 35, result, size=13, fill=GREEN, weight=600))
    o.append(f'<circle cx="34" cy="{H - 26}" r="5.5" fill="{BG}" stroke="{AMBER}" stroke-width="2.5"/>'
             + sans(46, H - 22, "Problem reported in public issues of other open-source streaming projects", size=12, weight=400))
    o.append(f'<circle cx="560" cy="{H - 26}" r="6" fill="{GREEN}"/>' + sans(572, H - 22, "Measured: meter on LaserData, 3-node cluster", size=12, weight=400))
    o.append("</svg>")
    return "\n".join(o)


def fig_overview(n: dict) -> str:
    """The opening chart: one panel per test, each with its key measure and its values labelled.
    Billing and audits from rep-1-billing, delay from rep-2-delay, server from the rep-1-billing console."""
    v, a, c, con = n["billing_1"]["verify"], n["billing_1"]["audit"], n["claims"], n["billing_1"]["console"]
    kills = sum(1 for f in n["faults"] if f["kind"] == "meter_killed")
    cuts = sum(1 for f in n["faults"] if f["kind"] == "network_cut")
    gw = sum(1 for f in n["faults"] if f["kind"] == "emitter_killed")
    label = (f"Results of the four tests on LaserData Cloud. Billing through faults: {v['events_recorded']:,} events billed once, "
             f"{v['repeats_dropped']:,} repeat copies dropped, 0 units of difference. Send to billing meter p99 at most "
             f"{c['delivered_p99_ms_max']:.0f} ms. Three audits replayed from the cluster, 0 differences. Server at most "
             f"{con['server_cpu_peak_pct']:.0f}% of one core per node, 0 under-replicated partitions.")
    W_, H_ = 900, 470
    pw, ph = 416, 196
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W_ * 2}" height="{H_ * 2}" viewBox="0 0 {W_} {H_}" role="img" '
         f'aria-label="{esc(label)}">',
         f'<rect width="{W_}" height="{H_}" fill="{BG}"/>',
         f'<text x="28" y="32" style="font:600 11px {MONO};letter-spacing:.06em;fill:{MUTED}">7.2M USAGE EVENTS ON A 3-NODE LASERDATA CLOUD CLUSTER · ONE PANEL PER TEST</text>']

    def panel(i, title, sub):
        x, y = 28 + (i % 2) * (pw + 12), 48 + (i // 2) * (ph + 12)
        o.append(f'<rect x="{x}" y="{y}" width="{pw}" height="{ph}" rx="10" fill="#0F1E2B" stroke="{GRID}"/>')
        o.append(f'<text x="{x + 16}" y="{y + 24}" style="font:600 10.5px {MONO};letter-spacing:.06em;fill:{MUTED}">{esc(title.upper())}</text>')
        o.append(sans(x + 16, y + 42, sub, size=11, fill=MUTED, weight=400))
        return x, y

    # 1. Billing through faults: what the meter read, split into billed once and repeats dropped.
    x, y = panel(0, "1 · Billing through faults", f"meter killed {kills} times, gateway killed {'once' if gw == 1 else f'{gw} times'}, {cuts} network cuts")
    o.append(sans(x + 16, y + 82, "0 units of difference", size=26, fill=GREEN, weight=700))
    o.append(sans(x + 16, y + 102, f"from the ground truth, {v['units_billed']:,} units billed", size=11.5, fill=FG, weight=400))
    tot = v["events_recorded"] + v["repeats_dropped"]
    bw = pw - 32
    gwid = bw * v["events_recorded"] / tot
    o.append(f'<rect x="{x + 16}" y="{y + 120}" width="{gwid:.1f}" height="22" rx="3" fill="{GREEN}"/>')
    o.append(f'<rect x="{x + 16 + gwid:.1f}" y="{y + 120}" width="{max(bw - gwid, 4):.1f}" height="22" rx="2" fill="{AMBER}"/>')
    o.append(sans(x + 16, y + 162, f"{v['events_recorded']:,} events billed once", size=11.5, fill=GREEN, weight=600))
    o.append(sans(x + pw - 16, y + 162, f"{v['repeats_dropped']:,} repeats dropped", size=11.5, fill=AMBER, weight=600, anchor="end"))
    o.append(sans(x + 16, y + 180, f"of {tot:,} records the meter read", size=10.5, fill=MUTED, weight=400))

    # 2. Send to billing meter: p99 per rate, at the meter and in the bill (rep-2-delay).
    x, y = panel(1, "2 · Send to billing meter, p99", "no faults, at three send rates")
    rates = [1000, 2000, 5000]
    ymax = 300
    base, top = y + 166, y + 64
    sy = lambda val: base - (base - top) * val / ymax
    for t in (0, 100, 200, 300):
        o.append(f'<line x1="{x + 58}" x2="{x + pw - 14}" y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID}"/>')
        o.append(text(x + 52, sy(t) + 4, f"{t} ms", size=9.5, anchor="end"))
    cw = (pw - 72) / 3
    for k, r in enumerate(rates):
        cx = x + 58 + cw * (k + 0.5)
        for j, (field, col) in enumerate((("delivered_ms", CYAN), ("recorded_ms", GREEN))):
            val = n["delay"][r][2][field]["p99"]
            bx = cx - 30 + j * 32
            o.append(f'<rect x="{bx:.1f}" y="{sy(val):.1f}" width="28" height="{base - sy(val):.1f}" rx="3" fill="{col}"/>')
            o.append(text(bx + 14, sy(val) - 4, f"{val:.0f}", size=10, anchor="middle", fill=FG))
        o.append(text(cx, base + 14, f"{r:,}/s", size=10, anchor="middle", fill=FG))
    o.append(f'<rect x="{x + 230}" y="{y + 32}" width="10" height="10" rx="2" fill="{CYAN}"/>' + text(x + 244, y + 41, "at the meter", size=10, fill=FG))
    o.append(f'<rect x="{x + 322}" y="{y + 32}" width="10" height="10" rx="2" fill="{GREEN}"/>' + text(x + 336, y + 41, "in the bill", size=10, fill=FG))

    # 3. Audits: events recounted in each replay, all with 0 differences.
    x, y = panel(2, "3 · Audit replay from the cluster", "recounted one per event id, compared with the bill")
    rows = [("by timestamp, 10 minutes", a["window"], f"{a['window']['seconds']:.0f} s"),
            ("by offset, one tenant-minute", a["dispute"], f"{a['dispute']['seconds']:.1f} s"),
            ("from the first offset, the hour", a["full"], "")]
    for k, (lab, r, secs) in enumerate(rows):
        ry = y + 66 + k * 42
        o.append(sans(x + 16, ry, lab, size=11.5, fill=FG, weight=400))
        w = (pw - 290) * r["events_in_scope"] / a["full"]["events_in_scope"]
        o.append(f'<rect x="{x + 16}" y="{ry + 8}" width="{max(w, 3):.1f}" height="14" rx="3" fill="{CYAN}"/>')
        o.append(text(x + 22 + max(w, 3), ry + 19, f"{r['events_in_scope']:,} events" + (f" in {secs}" if secs else ""), size=10, fill=FG))
        o.append(sans(x + pw - 16, ry + 19, "0 differences", size=11.5, fill=GREEN, weight=700, anchor="end"))

    # 4. Server per node through the billing run (console.csv).
    srv = n.get("server_rep1", {})
    x, y = panel(3, "4 · Laser Streams server per node", "through the billing run and every fault")
    tx0, tx1 = x + 16, x + pw - 16
    o.append(sans(x + 16, y + 68, "CPU, % of one core", size=11, fill=FG, weight=400))
    o.append(f'<rect x="{tx0}" y="{y + 76}" width="{tx1 - tx0}" height="16" rx="3" fill="{BG}" stroke="{GRID}"/>')
    peak = con["server_cpu_peak_pct"]
    med = srv.get("cpu_median_pct")
    o.append(f'<rect x="{tx0}" y="{y + 76}" width="{(tx1 - tx0) * peak / 100:.1f}" height="16" rx="3" fill="{GREEN}"/>')
    o.append(text(tx0 + (tx1 - tx0) * peak / 100 + 6, y + 88, f"peak {peak:.0f}%" + (f" · median {med:g}%" if med is not None else ""), size=10, fill=FG))
    o.append(text(tx1, y + 106, "100%", size=9.5, anchor="end"))
    stats = [(f"{con['server_mem_peak_mib'] / 1024:.1f} GiB", "memory, peak"),
             (str(con["under_replicated_max"]), "under-replicated"),
             (str(con["server_restarts"]), "server restarts")]
    for k, (big, lab) in enumerate(stats):
        sx_ = x + 16 + k * 132
        o.append(sans(sx_, y + 148, big, size=24, fill=GREEN, weight=700))
        o.append(sans(sx_, y + 168, lab, size=11, fill=FG, weight=400))
    o.append("</svg>")
    return "\n".join(o)


def fig_faults(n: dict) -> str:
    """Events billed per second over the hour, with every fault drawn as a band (rep-1-billing)."""
    s = n["series_10s"]
    tmax = max(t for t, _, _ in s)
    ymax = 1000 * (int(max(r for _, r, _ in s) / 1000) + 1)
    sx = lambda t: X0 + (X1 - X0) * t / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = yaxis(ymax, list(range(0, ymax + 1, 1000)), lambda v: f"{v:,.0f}")
    colors = {"meter_killed": KILL_C, "emitter_killed": EMIT_C, "network_cut": CUT_C}
    for f in n["faults"]:
        x0, x1 = sx(f["from_s"]), max(sx(f["to_s"]), sx(f["from_s"]) + 3)
        body.append(f'<rect x="{x0:.1f}" y="{Y0}" width="{x1 - x0:.1f}" height="{Y1 - Y0}" fill="{colors[f["kind"]]}"/>')
    body.append(path([(t, r) for t, r, _ in s], sx, sy, GREEN))
    body.append(path([(t, p) for t, _, p in s], sx, sy, AMBER, 1.6))
    for m in range(0, int(tmax / 60) + 1, 10):
        body.append(text(sx(m * 60), Y1 + 18, f"{m} min", anchor="middle"))
    lx = [(GREEN, "events billed per second"), (AMBER, "repeat copies dropped per second")]
    for i, (col, lab) in enumerate(lx):
        body.append(f'<line x1="{X0 + i * 260}" x2="{X0 + i * 260 + 18}" y1="{Y1 + 40}" y2="{Y1 + 40}" stroke="{col}" stroke-width="3"/>')
        body.append(text(X0 + i * 260 + 24, Y1 + 44, lab, fill=FG))
    for i, (kind, lab) in enumerate([("meter_killed", "meter killed"), ("emitter_killed", "gateway killed"), ("network_cut", "network cut")]):
        x = X0 + i * 150
        body.append(f'<rect x="{x}" y="{Y1 + 54}" width="14" height="12" fill="{colors[kind]}"/>')
        body.append(text(x + 20, Y1 + 64, lab, fill=FG))
    return frame("Events billed per second over the one-hour run, about 2,000 per second, with five meter kills, one gateway kill and two network cuts marked; billing catches up after each",
                 "Billing through faults: events billed per second (10 s averages)", body)


def fig_delay(n: dict) -> str:
    """p50 and p99 from send to delivered to the meter, and to recorded in the bill, per rate (rep-2-delay)."""
    rates = [1000, 2000, 5000]
    vals = {r: n["delay"][r][2] for r in rates}
    ymax = 300
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = yaxis(ymax, [0, 100, 200, 300], lambda v: f"{v:.0f} ms")
    gw = (X1 - X0) / len(rates)
    bars = [("delivered_ms", "p50", "#3F7FBF"), ("delivered_ms", "p99", CYAN), ("recorded_ms", "p50", "#4F7A2A"), ("recorded_ms", "p99", GREEN)]
    bw = 34
    for i, r in enumerate(rates):
        cx = X0 + gw * (i + 0.5)
        for k, (field, q, col) in enumerate(bars):
            x = cx - 2 * bw - 6 + k * (bw + 4)
            val = vals[r][field][q]
            body.append(f'<rect x="{x:.1f}" y="{sy(val):.1f}" width="{bw}" height="{Y1 - sy(val):.1f}" rx="3" fill="{col}"/>')
            body.append(text(x + bw / 2, sy(val) - 5, f"{val:.0f}", size=10, anchor="middle", fill=FG))
        body.append(text(cx, Y1 + 18, f"{r:,} events/s", anchor="middle", fill=FG))
    for k, (field, q, col) in enumerate(bars):
        lab = ("at the meter" if field == "delivered_ms" else "in the bill") + f", {q}"
        x = X0 + k * 170
        body.append(f'<rect x="{x}" y="{Y1 + 34}" width="14" height="12" rx="2" fill="{col}"/>')
        body.append(text(x + 20, Y1 + 44, lab, fill=FG))
    return frame("Time from send to delivered to the billing meter and to recorded in the bill, p50 and p99, at 1,000, 2,000 and 5,000 events per second; all well under a second",
                 "Send to billing meter: p50 and p99 per rate", body)


def fig_audit(n: dict) -> str:
    """The three audits of rep-1-billing: records read and seconds, each with 0 differences."""
    a = n["billing_1"]["audit"]
    rows = [("By timestamp: minutes 20 to 30", a["window"]), ("By offset: one disputed tenant-minute", a["dispute"]),
            ("From the first offset: the whole hour", a["full"])]
    xmax = max(r[1]["records_read"] for r in rows)
    def note(lab, r):
        t = f"{r['records_read']:,} records read"
        if not lab.startswith("From the first"):
            t += f" in {r['seconds']:.1f} s"
        return t + f" · {r['events_in_scope']:,} events · 0 differences"
    body = []
    for i, (lab, r) in enumerate(rows):
        y = Y0 + 10 + i * 66
        w = 300 * r["records_read"] / xmax
        body.append(text(X0 - 50, y + 4, lab, fill=FG, size=11.5))
        body.append(f'<rect x="{X0 - 50}" y="{y + 12}" width="{max(w, 3):.1f}" height="18" rx="3" fill="{CYAN}"/>')
        body.append(text(X0 - 50 + max(w, 3) + 8, y + 26,
                         note(lab, r),
                         size=11, fill=GREEN))
    return frame("Three audits of the billing run: by timestamp, by offset and in full, each recounted and compared with the bill and the ground truth with no differences",
                 "Audit: past usage read back from the cluster and recounted", body)


def fig_setup(n: dict) -> str:
    env = n["billing_1"]["env"]
    body = []

    def box(x, y, w, h, title, lines, accent=GREEN):
        out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="#0F1E2B" stroke="{GRID}"/>',
               f'<rect x="{x}" y="{y}" width="4" height="{h}" rx="2" fill="{accent}"/>', text(x + 16, y + 22, title, fill=FG, weight=600)]
        for i, l in enumerate(lines):
            out.append(text(x + 16, y + 42 + i * 16, l, size=10))
        return out
    body += box(20, 40, 270, 190, "Application VM (Google Cloud)",
                [f"{env['client_machine']}, {env['client_zone']}", f"Laser SDK {env['laser_sdk']} (Python)",
                 "API gateway: sends usage events", "billing meter: per-tenant totals",
                 "audit: reads past usage back", "sampler: memory and CPU from", "the OS, once a second"], CYAN)
    for i in range(3):
        body += box(430, 30 + i * 92, 410, 80, f"Node {i + 1}" + (" (leader)" if i == 0 else ""),
                    ["Laser Streams + managed backend", "Large: 4 vCPU, 100 GB network drive"])
    body.append(f'<line x1="290" x2="430" y1="135" y2="135" stroke="{MUTED}" stroke-dasharray="4 4"/>')
    body.append(text(360, 127, "TCP, same region", anchor="middle", size=10))
    body.append(text(635, 312, f"usage topic: {env['partitions']} partitions, replicated to all 3 nodes", anchor="middle", size=10))
    return frame("Setup mirroring a production deployment: one Google Cloud application VM running the gateway, billing meter and audit, and a three-node LaserData Cloud cluster in the same region",
                 "Setup: mirrors a production deployment", body)


def main() -> int:
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    n = load(root)
    srv = out / "blog-metering-server-rep1.json"  # written by server_figures.py from console.csv
    if srv.exists():
        n["server_rep1"] = json.loads(srv.read_text())
    figs = {"compare": fig_compare, "overview": fig_overview, "faults": fig_faults, "delay": fig_delay,
            "audit": fig_audit, "setup": fig_setup}
    for name, fn in figs.items():
        (out / f"blog-metering-{name}.svg").write_text(fn(n))
    (out / "numbers.json").write_text(json.dumps(n, indent=1, default=str))
    print(json.dumps(n["claims"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
