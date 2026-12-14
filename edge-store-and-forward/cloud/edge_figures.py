"""Draws the edge blog's charts (dark website palette, helpers from blog_figures.py) and numbers.json.

Every number in the charts and in numbers.json comes from the run folders given on the command line;
nothing is typed in by hand. The blog text quotes numbers.json.

Usage: python3 cloud/edge_figures.py <out dir> <run dir> [<run dir> ...]
       (each run dir is results/<label>/rep-<n>-outage-<m>)
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import (AMBER, BG, CYAN, FG, GREEN, GRID, MUTED, X0, X1, Y0, Y1, esc, frame,  # noqa: E402
                          path, sans, text, yaxis)

RED = "#d55181"

PURPLE = "#B48AE8"


def pct(xs, q):
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))] if s else None


def load_run(d: Path) -> dict:
    env = json.loads((d / "env.json").read_text())
    ev = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    first = lambda name: next((e for e in ev if e.get("event") == name), None)
    cut, back, caught = first("uplink_cut"), first("uplink_restored"), first("caught_up")
    dev = json.loads((d / "devices.json").read_text())
    fwd = json.loads((d / "forwarder.json").read_text())
    ver = json.loads((d / "verify.json").read_text())
    start = first("devices_started")["t"]
    t_cut, t_back = cut["t"], back["t"]
    t_caught = caught["t"] if caught else None
    t_end = first("forwarder_done")["t"]

    def phase_of(t):
        return "before" if t < t_cut else "outage" if t < t_back else "catch-up" if (t_caught is None or t < t_caught) else "after"

    acks = [{k: float(v) for k, v in r.items()} for r in csv.DictReader(open(d / "device_acks.csv"))]
    ack = {}
    for ph in ("before", "outage", "catch-up", "after"):
        rs = [r for r in acks if phase_of(r["t"]) == ph]
        if rs:
            ack[ph] = {"p50_ms_median": round(statistics.median(r["ack_p50_ms"] for r in rs), 2),
                       "p99_ms_median": round(statistics.median(r["ack_p99_ms"] for r in rs), 2),
                       "p99_ms_max": round(max(r["ack_p99_ms"] for r in rs), 2),
                       "records_per_s_median": statistics.median(r["records"] for r in rs)}
    samples = list(csv.DictReader(open(d / "samples.csv")))
    by = {}
    agg = {}  # the forwarder runs as one process per partition: sum them per sample time
    for r in samples:
        if r["target"].startswith("forwarder-"):
            k = round(float(r["t"]))
            a = agg.setdefault(k, {"t": str(k), "target": "forwarder", "phase": r["phase"], "rss_mib": 0.0, "cpu_pct": 0.0, "n": 0})
            a["rss_mib"] += float(r["rss_mib"] or 0)
            a["cpu_pct"] += float(r["cpu_pct"] or 0)
            a["n"] += 1
            continue
        by.setdefault(r["target"], []).append(r)
    if agg:
        nmax = max(a["n"] for a in agg.values())
        by["forwarder"] = [{**a, "rss_mib": str(a["rss_mib"]), "cpu_pct": str(a["cpu_pct"])} for _, a in sorted(agg.items())
                           if a["n"] == nmax]
    proc = {}
    for target, rows in by.items():
        if target == "disk":
            continue
        mem_key = "cgroup_mib" if target == "server" else "rss_mib"
        out = {}
        for ph in ("before", "outage", "catch-up", "after"):
            rs = [r for r in rows if r[mem_key] and t_cut - 10**9 < float(r["t"]) <= t_end and phase_of(float(r["t"])) == ph
                  and float(r["t"]) >= start]
            if rs:
                cpu = [float(r["cpu_pct"]) for r in rs if r["cpu_pct"]]
                out[ph] = {"mem_peak_mib": round(max(float(r[mem_key]) for r in rs), 1),
                           "mem_median_mib": round(statistics.median(float(r[mem_key]) for r in rs), 1),
                           "cpu_median_pct": round(statistics.median(cpu), 1) if cpu else None,
                           "cpu_p95_pct": round(pct(cpu, 0.95), 1) if cpu else None}
                if target == "server":
                    out[ph]["rss_peak_mib"] = round(max(float(r["rss_mib"] or 0) for r in rs), 1)
        proc[target] = out
    disk = [(float(r["t"]), float(r["disk_mib"])) for r in by.get("disk", []) if r["disk_mib"]]
    disk_at_back = max((v for t, v in disk if t <= t_back), default=None)
    disk_at_cut = max((v for t, v in disk if t <= t_cut), default=None)
    frows = [{k: float(v) for k, v in r.items()} for r in csv.DictReader(open(d / "forwarder.csv"))]
    catch_rate = [r["forwarded_per_s"] for r in frows if t_back + 5 < r["t"] < (t_caught or t_end) - 2]
    outage_records = round(dev["rate_target"] * (t_back - t_cut))
    cloud = None
    cf = d / "console.csv"
    if cf.exists():  # LaserData Cloud console, per node (server memory column left out: not trusted here)
        rows = [r for r in csv.DictReader(open(cf)) if start - 5 <= float(r["t"]) <= t_end + 5]
        cpu_ph = {}
        for ph in ("before", "outage", "catch-up", "after"):
            v = [float(r["iggy_cpu"]) for r in rows if phase_of(float(r["t"])) == ph]
            if v:
                cpu_ph[ph] = {"median_pct": round(statistics.median(v), 1), "max_pct": round(max(v), 1)}
        pids = {}
        for r in rows:
            pids.setdefault(r["node"], set()).add(r["pid"])
        cloud = {"cpu": cpu_ph, "cpu_max_pct": round(max(float(r["iggy_cpu"]) for r in rows), 1),
                 "under_replicated_max": max(int(r["under_repl"] or 0) for r in rows),
                 "below_quorum_max": max(int(r["below_quorum"] or 0) for r in rows),
                 "restarts": sum(len(v) - 1 for v in pids.values()), "nodes": len(pids), "samples": len(rows),
                 "series": {n: [(float(r["t"]), float(r["iggy_cpu"]), r["role"]) for r in rows if r["node"] == n] for n in sorted(pids)}}
    return {
        "dir": d.name, "label": d.parent.name, "env": env, "test": env["test"],
        "rate": dev["rate_target"], "records": dev["records"], "device_send_errors": dev["send_errors"],
        "outage_s": round(t_back - t_cut, 1), "outage_records": outage_records,
        "peak_backlog_records": fwd["peak_backlog_records"], "catch_up_s": fwd["catch_up_seconds"],
        "forward_rate_median_catch_up": round(statistics.median(catch_rate)) if catch_rate else None,
        "forward_rate_peak": round(max((r["forwarded_per_s"] for r in frows), default=0)),
        # failed sends come from events.jsonl (one event per send that raised with records in flight); the
        # forwarder.json counter of these runs also counted every failed reconnect during the outage
        "failed_sends": sum(1 for e in ev if e.get("event") == "forwarder_send_failed"),
        "reconnect_attempts": fwd.get("reconnect_attempts", fwd.get("reconnects")),
        # records a failed send had in fact stored, found on resume: the lost-acknowledgement path
        "already_in_cloud": fwd["already_in_cloud_after_failed_send"],
        "missing": ver["missing"], "duplicates": ver["duplicates"], "out_of_order": ver["out_of_order"],
        "received": ver["received_unique"], "edge_offset_gaps": ver["edge_offset_gaps"],
        "acks": ack, "proc": proc, "cloud": cloud,
        "disk_at_cut_mib": disk_at_cut, "disk_at_restore_mib": disk_at_back,
        "disk_peak_mib": max((v for _, v in disk), default=None),
        "backlog_disk_per_data": round((disk_at_back - disk_at_cut) / (outage_records * 1024 / 2**20), 3)
        if disk_at_back and disk_at_cut is not None else None,
        "t": {"start": start, "cut": t_cut, "restore": t_back, "caught_up": t_caught, "end": t_end},
        "series": {"backlog": [(r["t"], r["backlog_records"]) for r in frows],
                   "forwarded_per_s": [(r["t"], r["forwarded_per_s"]) for r in frows],
                   "disk": disk,
                   "acks": [(r["t"], r["ack_p50_ms"], r["ack_p99_ms"]) for r in acks],
                   "server_mem": [(float(r["t"]), float(r["cgroup_mib"])) for r in by.get("server", []) if r["cgroup_mib"]],
                   "server_rss": [(float(r["t"]), float(r["rss_mib"])) for r in by.get("server", []) if r["rss_mib"]],
                   "server_cpu": [(float(r["t"]), float(r["cpu_pct"])) for r in by.get("server", []) if r["cpu_pct"]],
                   "fwd_cpu": [(float(r["t"]), float(r["cpu_pct"])) for r in by.get("forwarder", []) if r["cpu_pct"]]},
    }


def band(r, sx, label=True):
    x0, x1 = sx(r["t"]["cut"]), sx(r["t"]["restore"])
    out = [f'<rect x="{x0:.1f}" y="{Y0}" width="{x1 - x0:.1f}" height="{Y1 - Y0}" fill="rgba(246,185,74,0.10)"/>']
    if label:
        out.append(text((x0 + x1) / 2, Y0 + 14, "uplink down", anchor="middle", fill=AMBER))
    return out


def time_axis(r, sx, t0, t1):
    out, step = [], 300 if t1 - t0 > 1800 else 120 if t1 - t0 > 600 else 60
    for t in range(0, int(t1 - t0) + 1, step):
        out.append(text(sx(t0 + t), Y1 + 18, f"{t // 60} min", anchor="middle"))
    return out


def nice(v, steps=(1, 2, 4, 8, 10)):
    import math
    e = 10 ** math.floor(math.log10(v))
    for s in steps:
        if v <= s * e:
            return s * e
    return 10 * e


def fig_backlog(r) -> str:
    """Backlog held on the edge (records) and edge disk, through the outage and the catch-up."""
    t0, t1 = r["t"]["start"], r["t"]["end"] + 10
    sx = lambda t: X0 + (X1 - X0) * (t - t0) / (t1 - t0)
    ymax = nice(r["peak_backlog_records"] * 1.15)
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = band(r, sx)
    body += yaxis(ymax, [ymax * i / 4 for i in range(5)], lambda v: f"{v / 1e6:g}M" if v else "0")
    pts = [(t, v) for t, v in r["series"]["backlog"] if t0 <= t <= t1]
    area = f"M{sx(pts[0][0]):.1f} {Y1} " + " ".join(f"L{sx(t):.1f} {sy(v):.1f}" for t, v in pts) + f" L{sx(pts[-1][0]):.1f} {Y1} Z"
    body.append(f'<path d="{area}" fill="rgba(140,198,63,0.25)" stroke="{GREEN}" stroke-width="2"/>')
    pk = max(pts, key=lambda p: p[1])
    body.append(text(sx(pk[0]) - 8, sy(pk[1]) - 8, f"{pk[1]:,.0f} records held on the edge", fill=FG, anchor="end"))
    if r["t"]["caught_up"]:
        x = sx(r["t"]["caught_up"])
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{Y0}" y2="{Y1}" stroke="{CYAN}" stroke-dasharray="3 4"/>')
        body.append(text(x + 6, Y0 + 32, ("caught up " + (f"{r['catch_up_s'] / 60:.1f} min" if r['catch_up_s'] >= 120 else f"{r['catch_up_s']:.0f} s") + " after the link returned"), fill=CYAN))
    body += time_axis(r, sx, t0, t1)
    body.append(f'<rect x="{X0}" y="{Y1 + 34}" width="12" height="12" rx="2" fill="{GREEN}"/>')
    body.append(text(X0 + 18, Y1 + 44, f"records written on the edge and not yet in LaserData Cloud (devices writing {r['rate']:,} records/s throughout)", fill=FG))
    return frame(f"Area chart: records held on the edge rise to {pk[1]:,.0f} while the uplink is down and fall to zero {r['catch_up_s']:.0f} seconds after the link returns",
                 "Backlog on the edge server (records not yet in LaserData Cloud)", body)


def edge_name(r) -> str:
    """The edge server as it ran: the open-source Apache Iggy server image named in env.json."""
    img = r["env"]["edge_server"]
    return f"Apache Iggy {img.split(':')[-1]}" if img.startswith("apache/iggy:") else img


def fig_server(r) -> str:
    """Edge server (open-source Apache Iggy) resident memory against the backlog it holds, through the run."""
    t0, t1 = r["t"]["start"], r["t"]["end"] + 10
    sx = lambda t: X0 + (X1 - X0) * (t - t0) / (t1 - t0)
    mem = [(t, v) for t, v in r["series"]["server_rss"] if t0 <= t <= t1]
    ymax = nice(max(v for _, v in mem) * 1.6)
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    bl = [(t, v) for t, v in r["series"]["backlog"] if t0 <= t <= t1]
    bmax = nice(max(v for _, v in bl) * 1.15)
    sb = lambda v: Y1 - (Y1 - Y0) * v / bmax
    body = band(r, sx)
    area = f"M{sx(bl[0][0]):.1f} {Y1} " + " ".join(f"L{sx(t):.1f} {sb(v):.1f}" for t, v in bl) + f" L{sx(bl[-1][0]):.1f} {Y1} Z"
    body.append(f'<path d="{area}" fill="rgba(180,138,232,0.18)" stroke="{PURPLE}" stroke-width="1.2"/>')
    body += yaxis(ymax, [ymax * i / 4 for i in range(5)], lambda v: f"{v:.0f}")
    for i in range(5):
        body.append(text(X1 + 8, sb(bmax * i / 4) + 4, f"{bmax * i / 4 / 1e6:g}M" if i else "0", fill=PURPLE))
    body.append(path(mem, sx, sy, GREEN))
    pk = max(mem, key=lambda p: p[1])
    body.append(text(X0 + 8, sy(pk[1]) - 10, f"memory peak {pk[1]:.0f} MiB", fill=GREEN))
    bk = max(bl, key=lambda p: p[1])
    body.append(text(sx(bk[0]) - 8, sb(bk[1]) - 8, f"{bk[1]:,.0f} records held on disk", fill=PURPLE, anchor="end"))
    body += time_axis(r, sx, t0, t1)
    body.append(f'<line x1="{X0}" x2="{X0 + 18}" y1="{Y1 + 40}" y2="{Y1 + 40}" stroke="{GREEN}" stroke-width="2.4"/>')
    body.append(text(X0 + 24, Y1 + 44, "edge server memory (resident, MiB, left)", fill=FG))
    body.append(f'<rect x="{X0 + 330}" y="{Y1 + 34}" width="12" height="12" rx="2" fill="{PURPLE}" opacity=".6"/>')
    body.append(text(X0 + 348, Y1 + 44, "records held on the edge, not yet in the cloud (right)", fill=FG))
    return frame(f"Line chart: edge server ({edge_name(r)}, open source) memory stays near {pk[1]:.0f} MiB while the backlog on disk grows to {bk[1]:,.0f} records and drains",
                 f"Edge server ({edge_name(r)}, open source): memory while the backlog grows", body)


def fig_records(runs) -> str:
    """Every run: records written on the edge and records read back from LaserData Cloud, once and in order."""
    xl, xr, body = 200, 520, []
    vmax = max(r["records"] for r in runs) * 1.08
    y = 44
    for r in runs:
        lab = f"uplink cut {r['outage_s'] / 60:.0f} min · run {r['dir'].split('-')[1]}"
        body.append(text(xl - 12, y + 16, lab, anchor="end", fill=FG))
        for k, (v, col) in enumerate([(r["records"], MUTED), (r["received"], GREEN)]):
            w = (xr - xl) * v / vmax
            body.append(f'<rect x="{xl}" y="{y + k * 13}" width="{w:.1f}" height="11" fill="{col}"/>')
            body.append(text(xl + w + 8, y + k * 13 + 10, f"{v / 1e6:.1f}M", size=10, fill=FG, weight=600))
        body.append(text(xr + 80, y + 16, f"{r['missing']} missing · {r['duplicates']} twice · {r['out_of_order']} out of order",
                         size=10, fill=GREEN))
        y += 44
    body.append(f'<rect x="{xl}" y="{y + 4}" width="12" height="10" fill="{MUTED}"/>')
    body.append(text(xl + 18, y + 13, "written by the devices on the edge", size=10))
    body.append(f'<rect x="{xl + 270}" y="{y + 4}" width="12" height="10" fill="{GREEN}"/>')
    body.append(text(xl + 288, y + 13, "read back from LaserData Cloud, each once and in order", size=10))
    total = sum(r["records"] for r in runs)
    body.append(text(xl, y + 38, f"{total:,} records in {len(runs)} runs: {sum(r['missing'] for r in runs)} missing, "
                     f"{sum(r['duplicates'] for r in runs)} stored twice, {sum(r['out_of_order'] for r in runs)} out of order",
                     size=11, fill=GREEN, weight=600))
    return frame("Bar chart: in every run the records read back from LaserData Cloud equal the records written on the edge, none missing, repeated or out of order",
                 "Every record in LaserData Cloud once, in order", body)


def panel(x, w, title, sub, bars, vmax, fmt, target=None, foot=()):
    """One overview panel: header, vertical bars with values on top, optional dashed target line, footer lines."""
    top, base = 96, 232
    out = [f'<rect x="{x:.1f}" y="36" width="{w:.1f}" height="284" rx="6" fill="#102233" stroke="{GRID}"/>',
           text(x + 10, 56, title, size=11, fill=FG, weight=600), text(x + 10, 71, sub, size=9.5)]
    out.append(f'<line x1="{x + 10:.1f}" x2="{x + w - 10:.1f}" y1="{base}" y2="{base}" stroke="{GRID}"/>')
    if target is not None:
        ty = base - (base - top) * target[0] / vmax
        out.append(f'<line x1="{x + 10:.1f}" x2="{x + w - 10:.1f}" y1="{ty:.1f}" y2="{ty:.1f}" stroke="{AMBER}" stroke-dasharray="4 3"/>')
        out.append(text(x + w - 10, ty - 5, target[1], size=9, fill=AMBER, anchor="end"))
    bw = (w - 20) / len(bars)
    for i, (label, v, col) in enumerate(bars):
        bx = x + 10 + bw * i + bw * 0.15
        h = max(1.5, (base - top) * v / vmax)
        out.append(f'<rect x="{bx:.1f}" y="{base - h:.1f}" width="{bw * 0.7:.1f}" height="{h:.1f}" fill="{col}"/>')
        out.append(text(bx + bw * 0.35, base - h - 5, fmt(v), size=9.5, fill=FG, anchor="middle", weight=600))
        for j, line in enumerate(label.split("\n")):
            out.append(text(bx + bw * 0.35, base + 13 + j * 11, line, size=9, anchor="middle"))
    for j, (line, col) in enumerate(foot):
        out.append(text(x + 10, 282 + j * 14, line, size=9.5, fill=col))
    return out


def fig_glance(runs) -> str:
    """The opening chart: one panel per test section, its key measure, values labelled."""
    o10 = [r for r in runs if round(r["outage_s"] / 60) == 10]
    o30 = [r for r in runs if round(r["outage_s"] / 60) == 30]
    before = max(r["acks"]["before"]["p50_ms_median"] for r in runs)
    out_ = max(r["acks"]["outage"]["p50_ms_median"] for r in runs)
    out99 = max(r["acks"]["outage"]["p99_ms_median"] for r in runs)
    rss = lambda ph: max(r["proc"]["server"][ph]["rss_peak_mib"] for r in runs)
    total = sum(r["records"] for r in runs)
    got = sum(r["received"] for r in runs)
    cl = [r["cloud"] for r in runs if r["cloud"]]
    w, gap = 163, 12.75
    xs = [i * (w + gap) for i in range(5)]
    body = []
    body += panel(xs[0], w, "1 · Device writes", "median ack on the edge",
                  [("uplink\nup", before, GREEN), ("uplink\ndown", out_, GREEN)], max(before, out_) * 1.5, lambda v: f"{v:.1f} ms",
                  None, [(f"{sum(r['device_send_errors'] for r in runs)} writes failed", GREEN), (f"slowest 1%: {out99:.1f} ms", MUTED)])
    body += panel(xs[1], w, "2 · Edge memory", "edge server, peak",
                  [("before", rss("before"), GREEN), ("uplink\ndown", rss("outage"), GREEN), ("catch-\nup", rss("catch-up"), GREEN)],
                  rss("before") * 1.5, lambda v: f"{v:.0f} MiB", None,
                  [(f"while {max(r['peak_backlog_records'] for r in runs) / 1e6:.1f}M records", MUTED), ("waited on disk", MUTED)])
    body += panel(xs[2], w, "3 · Catch-up", "seconds once link is back",
                  [(f"{r['outage_s'] / 60:.0f}m\nrun {r['dir'].split('-')[1]}", r["catch_up_s"], CYAN) for r in o10 + o30],
                  max(r["catch_up_s"] for r in runs) * 1.3, lambda v: f"{v:.0f}", None,
                  [(f"peak {max(r['forward_rate_peak'] for r in o30) / 1e3:.0f}k records/s", MUTED), ("bars: minutes down, run", MUTED)])
    body += panel(xs[3], w, "4 · Every record once", f"{len(runs)} runs, in order",
                  [("written", total, MUTED), ("in cloud\nonce", got, GREEN)], total * 1.3, lambda v: f"{v / 1e6:.1f}M", None,
                  [(f"{sum(r['missing'] for r in runs)} missing, {sum(r['duplicates'] for r in runs)} twice", GREEN),
                   (f"{sum(r['out_of_order'] for r in runs)} out of order", GREEN)])
    if cl:
        body += panel(xs[4], w, "5 · LaserData Cloud", "CPU, % of one core",
                      [("catch-up\nmedian", max(c["cpu"]["catch-up"]["median_pct"] for c in cl), CYAN),
                       ("highest", max(c["cpu_max_pct"] for c in cl), CYAN)], 100, lambda v: f"{v:g}%", (100, "one core"),
                      [(f"{max(c['under_replicated_max'] for c in cl)} under-replicated", GREEN),
                       (f"{sum(c['restarts'] for c in cl)} node restarts", GREEN)])
    return frame("Results across the five tests: device writes, edge memory, catch-up, every record once, LaserData Cloud CPU",
                 "Results across the five tests", body)


def fig_acks(r) -> str:
    """Local acknowledgement time of the devices' batches, per second."""
    t0, t1 = r["t"]["start"], r["t"]["end"] + 10
    sx = lambda t: X0 + (X1 - X0) * (t - t0) / (t1 - t0)
    pts = r["series"]["acks"]
    ymax = nice(pct([p99 for _, _, p99 in pts], 0.99) * 1.4)
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = band(r, sx)
    body += yaxis(ymax, [ymax * i / 4 for i in range(5)], lambda v: f"{v:g}")
    body.append(path([(t, p99) for t, _, p99 in pts], sx, sy, CYAN, width=1.0))
    body.append(path([(t, p50) for t, p50, _ in pts], sx, sy, GREEN, width=1.6))
    body += time_axis(r, sx, t0, t1)
    body.append(f'<line x1="{X0}" x2="{X0 + 18}" y1="{Y1 + 40}" y2="{Y1 + 40}" stroke="{GREEN}" stroke-width="2.4"/>')
    body.append(text(X0 + 24, Y1 + 44, "typical batch, ms (median per second)", fill=FG))
    body.append(f'<line x1="{X0 + 300}" x2="{X0 + 318}" y1="{Y1 + 40}" y2="{Y1 + 40}" stroke="{CYAN}" stroke-width="2.4"/>')
    body.append(text(X0 + 324, Y1 + 44, "slowest 1% per second, ms", fill=FG))
    return frame("Line chart: time for the edge server to acknowledge each batch of 100 device records, before, during and after the uplink outage",
                 "Device writes on the edge: time to acknowledge a batch of 100 records (persisted)", body)


def fig_cloud_cpu(r) -> str:
    """Server CPU on each LaserData Cloud node through the run (console)."""
    t0, t1 = r["t"]["start"], r["t"]["end"] + 10
    sx = lambda t: X0 + (X1 - X0) * (t - t0) / (t1 - t0)
    ymax = nice(r["cloud"]["cpu_max_pct"] * 1.2)
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = band(r, sx)
    body += yaxis(ymax, [ymax * i / 4 for i in range(5)], lambda v: f"{v:g}%")
    cols = ["#3987e5", "#d95926", "#199e70"]
    for i, (n, pts) in enumerate(r["cloud"]["series"].items()):
        body.append(path([(t, v) for t, v, _ in pts], sx, sy, cols[i % 3], width=1.4))
        role = "leader" if pts[-1][2] == "l" else "follower"
        body.append(f'<line x1="{X0 + i * 170}" x2="{X0 + i * 170 + 18}" y1="{Y1 + 40}" y2="{Y1 + 40}" stroke="{cols[i % 3]}" stroke-width="2.4"/>')
        body.append(text(X0 + i * 170 + 24, Y1 + 44, f"node {n} ({role})", fill=FG))
    if r["t"]["caught_up"]:
        x = sx(r["t"]["restore"])
        body.append(text(x + 6, Y0 + 32, "backlog arriving", fill=CYAN))
    body += time_axis(r, sx, t0, t1)
    return frame("Line chart: Laser Streams server CPU on each of the three LaserData Cloud nodes before, during and after the uplink outage and while the backlog arrives",
                 "LaserData Cloud: Laser Streams server CPU per node (% of one core)", body)


def fig_setup(r) -> str:
    """The setup: devices, the open-source Apache Iggy server and the forwarder on the edge VM; the uplink; the cluster."""
    W, H = 900, 300
    env = r["env"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 2}" height="{H * 2}" viewBox="0 0 {W} {H}" role="img" '
         f'aria-label="Setup: an Arm edge VM with devices, an open-source {edge_name(r)} server and a forwarder on the Laser SDK, connected over the uplink to a three-node LaserData Cloud cluster">',
         f'<rect width="{W}" height="{H}" fill="{BG}"/>']
    box = lambda x, y, w, h, stroke: f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="#0F2030" stroke="{stroke}" stroke-width="1.5"/>'
    o.append(box(24, 30, 500, 240, GRID))
    o.append(sans(40, 54, f"Edge site: Google Cloud Arm VM ({env['edge_machine']}, 2 vCPU)", size=13, fill=MUTED))
    for i, (title, sub) in enumerate([("Devices", f"{r['rate']:,} records/s"), (f"{edge_name(r)}", "open source, on disk"),
                                      ("Forwarder", f"Laser SDK {r['env']['laser_sdk']}")]):
        x = 44 + i * 160
        o.append(box(x, 120, 140, 80, GREEN if i == 1 else CYAN))
        o.append(sans(x + 70, 152, title, size=13, anchor="middle", weight=600))
        o.append(sans(x + 70, 174, sub, size=11, fill=MUTED, anchor="middle", weight=400))
        if i < 2:
            o.append(f'<path d="M{x + 142} 160 L{x + 158} 160" stroke="{FG}" stroke-width="1.5" marker-end="url(#a)"/>')
    o.insert(2, f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 z" fill="{FG}"/></marker></defs>')
    o.append(f'<path d="M506 160 L640 160" stroke="{AMBER}" stroke-width="2" stroke-dasharray="6 5" marker-end="url(#a)"/>')
    o.append(sans(573, 146, "uplink", size=12, fill=AMBER, anchor="middle"))
    o.append(sans(573, 184, "cut for 10 or 30 min", size=11, fill=AMBER, anchor="middle", weight=400))
    o.append(box(646, 30, 230, 240, GRID))
    o.append(sans(662, 54, "LaserData Cloud, us-central1", size=13, fill=MUTED))
    for i in range(3):
        o.append(box(668, 76 + i * 62, 186, 50, GREEN))
        o.append(sans(761, 106 + i * 62, f"Large node {i + 1}", size=12, anchor="middle", weight=600))
    o.append("</svg>")
    return "\n".join(o)


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    runs = [load_run(Path(p)) for p in sys.argv[2:]]
    for r in runs:
        tag = f"{r['label']}-{r['dir']}"
        (out / f"blog-edge-backlog-{tag}.svg").write_text(fig_backlog(r))
        (out / f"blog-edge-server-{tag}.svg").write_text(fig_server(r))
        (out / f"blog-edge-acks-{tag}.svg").write_text(fig_acks(r))
        if r["cloud"]:
            (out / f"blog-edge-cloud-cpu-{tag}.svg").write_text(fig_cloud_cpu(r))
    (out / "blog-edge-glance.svg").write_text(fig_glance(runs))
    (out / "blog-edge-records.svg").write_text(fig_records(runs))
    (out / "blog-edge-setup.svg").write_text(fig_setup(runs[0]))
    slim = [{k: ({kk: vv for kk, vv in v.items() if kk != "series"} if k == "cloud" and v else v) for k, v in r.items() if k != "series"} for r in runs]
    (out / "numbers.json").write_text(json.dumps(slim, indent=2))
    for r in slim:
        print(r["label"], r["dir"], {k: r[k] for k in ("records", "outage_s", "peak_backlog_records", "catch_up_s",
                                                       "forward_rate_median_catch_up", "missing", "duplicates", "out_of_order",
                                                       "device_send_errors", "disk_peak_mib", "backlog_disk_per_data")})


if __name__ == "__main__":
    main()
