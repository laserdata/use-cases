"""Server-side chart and numbers for one run, from the LaserData Cloud console recording.

Draws one SVG with two panels on the same timeline (dark website palette):
  top     Laser Streams server CPU per node (% of one core)
  bottom  disk used per node, above its level at the start of the run (GiB)
Run phases are shaded and fault times (kills, network drops) are ticks under the CPU panel, so the load
and the faults are visible next to the server's response. Replication health and restarts are stated on
the chart and written to <out>/<prefix>-server.json. Server memory is not drawn (see the engineering doc).

Every number comes from console.csv and the run's own events files; nothing is typed in by hand.

Usage: python3 cloud/server_figures.py <kind> <run dir> <out dir>
  kind = outbox | metering | fraud | bid | views | edge | stopped   (how to read phases and faults from the run dir)
The run dir must hold console.csv (cloud/console_recorder.js columns) for the run window.
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from pathlib import Path

BG, FG, MUTED, GRID = "#0A1722", "#E6EBF3", "#93A0B6", "#24344A"
GREEN, CYAN, AMBER, RED = "#8CC63F", "#52EAFD", "#F6B94A", "#F2726B"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
NODE = {"1": "#3987e5", "2": "#d95926", "3": "#199e70"}
W, H = 916, 520
X0, X1 = 70, 840
CPU_Y0, CPU_Y1 = 64, 214
TICK_Y = 236
DISK_Y0, DISK_Y1 = 290, 440


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=11, fill=MUTED, anchor="start", weight=400, extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" '
            f'style="font:{weight} {size}px {MONO};fill:{fill}{extra}">{esc(s)}</text>')


def nice(v: float) -> float:
    for s in (1, 2, 4, 8, 10, 20, 40, 60, 80, 100, 120, 160, 200):
        if v <= s:
            return float(s)
    return float(int(v / 100 + 1) * 100)


def events(d: Path, name: str = "events.jsonl") -> list[dict]:
    f = d / name
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []


# ---- phases and faults per kind -------------------------------------------------------------------

def spec_outbox(d: Path, t0: float, t1: float) -> dict:
    ev = events(d)
    ph = [e for e in ev if e.get("event") == "phase"]
    w = next((e["t"] for e in ph if e.get("phase") == "writing"), t0)
    wd = next((e["t"] for e in ev if e.get("event") == "writers_done"), None)
    bands = [(w, wd or t1, "orders written")] if wd else []
    drops = [(e["t"], next((r["t"] for r in ev if r.get("event") == "network_restored" and r["t"] >= e["t"]), e["t"]))
             for e in ev if e.get("event") == "network_drop"]
    ticks = {"relay crashed": [e["t"] for e in ev if e.get("event") == "relay_killed"
                               or (e.get("event") == "process_exited" and e.get("role") == "relay" and e.get("code") == -6)],
             "application crashed": [e["t"] for e in ev if e.get("event") == "writer_killed"]}
    counts = {}
    vf = d / "verify.json"
    if vf.exists():  # the blog's fault counts come from verify.json; the legend uses the same counts
        v = json.loads(vf.read_text())
        v = v.get("verify", v)
        counts = {"relay crashed": v["relay_kills"] + v["relay_aborts_after_send"], "application crashed": v["writer_kills"],
                  "network to cluster dropped": v["network_drops"]}
    return {"bands": bands, "ticks": ticks, "spans": {"network to cluster dropped": drops}, "counts": counts}


def spec_metering(d: Path, t0: float, t1: float) -> dict:
    ev = events(d)
    cuts = [(e["t"], next((r["t"] for r in ev if r.get("event") == "network_restored" and r["t"] >= e["t"]), e["t"]))
            for e in ev if e.get("event") == "network_cut"]
    s = next((e["t"] for e in ev if e.get("event") == "emitter_start"), t0)
    done = next((e["t"] for e in ev if e.get("event") == "emitter_done"), None)
    return {"bands": [(s, done, "usage events sent")] if done else [],
            "ticks": {"meter killed": [e["t"] for e in ev if e.get("event") == "meter_killed"],
                      "gateway killed": [e["t"] for e in ev if e.get("event") == "emitter_killed"]},
            "spans": {"network to cluster cut": cuts},
            "disk": False}  # disk on this cluster also held other runs' streams, so only CPU is drawn


def spec_fraud(d: Path, t0: float, t1: float) -> dict:
    b = json.loads((d / "burst.json").read_text())
    start = int((d / "start_ns").read_text().strip()) / 1e9
    sched = b["schedule"]
    bands = []
    for i, (a, rate) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else b["duration_s"]
        if rate > sched[0][1]:
            bands.append((start + a, start + e, f"{rate / sched[0][1]:g}x burst"))
    rp = b["replay"]
    bands.append((start + rp["started_s"], start + rp["started_s"] + rp["catch_up_seconds"], "backfill"))
    return {"bands": bands, "ticks": {}, "spans": {}}


def spec_bid(d: Path, t0: float, t1: float) -> dict:
    """bid-stream-ingest: the traffic peak and the ad-event replay, from peak.json."""
    b = json.loads((d / "peak.json").read_text())
    start = int((d / "start_ns").read_text().strip()) / 1e9
    sched = b["schedule"]
    bands = []
    for i, (a, rate) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else b["duration_s"]
        if rate > sched[0][1]:
            bands.append((start + a, start + e, f"{rate / sched[0][1]:g}x peak"))
    rp = b.get("events_replay") or {}
    if rp.get("catch_up_seconds"):
        bands.append((start + rp["started_s"], start + rp["started_s"] + rp["catch_up_seconds"], "event replay"))
    # the run's own window: before time zero the previous run's stream is being deleted, and after the last
    # request this run's stream is deleted (cleanup, not load)
    return {"bands": bands, "ticks": {}, "spans": {}, "t_from": start - 5, "t_to": start + b["duration_s"] + 5}


def run_t0(d: Path) -> float:
    """The run's time zero: env.json t0_ns (the start_ns marker of older runs before it was folded in)."""
    e = json.loads((d / "env.json").read_text())
    if e.get("t0_ns"):
        return int(e["t0_ns"]) / 1e9
    return int((d / "start_ns").read_text().strip()) / 1e9


def spec_views(d: Path, t0: float, t1: float) -> dict:
    """inventory-pricing-status: the sale-day spike is shaded, each view's rebuild (killed to caught up)
    is shaded, and each kill is a tick. The window is the run's own (time zero to the last change + 5 s):
    before it the previous run's stream is deleted, after it this run's stream is (cleanup, not load)."""
    r = json.loads((d / "sale.json").read_text())
    start = run_t0(d)
    sched = r["schedule"]
    bands = []
    for i, (a, rate) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else r["duration_s"]
        if rate > sched[0][1]:
            bands.append((start + a, start + e, f"{rate / sched[0][1]:g}x spike"))
    ev = events(d)
    kills = [e for e in ev if e.get("event") == "view_killed"]
    for k in kills:
        done = [e["t"] for e in ev if e.get("event") == "view_caught_up" and e.get("view") == k["view"] and e["t"] >= k["t"]]
        if done:
            bands.append((k["t"], max(done), f"{k['view']} rebuild"))
    return {"bands": bands, "ticks": {"view killed": [k["t"] for k in kills]}, "spans": {},
            "t_from": start - 5, "t_to": start + r["duration_s"] + 5}


def spec_views_ramp(d: Path, t0: float, t1: float) -> dict:
    """inventory-pricing-status ramp: each rate step is a band; the window ends 10 s after the last
    second a change was made (latency-seconds.csv), before the stream is deleted."""
    r = json.loads((d / "ramp.json").read_text())
    start = run_t0(d)
    last = max(int(x["second"]) for x in csv.DictReader(open(d / "latency-seconds.csv")))
    sched = r["schedule"]
    bands = []
    for i, (a, rate) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else r["duration_s"]
        if a <= last:
            bands.append((start + a, start + min(e, last + 1), f"{rate:,.0f}/s"))
    return {"bands": bands, "ticks": {}, "spans": {}, "t_from": start - 5, "t_to": start + last + 10}


def spec_none(d: Path, t0: float, t1: float) -> dict:
    return {"bands": [], "ticks": {}, "spans": {}}


SPECS = {"outbox": spec_outbox, "metering": spec_metering, "fraud": spec_fraud, "bid": spec_bid, "views": spec_views, "views-ramp": spec_views_ramp, "edge": spec_none, "stopped": spec_none}


# ---- data ----------------------------------------------------------------------------------------

def load_console(f: Path) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    for r in csv.DictReader(open(f)):
        by.setdefault(r["node"], []).append(r)
    for v in by.values():
        v.sort(key=lambda r: float(r["t"]))
    return by


def numbers(by: dict[str, list[dict]], bands) -> dict:
    allr = [r for v in by.values() for r in v]
    cpu = lambda rs: [float(r["iggy_cpu"]) for r in rs if r.get("iggy_cpu") not in (None, "")]
    out = {"nodes": len(by), "samples": len(allr),
           "t_start": min(float(r["t"]) for r in allr), "t_end": max(float(r["t"]) for r in allr),
           "cpu_max_pct": round(max(cpu(allr)), 1),
           "cpu_median_pct": round(statistics.median(cpu(allr)), 1),
           "under_replicated_max": max(int(float(r["under_repl"] or 0)) for r in allr),
           "below_quorum_max": max(int(float(r["below_quorum"] or 0)) for r in allr),
           "restarts": sum(len({(r["pid"], r["start_time"]) for r in v}) - 1 for v in by.values()),
           "per_node": {}}
    for n, v in sorted(by.items()):
        d0 = float(v[0]["disk_used_mib"])
        out["per_node"][n] = {"cpu_max_pct": round(max(cpu(v)), 1),
                              "disk_growth_gib": round((max(float(r["disk_used_mib"]) for r in v) - d0) / 1024, 2),
                              "written_gib": round((float(v[-1]["written_mib"]) - float(v[0]["written_mib"])) / 1024, 2),
                              "role_end": "leader" if v[-1]["role"] == "l" else "follower"}
    for a, b, name in bands:
        rs = [r for r in allr if a <= float(r["t"]) <= b]
        if rs:
            out.setdefault("cpu_max_pct_in", {})[name] = round(max(cpu(rs)), 1)
    return out


# ---- chart ---------------------------------------------------------------------------------------

def path(points, sx, sy, color, width=1.6):
    d = " ".join(("M" if i == 0 else "L") + f"{sx(t):.1f} {sy(v):.1f}" for i, (t, v) in enumerate(points))
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"/>'


def smooth(pts, window=30.0):
    """30-second trailing mean, so the CPU lines stay readable; the peak on the chart's footer is the raw maximum."""
    out, j, acc = [], 0, 0.0
    for i, (t, v) in enumerate(pts):
        acc += v
        while pts[j][0] < t - window:
            acc -= pts[j][1]
            j += 1
        out.append((t, acc / (i - j + 1)))
    return out


def chart(by, spec, num, title, label) -> str:
    disk = spec.get("disk", True)
    H = 520 if disk else 340
    AX_Y = (DISK_Y1 if disk else TICK_Y + 24) + 16
    t0, t1 = num["t_start"], num["t_end"]
    sx = lambda t: X0 + (X1 - X0) * (t - t0) / (t1 - t0)
    cmax = nice(num["cpu_max_pct"] * 1.15)
    dvals = {n: [(float(r["t"]), (float(r["disk_used_mib"]) - float(v[0]["disk_used_mib"])) / 1024) for r in v] for n, v in by.items()}
    dmax = nice(max([x for s in dvals.values() for _, x in s] + [0.5]) * 1.15)
    cy = lambda v: CPU_Y1 - (CPU_Y1 - CPU_Y0) * v / cmax
    dy = lambda v: DISK_Y1 - (DISK_Y1 - DISK_Y0) * max(v, 0) / dmax
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 2}" height="{H * 2}" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(label)}">',
         f'<rect width="{W}" height="{H}" fill="{BG}"/>',
         text(20, 26, title.upper(), weight=600, extra=";letter-spacing:.06em", fill=FG)]
    for a, b, name in spec["bands"]:
        for y0, y1 in ((CPU_Y0, CPU_Y1), (DISK_Y0, DISK_Y1))[:2 if disk else 1]:
            o.append(f'<rect x="{sx(a):.1f}" y="{y0}" width="{max(sx(b) - sx(a), 1):.1f}" height="{y1 - y0}" fill="{AMBER}" opacity=".10"/>')
        o.append(text((sx(a) + sx(b)) / 2, CPU_Y0 + 13, name, anchor="middle", fill=AMBER, size=10))
    for name, spans in spec["spans"].items():
        for a, b in spans:
            for y0, y1 in ((CPU_Y0, CPU_Y1), (DISK_Y0, DISK_Y1))[:2 if disk else 1]:
                o.append(f'<rect x="{sx(a):.1f}" y="{y0}" width="{max(sx(b) - sx(a), 1.5):.1f}" height="{y1 - y0}" fill="{RED}" opacity=".18"/>')
    # panels
    o.append(text(X0, CPU_Y0 - 10, "Laser Streams server CPU per node, % of one core (30-second average)", fill=FG, size=11))
    for i in range(5):
        v = cmax * i / 4
        o.append(f'<line x1="{X0}" x2="{X1}" y1="{cy(v):.1f}" y2="{cy(v):.1f}" stroke="{GRID}"/>')
        o.append(text(X0 - 8, cy(v) + 4, f"{v:g}%", anchor="end"))
    if disk:
        o.append(text(X0, DISK_Y0 - 10, "Disk used per node, above its level at the start (GiB)", fill=FG, size=11))
    for i in range(5 if disk else 0):
        v = dmax * i / 4
        o.append(f'<line x1="{X0}" x2="{X1}" y1="{dy(v):.1f}" y2="{dy(v):.1f}" stroke="{GRID}"/>')
        o.append(text(X0 - 8, dy(v) + 4, f"{v:g}", anchor="end"))
    for n, v in sorted(by.items()):
        col = NODE.get(n, CYAN)
        o.append(path(smooth([(float(r["t"]), float(r["iggy_cpu"])) for r in v]), sx, cy, col, 1.5))
        if disk:
            o.append(path(dvals[n], sx, dy, col, 1.8))
    # fault ticks
    tick_cols = [RED, CYAN, AMBER]
    lx = X0
    for i, (name, ts) in enumerate(spec["ticks"].items()):
        if not ts:
            continue
        col = tick_cols[i % len(tick_cols)]
        y = TICK_Y + i * 8 - 6
        for t in ts:
            o.append(f'<line x1="{sx(t):.1f}" x2="{sx(t):.1f}" y1="{y}" y2="{y + 6}" stroke="{col}" stroke-width="1.4"/>')
    # time axis (minutes)
    mins = (t1 - t0) / 60
    step = next(s for s in (1, 2, 5, 10, 15, 30, 60) if mins / s <= 10)
    for m in range(0, int(mins) + 1, step):
        o.append(text(sx(t0 + m * 60), AX_Y, f"{m} min", anchor="middle", size=10))
    # legend
    y = H - 30
    x = X0
    for n in sorted(by):
        o.append(f'<line x1="{x}" x2="{x + 16}" y1="{y - 4}" y2="{y - 4}" stroke="{NODE.get(n, CYAN)}" stroke-width="2.4"/>')
        o.append(text(x + 21, y, f"node {n}", fill=FG, size=10))
        x += 78
    for i, (name, ts) in enumerate(spec["ticks"].items()):
        if ts:
            col = tick_cols[i % len(tick_cols)]
            o.append(f'<line x1="{x}" x2="{x}" y1="{y - 9}" y2="{y + 1}" stroke="{col}" stroke-width="1.6"/>')
            lab = f"{name} ({spec.get('counts', {}).get(name, len(ts))})"
            o.append(text(x + 6, y, lab, fill=FG, size=10))
            x += 16 + 7 * len(lab)
    for name, spans in spec["spans"].items():
        if spans:
            o.append(f'<rect x="{x}" y="{y - 10}" width="10" height="10" fill="{RED}" opacity=".45"/>')
            lab = f"{name} ({spec.get('counts', {}).get(name, len(spans))})"
            o.append(text(x + 15, y, lab, fill=FG, size=10))
            x += 24 + 7 * len(lab)
    health = (f"{num['under_replicated_max']} under-replicated partitions · {num['below_quorum_max']} below quorum · "
              f"{num['restarts']} server restarts · highest single CPU reading {num['cpu_max_pct']:g}% of one core")
    o.append(text(X0, H - 10, health, fill=GREEN, size=10))
    o.append("</svg>")
    return "".join(o)


def main() -> None:
    kind, d, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    prefix = sys.argv[4] if len(sys.argv) > 4 else f"blog-{kind}-server"
    out.mkdir(parents=True, exist_ok=True)
    by = load_console(d / "console.csv")
    t0 = min(float(r["t"]) for v in by.values() for r in v)
    t1 = max(float(r["t"]) for v in by.values() for r in v)
    spec = SPECS[kind](d, t0, t1)
    if "t_from" in spec:  # keep only the run's own window
        by = {k: [r for r in v if spec["t_from"] <= float(r["t"]) <= spec["t_to"]] for k, v in by.items()}
        t0 = min(float(r["t"]) for v in by.values() for r in v)
        t1 = max(float(r["t"]) for v in by.values() for r in v)
    spec["bands"] = [(max(a, t0), min(b, t1), n) for a, b, n in spec["bands"] if b > t0 and a < t1]
    num = numbers(by, spec["bands"])
    num["source"] = str(d)
    num["faults"] = ({k: len(v) for k, v in spec["ticks"].items()} | {k: len(v) for k, v in spec["spans"].items()}
                     | spec.get("counts", {}))
    titles = {"outbox": "LaserData Cloud server through relay and application crashes",
              "metering": "LaserData Cloud server through meter, gateway and network faults",
              "fraud": "LaserData Cloud server through the 2x burst and the backfill",
              "bid": "LaserData Cloud server through the traffic peak and the event replay",
              "views": "LaserData Cloud server through the sale-day spike and two view rebuilds"}
    label = ("Two line charts on one timeline: Laser Streams server CPU per node, and disk used per node above its start, "
             "for each of the three LaserData Cloud nodes, with the run's phases shaded and every fault marked")
    (out / f"{prefix}.svg").write_text(chart(by, spec, num, titles.get(kind, "LaserData Cloud server per node"), label))
    (out / f"{prefix}.json").write_text(json.dumps(num, indent=2))
    print(json.dumps(num, indent=2))


if __name__ == "__main__":
    main()
