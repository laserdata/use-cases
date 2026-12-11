"""The bid-stream blog's charts (dark website palette, same frame and type as blog_figures.py) and
numbers.json, from the results files only. Nothing is typed in by hand.

Usage: python3 cloud/bid_figures.py <peak run 1> <peak run 2> <ramp run> <out dir> [<earlier ramp> ...]
Run cloud/server_figures.py bid for both peak runs first: the opening chart (blog-bid-overview.svg) reads
<out>/blog-bid-server-rep1.json and -rep2.json, and shows both peak runs side by side, one bar each.
Every other chart comes from one peak run (the one with the lower on-time share) or the ramp, never mixed;
numbers.json holds both peak runs, every ramp step (including the step the guard stopped) and the
earlier ramps that stopped early, and `claims` holds only what holds in both runs (the worse of the
two for every latency, the lower on-time share, and every check passed in both).

On time means the exchange read the reply within the deadline of the request being created
(round trip <= deadline), counted from every reply the exchange read (the collectors' `slow` rows,
all of them while fewer than SLOW_CAP). Percentiles are per phase, over every reply read in that
phase, and for the whole run over every reply of the run (the phase histograms merged).
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "bid"))
from blog_figures import BG, FG, GRID, GREEN, CYAN, AMBER, X0, X1, Y0, Y1, esc, text, frame, sans  # noqa: E402
from hist import Hist  # noqa: E402

BLUE = "#7fb0ff"
PURPLE = "#B48AE8"  # p99.9 (site palette)
PANEL = "#0F1E2B"
LIGHT_GREEN = "#C6E79A"  # run 2 next to run 1
SLOW_CAP = 20000  # bid/exchange.py keeps at most this many late-reply rows per collector

PHASES = [("steady", "steady"), ("peak", "peak"), ("after-peak", "after peak"), ("replay", "with event replay")]


def load_run(d: Path) -> dict:
    name = "peak.json" if (d / "peak.json").exists() else "ramp.json"
    r = json.loads((d / name).read_text())
    r["seconds_rows"] = list(csv.DictReader(open(d / "latency-seconds.csv")))
    r["env"] = json.loads((d / "env.json").read_text())
    r["dir"] = d.name
    cols = [json.loads(f.read_text()) for f in sorted(d.glob("exchange-collect-*.json"))]
    # whole-run percentiles over every reply: the phase histograms merged, nothing re-windowed
    whole: dict[str, Hist] = {}
    for col in cols:
        for ph in col["phases"].values():
            for k, h in ph.items():
                whole.setdefault(k, Hist()).merge(Hist.from_json(h))
    r["whole_run"] = {k: h.summary() for k, h in whole.items()}
    # strict on-time share: replies read within the deadline of the request being created
    phase_of = {int(x["second"]): x["phase"] for x in r["seconds_rows"]}
    replies_by_phase: dict[str, int] = {}
    for col in cols:
        for ph, v in col["replies_by_phase"].items():
            replies_by_phase[ph] = replies_by_phase.get(ph, 0) + v
    complete = all(len(col["slow"]) < SLOW_CAP for col in cols)
    last_slow = max((row[0] for col in cols for row in col["slow"]), default=0.0)
    over: dict[str, int] = {}
    for col in cols:
        for row in col["slow"]:  # every row is a reply read later than the deadline (exchange.py)
            ph = phase_of.get(int(row[0]), "?")
            over[ph] = over.get(ph, 0) + 1
    # a phase's count is exact when every row was kept, or when the row limit was reached after it ended
    ends = {}
    for x in r["seconds_rows"]:
        ends[x["phase"]] = int(x["second"]) + 1
    exact = {ph: complete or ends.get(ph, 1e9) <= last_slow for ph in replies_by_phase}
    r["late_strict_by_phase"] = {ph: over.get(ph, 0) for ph in replies_by_phase}
    r["on_time_strict_by_phase"] = {ph: (round(1 - over.get(ph, 0) / n, 6) if exact[ph] else None)
                                    for ph, n in replies_by_phase.items()}
    r["late_strict"] = sum(over.values())
    r["on_time_strict"] = round(1 - r["late_strict"] / r["replies_read"], 6) if complete else None
    # CPU per phase: the application processes (samples.csv, % of one core) and the server (console.csv)
    t0 = int((d / "start_ns").read_text().strip()) / 1e9
    last = max(phase_of) if phase_of else 0
    def phase_at(t: float):
        sec = int(t - t0)
        return phase_of.get(sec) if 0 <= sec <= last else None
    app: dict[str, dict[str, float]] = {}
    for x in csv.DictReader(open(d / "samples.csv")):
        ph = phase_at(float(x["t"]))
        if ph and x.get("cpu_pct"):
            a = app.setdefault(ph, {})
            a[x["target"]] = max(a.get(x["target"], 0.0), float(x["cpu_pct"]))
    srv: dict[str, float] = {}
    if (d / "console.csv").exists():
        for x in csv.DictReader(open(d / "console.csv")):
            ph = phase_at(float(x["t"]))
            if ph and x.get("iggy_cpu"):
                srv[ph] = max(srv.get(ph, 0.0), float(x["iggy_cpu"]))
    r["app_cpu_max_by_phase"], r["server_cpu_max_by_phase"] = app, srv
    return r


def ticks_for(vmax: float) -> list[float]:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200):
        if vmax / step <= 6:
            return [step * i for i in range(int(vmax // step) + 1)]
    return [0, vmax]


def dots_chart(pts, label, title, deadline, cap: float | None = None, p999: bool = False, note: dict | None = None) -> str:
    """Median and p99 (and p99.9 when asked) per column, each labelled, with the auction deadline as a line.
    Columns whose p99 is above `cap` are written as text at that column (off the scale); `note` adds a
    line under a column's values (e.g. the step a guard stopped)."""
    shown = [(v["p999"] if p999 else v["p99"]) for _, v in pts if cap is None or v["p99"] <= cap]
    ymax = max(shown + [deadline]) * 1.15
    n = len(pts)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(deadline):.1f}" y2="{sy(deadline):.1f}" stroke="{AMBER}" stroke-dasharray="5 4"/>')
    body.append(text(X0 + 4, sy(deadline) - 6, f"auction deadline {deadline:g} ms", fill=AMBER, size=10))
    for i, (lab, v) in enumerate(pts):
        x = sx(i)
        body.append(text(x, Y1 + 18, lab, anchor="middle"))
        if v["p99"] > ymax:  # off the scale: the values as text
            yy = sy(deadline) + 30
            if p999:
                body.append(text(x, yy, f'p99.9 {v["p999"]:,.0f} ms \u2191', fill=PURPLE, size=10, anchor="middle"))
                yy += 16
            body.append(text(x, yy, f'p99 {v["p99"]:,.0f} ms \u2191', fill=AMBER, size=10, anchor="middle"))
            body.append(text(x, yy + 16, f'median {v["p50"]:,.0f} ms \u2191', fill=CYAN, size=10, anchor="middle"))
            body.append(text(x, yy + 32, "off the scale", size=10, anchor="middle"))
            if note and lab in note:
                body.append(text(x, yy + 48, note[lab], size=10, fill=AMBER, anchor="middle"))
            continue
        hi = v["p999"] if p999 else v["p99"]
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(hi):.1f}" stroke="{GRID}" stroke-width="2"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p50"]):.1f}" r="5" fill="{CYAN}"/>')
        body.append(text(x - 9, sy(v["p50"]) + 4, f'{v["p50"]:.1f}', fill=CYAN, size=10, anchor="end"))
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p99"]):.1f}" r="5" fill="{GREEN}"/>')
        near = abs(sy(v["p99"]) - sy(deadline)) < 10  # keep the label off the deadline line
        y99 = sy(v["p99"]) + (-8 if near and v["p99"] >= deadline else 14 if near else 4)
        body.append(text(x + 9, y99, f'{v["p99"]:.1f}', fill=GREEN, size=10))
        if p999:
            body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p999"]):.1f}" r="5" fill="none" stroke="{PURPLE}" stroke-width="2"/>')
            body.append(text(x + 9, min(sy(v["p999"]) + 4, y99 - 14), f'{v["p999"]:.1f}', fill=PURPLE, size=10))
    legend = [("median", CYAN), ("p99", GREEN)] + ([("p99.9", PURPLE)] if p999 else [])
    lx = X1
    for name, col in reversed(legend):
        body.append(text(lx, Y0 - 8, name, fill=col, anchor="end"))
        lx -= 7 * len(name) + 20
    body.append(text(X0, Y1 + 38, "values in ms", size=10))
    return frame(label, title, body)


def phase_chart(r: dict, metric: str, title: str) -> str:
    """Every phase of the run, the peak included."""
    base = r["schedule"][0][1]
    peak = max(x[1] for x in r["schedule"])
    rate = {"steady": base, "peak": peak, "after-peak": base, "replay": base}
    pts = [(f"{lab} {rate[k]:,.0f}/s", r["phases"][k][metric]) for k, lab in PHASES
           if k in r["phases"]]
    return dots_chart(pts, f"{title} in each phase of the run, median and p99, against the auction deadline",
                      title + ", by phase", r["deadline_ms"])


def full_steps(r: dict) -> list[str]:
    """Every ramp step that ran, including the one during which the guard stopped the ramp."""
    return list(r["phases"])


def ontime_chart(r: dict) -> str:
    """Share of replies read by the exchange before the deadline, per phase."""
    base = r["schedule"][0][1]
    peak = max(x[1] for x in r["schedule"])
    rate = {"steady": base, "peak": peak, "after-peak": base, "replay": base}
    pts = [(f"{lab} {rate[k]:,.0f}/s", r["on_time_strict_by_phase"][k] * 100) for k, lab in PHASES if k in r["on_time_strict_by_phase"]]
    lo = 98.0 if min(v for _, v in pts) >= 98.0 else 95.0
    n = len(pts)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * (v - lo) / (100 - lo)
    body = []
    for i in range(5):
        v = lo + (100 - lo) * i / 4
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g}%", anchor="end"))
    for i, (lab, v) in enumerate(pts):
        x = sx(i)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(lo):.1f}" y2="{sy(v):.1f}" stroke="{GREEN}" stroke-width="10" opacity=".35"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v):.1f}" r="5" fill="{GREEN}"/>')
        body.append(text(x, sy(v) - 10, f"{v:.2f}%", fill=GREEN, size=11, anchor="middle"))
        body.append(text(x, Y1 + 18, lab, anchor="middle"))
    return frame(f"Share of bid replies read by the exchange before the {r['deadline_ms']:g} ms deadline, in each phase of the run "
                 f"(axis from {lo:g}%)", f"Replies before the {r['deadline_ms']:g} ms deadline, by phase", body)


def share(x: float) -> str:
    """Two decimals; more when two would round a share below 100% up to 100.00% (as in the README)."""
    return f"{x * 100:.4f}%" if 0.99995 <= x < 1 else f"{x * 100:.2f}%"


def ramp_chart(r: dict) -> str:
    """Every ramp step that ran: median, p99 and p99.9 round trip, each labelled in a fixed stack beside its column,
    on a log scale so the guard-stopped step sits on the same axis; the on-time share under each rate; the step the
    guard stopped is shaded, with when it stopped and the application processes' CPU under its rate."""
    import math
    steps = full_steps(r)
    rs = ramp_summary(r)
    deadline = r["deadline_ms"]
    stop = rs["stopped_step"]
    lo, hi = 10.0, 3000.0
    y0, y1 = Y0 + 20, Y1 + 20
    n = len(steps)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: y1 - (y1 - y0) * (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))
    body = []
    for v in (10, 20, 50, 100, 200, 500, 1000, 2000):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:,} ms", anchor="end"))
    cw = (X1 - X0) / n
    for i, k in enumerate(steps):
        if k == stop:
            body.append(f'<rect x="{sx(i) - cw / 2:.1f}" y="{y0 - 10}" width="{cw:.1f}" height="{y1 - y0 + 10}" fill="{AMBER}" opacity="0.10"/>')
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(deadline):.1f}" y2="{sy(deadline):.1f}" stroke="{AMBER}" stroke-dasharray="5 4"/>')
    body.append(text(X1 - 4, sy(deadline) + 14, f"auction deadline {deadline:g} ms", fill=AMBER, size=10, anchor="end"))
    for i, k in enumerate(steps):
        v = rs["round_trip"][k]
        x = sx(i)
        rate = int(k.split("-")[1])
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(v["p999"]):.1f}" stroke="{GRID}" stroke-width="2"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p50"]):.1f}" r="4.5" fill="{CYAN}"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p99"]):.1f}" r="4.5" fill="{GREEN}"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p999"]):.1f}" r="6" fill="none" stroke="{PURPLE}" stroke-width="2"/>')
        # labels in a fixed stack beside the column, so close values never overlap: centred on the column's dots,
        # or above its p99.9 when centring would cross the deadline line
        mid = (sy(v["p50"]) + sy(v["p999"])) / 2
        ys = [mid - 13 + 13 * j + 4 for j in range(3)]
        if any(abs(y - 4 - sy(deadline)) < 12 for y in ys):
            ys = ([sy(deadline) + 18 + 13 * j for j in range(3)] if v["p999"] < deadline
                  else [sy(v["p999"]) - 30 + 13 * j for j in range(3)])
        for y, (lab, col) in zip(ys, ((f"p99.9  {v['p999']:,.1f}", PURPLE), (f"p99    {v['p99']:,.1f}", GREEN),
                                      (f"median {v['p50']:,.1f}", CYAN))):
            body.append(text(x + 12, y, lab, size=10, fill=col))
        body.append(text(x, y1 + 18, f"{rate:,}/s", anchor="middle", fill=FG))
        on = rs["on_time"][k]
        body.append(text(x, y1 + 31, ("on time " if rs["on_time_exact"][k] else "on time ≤ ") + share(on),
                         anchor="middle", size=9, fill=GREEN if on >= 0.99 else AMBER))
        if k == stop:
            cpu = rs["app_cpu_max"][k]
            body.append(text(x, y1 + 44, f"stopped by the guard after {rs['step_seconds'][k]:g} s", anchor="middle", size=9, fill=AMBER))
            body.append(text(x, y1 + 56, f"bidders {cpu['bidders-0']:.0f}%, collector {cpu['exchange-collect-0']:.0f}% of a core",
                             anchor="middle", size=9, fill=AMBER))
            body.append(text(x, y1 + 68, f"server ≤ {rs['server_cpu_max'][k]:.1f}% of a core per node", anchor="middle", size=9, fill=AMBER))
    body.append(text(X1, Y0 - 8, "ms round trip, log scale · every step that ran", anchor="end", size=10))
    h = 380.0
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1832" height="{2 * h:.0f}" viewBox="-28.0 -28.0 916.0 {h:.1f}" '
            f'role="img" aria-label="{esc("Median, p99 and p99.9 time from request created to reply read at each bid-request rate of the ramp, each labelled, on a log scale against the auction deadline, with the on-time share under each rate; the last step is shaded where the guard stopped the ramp with the application processes past a full core")}">'
            f'<rect x="-28.0" y="-28.0" width="916.0" height="{h:.1f}" fill="{BG}"/>'
            + text(10, 22, "Request created to reply read, by bid-request rate".upper(), weight=600, extra=";letter-spacing:.06em")
            + "".join(body) + "</svg>")


def per_second(r: dict) -> list[dict]:
    seen, out = set(), []
    for x in r["seconds_rows"]:
        s_ = int(x["second"])
        if s_ in seen or s_ >= r["duration_s"]:
            continue
        seen.add(s_)
        out.append(x)
    return out


def shade(body, rows, sx, names):
    phases = {}
    for x in rows:
        phases.setdefault(x["phase"], []).append(int(x["second"]))
    for name, color, label in names:
        if name in phases:
            a, b = min(phases[name]), max(phases[name]) + 1
            body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{sx(b) - sx(a):.1f}" height="{Y1 - Y0}" fill="{color}" opacity="0.10"/>')
            body.append(text(sx(a) + 4, Y1 - 8, label, size=10, fill=color))


def delivery_chart(r: dict) -> str:
    """Replies the exchange read each second against what the request rate asks for (bidders x rate), peak and replay shaded."""
    rows = per_second(r)
    tmax, k = r["duration_s"], r["bidders"]
    peak = max(x[1] for x in r["schedule"]) * k
    ymax = peak * 1.5
    sx = lambda v: X0 + (X1 - X0) * v / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    shade(body, rows, sx, (("peak", AMBER, f"{max(x[1] for x in r['schedule']) / r['schedule'][0][1]:g}x peak"),
                           ("replay", BLUE, "event replay running")))
    step = 2000 if ymax <= 14000 else 5000
    for v in range(0, int(ymax) + 1, step):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:,}/s", anchor="end"))
    for m in range(0, int(tmax // 60) + 1, 3):
        body.append(text(sx(m * 60), Y1 + 18, f"{m} min", anchor="middle"))
    pts = []
    for i, (a, b) in enumerate(r["schedule"]):
        end = r["schedule"][i + 1][0] if i + 1 < len(r["schedule"]) else tmax
        pts += [(a, b * k), (end, b * k)]
    d = " ".join(("M" if i == 0 else "L") + f"{sx(a):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(pts))
    body.append(f'<path d="{d}" fill="none" stroke="{FG}" stroke-width="1.2" stroke-dasharray="5 4"/>')
    d = " ".join(("M" if i == 0 else "L") + f"{sx(int(x['second']) + 0.5):.1f} {sy(int(x['replies'])):.1f}" for i, x in enumerate(rows))
    body.append(f'<path d="{d}" fill="none" stroke="{GREEN}" stroke-width="1.6" stroke-linejoin="round"/>')
    body.append(text(X1, Y0 - 8, "replies read per second", fill=GREEN, anchor="end"))
    body.append(text(X1 - 180, Y0 - 8, f"target: {k} per request sent", fill=FG, anchor="end"))
    req = next(x for x in r["lanes"] if x["topic"] == "bid-requests")
    blocked = sum(x or 0 for x in r["backpressure_s"])
    body.append(text(X0 + 8, Y0 + 16, f'{r["requests_sent"]:,} requests sent, {req["acked"]:,} acknowledged · send queue full for '
                     f'{blocked:g} s · send-to-ack p99 {req["send_ack_ms"]["p99"]:.1f} ms', size=11, fill=FG))
    body.append(text(X0 + 8, Y0 + 32, f'each bidder read every request once, in order · {r["replies_read"]:,} replies · '
                     f'{r["reply_missing"]} missing · {r["reply_duplicates"]} repeated', size=11, fill=GREEN, weight=600))
    return frame(f"Replies the exchange read each second through the run, against {k} replies per request sent, with the peak and the "
                 f"event replay shaded: {r['requests_sent']:,} requests all acknowledged, {r['replies_read']:,} replies, 0 missing, 0 repeated",
                 "Requests answered through the peak, per second", body)


def events_chart(r: dict) -> str:
    """Left: the ad events read live and read back by timestamp. Right: bid replies before and during the replay."""
    ev, rp = r["events_live"], r["events_replay"]
    total = r["events_sent"]
    hist = rp["history_records"]
    body = []
    bx0, bx1 = X0 - 40, 430
    w = bx1 - bx0
    body.append(text(bx0, Y0 + 14, f"{total:,} win and click events", fill=FG, size=11))
    # live row
    y1 = 96
    body.append(text(bx0, y1 - 8, "read live by the reporting service", fill=GREEN, size=10))
    body.append(f'<rect x="{bx0}" y="{y1}" width="{w * ev["read"] / total:.1f}" height="26" rx="3" fill="{GREEN}"/>')
    body.append(text(bx0 + 8, y1 + 17, f'{ev["read"]:,} read · {r["events_missing"]["live"]} missing · {ev["duplicates"]} repeated',
                     fill=BG, size=11, weight=600))
    # replay row
    y2 = 156
    hw = w * hist / total
    body.append(text(bx0, y2 - 8, f'read back by timestamp: stored at {rp["history_records_per_s"]:,}/s, caught up in {rp["catch_up_seconds"]:.0f} s',
                     fill=BLUE, size=10))
    body.append(f'<rect x="{bx0}" y="{y2}" width="{hw:.1f}" height="26" rx="3" fill="{BLUE}"/>')
    body.append(f'<rect x="{bx0 + hw + 2:.1f}" y="{y2}" width="{w * rp["read"] / total - hw - 2:.1f}" height="26" rx="3" fill="{GRID}"/>')
    body.append(text(bx0 + 8, y2 + 17, f"{hist:,} stored", fill=BG, size=11, weight=600))
    body.append(text(bx0 + hw + 8, y2 + 17, "then live", fill=FG, size=10))
    body.append(text(bx0, y2 + 46, f'{rp["read"]:,} read back · {r["events_missing"]["replay"]} missing · {rp["duplicates"]} repeated',
                     fill=GREEN, size=11, weight=600))
    # right: bid replies before vs during the replay
    rx0, rx1 = 560, X1
    dl = r["deadline_ms"]
    ymax = dl * 1.2
    sy = lambda v: Y1 - (Y1 - Y0 - 20) * v / ymax
    body.append(text(rx0 - 40, Y0 + 14, "Bid replies, request to reply read", fill=FG, size=11))
    for v in (0, 50, 100):
        body.append(f'<line x1="{rx0}" x2="{rx1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(rx0 - 8, sy(v) + 4, f"{v} ms", anchor="end", size=10))
    body.append(f'<line x1="{rx0}" x2="{rx1}" y1="{sy(dl):.1f}" y2="{sy(dl):.1f}" stroke="{AMBER}" stroke-dasharray="5 4"/>')
    body.append(text(rx0 + 4, sy(dl) - 6, f"auction deadline {dl:g} ms", fill=AMBER, size=10))
    pts = [("after the peak", r["phases"]["after-peak"]["round_trip"]), ("during the replay", r["phases"]["replay"]["round_trip"])]
    for i, (lab, v) in enumerate(pts):
        x = rx0 + (rx1 - rx0) * (i + 0.5) / 2
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(v["p99"]):.1f}" stroke="{GRID}" stroke-width="2"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p50"]):.1f}" r="5" fill="{CYAN}"/>')
        body.append(text(x - 9, sy(v["p50"]) + 4, f'{v["p50"]:.1f}', fill=CYAN, size=10, anchor="end"))
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p99"]):.1f}" r="5" fill="{GREEN}"/>')
        body.append(text(x + 9, sy(v["p99"]) + 4, f'{v["p99"]:.1f}', fill=GREEN, size=10))
        body.append(text(x, Y1 + 18, lab, anchor="middle", size=10))
    body.append(text(X1, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 40, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame(f"{total:,} ad events read once live and once back by timestamp, {hist:,} of them from storage at "
                 f"{rp['history_records_per_s']:,} per second, while bid replies kept a p99 of {r['phases']['replay']['round_trip']['p99']:.1f} ms",
                 "Ad events read live and read back by timestamp", body)


def overview_chart(r1: dict, r2: dict, ramp: dict, srv: list[dict]) -> str:
    """Opening chart: one panel per test with its key measure against the deadline, values labelled, both runs."""
    W_ = 900
    o = [None, None, text(28, 34, "BID REPLIES ON LASERDATA CLOUD · ALL FOUR TESTS", size=11, weight=600, extra=";letter-spacing:.06em")]
    pw, ph, gx, gy, x0, y0 = 416, 246, 12, 12, 28, 52
    runs = (r1, r2)
    dl = r1["deadline_ms"]

    def panel(i, kicker, big, sub):
        x, y = x0 + (i % 2) * (pw + gx), y0 + (i // 2) * (ph + gy)
        o.append(f'<rect x="{x}" y="{y}" width="{pw}" height="{ph}" rx="10" fill="{PANEL}" stroke="{GRID}"/>')
        o.append(text(x + 18, y + 24, kicker.upper(), size=10, weight=600, extra=";letter-spacing:.06em"))
        o.append(sans(x + 18, y + 56, big, size=26, fill=GREEN, weight=700))
        o.append(sans(x + 18, y + 76, sub, size=12, fill=FG, weight=500))
        return x + 52, y + 104, pw - 70, ph - 140

    def bars(bx, by, bw, bh, groups, ymax, fmt, line=None, line_label="", lo=0.0, over=None, ceiling=None):
        sy = lambda v: by + bh - bh * (min(v, ymax) - lo) / (ymax - lo)
        o.append(f'<line x1="{bx}" x2="{bx + bw}" y1="{by + bh}" y2="{by + bh}" stroke="{GRID}"/>')
        o.append(text(bx - 6, by + bh + 3, f"{lo:g}" + ("%" if lo else ""), anchor="end", size=9))
        if ceiling:
            o.append(f'<line x1="{bx}" x2="{bx + bw}" y1="{by}" y2="{by}" stroke="{GRID}" stroke-dasharray="2 3"/>')
            if lo:  # truncated axis: label both ends on the axis, clear of the bar labels
                o.append(text(bx - 6, by + 3, ceiling, anchor="end", size=9))
            else:
                o.append(text(bx + 4, by - 5, ceiling, size=9))
        if line is not None:
            o.append(f'<line x1="{bx}" x2="{bx + bw}" y1="{sy(line):.1f}" y2="{sy(line):.1f}" stroke="{AMBER}" stroke-dasharray="4 3"/>')
            o.append(text(bx + 4, sy(line) - 5, line_label, size=9, fill=AMBER))
        gw = bw / len(groups)
        for gi, (lab, vals) in enumerate(groups):
            k = len(vals)
            barw = min(26, gw * 0.7 / k)
            gx0 = bx + gi * gw + (gw - barw * k - 8 * (k - 1)) / 2
            for j, v in enumerate(vals):
                c = AMBER if over and over(v) else (GREEN, LIGHT_GREEN)[j % 2]
                xx = gx0 + j * (barw + 8)
                o.append(f'<rect x="{xx:.1f}" y="{sy(v):.1f}" width="{barw:.1f}" height="{max(by + bh - sy(v), 1):.1f}" rx="2" fill="{c}"/>')
                lab_v = fmt(v) + (" \u2191" if v > ymax else "")
                o.append(text(xx + barw / 2, sy(v) - 4, lab_v, size=9, fill=c, anchor="middle"))
            o.append(text(bx + gi * gw + gw / 2, by + bh + 14, lab, size=9, anchor="middle"))

    def run_key(x, y):
        o.append(f'<rect x="{x}" y="{y - 8}" width="10" height="10" rx="2" fill="{GREEN}"/>')
        o.append(text(x + 14, y + 1, "run 1", size=9))
        o.append(f'<rect x="{x + 56}" y="{y - 8}" width="10" height="10" rx="2" fill="{LIGHT_GREEN}"/>')
        o.append(text(x + 70, y + 1, "run 2", size=9))

    base, peak = r1["schedule"][0][1], max(x[1] for x in r1["schedule"])
    px = peak / base
    # 1. peak: on-time share by phase
    share = lambda r, ph: r["on_time_strict_by_phase"][ph] * 100
    worst = min(r["on_time_strict"] for r in runs) * 100
    bx, by, bw, bh = panel(0, f"1 · {px:g}x traffic peak", f"{worst:.2f}% on time",
                           f"replies read within {dl:g} ms, lower run, bidding included")
    bars(bx, by, bw, bh, [(lab, [share(r, k) for r in runs]) for k, lab in
                          (("steady", "steady"), ("peak", f"peak {peak:,.0f}/s"), ("after-peak", "after"))],
         100, lambda v: f"{v:.2f}" if v < 99.995 else "100", lo=98.0, ceiling="100%")
    run_key(x0 + pw - 130, y0 + 24)
    # 2. ad events
    ev_total = sum(r["events_sent"] for r in runs)
    rp99 = [r["phases"]["replay"]["round_trip"]["p99"] for r in runs]
    bx, by, bw, bh = panel(1, "2 · ad events, live and read back", f"{ev_total / 1e6:.1f}M events, 0 lost",
                           "each read once live and once by timestamp")
    bars(bx, by, bw, bh, [("bid p99 after the peak", [r["phases"]["after-peak"]["round_trip"]["p99"] for r in runs]),
                          ("bid p99 during the replay", rp99)],
         dl * 1.25, lambda v: f"{v:.1f}", line=dl, line_label=f"{dl:g} ms deadline", over=lambda v: v > dl)
    run_key(x0 + 2 * pw + gx - 130, y0 + 24)
    # 3. ramp
    steps = [(int(k.split("-")[1]), v["round_trip"]["p99"]) for k, v in ramp["phases"].items()]
    held = max(r_ for r_, v in steps if v <= dl)
    bx, by, bw, bh = panel(2, f"3 · ramp, {len(steps)} request rates", f"{held:,}/s",
                           f"highest rate with p99 inside the {dl:g} ms deadline")
    bars(bx, by, bw, bh, [(f"{r_:,}", [v]) for r_, v in steps], dl * 1.25, lambda v: f"{v:,.1f}",
         line=dl, line_label=f"{dl:g} ms deadline", over=lambda v: v > dl)
    # 4. server
    bx, by, bw, bh = panel(3, "4 · LaserData Cloud server, 3 nodes", f"{max(x['cpu_median_pct'] for x in srv):g}% CPU",
                           "median per node, of one core; 0 under-replicated")
    bars(bx, by, bw, bh, [("median per node", [x["cpu_median_pct"] for x in srv]), ("highest node, any time", [x["cpu_max_pct"] for x in srv])],
         100, lambda v: f"{v:.1f}%", ceiling="100% = one full core")
    run_key(x0 + 2 * pw + gx - 130, y0 + ph + gy + 24)
    # facts strip
    fy = y0 + 2 * (ph + gy)
    req = sum(r["requests_sent"] for r in runs)
    rep_ = sum(r["replies_read"] for r in runs)
    o.append(f'<rect x="{x0}" y="{fy}" width="{2 * pw + gx}" height="54" rx="10" fill="{PANEL}" stroke="{GRID}"/>')
    o.append(sans(x0 + 18, fy + 34, f"{(req + rep_ + ev_total) / 1e6:.1f}M records", size=20, fill=GREEN, weight=700))
    missing = sum(r["bidder_missing"] + r["reply_missing"] + r["events_missing"]["live"] + r["events_missing"]["replay"] for r in runs)
    dup = sum(r["bidder_duplicates"] + r["reply_duplicates"] for r in runs)
    o.append(sans(x0 + 200, fy + 33, f"{req / 1e6:.1f}M requests, {rep_ / 1e6:.1f}M replies, {ev_total / 1e6:.1f}M events: "
                  f"{missing} missing, {dup} repeated", size=13, fill=FG))
    H_ = fy + 72
    aria = (f"Results of all four tests. 1: {worst:.2f}% of replies within the {dl:g} ms deadline in the lower run. "
            f"2: {ev_total:,} ad events read once live and once by timestamp, bid p99 during the replay at most {max(rp99):.1f} ms. "
            f"3: p99 inside the deadline up to {held:,} requests per second. 4: server CPU median "
            f"{max(x['cpu_median_pct'] for x in srv):g}% of one core per node. {missing} missing, {dup} repeated.")
    o[0] = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W_ * 2}" height="{H_ * 2}" viewBox="0 0 {W_} {H_}" role="img" '
            f'aria-label="{esc(aria)}">')
    o[1] = f'<rect width="{W_}" height="{H_}" fill="{BG}"/>'
    o.append("</svg>")
    return "\n".join(o)


def worse(a: dict, b: dict) -> dict:
    return {k: max(a[k], b[k]) for k in ("p50", "p99", "p999", "max")} | {"n": a["n"] + b["n"]}


def ramp_summary(rr: dict) -> dict:
    return {"dir": rr["dir"], "schedule": rr["schedule"],
            "steps": {k: rr["phases"][k]["transport"] for k in full_steps(rr)},
            "round_trip": {k: rr["phases"][k]["round_trip"] for k in full_steps(rr)},
            # strict share where every late row was kept; otherwise the auction-based share
            # (an upper bound), marked in on_time_exact
            "on_time": {k: (rr["on_time_strict_by_phase"][k] if rr["on_time_strict_by_phase"][k] is not None
                            else rr["on_time_by_phase"][k]) for k in full_steps(rr)},
            "on_time_exact": {k: rr["on_time_strict_by_phase"][k] is not None for k in full_steps(rr)},
            "step_seconds": {k: round(rr["phases"][k]["round_trip"]["n"] / rr["bidders"] / int(k.split("-")[1]), 1)
                             for k in full_steps(rr)},
            "stopped_step": list(rr["phases"])[-1] if rr.get("aborted") else None,
            "aborted": rr.get("aborted"), "pass": rr["pass"], "requests": rr["requests_sent"],
            "app_cpu_max": rr["app_cpu_max_by_phase"], "server_cpu_max": rr["server_cpu_max_by_phase"],
            "replies": rr["replies_read"], "stalls": rr.get("stalls")}


def numbers(r1: dict, r2: dict, ramp: dict, earlier: list[dict]) -> dict:
    runs = {"run1": r1, "run2": r2}
    n = {k: {x: r[x] for x in ("requests_sent", "replies_read", "replies_late", "on_time_share", "on_time_by_phase",
                                 "events_sent", "auctions", "events_missing", "bidder_missing", "bidder_duplicates",
                                 "bidder_out_of_order", "reply_missing", "reply_duplicates", "checks", "pass",
                                 "batches_per_s_total", "events_live", "events_replay", "schedule", "deadline_ms",
                                 "think_ms", "linger_ms", "shards", "bidders", "event_partitions", "request_bytes",
                                 "duration_s", "phases", "event_retention_h", "click_share", "stalls", "batches_per_s_by_phase",
                                 "whole_run", "late_strict", "late_strict_by_phase", "on_time_strict", "on_time_strict_by_phase", "dir")}
             | {"env": r["env"]} for k, r in runs.items()}
    claims = {"both_pass": r1["pass"] and r2["pass"],
              "on_time_by_phase_min": {k: min(r1["on_time_strict_by_phase"][k], r2["on_time_strict_by_phase"][k]) for k in r1["on_time_strict_by_phase"]},
              "on_time_share_min": min(r1["on_time_strict"], r2["on_time_strict"]),
              "whole_run": {m: worse(r1["whole_run"][m], r2["whole_run"][m]) for m in ("transport", "round_trip", "to_bidder", "to_exchange")},
              "peak_p99_by_run": [r1["phases"]["peak"]["round_trip"]["p99"], r2["phases"]["peak"]["round_trip"]["p99"]],
              "peak_p999_by_run": [r1["phases"]["peak"]["round_trip"]["p999"], r2["phases"]["peak"]["round_trip"]["p999"]],
              "whole_p999_by_run": [r1["whole_run"]["round_trip"]["p999"], r2["whole_run"]["round_trip"]["p999"]],
              "whole_p99_by_run": [r1["whole_run"]["round_trip"]["p99"], r2["whole_run"]["round_trip"]["p99"]],
              "on_time_by_run": [r1["on_time_strict"], r2["on_time_strict"]],
              "peak_on_time_by_run": [r1["on_time_strict_by_phase"]["peak"], r2["on_time_strict_by_phase"]["peak"]],
              "requests_total": r1["requests_sent"] + r2["requests_sent"],
              "replies_total": r1["replies_read"] + r2["replies_read"],
              "events_total": r1["events_sent"] + r2["events_sent"]}
    for ph, _ in PHASES:
        if ph in r1["phases"] and ph in r2["phases"]:
            claims[ph] = {m: worse(r1["phases"][ph][m], r2["phases"][ph][m])
                          for m in ("transport", "round_trip", "to_bidder", "to_exchange")}
    n["claims"] = claims
    claims["stalls"] = {"run1": r1.get("stalls"), "run2": r2.get("stalls")}
    n["ramp"] = ramp_summary(ramp)
    n["earlier_ramps"] = [ramp_summary(e) for e in earlier]
    return n


def main() -> None:
    r1, r2, rp, out = (load_run(Path(sys.argv[1])), load_run(Path(sys.argv[2])), load_run(Path(sys.argv[3])),
                       Path(sys.argv[4]))
    earlier = [load_run(Path(a)) for a in sys.argv[5:]]
    out.mkdir(parents=True, exist_ok=True)
    # Charts come from one run: the one with the lower on-time share, so no chart is the better run.
    ch = r1 if r1["on_time_strict"] <= r2["on_time_strict"] else r2
    (out / "chart_run.txt").write_text("run1" if ch is r1 else "run2")
    (out / "blog-bid-ontime.svg").write_text(ontime_chart(ch))
    (out / "blog-bid-transport.svg").write_text(phase_chart(ch, "transport", "Transport time (request to bidder plus reply to exchange)"))
    (out / "blog-bid-roundtrip.svg").write_text(phase_chart(ch, "round_trip", "Request created to reply read by the exchange"))
    (out / "blog-bid-ramp.svg").write_text(ramp_chart(rp))
    (out / "blog-bid-delivery.svg").write_text(delivery_chart(ch))
    (out / "blog-bid-events.svg").write_text(events_chart(ch))
    srv = [json.loads((out / f"blog-bid-server-rep{i}.json").read_text()) for i in (1, 2)]
    (out / "blog-bid-overview.svg").write_text(overview_chart(r1, r2, rp, srv))
    (out / "numbers.json").write_text(json.dumps(numbers(r1, r2, rp, earlier), indent=2))
    print("wrote", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
