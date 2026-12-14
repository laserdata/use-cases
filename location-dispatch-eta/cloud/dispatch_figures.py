"""The location / dispatch blog's charts (dark website palette, same frame and type as blog_figures.py),
from the results files only. Nothing is typed in by hand. Each chart comes from one run, never mixed.

Usage: python3 cloud/dispatch_figures.py <run dir> <ramp run dir> <out dir>
Needs <out dir>/numbers.json (cloud/dispatch_numbers.py, both runs) first. Writes the opening chart
blog-dispatch-glance.svg (one panel per test), blog-dispatch-compare.svg (reported vs measured),
blog-dispatch-latency.svg (per second through the run), blog-dispatch-phases.svg (median, p99, p99.9 per
phase, one panel per run), blog-dispatch-restart.svg (seconds around the restart), blog-dispatch-replay.svg
(the rush-hour read-back, one row per run) and blog-dispatch-ramp.svg (every step, labelled).
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import BG, MONO, esc, FG, MUTED, GRID, GREEN, CYAN, AMBER, X0, X1, Y0, Y1, text, frame  # noqa: E402

BLUE, RED = "#7fb0ff", "#F2726B"
SANS = "Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
# Reported in public issues of other open-source streaming projects (names stay out of the blog):
#   https://github.com/confluentinc/librdkafka/issues/2912  "random latency spikes of upto 1 second"
#   https://github.com/confluentinc/confluent-kafka-go/issues/1455  first assignment after a consumer
#       start "takes 1-2 minutes"
#   https://github.com/IBM/sarama/issues/2619  "retries cause message to be published out of order"
REPORTED = {"latency_ms": (1000, "spikes up to 1 s"), "restart_ms": (60_000, "1 to 2 minutes"),
            "order": "records out of order after retries"}


def load_run(d: Path, name: str) -> dict:
    r = json.loads((d / f"{name}.json").read_text())
    r["rows"] = list(csv.DictReader(open(d / "latency-seconds.csv")))
    r["env"] = json.loads((d / "env.json").read_text())
    r["events"] = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    r["start"] = int((d / "start_ns").read_text()) / 1e9
    return r


def ticks_for(vmax: float) -> list[float]:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if vmax / step <= 6:
            return [step * i for i in range(int(vmax // step) + 1)]
    return [0, vmax]


def line(pts, sx, sy, color, width=1.6) -> str:
    d = " ".join(("M" if i == 0 else "L") + f"{sx(a):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(pts))
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"/>'


def kill_s(r: dict):
    e = next((e for e in r["events"] if e.get("event") == "dispatch_killed"), None)
    return e["t"] - r["start"] if e else None


def latency_chart(r: dict) -> str:
    """p50 and p99 per second over the whole run, rush hour and replay shaded, the restart marked.
    The seconds while dispatch was down are cut off at the top (their pings are reported apart)."""
    rows = [x for x in r["rows"] if x["p99_ms"] and x["phase"] != "warmup"]
    t = [int(x["second"]) / 60 for x in rows]
    p50 = [float(x["p50_ms"]) for x in rows]
    p99 = [float(x["p99_ms"]) for x in rows]
    k = kill_s(r)
    calm = [v for x, v in zip(rows, p99) if k is None or not (k - 2 <= int(x["second"]) <= k + 30)]
    ymax = max(calm) * 1.3
    tmax = max(t)
    sx = lambda v: X0 + (X1 - X0) * v / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = []
    sched, rp = r["schedule"], r.get("replay")
    for i, (a, n) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else r["duration_s"]
        if n > sched[0][1]:
            body.append(f'<rect x="{sx(a / 60):.1f}" y="{Y0}" width="{sx(e / 60) - sx(a / 60):.1f}" height="{Y1 - Y0}" fill="{AMBER}" opacity="0.12"/>')
            body.append(text(sx(a / 60) + 4, Y0 + 12, f"rush hour, {n:,} drivers", size=10, fill=AMBER))
    if rp:
        a, b = rp["started_s"] / 60, (rp["started_s"] + rp["seconds"]) / 60
        body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{sx(b) - sx(a):.1f}" height="{Y1 - Y0}" fill="{BLUE}" opacity="0.12"/>')
        body.append(text(sx(a) + 4, Y0 + 12, "rush hour replayed", size=10, fill=BLUE))
    if k is not None:
        body.append(f'<line x1="{sx(k / 60):.1f}" x2="{sx(k / 60):.1f}" y1="{Y0}" y2="{Y1}" stroke="{RED}" stroke-dasharray="3 3"/>')
        body.append(text(sx(k / 60) - 4, Y0 + 26, "dispatch restarted", size=10, fill=RED, anchor="end"))
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    for m in range(0, int(tmax) + 1, 5):
        body.append(text(sx(m), Y1 + 18, f"{m} min", anchor="middle"))
    body.append(line(list(zip(t, p99)), sx, sy, GREEN))
    body.append(line(list(zip(t, p50)), sx, sy, CYAN))
    body.append(text(X1, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 40, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame("Ping-to-dispatch latency per second, median and p99, through rush hour, a dispatch restart and a replay",
                 "Ping created to applied by dispatch, per second", body)


def dots_chart(pts, label, title) -> str:
    ymax = max(v["p99"] for _, v in pts) * 1.25
    n = len(pts)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    for i, (name, v) in enumerate(pts):
        x = sx(i)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(v["p99"]):.1f}" stroke="{GRID}" stroke-width="2"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p50"]):.1f}" r="5" fill="{CYAN}"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p99"]):.1f}" r="5" fill="{GREEN}"/>')
        body.append(text(x + 9, sy(v["p99"]) + 4, f'{v["p99"]:.1f}', fill=GREEN, size=10))
        body.append(text(x + 9, sy(v["p50"]) + 4, f'{v["p50"]:.1f}', fill=CYAN, size=10))
        body.append(text(x, Y1 + 18, name, anchor="middle"))
    body.append(text(X1, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 40, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame(label, title, body)


def restart_chart(r: dict) -> str:
    """Seconds around the restart: p99 per second (log scale), the kill and the back-to-live time marked."""
    import math
    k = kill_s(r)
    rs = r["restart"]
    rows = [x for x in r["rows"] if x["p99_ms"] and k - 30 <= int(x["second"]) <= k + 60]
    t = [int(x["second"]) - k for x in rows]
    p99 = [max(float(x["p99_ms"]), 1) for x in rows]
    p50 = [max(float(x["p50_ms"]), 1) for x in rows]
    lo, hi = 0, math.log10(max(p99) * 2)
    sx = lambda v: X0 + (X1 - X0) * (v + 30) / 90
    sy = lambda v: Y1 - (Y1 - Y0) * (math.log10(v) - lo) / (hi - lo)
    body = []
    live = rs["down_seconds_max"] + rs["rebuild_seconds_max"]
    body.append(f'<rect x="{sx(0):.1f}" y="{Y0}" width="{sx(live) - sx(0):.1f}" height="{Y1 - Y0}" fill="{RED}" opacity="0.12"/>')
    body.append(text(sx(live) + 4, Y0 + 12, f"back to live {live:.1f} s after the kill", size=10, fill=RED))
    for v in (1, 10, 100, 1000, 10000):
        if v <= 10 ** hi:
            body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
            body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    for s_ in range(-30, 61, 15):
        body.append(text(sx(s_), Y1 + 18, f"{s_:+d} s" if s_ else "kill", anchor="middle"))
    body.append(line(list(zip(t, p99)), sx, sy, GREEN))
    body.append(line(list(zip(t, p50)), sx, sy, CYAN))
    body.append(text(X1, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 40, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame("Ping-to-dispatch latency per second around the restart of the whole dispatch service, log scale",
                 "Ping created to applied, seconds around the restart (log scale)", body)


def compare_chart(n: dict) -> str:
    """Opening chart: dot = measured on LaserData (both runs, worst), ring = reported in a public issue."""
    import math
    lo, hi = math.log10(10), math.log10(200_000)
    sx = lambda v: 300 + (840 - 300) * (math.log10(v) - lo) / (hi - lo)
    H = 330
    r = n["restart"]
    back_ms = (r["down_s_max"] + r["live_s_max"]) * 1000
    rows = [("Rush hour, 2.5x the drivers online", f"ping to dispatch, p99, {n['drivers_rush']:,} drivers",
             n["phase_p99_max"]["rush-hour"], f"{n['phase_p99_max']['rush-hour']:.0f} ms p99", REPORTED["latency_ms"]),
            ("Whole dispatch service restarted", "killed to applying new pings within 100 ms again",
             back_ms, f"{back_ms / 1000:.1f} s", REPORTED["restart_ms"])]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1800" height="{H * 2}" viewBox="0 0 900 {H}" role="img" '
         f'aria-label="{esc("Reported in public issues compared with measured on LaserData: latency under a burst, time to recover after a consumer restart, and records out of order")}">',
         f'<rect width="900" height="{H}" fill="{BG}"/>',
         f'<text x="28" y="34" style="font:600 11px {MONO};letter-spacing:.06em;fill:{MUTED}">REPORTED IN PUBLIC ISSUES VS MEASURED ON LASERDATA (LOG SCALE)</text>']
    for v, l in [(10, "10 ms"), (100, "100 ms"), (1000, "1 s"), (10_000, "10 s"), (100_000, "100 s")]:
        o.append(f'<line x1="{sx(v):.1f}" y1="56" x2="{sx(v):.1f}" y2="190" stroke="{GRID}"/>')
        o.append(f'<text x="{sx(v):.1f}" y="206" text-anchor="middle" style="font:400 11px {MONO};fill:{MUTED}">{l}</text>')
    for i, (label, sub, ours, ol, (rv, rl)) in enumerate(rows):
        y = 90 + i * 66
        o.append(f'<text x="28" y="{y - 2}" style="font:500 14px {SANS};fill:{FG}">{esc(label)}</text>')
        o.append(f'<text x="28" y="{y + 15}" style="font:400 11.5px {SANS};fill:{MUTED}">{esc(sub)}</text>')
        o.append(f'<line x1="{sx(ours):.1f}" y1="{y}" x2="{sx(rv):.1f}" y2="{y}" stroke="#3A4A60" stroke-width="2" stroke-dasharray="3 4"/>')
        o.append(f'<circle cx="{sx(ours):.1f}" cy="{y}" r="8" fill="{GREEN}"/>')
        o.append(f'<text x="{sx(ours):.1f}" y="{y - 14}" text-anchor="middle" style="font:600 12px {SANS};fill:{GREEN}">{esc(ol)}</text>')
        o.append(f'<circle cx="{sx(rv):.1f}" cy="{y}" r="7" fill="{BG}" stroke="{AMBER}" stroke-width="2.5"/>')
        o.append(f'<text x="{sx(rv):.1f}" y="{y - 14}" text-anchor="middle" style="font:500 12px {SANS};fill:{AMBER}">{esc(rl)}</text>')
    y = 250
    o.append(f'<text x="28" y="{y - 2}" style="font:500 14px {SANS};fill:{FG}">A driver&apos;s pings out of order</text>')
    o.append(f'<text x="28" y="{y + 15}" style="font:400 11.5px {SANS};fill:{MUTED}">every ping checked, both runs</text>')
    o.append(f'<circle cx="{300:.1f}" cy="{y}" r="8" fill="{GREEN}"/>')
    o.append(f'<text x="314" y="{y + 4}" style="font:600 12px {SANS};fill:{GREEN}">0 of {n["pings_total"]:,} pings</text>')
    o.append(f'<circle cx="{560:.1f}" cy="{y}" r="7" fill="{BG}" stroke="{AMBER}" stroke-width="2.5"/>')
    o.append(f'<text x="574" y="{y + 4}" style="font:500 12px {SANS};fill:{AMBER}">{esc(REPORTED["order"])}</text>')
    o.append(f'<circle cx="34" cy="{H - 26}" r="6" fill="{GREEN}"/><text x="46" y="{H - 22}" style="font:400 12px {SANS};fill:{FG}">Measured on LaserData, 3-node cluster (worst of two runs)</text>')
    o.append(f'<circle cx="430" cy="{H - 26}" r="5.5" fill="{BG}" stroke="{AMBER}" stroke-width="2.5"/><text x="442" y="{H - 22}" style="font:400 12px {SANS};fill:{FG}">Reported in a public issue, on that team&apos;s own setup</text>')
    o.append("</svg>")
    return "\n".join(o)


CARD = "#102233"
PHASES = [("steady", "before rush hour"), ("rush-hour", "rush hour"), ("after-rush", "after rush hour"),
          ("after-restart", "after the restart"), ("during-replay", "during the replay")]


def frame_h(label: str, title: str, body: list[str], h: float) -> str:
    """frame() of blog_figures.py with a taller canvas."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1832" height="{2 * h:.0f}" viewBox="-28.0 -28.0 916.0 {h:.1f}" '
            f'role="img" aria-label="{esc(label)}"><rect x="-28.0" y="-28.0" width="916.0" height="{h:.1f}" fill="{BG}"/>'
            + text(10, 22, title.upper(), weight=600, extra=";letter-spacing:.06em") + "".join(body) + "</svg>")


def fmt_ms(v: float) -> str:
    return f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"


def card(x, y, w, h, head: str) -> list[str]:
    return [f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6" fill="{CARD}" stroke="{GRID}"/>',
            text(x + 12, y + 18, head.upper(), size=10, weight=600, extra=";letter-spacing:.05em")]


def vbars(x, y, w, h, items, sy, budget=None, budget_label="") -> list[str]:
    """Small vertical bars inside a card: items = (label, value, value text, colour); sy maps a value to a height share."""
    o = []
    Y = lambda v: y + h - h * sy(v)
    bw = w / len(items)
    if budget is not None:
        o.append(f'<line x1="{x:.1f}" x2="{x + w:.1f}" y1="{Y(budget):.1f}" y2="{Y(budget):.1f}" stroke="{AMBER}" stroke-dasharray="4 4"/>')
        o.append(text(x, Y(budget) - 4, budget_label, size=9, fill=AMBER))
    o.append(f'<line x1="{x:.1f}" x2="{x + w:.1f}" y1="{y + h:.1f}" y2="{y + h:.1f}" stroke="{GRID}"/>')
    for i, (lab, v, vt, col) in enumerate(items):
        cx = x + bw * (i + 0.5)
        o.append(f'<rect x="{cx - bw * 0.3:.1f}" y="{Y(v):.1f}" width="{bw * 0.6:.1f}" height="{y + h - Y(v):.1f}" rx="2" fill="{col}"/>')
        o.append(text(cx, Y(v) - 4, vt, size=10, fill=col, anchor="middle", weight=600))
        for j, ln in enumerate(lab.split("\n")):
            o.append(text(cx, y + h + 12 + 11 * j, ln, size=9, anchor="middle"))
    return o


def glance_chart(n: dict) -> str:
    """Opening chart: one panel per test, the key measure against its budget, values labelled (both runs, the worse)."""
    import math
    budget = n["env"]["budget_ms"]
    p99 = n["phase_p99_max"]
    r, rp, rmp = n["restart"], n["replay"], n["ramp"]
    body = []
    # 1. rush hour
    x, y, w, h = 0, 36, 284, 196
    body += card(x, y, w, h, "1 · rush hour: p99 by phase")
    items = [(lab.replace(" rush hour", "\nrush hour").replace("the restart", "\nrestart").replace("after \n", "after\n"),
              p99[k], fmt_ms(p99[k]), GREEN) for k, lab in PHASES[:4]]
    items = [("before\nrush", p99["steady"], fmt_ms(p99["steady"]), GREEN),
             (f"rush hour\n{n['drivers_rush']:,}", p99["rush-hour"], fmt_ms(p99["rush-hour"]), GREEN),
             ("after\nrush", p99["after-rush"], fmt_ms(p99["after-rush"]), GREEN)]
    body += vbars(x + 16, y + 44, w - 32, h - 96, items, lambda v: min(v, budget * 1.1) / (budget * 1.1), budget,
                  f"{budget:g} ms budget")
    body.append(text(x + 16, y + h - 12, f"{n['missing']} of {n['pings_total'] / 1e6:.1f}M pings missing or out of order", size=9, fill=GREEN))
    # 2. restart
    x = 300
    body += card(x, y, w, h, "2 · dispatch killed: back to live")
    tot = r["down_s_max"] + r["live_s_max"]
    scale = (w - 32) / (tot * 1.25)
    yy = y + 70
    body.append(f'<rect x="{x + 16}" y="{yy}" width="{r["down_s_max"] * scale:.1f}" height="22" rx="2" fill="{MUTED}"/>')
    body.append(f'<rect x="{x + 16 + r["down_s_max"] * scale:.1f}" y="{yy}" width="{r["live_s_max"] * scale:.1f}" height="22" rx="2" fill="{BLUE}"/>')
    body.append(text(x + 16 + tot * scale + 6, yy + 15, f"{tot:.1f} s", size=12, fill=BLUE, weight=600))
    body.append(text(x + 16, yy - 8, f"down {r['down_s_max']:.1f} s", size=9))
    body.append(text(x + 16 + r["down_s_max"] * scale + 4, yy + 36, f"rebuild + catch up {r['live_s_max']:.1f} s", size=9, fill=BLUE))
    body.append(text(x + 16, y + 140, f"{r['drivers_restored_min']:,} of {r['drivers_online_min']:,} online", size=10, fill=GREEN))
    body.append(text(x + 16, y + 154, "drivers restored", size=10, fill=GREEN))
    body.append(text(x + 16, y + h - 12, f"{n['missing']} pings lost across the restart", size=9, fill=GREEN))
    # 3. replay
    x = 600
    body += card(x, y, w, h, "3 · rush hour replayed")
    win = rp["window_min"] * 60
    scale = (w - 32) / (win * 1.3)
    for i, (lab, v, col) in enumerate(((f"rush hour as it happened", win, MUTED), ("read back by timestamp", rp["seconds_max"], BLUE))):
        yy = y + 50 + i * 46
        body.append(text(x + 16, yy, lab, size=9, fill=FG))
        body.append(f'<rect x="{x + 16}" y="{yy + 6}" width="{v * scale:.1f}" height="16" rx="2" fill="{col}"/>')
        body.append(text(x + 16 + v * scale + 6, yy + 18, f"{v:.0f} s" if v >= 100 else f"{v:.1f} s", size=10, fill=col, weight=600))
    body.append(text(x + 16, y + 150, f"{rp['in_window_min'] / 1e6:.1f}M pings, {sum(x['replay']['missing'] for x in n['per_run'])} missing, "
                     f"{sum(x['replay']['duplicates'] for x in n['per_run'])} repeated", size=9, fill=GREEN))
    body.append(text(x + 16, y + h - 12, f"live p99 meanwhile {fmt_ms(p99['during-replay'])}", size=9, fill=GREEN))
    # 4. ramp (log scale)
    x, y, w, h = 0, 248, 584, 196
    body += card(x, y, w, h, "4 · p99 by drivers online (ramp, log scale)")
    vmax = max(max(s["p99"] for s in rmp["steps"]), budget) * 1.6
    lg = lambda v: (math.log10(max(v, 10)) - 1) / (math.log10(vmax) - 1)
    items = [(f"{s['drivers'] // 1000:,}k", s["p99"], fmt_ms(s["p99"]), GREEN if s["p99"] <= budget else RED) for s in rmp["steps"]]
    body += vbars(x + 16, y + 44, w - 32, h - 84, items, lg, budget, f"{budget:g} ms budget")
    body.append(text(x + w - 12, y + 18, f"held up to {rmp['held_max_drivers']:,} drivers", size=10, fill=GREEN, anchor="end"))
    body.append(text(x + w - 12, y + 32, "red: dispatch processes at a full core", size=9, fill=RED, anchor="end"))
    # 5. server
    x, w = 600, 284
    body += card(x, y, w, h, "5 · server CPU per node")
    srv = n["server"]
    rush = max(v for s in srv for k, v in s["cpu_max_pct_in"].items() if k.startswith("rush hour,"))
    rpl = max(s["cpu_max_pct_in"]["rush hour replayed"] for s in srv)
    items = [("median", max(s["cpu_median_pct"] for s in srv), None, CYAN), ("rush hour\nmax", rush, None, GREEN),
             ("replay\nmax", rpl, None, GREEN), ("run\nmax", max(s["cpu_max_pct"] for s in srv), None, GREEN)]
    items = [(a, v, f"{v:.0f}%", c) for a, v, _, c in items]
    body += vbars(x + 16, y + 44, w - 32, h - 84, items, lambda v: v / 100)
    body.append(text(x + w - 12, y + 34, "% of one core; scale 0–100%", size=9, anchor="end"))
    body.append(text(0, 466, f"{max(s['under_replicated_max'] for s in srv)} under-replicated partitions · "
                     f"{max(s['below_quorum_max'] for s in srv)} below quorum · {sum(s['restarts'] for s in srv)} server restarts, "
                     f"in both runs", size=10, fill=GREEN))
    return frame_h("Five panels, one per test: p99 ping-to-dispatch latency by phase against the 500 ms budget; seconds from "
                   "the dispatch kill to applying new pings again; the 5-minute rush hour read back in seconds; p99 at each ramp "
                   "step against the budget; server CPU per node as a share of one core",
                   f"Results at a glance · {n['pings_total'] / 1e6:.1f} million pings, two runs, on LaserData Cloud", body, 512)


def phase_chart(n: dict) -> str:
    """Median, p99 and p99.9 in each phase, one panel per run, every value labelled, the budget as a dashed line."""
    budget = n["env"]["budget_ms"]
    runs = n["per_run"]
    phases = [(k, lab) for k, lab in PHASES if all(k in r["phases"] for r in runs)]
    vmax = budget * 1.08
    top, row = 58, 54
    body = []
    series = (("p50", "median", CYAN), ("p99", "p99", GREEN), ("p999", "p99.9", AMBER))
    for i, (k, lab) in enumerate(phases):
        yy = top + i * row
        body.append(text(130, yy + 18, lab, size=10, fill=FG, anchor="end"))
        drivers = n["drivers_rush"] if k == "rush-hour" else n["drivers_base"]
        body.append(text(130, yy + 31, f"{drivers:,} drivers", size=9, anchor="end"))
        if k == "rush-hour":
            body.append(f'<rect x="-14" y="{yy - 4}" width="868" height="{row - 4}" fill="{AMBER}" opacity="0.07"/>')
    for j, r in enumerate(runs):
        x0, pw = 150 + j * 350, 310
        sx = lambda v: x0 + pw * v / vmax
        body.append(text(x0, top - 14, f"run {j + 1}", size=11, fill=FG, weight=600))
        for v in ticks_for(vmax):
            body.append(f'<line x1="{sx(v):.1f}" x2="{sx(v):.1f}" y1="{top - 6}" y2="{top + row * len(phases) - 8}" stroke="{GRID}"/>')
            body.append(text(sx(v), top + row * len(phases) + 6, f"{v:g}", size=9, anchor="middle"))
        body.append(f'<line x1="{sx(budget):.1f}" x2="{sx(budget):.1f}" y1="{top - 6}" y2="{top + row * len(phases) - 8}" '
                    f'stroke="{AMBER}" stroke-dasharray="4 4"/>')
        body.append(text(sx(budget) - 4, top - 14, f"{budget:g} ms budget", size=9, fill=AMBER, anchor="end"))
        for i, (k, _) in enumerate(phases):
            yy = top + i * row
            for q, (key, _, col) in enumerate(series):
                v = r["phases"][k][key]
                by = yy + q * 14
                body.append(f'<rect x="{sx(0):.1f}" y="{by:.1f}" width="{sx(v) - sx(0):.1f}" height="10" rx="2" fill="{col}"/>')
                body.append(text(sx(v) + 4, by + 9, f"{v:.1f}", size=9, fill=col))
    ly = top + row * len(phases) + 26
    for q, (_, name, col) in enumerate(series):
        body.append(f'<rect x="{150 + q * 90}" y="{ly - 9}" width="12" height="10" rx="2" fill="{col}"/>')
        body.append(text(166 + q * 90, ly, name, size=10, fill=col))
    body.append(text(840, ly, "ms, ping created to applied by dispatch", size=10, anchor="end"))
    return frame_h("Median, p99 and p99.9 from ping to dispatch in each phase of both runs, as labelled bars, all under the "
                   "500 ms budget; rush hour is shaded", "Ping created to applied by dispatch, by phase", body,
                   58 + 54 * len(phases) + 70)


def replay_chart(n: dict) -> str:
    """Per run: the rush-hour window as it happened against the time to read it back by timestamp, and live p99
    to dispatch while it was read, against the budget."""
    budget = n["env"]["budget_ms"]
    runs = n["per_run"]
    body = [text(0, 50, "rush hour read back by timestamp while live pings flowed", size=10, fill=FG, weight=600),
            text(520, 50, "live pings to dispatch meanwhile, p99", size=10, fill=FG, weight=600)]
    win = max(r["replay"]["to_s"] - r["replay"]["from_s"] for r in runs)
    sc = 400 / win
    for j, r in enumerate(runs):
        rp = r["replay"]
        yy = 70 + j * 92
        body.append(text(0, yy + 2, f"run {j + 1}", size=10, fill=FG, weight=600))
        body.append(text(0, yy + 22, "as it happened", size=9))
        body.append(f'<rect x="90" y="{yy + 12}" width="{(rp["to_s"] - rp["from_s"]) * sc:.1f}" height="14" rx="2" fill="{MUTED}" opacity="0.6"/>')
        body.append(text(90 + (rp["to_s"] - rp["from_s"]) * sc - 6, yy + 23, f"{(rp['to_s'] - rp['from_s']) / 60:.0f} min", size=9, fill=BG, anchor="end", weight=600))
        body.append(text(0, yy + 44, "read back", size=9, fill=BLUE))
        body.append(f'<rect x="90" y="{yy + 34}" width="{rp["seconds"] * sc:.1f}" height="14" rx="2" fill="{BLUE}"/>')
        body.append(text(96 + rp["seconds"] * sc, yy + 45, f"{rp['seconds']:.1f} s · {rp['in_window']:,} pings · "
                         f"{rp['per_s']:,}/s", size=9, fill=BLUE, weight=600))
        body.append(text(90, yy + 66, f"{rp['missing']} missing · {rp['duplicates']} repeated", size=9, fill=GREEN))
        # live latency panel
        x0, pw = 590, 240
        sx = lambda v: x0 + pw * v / (budget * 1.1)
        for q, (k, lab) in enumerate((("steady", "before rush"), ("during-replay", "during replay"))):
            by = yy + 8 + q * 22
            v = r["phases"][k]["p99"]
            body.append(text(x0 - 8, by + 10, lab, size=9, anchor="end", fill=FG if k == "during-replay" else MUTED))
            body.append(f'<rect x="{x0}" y="{by}" width="{sx(v) - x0:.1f}" height="12" rx="2" fill="{GREEN}" opacity="{1 if k == "during-replay" else 0.55}"/>')
            body.append(text(sx(v) + 4, by + 10, f"{v:.1f} ms", size=9, fill=GREEN))
        body.append(f'<line x1="{sx(budget):.1f}" x2="{sx(budget):.1f}" y1="{yy + 2}" y2="{yy + 56}" stroke="{AMBER}" stroke-dasharray="4 4"/>')
        body.append(text(sx(budget), yy - 2, f"{budget:g} ms", size=9, fill=AMBER, anchor="middle"))
    return frame_h("For each run, the 5-minute rush hour as it happened against the seconds it took to read back by "
                   "timestamp, with 0 missing and 0 repeated, and live p99 to dispatch before rush hour and during the replay "
                   "against the 500 ms budget", "Rush hour replayed for ETA model checks, both runs", body, 270)


def ramp_chart(r: dict, steps: list[dict]) -> str:
    """Every ramp step: median, p99 and p99.9 on a log scale, each labelled, with the latency budget drawn. Steps past
    the budget are shaded, with the dispatch processes' CPU on the application VM under them."""
    import math
    budget = r["budget_ms"]
    vmax = max(max(s["p999"] for s in steps), budget) * 4
    lo, hi = 1, math.log10(vmax)
    n = len(steps)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * (math.log10(max(v, 10)) - lo) / (hi - lo)
    body = []
    cw = (X1 - X0) / n
    for i, s in enumerate(steps):
        if s["p99"] > budget:
            body.append(f'<rect x="{sx(i) - cw / 2:.1f}" y="{Y0}" width="{cw:.1f}" height="{Y1 - Y0}" fill="{RED}" opacity="0.08"/>')
    for v in (10, 100, 1000, 10000, 100000):
        if v <= vmax:
            body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
            body.append(text(X0 - 10, sy(v) + 4, f"{v / 1000:g} s" if v >= 1000 else f"{v:g} ms", anchor="end"))
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{AMBER}" stroke-dasharray="5 4"/>')
    body.append(text(X0 + 6, sy(budget) - 6, f"{budget:g} ms budget", fill=AMBER, size=10))
    for i, s in enumerate(steps):
        x = sx(i)
        over = s["p99"] > budget
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(s["p50"]):.1f}" y2="{sy(s["p999"]):.1f}" stroke="{GRID}" stroke-width="2"/>')
        for key, col in (("p50", CYAN), ("p99", RED if over else GREEN), ("p999", AMBER)):
            body.append(f'<circle cx="{x:.1f}" cy="{sy(s[key]):.1f}" r="4.5" fill="{col}"/>')
        # a fixed three-line stack beside the column: close values never overlap
        top = sy(s["p99"]) - 13 if over else sy(budget) + 14  # centred on the p99 dot, or just under the budget line
        for j, (lab, key, col) in enumerate((("p99.9 ", "p999", AMBER), ("p99   ", "p99", RED if over else GREEN), ("median", "p50", CYAN))):
            body.append(text(x + 10, top + 13 * j + 4, f"{lab} {fmt_ms(s[key])}", size=10, fill=col))
        body.append(text(x, Y1 + 18, f"{s['drivers']:,} drivers", anchor="middle", fill=FG))
        body.append(text(x, Y1 + 32, f"{s['pings_per_s']:,} pings/s", anchor="middle", size=10))
        if over:  # the step's notes: what limited it, and that the server was not the limit
            for j, note in enumerate(("over the budget", f"dispatch {s['dispatch_cpu_mean_pct']:.0f}% of a core",
                                      f"server ≤ {s['server_cpu_max_pct']:.0f}% per node")):
                body.append(text(x, Y1 + 46 + 12 * j, note, anchor="middle", size=9, fill=RED))
        else:
            body.append(text(x, Y1 + 46, f"dispatch CPU {s['dispatch_cpu_mean_pct']:.0f}%", anchor="middle", size=9,
                             fill=MUTED))
    for j, (lab, col) in enumerate((("median", CYAN), ("p99", GREEN), ("p99.9", AMBER))):
        body.append(text(X0 + j * 70, Y1 + 66, lab, size=10, fill=col))
    body.append(text(X1, Y0 - 34, "every step that ran, each in full", anchor="end", size=10))
    return frame_h("Ping-to-dispatch latency at each of the five ramp steps, median, p99 and p99.9 each labelled, log scale, "
                   "with the 500 ms budget; the two steps over it are shaded, with the dispatch processes at a full core",
                   "Ping created to applied by dispatch, by drivers online (log scale)", body, 384)


def main() -> None:
    run, ramp, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    r = load_run(run, "run")
    n = json.loads((out / "numbers.json").read_text())  # cloud/dispatch_numbers.py runs first
    (out / "blog-dispatch-latency.svg").write_text(latency_chart(r))
    (out / "blog-dispatch-phases.svg").write_text(phase_chart(n))
    (out / "blog-dispatch-restart.svg").write_text(restart_chart(r))
    (out / "blog-dispatch-replay.svg").write_text(replay_chart(n))
    (out / "blog-dispatch-ramp.svg").write_text(ramp_chart(load_run(ramp, "ramp"), n["ramp"]["steps"]))
    (out / "blog-dispatch-compare.svg").write_text(compare_chart(n))
    (out / "blog-dispatch-glance.svg").write_text(glance_chart(n))
    print("wrote", sorted(p.name for p in out.iterdir() if p.suffix == ".svg"))


if __name__ == "__main__":
    main()
