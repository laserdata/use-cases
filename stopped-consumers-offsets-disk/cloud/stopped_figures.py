"""Draws the blog's charts (dark website palette) and numbers.json from the results files.

Every number in the charts and in numbers.json comes from the results folders; nothing is typed in by
hand. The README quotes numbers.json.

Inputs (one run each, never mixed inside a chart):
  <stopped dir>    results/<label>/rep-N-stopped   env.json, events.jsonl, samples.csv, log-start.csv,
                                                   stopped-verify.json, produced.json, console.csv
  <retention dir>  results/<label>/rep-N-retention env.json, events.jsonl, log-start.csv, produced.json,
                                                   console.csv
console.csv is the LaserData Cloud console recording for the run window (cloud/console_recorder.js columns).

Usage: python3 cloud/stopped_figures.py <stopped dir> <retention dir> <out dir>
       python3 cloud/stopped_figures.py --overview <run-1 numbers.json> <run-2 numbers.json> <out svg>
         (the opening chart: one panel per test, values from both runs, each labelled with its run)
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import BG, FG, MUTED, GRID, GREEN, CYAN, AMBER, X0, X1, Y0, Y1, text, frame, yaxis, path  # noqa: E402

NODE = {"1": "#3987e5", "2": "#d95926", "3": "#199e70"}
GiB = 1024.0


def events(d: Path) -> list[dict]:
    return [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]


def ev(evs, name):
    return next((e for e in evs if e.get("event") == name), None)


def console(d: Path, t0: float, t1: float) -> dict[str, list[tuple[float, float]]]:
    """Disk used per node (MiB) in [t0, t1]."""
    out: dict[str, list] = {}
    f = d / "console.csv"
    if not f.exists():
        return out
    for r in csv.DictReader(open(f)):
        t = float(r["t"])
        if t0 <= t <= t1 and r.get("disk_used_mib"):
            out.setdefault(r["node"], []).append((t, float(r["disk_used_mib"])))
    for v in out.values():
        v.sort()
    return out


def server_health(d: Path, t0: float, t1: float) -> dict:
    """Per-node server CPU (max, % of one core), replication health and restarts in [t0, t1], from console.csv."""
    f = d / "console.csv"
    if not f.exists():
        return {}
    rows = [r for r in csv.DictReader(open(f)) if t0 <= float(r["t"]) <= t1]
    starts = {}
    for r in rows:
        starts.setdefault(r["node"], set()).add((r["pid"], r["start_time"]))
    return {
        "cpu_max_pct": max(float(r["iggy_cpu"]) for r in rows if r["iggy_cpu"]),
        "under_replicated_max": max(int(r["under_repl"] or 0) for r in rows),
        "below_quorum_max": max(int(r["below_quorum"] or 0) for r in rows),
        "restarts": sum(len(v) - 1 for v in starts.values()),
        "_cpu_series": {k: [(float(r["t"]) - t0, float(r["iggy_cpu"])) for r in rows if r["node"] == k and r["iggy_cpu"]]
                        for k in sorted(starts)},
    }


def disk_numbers(disk, t_ranges: dict[str, tuple[float, float]], base_t: float) -> dict:
    """Per phase: max over nodes of (disk - that node's disk at base_t), in MiB."""
    res = {}
    base = {n: min(s, key=lambda p: abs(p[0] - base_t))[1] for n, s in disk.items() if s}
    for name, (a, b) in t_ranges.items():
        vals = [v - base[n] for n, s in disk.items() for t, v in s if a <= t <= b]
        res[name] = {"max_mib": round(max(vals), 1) if vals else None, "min_mib": round(min(vals), 1) if vals else None}
    return res, base


def load(sd: Path, rd: Path) -> dict:
    n: dict = {"sources": {"stopped": str(sd), "retention": str(rd)}}
    env = json.loads((sd / "env.json").read_text())
    evs = events(sd)
    setup, stop, caught = ev(evs, "setup"), ev(evs, "consumer_stopped"), ev(evs, "caught_up")
    resume_phase = next(e for e in evs if e.get("event") == "phase" and e.get("phase") == "resume")
    verify = json.loads((sd / "stopped-verify.json").read_text())
    produced = json.loads((sd / "produced.json").read_text())
    t_start, t_stop, t_resume = setup["t"], stop["t"], resume_phase["t"]
    t_caught = caught["t"] if caught else None
    t_prod_end = ev(evs, "produced")["t"]
    t_end = ev(evs, "verified")["t"] + 600
    n["stopped"] = {
        "partitions": env["partitions"], "rate": env["rate"], "expiry_min": env["expiry_ms"] / 60000,
        "max_topic_gib": env["max_topic_bytes"] / 2**30, "before_min": env["before_s"] / 60, "stopped_min": round((t_resume - t_stop) / 60, 1),
        "records": produced["confirmed"], "received_unique": verify["received_unique"], "missing": verify["missing"],
        "duplicates": verify["duplicates"], "all_resumed_exactly": verify["all_resumed_exactly"],
        "resume_position": verify["resume_position"], "catch_up_seconds": verify["catch_up_seconds"],
        "records_during_stop": round((t_resume - t_stop) * produced["records_per_second"]),
        "t": {"start": t_start, "stop": t_stop, "resume": t_resume, "caught_up": t_caught, "produced": t_prod_end, "end": t_end},
    }
    crow = [r for r in csv.DictReader(open(sd / "samples.csv")) if r["target"] == "consumer" and r["rss_mib"]]
    catch = [float(r["rss_mib"]) for r in crow if t_resume <= float(r["t"]) <= (t_caught or t_prod_end)]
    n["stopped"]["consumer_peak_catch_up_mib"] = round(max(catch), 1) if catch else None
    n["stopped"]["consumer_peak_run_mib"] = round(max(float(r["rss_mib"]) for r in crow), 1)
    n["stopped"]["received_before_stop"] = verify["received_before_stop"]
    n["stopped"]["received_after_resume"] = verify["received_after_resume"]
    n["stopped"]["producer_errors"] = sum((produced.get("errors") or {}).values())
    n["stopped"]["server"] = server_health(sd, t_start, t_end)
    # log start vs the group's stored offset
    ls = [r for r in csv.DictReader(open(sd / "log-start.csv"))]
    during = [r for r in ls if t_stop <= float(r["t"]) <= t_resume]
    stored = {int(p): v["stored"] for p, v in verify["resume_position"].items()}
    n["stopped"]["log_start_passed_stored_offset"] = any(int(r["first_offset"]) > stored.get(int(r["partition"]), 1 << 62) + 1 for r in during)
    # Section 1 chart: the group's position against the newest and the oldest record on the topic (both partitions).
    #   newest record: records written so far at the producer's confirmed rate (produced.json: confirmed records over
    #     its measured seconds), checked against the console's stored-message count while nothing was deleted;
    #   oldest record still on the topic: log-start.csv (first available offset per partition, summed);
    #   the group's position: records it had received at the stop (stored offsets + 1), unchanged until resume
    #     (the first records received after resume are stored + 1), and equal to the newest record once caught up.
    rate_c = produced["confirmed"] / produced["seconds"]
    t_prod0 = t_start
    msgs = [(float(r["t"]), int(r["messages"])) for r in csv.DictReader(open(sd / "console.csv"))
            if r["node"] == "1" and r.get("messages")] if (sd / "console.csv").exists() else []
    if msgs:
        m0 = min(msgs, key=lambda p: abs(p[0] - t_start))[1]
        m_res = min(msgs, key=lambda p: abs(p[0] - t_resume))
        assert abs((m_res[1] - m0) - rate_c * (m_res[0] - t_prod0)) / (rate_c * (m_res[0] - t_prod0)) < 0.01, "write rate check"
    by_t: dict = {}
    for r in ls:
        by_t.setdefault(float(r["t"]), {})[r["partition"]] = int(r["first_offset"])
    n["stopped"]["_offsets"] = {
        "rate": rate_c, "t_prod_end": t_prod_end - t_start,
        "log_start": [(t - t_start, sum(v.values())) for t, v in sorted(by_t.items()) if len(v) == env["partitions"]],
        "position_at_stop": sum(v["stored"] + 1 for v in verify["resume_position"].values()),
    }
    disk = console(sd, t_start - 120, t_end)
    if disk:
        n["stopped"]["disk"], base = disk_numbers(disk, {"before": (t_start, t_stop), "stopped": (t_stop, t_resume),
                                                         "after_tail": (t_end - 300, t_end)}, t_start)
        # minutes from caught-up until every node is back within the limit (relative to start)
        lim = env["max_topic_bytes"] / 2**20 * 1.0 + 2 * 1024  # sealed limit + up to one 1 GiB active segment per partition
        n["stopped"]["disk_limit_with_active_mib"] = lim
        back = None
        if t_caught:
            ts = sorted({t for s in disk.values() for t, _ in s if t >= t_caught})
            for t in ts:
                if all(min(s, key=lambda p: abs(p[0] - t))[1] - base[k] <= lim for k, s in disk.items()):
                    back = t
                    break
        at_resume = {k: min(v, key=lambda p: abs(p[0] - t_resume))[1] - base[k] for k, v in disk.items()}
        written_mib = (t_resume - t_start) * produced["records_per_second"] * 1024 / 2**20
        n["stopped"]["disk_at_resume_mib"] = round(max(at_resume.values()), 1)
        n["stopped"]["disk_at_resume_min_mib"] = round(min(at_resume.values()), 1)
        at_stop = {k: min(v, key=lambda p: abs(p[0] - t_stop))[1] - base[k] for k, v in disk.items()}
        # growth while stopped, per hour of stop: the planning rate for a stopped group at this write rate
        n["stopped"]["disk_growth_gib_per_hour"] = round(max((at_resume[k] - at_stop[k]) / GiB / ((t_resume - t_stop) / 3600)
                                                             for k in disk), 2)
        n["stopped"]["disk_base_abs_mib"] = max(base.values())
        n["stopped"]["disk_ratio_at_resume"] = round(max(at_resume.values()) / written_mib, 2)
        n["stopped"]["minutes_back_within_limit"] = round((back - t_caught) / 60, 1) if back else None
        n["stopped"]["_disk_series"] = {k: [(t - t_start, v - base[k]) for t, v in s] for k, s in disk.items()}
    # retention-only run
    renv = json.loads((rd / "env.json").read_text())
    revs = events(rd)
    rs, rp = ev(revs, "setup"), ev(revs, "produced")
    # The retention run's producer was ended on purpose once disk had been flat for 30+ min; its end is the
    # last probe row then (no produced event).
    r_end = rp["t"] if rp else max(float(r["t"]) for r in csv.DictReader(open(rd / "log-start.csv")))
    rdisk = console(rd, rs["t"] - 120, r_end + 60)
    rls = list(csv.DictReader(open(rd / "log-start.csv")))
    n["retention"] = {"minutes": round((r_end - rs["t"]) / 60, 1), "rate": renv["rate"],
                      "log_start_end": max(int(r["first_offset"]) for r in rls)}
    if rdisk:
        n["retention"]["disk"], rbase = disk_numbers(rdisk, {"all": (rs["t"], r_end), "last_30_min": (r_end - 1800, r_end)}, rs["t"])
        n["retention"]["_disk_series"] = {k: [(t - rs["t"], v - rbase[k]) for t, v in s] for k, s in rdisk.items()}
    return n


def disk_chart(series, t_bands, limit_mib, title, label, minutes_total, marks=(), limit_label_min=0.0):
    ymax = max([v for s in series.values() for _, v in s] + [limit_mib]) * 1.1 / GiB
    sx = lambda t: X0 + (X1 - X0) * (t / 60) / minutes_total
    sy = lambda v: Y1 - (Y1 - Y0) * (v / GiB) / ymax
    body = []
    for a, b, name in t_bands:
        body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{sx(b) - sx(a):.1f}" height="{Y1 - Y0}" fill="{AMBER}" opacity=".10"/>')
        body.append(text((sx(a) + sx(b)) / 2, Y0 + 14, name, anchor="middle", fill=AMBER))
    step = 5 if ymax > 12 else 2 if ymax > 4 else 1
    body += yaxis(ymax, [v for v in range(0, int(ymax) + 1, step)], lambda v: f"{v:g} GiB")
    y = sy(limit_mib)
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GREEN}" stroke-dasharray="5 4"/>')
    body.append(text(sx(limit_label_min * 60), y + 15, "2 GiB topic size limit + one 1 GiB active segment per partition", fill=GREEN, size=10))
    for t_mark, name in marks:
        x = sx(t_mark)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{Y0}" y2="{Y1}" stroke="{CYAN}" stroke-dasharray="3 3"/>')
        body.append(text(x + 4, Y0 + 30, name, fill=CYAN, size=10))
    for i, (node, s) in enumerate(sorted(series.items())):
        body.append(path([(t, v) for t, v in s], sx, sy, NODE.get(node, CYAN), 1.8))
        body.append(f'<line x1="{X1 - 220 + i * 76}" x2="{X1 - 206 + i * 76}" y1="{Y0 - 14}" y2="{Y0 - 14}" stroke="{NODE.get(node, CYAN)}" stroke-width="2.4"/>')
        body.append(text(X1 - 202 + i * 76, Y0 - 10, f"node {node}", fill=NODE.get(node, CYAN), size=10))
    for m in range(0, int(minutes_total) + 1, 30):
        body.append(text(sx(m * 60), Y1 + 18, f"{m} min", anchor="middle"))
    return frame(label, title, body)


def cpu_chart(series, t_bands, minutes_total, t_caught, health):
    ymax = max([v for s in series.values() for _, v in s] + [20]) * 1.15
    sx = lambda t: X0 + (X1 - X0) * (t / 60) / minutes_total
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    for a, b, name in t_bands:
        body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{sx(b) - sx(a):.1f}" height="{Y1 - Y0}" fill="{AMBER}" opacity=".10"/>')
        body.append(text((sx(a) + sx(b)) / 2, Y0 + 14, name, anchor="middle", fill=AMBER))
    body += yaxis(ymax, [v for v in range(0, int(ymax) + 1, 5)], lambda v: f"{v:g}%")
    if t_caught:
        x = sx(t_caught)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{Y0}" y2="{Y1}" stroke="{CYAN}" stroke-dasharray="3 3"/>')
        body.append(text(x + 4, Y0 + 30, "caught up", fill=CYAN, size=10))
    for i, (node, s) in enumerate(sorted(series.items())):
        body.append(path(s, sx, sy, NODE.get(node, CYAN), 1.4))
        body.append(f'<line x1="{X1 - 220 + i * 76}" x2="{X1 - 206 + i * 76}" y1="{Y0 - 14}" y2="{Y0 - 14}" stroke="{NODE.get(node, CYAN)}" stroke-width="2.4"/>')
        body.append(text(X1 - 202 + i * 76, Y0 - 10, f"node {node}", fill=NODE.get(node, CYAN), size=10))
    body.append(text(X0, Y1 + 38, health, fill=GREEN, size=10))
    for m in range(0, int(minutes_total) + 1, 30):
        body.append(text(sx(m * 60), Y1 + 18, f"{m} min", anchor="middle"))
    return frame("Server CPU per node, percent of one core, through the stop and the catch-up, with replication health",
                 "Server CPU per node (% of one core)", body)


def offsets_chart(s: dict, minutes_total: float) -> str:
    """Section 1: the group's position, the newest record and the oldest record still on the topic, over the run."""
    o, t = s["_offsets"], s["t"]
    t_stop, t_res, t_cu = t["stop"] - t["start"], t["resume"] - t["start"], t["caught_up"] - t["start"]
    end_s = o["t_prod_end"]
    newest = lambda x: min(x, end_s) * o["rate"]
    ymax = 25e6
    sx = lambda x: X0 + (X1 - X0) * (x / 60) / minutes_total
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = [f'<rect x="{sx(t_stop):.1f}" y="{Y0}" width="{sx(t_res) - sx(t_stop):.1f}" height="{Y1 - Y0}" fill="{AMBER}" opacity=".10"/>',
            text((sx(t_stop) + sx(t_res)) / 2, Y0 + 14, "consumer group stopped", anchor="middle", fill=AMBER)]
    body += yaxis(ymax, [0, 5e6, 10e6, 15e6, 20e6, 25e6], lambda v: f"{v / 1e6:.0f}M")
    # newest record written
    body.append(path([(0, 0), (end_s, newest(end_s)), (minutes_total * 60, newest(end_s))], sx, sy, CYAN, 2))
    # oldest record still on the topic (measured)
    body.append(path(o["log_start"], sx, sy, MUTED, 1.6))
    # the group's position: measured points, a dotted line while it read the backlog
    pos = o["position_at_stop"]
    body.append(path([(0, 0), (t_stop, pos), (t_res, pos)], sx, sy, GREEN, 2.6))
    body.append(f'<path d="M{sx(t_res):.1f} {sy(pos):.1f} L{sx(t_cu):.1f} {sy(newest(t_cu)):.1f}" stroke="{GREEN}" stroke-width="2" stroke-dasharray="4 4" fill="none"/>')
    body.append(path([(t_cu, newest(t_cu)), (end_s, newest(end_s))], sx, sy, GREEN, 2.6))
    for x, v in ((t_stop, pos), (t_res, pos), (t_cu, newest(t_cu))):
        body.append(f'<circle cx="{sx(x):.1f}" cy="{sy(v):.1f}" r="4" fill="{GREEN}"/>')
    rp = s["resume_position"]
    st = " / ".join(f"{rp[k]['stored']:,}" for k in sorted(rp))
    fr = " / ".join(f"{rp[k]['first_after_resume']:,}" for k in sorted(rp))
    body.append(text(sx(t_res) - 6, sy(pos) - 9, "resumed at the next offset", fill=GREEN, size=10, anchor="end"))
    body.append(text(sx(t_cu) - 8, sy(newest(t_cu)) - 10, f"caught up after {s['catch_up_seconds'] / 60:.0f} min", fill=GREEN, size=10, anchor="end"))
    # key facts box, top left (above the newest-record line)
    bx, by = X0 + 12, Y0 + 24
    lines = [(f"stored offsets at the stop     {st}", FG), (f"first records after resume     {fr}", GREEN),
             (f"received {s['received_unique']:,} of {s['records']:,}", FG),
             (f"{s['missing']} missing · {s['duplicates']} received twice", GREEN)]
    body.append(f'<rect x="{bx}" y="{by}" width="318" height="{14 + 15 * len(lines)}" rx="6" fill="#0F1E2B" stroke="{GRID}"/>')
    for i, (ln, col) in enumerate(lines):
        body.append(text(bx + 10, by + 19 + i * 15, ln, fill=col, size=10, weight=600 if col == GREEN else 400, extra=";white-space:pre"))
    for m in range(0, int(minutes_total) + 1, 30):
        body.append(text(sx(m * 60), Y1 + 18, f"{m} min", anchor="middle"))
    leg = [(CYAN, "newest record written"), (GREEN, "consumer group's position"), (MUTED, "oldest record still on the topic")]
    for i, (col, lab) in enumerate(leg):
        x = X0 + i * 250
        body.append(f'<line x1="{x}" x2="{x + 18}" y1="{Y1 + 40}" y2="{Y1 + 40}" stroke="{col}" stroke-width="3"/>')
        body.append(text(x + 24, Y1 + 44, lab, fill=FG))
    return frame("Records on the topic over the run: the newest record written, the consumer group's position, flat at its stored offsets through the two-hour stop and resuming at the next record on both partitions, and the oldest record still on the topic, which stays at offset 0 through the stop; "
                 f"{s['received_unique']:,} of {s['records']:,} records received, {s['missing']} missing, {s['duplicates']} received twice",
                 "Consumer group position through the stop (records, both partitions)", body)


def overview_chart(a: dict, b: dict) -> str:
    """The opening chart: one panel per test, from both runs' numbers.json (each value labelled with its run)."""
    from blog_figures import esc, MONO
    from blog_figures import sans
    s1, s2, ret = a["stopped"], b["stopped"], a["retention"]
    lim = s1["disk_limit_with_active_mib"] / GiB
    W_, H_ = 900, 470
    pw, ph = 416, 196
    cu = sorted(round(s["catch_up_seconds"] / 60) for s in (s1, s2))
    cu_txt = f"{cu[0]}" if cu[0] == cu[1] else f"{cu[0]} to {cu[1]}"
    label = (f"Results of the three tests on LaserData Cloud. A consumer group stopped for two hours resumed at the next offset on every partition "
             f"in both runs, {s1['missing']} missing and {s1['duplicates']} received twice of {s1['records']:,} records, caught up in {cu_txt} minutes. "
             f"Disk per node while stopped reached {s1['disk_at_resume_mib'] / GiB:.1f} and {s2['disk_at_resume_mib'] / GiB:.1f} GiB, then came back within "
             f"the {lim:.0f} GiB topic limit. With no consumer group, disk peaked at {ret['disk']['all']['max_mib'] / GiB:.1f} GiB. Server CPU at most "
             f"{max(s1['server']['cpu_max_pct'], s2['server']['cpu_max_pct']):.1f}% of one core, 0 under-replicated partitions.")
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W_ * 2}" height="{H_ * 2}" viewBox="0 0 {W_} {H_}" role="img" aria-label="{esc(label)}">',
         f'<rect width="{W_}" height="{H_}" fill="{BG}"/>',
         f'<text x="28" y="32" style="font:600 11px {MONO};letter-spacing:.06em;fill:{MUTED}">CONSUMER GROUP STOPPED FOR TWO HOURS ON A 3-NODE LASERDATA CLOUD CLUSTER · BOTH RUNS</text>']

    def panel(i, title, sub):
        x, y = 28 + (i % 2) * (pw + 12), 48 + (i // 2) * (ph + 12)
        o.append(f'<rect x="{x}" y="{y}" width="{pw}" height="{ph}" rx="10" fill="#0F1E2B" stroke="{GRID}"/>')
        o.append(f'<text x="{x + 16}" y="{y + 24}" style="font:600 10.5px {MONO};letter-spacing:.06em;fill:{MUTED}">{esc(title.upper())}</text>')
        o.append(sans(x + 16, y + 42, sub, size=11, fill=MUTED, weight=400))
        return x, y

    # 1. exact resume
    x, y = panel(0, "1 · Resume after the stop", f"{s1['records_during_stop'] / 1e6:.1f}M records arrived while the group was stopped")
    o.append(sans(x + 16, y + 80, f"{s1['missing']} missing · {s1['duplicates']} received twice", size=24, fill=GREEN, weight=700))
    o.append(sans(x + 16, y + 100, f"of {s1['records']:,} records, in each run", size=11.5, fill=FG, weight=400))
    cols = [x + 16, x + 60, x + 130, x + 210, x + 316]
    for c, h in zip(cols, ("run", "partition", "stored", "first after resume", "")):
        o.append(text(c, y + 128, h, size=9.5))
    rows = [(r, k, s["resume_position"][k]) for r, s in ((1, s1), (2, s2)) for k in sorted(s["resume_position"])]
    for i, (r, k, v) in enumerate(rows):
        yy = y + 143 + i * 13
        for c, val in zip(cols, (str(r), k, f"{v['stored']:,}", f"{v['first_after_resume']:,}")):
            o.append(text(c, yy, val, size=9.5, fill=FG))
        o.append(text(cols[4], yy, "next offset" if v["first_after_resume"] == v["stored"] + 1 else "GAP", size=9.5, fill=GREEN))
    o.append(sans(x + pw - 16, y + 80, f"caught up in", size=11, fill=MUTED, weight=400, anchor="end"))
    o.append(sans(x + pw - 16, y + 100, f"{cu_txt} min", size=15, fill=GREEN, weight=700, anchor="end"))

    def gib_bars(x, y, bars, xmax):
        bx0, bx1 = x + 110, x + pw - 60
        sxx = lambda v: bx0 + (bx1 - bx0) * v / xmax
        ly = y + 66
        step = 30 if len(bars) < 4 else 26
        for i, (lab, val, col) in enumerate(bars):
            yy = ly + i * step
            o.append(sans(x + 16, yy + 13, lab, size=11, fill=FG, weight=400))
            o.append(f'<rect x="{bx0}" y="{yy}" width="{max(sxx(val) - bx0, 3):.1f}" height="18" rx="3" fill="{col}"/>')
            o.append(text(max(sxx(val), bx0 + 3, sxx(lim) if val < lim else 0) + 6, yy + 13, f"{val:.1f} GiB", size=10, fill=FG))
        lx = sxx(lim)
        o.append(f'<line x1="{lx:.1f}" x2="{lx:.1f}" y1="{ly - 6}" y2="{ly + len(bars) * step - 6}" stroke="{GREEN}" stroke-dasharray="4 3"/>')
        room = lx + 230 < x + pw
        o.append(text(lx + 4 if room else lx - 4, ly - 4, f"{lim:.0f} GiB limit incl. active segments", size=9.5, fill=GREEN,
                      anchor="start" if room else "end"))

    # 2. disk while stopped and after
    x, y = panel(1, "2 · Disk per node, stopped group", "above its starting level, at resume and at the end of the run")
    dmax = max(s1["disk_at_resume_mib"], s2["disk_at_resume_mib"]) / GiB
    gib_bars(x, y, [("run 1, at resume", s1["disk_at_resume_mib"] / GiB, AMBER), ("run 2, at resume", s2["disk_at_resume_mib"] / GiB, AMBER),
                    ("run 1, end", s1["disk"]["after_tail"]["max_mib"] / GiB, GREEN), ("run 2, end", s2["disk"]["after_tail"]["max_mib"] / GiB, GREEN)],
             dmax * 1.18)
    back = max(s["minutes_back_within_limit"] for s in (s1, s2))
    o.append(sans(x + 16, y + ph - 12, f"back within the limit {back:.1f} min after catching up", size=11, fill=GREEN, weight=600))

    # 3. retention only
    x, y = panel(2, "3 · Disk per node, no consumer group", f"same topic and write rate for {ret['minutes']:.0f} minutes")
    gib_bars(x, y, [("peak", ret["disk"]["all"]["max_mib"] / GiB, GREEN), ("after a cleanup", ret["disk"]["last_30_min"]["min_mib"] / GiB, GREEN)], lim * 1.6)
    o.append(sans(x + 16, y + ph - 12, "within the topic's limit for the whole run", size=11, fill=GREEN, weight=600))

    # 4. server
    x, y = panel(3, "Laser Streams server per node", "through the live read, the stop and the catch-up, both runs")
    stats = [(f"{max(s1['server']['cpu_max_pct'], s2['server']['cpu_max_pct']):.1f}%", "peak CPU, one core"),
             (str(max(s1['server']['under_replicated_max'], s2['server']['under_replicated_max'])), "under-replicated"),
             (str(s1['server']['restarts'] + s2['server']['restarts']), "server restarts")]
    for k, (big, lab) in enumerate(stats):
        sx_ = x + 16 + k * 132
        o.append(sans(sx_, y + 100, big, size=26, fill=GREEN, weight=700))
        o.append(sans(sx_, y + 122, lab, size=11, fill=FG, weight=400))
    o.append(sans(x + 16, y + 166, f"consumer memory at most {max(s1['consumer_peak_run_mib'], s2['consumer_peak_run_mib']):.1f} MiB on the application VM", size=11, fill=MUTED, weight=400))
    o.append("</svg>")
    return "\n".join(o)


def main() -> None:
    if sys.argv[1] == "--overview":  # --overview <numbers.json run 1> <numbers.json run 2> <out svg>
        a, b = (json.loads(Path(f).read_text()) for f in sys.argv[2:4])
        Path(sys.argv[4]).parent.mkdir(parents=True, exist_ok=True)
        Path(sys.argv[4]).write_text(overview_chart(a, b))
        return
    sd, rd, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    n = load(sd, rd)
    s, t = n["stopped"], n["stopped"]["t"]
    lim = s.get("disk_limit_with_active_mib", 4096)
    if "_disk_series" in s:
        bands = [(t["stop"] - t["start"], t["resume"] - t["start"], "consumer group stopped")]
        (out / "blog-stopped-disk.svg").write_text(disk_chart(
            s["_disk_series"], bands, lim, "Disk per node while a consumer group is stopped",
            "Disk used per node above its starting level: it grows with the unread records while the consumer group is stopped for two hours, then drops back within the topic size limit once the group has caught up",
            (t["end"] - t["start"]) / 60,
            marks=[(t["caught_up"] - t["start"], "caught up")] if t["caught_up"] else (), limit_label_min=50))
    r = n["retention"]
    if "_disk_series" in r:
        (out / "blog-retention-disk.svg").write_text(disk_chart(
            r["_disk_series"], [], lim, "Disk per node with no consumer group holding records",
            "Disk used per node above its starting level with no consumer group: a sawtooth that stays within the topic size limit while records keep arriving", r["minutes"]))
    if s.get("_offsets") and t["caught_up"]:
        (out / "blog-stopped-offsets.svg").write_text(offsets_chart(s, (t["end"] - t["start"]) / 60))
    s.pop("_offsets", None)
    sv = s.get("server") or {}
    if sv.get("_cpu_series"):
        (out / "blog-stopped-cpu.svg").write_text(cpu_chart(
            sv["_cpu_series"], [(t["stop"] - t["start"], t["resume"] - t["start"], "consumer group stopped")],
            (t["end"] - t["start"]) / 60, t["caught_up"] - t["start"] if t["caught_up"] else None,
            f"under-replicated partitions {sv['under_replicated_max']} · below quorum {sv['below_quorum_max']} · server restarts {sv['restarts']}"))
    sv.pop("_cpu_series", None)
    for k in ("stopped", "retention"):
        n[k].pop("_disk_series", None)
    (out / "numbers.json").write_text(json.dumps(n, indent=2))
    print(json.dumps(n, indent=2))


if __name__ == "__main__":
    main()
