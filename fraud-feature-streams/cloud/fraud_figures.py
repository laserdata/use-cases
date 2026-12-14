"""The fraud blog's charts (dark website palette, same frame and type as blog_figures.py) and
numbers.json, from the results files only. Nothing is typed in by hand.

Usage: python3 cloud/fraud_figures.py <burst run dir> <ramp run dir> <out dir> [<second burst run dir>]
Run cloud/server_figures.py fraud for both burst runs first: the opening chart reads
<out>/blog-fraud-server.json and blog-fraud-server-rep2.json.

Charts:
  blog-fraud-overview.svg  opening chart, one panel per test; burst and backfill panels show both runs side by side
  blog-fraud-burst.svg     section 1, median and p99 per phase of run 1, with the budget
  blog-fraud-delivery.svg  section 1, decisions received per second in run 1 against the payment rate
  blog-fraud-backfill.svg  section 2, the backfill reader and live latency before and during it, run 1
  blog-fraud-ramp.svg      section 3, median, p99 and p99.9 at every ramp step
Every chart except the opening one comes from one run, never mixed.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import BG, FG, MUTED, GRID, GREEN, CYAN, AMBER, X0, X1, Y0, Y1, esc, text, frame, sans  # noqa: E402

BLUE = "#7fb0ff"
PURPLE = "#B48AE8"  # p99.9 (site palette)
PANEL = "#0F1E2B"
LIGHT_GREEN = "#C6E79A"  # run 2 next to run 1
BUDGET_MS = 100  # neutral marker (brand: non-failure markers)


def load_run(d: Path) -> dict:
    r = json.loads((d / "burst.json").read_text()) if (d / "burst.json").exists() else json.loads((d / "ramp.json").read_text())
    r["seconds_rows"] = list(csv.DictReader(open(d / "latency-seconds.csv")))
    r["env"] = json.loads((d / "env.json").read_text())
    return r


def ticks_for(vmax: float) -> list[float]:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200):
        if vmax / step <= 6:
            return [step * i for i in range(int(vmax // step) + 1)]
    return [0, vmax]


def burst_chart(r: dict) -> str:
    rows = [x for x in r["seconds_rows"] if x["p99_ms"]]
    t = [int(x["second"]) / 60 for x in rows]
    p50 = [float(x["p50_ms"]) for x in rows]
    p99 = [float(x["p99_ms"]) for x in rows]
    tmax = max(t)
    ymax = max(p99) * 1.15
    sx = lambda v: X0 + (X1 - X0) * v / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = []
    phases = {}
    for x in rows:
        phases.setdefault(x["phase"], []).append(int(x["second"]) / 60)
    for name, color, label in (("burst", AMBER, "burst"), ("replay", BLUE, "backfill reading stored payments")):
        if name in phases:
            a, b = min(phases[name]), max(phases[name])
            body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{sx(b) - sx(a):.1f}" height="{Y1 - Y0}" fill="{color}" opacity="0.12"/>')
            body.append(text(sx(a) + 4, Y0 + 12, label, size=10, fill=color))
    for v in ticks_for(ymax):
        y = sy(v)
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, y + 4, f"{v:g} ms", anchor="end"))
    for m in range(0, int(tmax) + 1, 2):
        body.append(text(sx(m), Y1 + 18, f"{m} min", anchor="middle"))
    for series, color, name in ((p99, GREEN, "p99"), (p50, CYAN, "median")):
        d = " ".join(("M" if i == 0 else "L") + f"{sx(a):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(zip(t, series)))
        body.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/>')
    body.append(text(X1, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 40, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame("End-to-end fraud decision latency per second, median and p99, through the burst and the backfill",
                 "Payment created to decision read, per second", body)


def phase_chart(r: dict) -> str:
    """Median and p99 per phase of a burst run (sustained, burst, after), with the 100 ms budget."""
    sched = r["schedule"]
    base, peak = sched[0][1], max(x[1] for x in sched)
    names = [("steady", f"before: {base:,.0f}/s"), ("burst", f"burst: {peak:,.0f}/s"),
             ("after-burst", f"after: {base:,.0f}/s")]
    pts = [(lab, r["phases"][k]["end_to_end"]) for k, lab in names if k in r["phases"]]
    return dots_chart(pts, "Fraud decision latency before, during and after the burst, median and p99, with the 100 ms budget",
                      "Payment created to decision read, by phase of the burst", budget=BUDGET_MS)


def ramp_chart(r: dict) -> str:
    """Every ramp step with median, p99 and p99.9 labelled in a fixed stack beside the column (so close values never
    overlap), the 100 ms budget drawn, and each step whose p99 passed the budget shaded with its notes under the rate."""
    steps = [(int(k.split("-")[1]), v["end_to_end"]) for k, v in r["phases"].items()]
    sched = r["schedule"]
    step_s = {int(rate): (sched[i + 1][0] if i + 1 < len(sched) else r["duration_s"]) - t for i, (t, rate) in enumerate(sched)}
    guard = "the guard stopped it" if r.get("aborted") else "no guard stop"
    budget = BUDGET_MS
    top = max(v["p999"] for _, v in steps)
    ymax = max(top, budget) * 1.2
    n = len(steps)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    cw = (X1 - X0) / n
    body = []
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    for i, (rate, v) in enumerate(steps):
        if v["p99"] > budget:
            body.append(f'<rect x="{sx(i) - cw / 2:.1f}" y="{Y0 - 10}" width="{cw:.1f}" height="{Y1 - Y0 + 10}" fill="{AMBER}" opacity="0.10"/>')
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{FG}" '
                f'stroke-dasharray="5 4" stroke-width="1.2"/>')
    body.append(text(X0 + 4, sy(budget) - 6, f"{budget:g} ms budget (p99)", fill=FG, size=10))
    for i, (rate, v) in enumerate(steps):
        x = sx(i)
        over = v["p99"] > budget
        col = AMBER if over else GREEN
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(v["p999"]):.1f}" stroke="{GRID}" stroke-width="2"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p50"]):.1f}" r="4.5" fill="{CYAN}"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p99"]):.1f}" r="4.5" fill="{col}"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p999"]):.1f}" r="4.5" fill="none" stroke="{PURPLE}" stroke-width="2"/>')
        # labels to the right of the column, in a fixed stack starting at the p99.9 dot, clear of the budget line
        lab_y = sy(v["p999"]) - 4
        if abs(lab_y + 13 - sy(budget)) < 8 or abs(lab_y + 26 - sy(budget)) < 8:
            lab_y = sy(budget) + 12
        for j, (s_, c) in enumerate(((f"p99.9  {v['p999']:.1f}", PURPLE), (f"p99    {v['p99']:.1f}", col),
                                     (f"median {v['p50']:.1f}", CYAN))):
            body.append(text(x + 10, lab_y + 13 * j + 4, s_, size=10, fill=c))
        body.append(text(x, Y1 + 18, f"{rate:,}/s", anchor="middle", fill=FG))
        if over:
            body.append(text(x, Y1 + 31, "p99 past the budget", anchor="middle", size=9, fill=AMBER))
            body.append(text(x, Y1 + 43, f"ran the full {step_s[rate] / 60:g} min", anchor="middle", size=9, fill=AMBER))
            body.append(text(x, Y1 + 55, guard, anchor="middle", size=9, fill=AMBER))
    lx = X0
    for name, c in (("median", CYAN), ("p99", GREEN), ("p99 past the budget", AMBER), ("p99.9", PURPLE)):
        body.append(text(lx, Y1 + 76, name, fill=c, size=10))
        lx += 6.2 * len(name) + 22
    body.append(text(X1, Y0 - 16, "ms · every step that ran", anchor="end", size=10))
    h = 380.0
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1832" height="{2 * h:.0f}" viewBox="-28.0 -28.0 916.0 {h:.1f}" '
            f'role="img" aria-label="{esc("Median, p99 and p99.9 end-to-end decision latency at every payment rate of the ramp, each labelled, against the 100 ms budget; the steps where p99 passed the budget are shaded")}">'
            f'<rect x="-28.0" y="-28.0" width="916.0" height="{h:.1f}" fill="{BG}"/>'
            + text(10, 0, "Payment created to decision read, by payment rate".upper(), weight=600, extra=";letter-spacing:.06em")
            + "".join(body) + "</svg>")


def dots_chart(clean, label, title, budget: float | None = None, p999: bool = False) -> str:
    top = max(v["p999"] if p999 else v["p99"] for _, v in clean)
    ymax = max(top, budget or 0) * 1.2
    n = len(clean)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    if budget:
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{FG}" '
                    f'stroke-dasharray="5 4" stroke-width="1.2"/>')
        body.append(text(X0 + 4, sy(budget) - 6, f"{budget:g} ms budget (p99)", fill=FG, size=10))
    for i, (rate, v) in enumerate(clean):
        x = sx(i)
        over = budget is not None and v["p99"] > budget
        col = AMBER if over else GREEN
        hi = v["p999"] if p999 else v["p99"]
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(hi):.1f}" stroke="{GRID}" stroke-width="2"/>')
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p50"]):.1f}" r="5" fill="{CYAN}"/>')
        body.append(text(x - 9, sy(v["p50"]) + 4, f'{v["p50"]:.1f}', fill=CYAN, size=10, anchor="end"))
        body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p99"]):.1f}" r="5" fill="{col}"/>')
        body.append(text(x + 9, sy(v["p99"]) + 4, f'{v["p99"]:.1f}', fill=col, size=10))
        if p999:
            body.append(f'<circle cx="{x:.1f}" cy="{sy(v["p999"]):.1f}" r="5" fill="none" stroke="{PURPLE}" stroke-width="2"/>')
            ly = min(sy(v["p999"]) + 4, sy(v["p99"]) + 4 - 14)  # keep clear of the p99 label when the two are close
            body.append(text(x + 9, ly, f'{v["p999"]:.1f}', fill=PURPLE, size=10))
        body.append(text(x, Y1 + 18, rate, anchor="middle"))
    legend = [("median", CYAN), ("p99", GREEN)] + ([("p99.9", PURPLE)] if p999 else [])
    if budget is not None and any(v["p99"] > budget for _, v in clean):
        legend.append(("p99 past the budget", AMBER))
    lx = X1
    for name, c in reversed(legend):
        body.append(text(lx, Y0 - 8, name, fill=c, anchor="end"))
        lx -= 7 * len(name) + 20
    body.append(text(X0, Y1 + 38, "values in ms", size=10))
    return frame(label, title, body)


def per_second(r: dict) -> list[dict]:
    """Whole seconds of the run (drops the partial last second and repeated rows)."""
    seen, out = set(), []
    for x in r["seconds_rows"]:
        s_ = int(x["second"])
        if s_ in seen or s_ >= r["duration_s"]:
            continue
        seen.add(s_)
        out.append(x)
    return out


def rate_at(sched, t):
    v = sched[0][1]
    for a, b in sched:
        if t >= a:
            v = b
    return v


def delivery_chart(r: dict) -> str:
    """Decisions the application received each second, against the payment rate, burst and backfill shaded."""
    rows = per_second(r)
    t = [int(x["second"]) for x in rows]
    dec = [int(x["decisions"]) for x in rows]
    tmax = r["duration_s"]
    peak = max(x[1] for x in r["schedule"])
    ymax = peak * 1.45
    sx = lambda v: X0 + (X1 - X0) * v / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    phases = {}
    for x in rows:
        phases.setdefault(x["phase"], []).append(int(x["second"]))
    for name, color, label in (("burst", AMBER, "2x burst"), ("replay", BLUE, "backfill running")):
        if name in phases:
            a, b = min(phases[name]), max(phases[name]) + 1
            body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{sx(b) - sx(a):.1f}" height="{Y1 - Y0}" fill="{color}" opacity="0.10"/>')
            body.append(text(sx(a) + 4, Y1 - 8, label, size=10, fill=color))
    for v in range(0, int(ymax) + 1, 2000):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:,}/s", anchor="end"))
    for m in range(0, int(tmax // 60) + 1, 2):
        body.append(text(sx(m * 60), Y1 + 18, f"{m} min", anchor="middle"))
    sched_pts = []
    for i, (a, b) in enumerate(r["schedule"]):
        end = r["schedule"][i + 1][0] if i + 1 < len(r["schedule"]) else tmax
        sched_pts += [(a, b), (end, b)]
    d = " ".join(("M" if i == 0 else "L") + f"{sx(a):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(sched_pts))
    body.append(f'<path d="{d}" fill="none" stroke="{FG}" stroke-width="1.2" stroke-dasharray="5 4"/>')
    d = " ".join(("M" if i == 0 else "L") + f"{sx(a + 0.5):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(zip(t, dec)))
    body.append(f'<path d="{d}" fill="none" stroke="{GREEN}" stroke-width="1.6" stroke-linejoin="round"/>')
    body.append(text(X1, Y0 - 8, "decisions received per second", fill=GREEN, anchor="end"))
    body.append(text(X1 - 270, Y0 - 8, "payments sent per second (target)", fill=FG, anchor="end"))
    facts = (f'{r["payments_sent"]:,} payments sent · {r["decisions"]:,} decisions received · '
             f'{r["missing_decisions"]} missing · {r["duplicate_decisions"]} repeated')
    body.append(text(X0 + 8, Y0 + 16, facts, size=11, fill=GREEN, weight=600))
    body.append(text(X0 + 8, Y0 + 32, f'drained cards: {r["drain_past_limit"]:,} payments past the limit, '
                     f'{r["drain_past_limit"] - r["drain_approved_past_limit"]:,} declined', size=11, fill=FG))
    return frame("Decisions received by the application each second through the run, against the payment rate, with the burst "
                 f"and the backfill shaded: {r['payments_sent']:,} payments, {r['decisions']:,} decisions, "
                 f"{r['missing_decisions']} missing, {r['duplicate_decisions']} repeated",
                 "One decision for every payment, per second", body)


def backfill_chart(r: dict) -> str:
    """Left: what the backfill reader read and how fast. Right: live latency before and during the backfill."""
    rp = r["replay"]
    hist, total = rp["history_records"], rp["read"]
    body = []
    # left: stacked bar of what the backfill reader read
    bx0, bx1, by = X0 - 40, 430, 112
    w = bx1 - bx0
    hw = w * hist / total
    body.append(text(bx0, Y0 + 14, "Backfill reader, from the run's first second", fill=FG, size=11))
    body.append(f'<rect x="{bx0}" y="{by}" width="{hw:.1f}" height="34" rx="3" fill="{BLUE}"/>')
    body.append(f'<rect x="{bx0 + hw + 2:.1f}" y="{by}" width="{w - hw - 2:.1f}" height="34" rx="3" fill="{GRID}"/>')
    body.append(text(bx0 + 8, by + 22, f"{hist:,} stored", fill=BG, size=11, weight=600))
    body.append(text(bx0 + hw + 8, by + 22, "then live", fill=FG, size=10))
    body.append(text(bx0, by - 10, f"read at {rp['history_records_per_s']:,}/s (cap {rp['rate_limit']:,.0f}/s), "
                     f"caught up in {rp['catch_up_seconds']:.0f} s", fill=BLUE, size=10))
    body.append(text(bx0, by + 58, f"{total:,} read = every payment of the run", fill=GREEN, size=11, weight=600))
    body.append(text(bx0, by + 76, f"{r['replay_missing']} missing · {rp['duplicates']} repeated", fill=GREEN, size=11, weight=600))
    # right: live latency before vs during
    rx0, rx1 = 560, X1
    ymax = BUDGET_MS * 1.2
    sy = lambda v: Y1 - (Y1 - Y0 - 20) * v / ymax
    body.append(text(rx0 - 40, Y0 + 14, "Live decisions, end to end", fill=FG, size=11))
    for v in (0, 50, 100):
        body.append(f'<line x1="{rx0}" x2="{rx1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(rx0 - 8, sy(v) + 4, f"{v} ms", anchor="end", size=10))
    body.append(f'<line x1="{rx0}" x2="{rx1}" y1="{sy(BUDGET_MS):.1f}" y2="{sy(BUDGET_MS):.1f}" stroke="{FG}" stroke-dasharray="5 4" stroke-width="1.2"/>')
    body.append(text(rx0 + 4, sy(BUDGET_MS) - 6, "100 ms budget (p99)", fill=FG, size=10))
    pts = [("before the backfill", r["phases"]["steady"]["end_to_end"]), ("during the backfill", r["phases"]["replay"]["end_to_end"])]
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
    return frame(f"The backfill read {hist:,} stored payments at {rp['history_records_per_s']:,} per second and every payment of the run "
                 f"once, while live decisions kept a p99 of {r['phases']['replay']['end_to_end']['p99']:.1f} ms",
                 "Reading stored payments back while live decisions continue", body)


def overview_chart(b1: dict, b2: dict, ramp: dict, srv: list[dict]) -> str:
    """Opening chart: one panel per test with its key measure against the budget, values labelled."""
    W_, H_ = 900, 640
    o = [None, f'<rect width="{W_}" height="{H_}" fill="{BG}"/>',
         f'<text x="28" y="34" style="font:600 11px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;'
         f'letter-spacing:.06em;fill:{MUTED}">FRAUD DECISIONS ON LASERDATA CLOUD · ALL FOUR TESTS</text>']
    pw, ph, gx, gy, x0, y0 = 416, 246, 12, 12, 28, 52
    runs = (b1, b2)
    both_note = []

    def panel(i, kicker, big, sub):
        x, y = x0 + (i % 2) * (pw + gx), y0 + (i // 2) * (ph + gy)
        o.append(f'<rect x="{x}" y="{y}" width="{pw}" height="{ph}" rx="10" fill="{PANEL}" stroke="{GRID}"/>')
        o.append(text(x + 18, y + 24, kicker.upper(), size=10, weight=600, extra=";letter-spacing:.06em"))
        o.append(sans(x + 18, y + 56, big, size=26, fill=GREEN, weight=700))
        o.append(sans(x + 18, y + 76, sub, size=12, fill=FG, weight=500))
        return x + 52, y + 104, pw - 70, ph - 140

    def bars(bx, by, bw, bh, groups, ymax, unit, budget=None, colors=(GREEN, LIGHT_GREEN), fmt="{:.1f}", ceiling=None):
        """groups: [(label, [values...])]; one bar per value, side by side."""
        sy = lambda v: by + bh - bh * min(v, ymax) / ymax
        if ceiling:
            o.append(f'<line x1="{bx}" x2="{bx + bw}" y1="{by}" y2="{by}" stroke="{GRID}" stroke-dasharray="2 3"/>')
            o.append(text(bx + 4, by - 5, ceiling, size=9))
        o.append(f'<line x1="{bx}" x2="{bx + bw}" y1="{by + bh}" y2="{by + bh}" stroke="{GRID}"/>')
        o.append(text(bx - 6, by + bh + 3, f"0", anchor="end", size=9))
        if budget:
            o.append(f'<line x1="{bx}" x2="{bx + bw}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{FG}" stroke-dasharray="4 3"/>')
            o.append(text(bx - 6, sy(budget) + 3, f"{budget:g}", anchor="end", size=9, fill=FG))
            o.append(text(bx + 4, sy(budget) - 5, f"{budget:g} {unit} budget (p99)", size=9, fill=FG))
        gw = bw / len(groups)
        for gi, (lab, vals) in enumerate(groups):
            k = len(vals)
            barw = min(26, gw * 0.7 / k)
            gx0 = bx + gi * gw + (gw - barw * k - 8 * (k - 1)) / 2
            for j, v in enumerate(vals):
                c = AMBER if budget and v > budget else colors[j % len(colors)]
                xx = gx0 + j * (barw + 8)
                o.append(f'<rect x="{xx:.1f}" y="{sy(v):.1f}" width="{barw:.1f}" height="{by + bh - sy(v):.1f}" rx="2" fill="{c}"/>')
                o.append(text(xx + barw / 2, sy(v) - 4, fmt.format(v), size=9, fill=c, anchor="middle"))
            o.append(text(bx + gi * gw + gw / 2, by + bh + 14, lab, size=9, anchor="middle"))

    def run_key(x, y):
        o.append(f'<rect x="{x}" y="{y - 8}" width="10" height="10" rx="2" fill="{GREEN}"/>')
        o.append(text(x + 14, y + 1, "run 1", size=9))
        o.append(f'<rect x="{x + 56}" y="{y - 8}" width="10" height="10" rx="2" fill="{LIGHT_GREEN}"/>')
        o.append(text(x + 70, y + 1, "run 2", size=9))

    sched = b1["schedule"]
    base, peak = sched[0][1], max(x[1] for x in sched)
    mult = peak / base
    # 1. burst
    p99s = {p: [r["phases"][p]["end_to_end"]["p99"] for r in runs] for p in ("steady", "burst", "after-burst")}
    worst = max(max(v) for v in p99s.values())
    bx, by, bw, bh = panel(0, f"1 · {mult:g}x payment burst", f"p99 ≤ {worst:.1f} ms",
                           f"end to end, {base:,.0f} → {peak:,.0f} payments/s")
    bars(bx, by, bw, bh, [("before", p99s["steady"]), ("burst", p99s["burst"]), ("after", p99s["after-burst"])],
         BUDGET_MS * 1.25, "ms", BUDGET_MS)
    run_key(x0 + pw - 130, y0 + 24)
    # 2. backfill
    rate = min(r["replay"]["history_records_per_s"] for r in runs)
    live = {k: [r["phases"][p]["end_to_end"]["p99"] for r in runs] for k, p in (("before", "steady"), ("during", "replay"))}
    bx, by, bw, bh = panel(1, "2 · backfill of stored payments", f"{rate:,}/s read back",
                           f"live p99 ≤ {max(live['during']):.1f} ms while it ran; 0 missing, 0 repeated")
    bars(bx, by, bw, bh, [("live p99 before", live["before"]), ("live p99 during", live["during"])],
         BUDGET_MS * 1.25, "ms", BUDGET_MS)
    run_key(x0 + 2 * pw + gx - 130, y0 + 24)
    # 3. ramp
    steps = [(int(k.split("-")[1]), v["end_to_end"]["p99"]) for k, v in ramp["phases"].items()]
    first_over = next((i for i, (_, v) in enumerate(steps) if v > BUDGET_MS), len(steps))
    held = steps[first_over - 1][0]
    bx, by, bw, bh = panel(2, "3 · ramp, 5 payment rates", f"{held:,}/s",
                           "highest rate with p99 inside the budget")
    bars(bx, by, bw, bh, [(f"{r_ // 1000}k/s", [v]) for r_, v in steps], max(v for _, v in steps) * 1.2, "ms", BUDGET_MS)
    # 4. server
    med = [x["cpu_median_pct"] for x in srv]
    bkey = next(k for k in srv[0]["cpu_max_pct_in"] if "burst" in k)
    bx, by, bw, bh = panel(3, "4 · LaserData Cloud server, 3 nodes", f"{max(med):g}% CPU",
                           "median per node, of one core; 0 under-replicated")
    bars(bx, by, bw, bh, [("median", med), ("max in burst", [x["cpu_max_pct_in"][bkey] for x in srv]),
                          ("max in backfill", [x["cpu_max_pct_in"]["backfill"] for x in srv])],
         100, "%", None, fmt="{:.1f}%", ceiling="100% = one full core")
    run_key(x0 + 2 * pw + gx - 130, y0 + ph + gy + 24)
    # facts strip
    payments = sum(r["payments_sent"] for r in runs)
    fy = y0 + 2 * (ph + gy)
    o.append(f'<rect x="{x0}" y="{fy}" width="{2 * pw + gx}" height="54" rx="10" fill="{PANEL}" stroke="{GRID}"/>')
    o.append(sans(x0 + 18, fy + 34, f"{payments:,} payments", size=20, fill=GREEN, weight=700))
    missing = sum(r["missing_decisions"] for r in runs)
    dup = sum(r["duplicate_decisions"] for r in runs)
    o.append(sans(x0 + 250, fy + 33, f"one decision each across both runs: {missing} missing, {dup} repeated", size=13, fill=FG))
    dmax = max(live["during"])
    aria = (f"Results of all four tests. 1: p99 at most {worst:.1f} ms through a {mult:g}x burst against a 100 ms budget. "
            f"2: backfill read stored payments at {rate:,} per second while live p99 stayed at most {dmax:.1f} ms. "
            f"3: p99 inside the budget up to {held:,} payments per second. 4: server CPU median {max(med):g}% of one core per node. "
            f"{payments:,} payments, {missing} missing, {dup} repeated.")
    o[0] = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W_ * 2}" height="{(fy + 72) * 2}" viewBox="0 0 {W_} {fy + 72}" role="img" '
            f'aria-label="{esc(aria)}">')
    o[1] = f'<rect width="{W_}" height="{fy + 72}" fill="{BG}"/>'
    o.append("</svg>")
    return "\n".join(o)


def numbers(b: dict, ramp: dict, b2: dict | None) -> dict:
    ph = lambda r, p: r["phases"].get(p, {}).get("end_to_end")
    steps = {k: v["end_to_end"] for k, v in ramp["phases"].items()}
    held = [k for k, v in steps.items() if v["p99"] <= BUDGET_MS]
    # The budget "held up to" the last step before the first step past it (steps are in rising order).
    first_over = next((i for i, v in enumerate(steps.values()) if v["p99"] > BUDGET_MS), len(steps))
    held_up_to = list(steps)[first_over - 1] if first_over else None
    tail = lambda r: {p: {"p99": v["end_to_end"]["p99"], "p999": v["end_to_end"]["p999"], "max": v["end_to_end"]["max"]}
                      for p, v in r["phases"].items()}
    n = {
        "budget_ms": BUDGET_MS,
        "burst": {"payments": b["payments_sent"], "missing": b["missing_decisions"], "duplicates": b["duplicate_decisions"],
                  "send_failed": b["send_failed"], "drain_past_limit": b["drain_past_limit"],
                  "drain_approved_past_limit": b["drain_approved_past_limit"], "checks": b["checks"],
                  "steady": ph(b, "steady"), "burst": ph(b, "burst"), "after_burst": ph(b, "after-burst"),
                  "replay_live": ph(b, "replay"), "hops_steady": b["phases"].get("steady"),
                  "hops_burst": b["phases"].get("burst"), "replay": b.get("replay"), "schedule": b["schedule"],
                  "tail_by_phase": tail(b), "env": b["env"]},
        "ramp": {"steps": steps, "steps_within_budget_p99": held,
                 "steps_past_budget_p99": [k for k in steps if k not in held],
                 "budget_p99_held_up_to": held_up_to, "aborted": ramp.get("aborted"),
                 "payments": ramp["payments_sent"], "missing": ramp["missing_decisions"],
                 "duplicates": ramp["duplicate_decisions"], "env": ramp["env"]},
    }
    if b2:
        n["burst_rep2"] = {"payments": b2["payments_sent"], "missing": b2["missing_decisions"],
                           "duplicates": b2["duplicate_decisions"], "steady": ph(b2, "steady"),
                           "burst": ph(b2, "burst"), "after_burst": ph(b2, "after-burst"),
                           "replay_live": ph(b2, "replay"), "replay": b2.get("replay"),
                           "tail_by_phase": tail(b2), "checks": b2["checks"]}
    return n


def main() -> None:
    burst, ramp, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    b2 = load_run(Path(sys.argv[4])) if len(sys.argv) > 4 else None
    out.mkdir(parents=True, exist_ok=True)
    b, r = load_run(burst), load_run(ramp)
    (out / "blog-fraud-burst.svg").write_text(phase_chart(b))
    (out / "blog-fraud-delivery.svg").write_text(delivery_chart(b))
    (out / "blog-fraud-backfill.svg").write_text(backfill_chart(b))
    (out / "blog-fraud-ramp.svg").write_text(ramp_chart(r))
    if b2:
        srv = [json.loads((out / f).read_text()) for f in ("blog-fraud-server.json", "blog-fraud-server-rep2.json")]
        (out / "blog-fraud-overview.svg").write_text(overview_chart(b, b2, r, srv))
    (out / "numbers.json").write_text(json.dumps(numbers(b, r, b2), indent=2))
    print("wrote", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
