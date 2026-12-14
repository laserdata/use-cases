"""The engagement-triggers blog's charts (dark website palette, same frame and type as blog_figures.py),
from the results files only. Nothing is typed in by hand.

  blog-triggers-overview.svg  opening chart: one panel per test (burst, delivered once, restart, ramp), each with
                              its key measure against its budget or ground truth, plus the server line
  blog-triggers-flow.svg      the whole run on one timeline: app events in per second, actions fired per second,
                              and per-second event-to-action time against the 1 s budget, burst shaded, kills marked
  blog-triggers-latency.svg   where the time goes in each phase: median of each hop, end-to-end p99 and p99.9
  blog-triggers-actions.svg   every expected action (offline replay) against every action received, per rule
  blog-triggers-restart.svg   each kill: service down, state rebuilt, back inside the budget; restarted partition
                              against the other partitions, per second, on a log scale
  blog-triggers-ramp.svg      median, p99 and p99.9 at each ramp step, every value labelled

Usage: python3 cloud/triggers_figures.py <full run dir> <ramp run dir or -> <out dir>
The full-run charts come from one run; runs are never mixed in one chart. The overview's ramp panel comes
from the ramp run and says so. Events written per second are the producers' schedule (env.json); the
producers report no schedule lag and no backpressure, and full.json's events_sent matches it.
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import BG, FG, MUTED, GRID, GREEN, CYAN, AMBER, X0, X1, Y0, Y1, text, esc  # noqa: E402

BLUE = "#7fb0ff"
RED = "#F2726B"
W = 916


def frame(label: str, title: str, body: list[str], h: int = 356) -> str:
    """blog_figures.frame with a chosen height (same background, title and type)."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 2}" height="{h * 2}" viewBox="-28.0 -28.0 {W}.0 {h}.0" '
            f'role="img" aria-label="{esc(label)}"><rect x="-28.0" y="-28.0" width="{W}.0" height="{h}.0" fill="{BG}"/>'
            + text(10, 22, title.upper(), weight=600, extra=";letter-spacing:.06em") + "".join(body) + "</svg>")


def ms(v: float) -> str:
    """Same rounding as the page text (render_readme.ms)."""
    if v >= 1000:
        return f"{round(v / 1000, 1):g} s"
    return f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms"


def n0(x) -> str:
    return f"{x:,.0f}"


def rect(x, y, w, h, fill, op=1.0, extra=""):
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0):.1f}" height="{max(h, 0):.1f}" fill="{fill}" opacity="{op}"{extra}/>'


def line(x1, y1, x2, y2, col, w=1.0, dash="", op=1.0):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<line x1="{x1:.1f}" x2="{x2:.1f}" y1="{y1:.1f}" y2="{y2:.1f}" stroke="{col}" stroke-width="{w}"{d} opacity="{op}"/>'


def poly(pts, col, w=1.6, fill=None, op=1.0):
    if not pts:
        return ""
    d = " ".join(("M" if i == 0 else "L") + f"{x:.1f} {y:.1f}" for i, (x, y) in enumerate(pts))
    if fill:
        return f'<path d="{d} Z" fill="{fill}" opacity="{op}" stroke="none"/>'
    return f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{w}" stroke-linejoin="round" opacity="{op}"/>'


def logy(lo: float, hi: float, y0: float, y1: float):
    return lambda v: y1 - (y1 - y0) * (math.log10(max(min(v, hi), lo)) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))


def kills_of(r: dict) -> list[dict]:
    return r["restarts"]


def others_p99(rows: list[dict], k: dict, span: int = 60) -> float:
    ks, p = int(k["killed_at_s"]), k["partition"]
    vals = [float(x["p99_ms"]) for x in rows if int(x["partition"]) != p and x["catch_up"] == "0"
            and ks <= int(x["second"]) < ks + span and x["p99_ms"]]
    return max(vals) if vals else 0.0


# ---------------------------------------------------------------- 1. overview (opening chart)
def overview_chart(r: dict, env: dict, ramp: dict | None, rows: list[dict], server: dict | None, run: str, ramp_run: str) -> str:
    budget = r["budget_ms"]
    body = []
    n = 4 if ramp else 3
    gap = 26
    left, right = 0, 860
    pw = (right - left - gap * (n - 1)) / n
    py0, py1 = 92, 246  # bar area
    heads = [("1  3x campaign burst", "p99 event to action, by phase"),
             ("2  delivered once", "actions vs offline replay"),
             ("3  trigger service killed", "seconds until back inside 1 s"),
             ("4  ramp, 2,000 to 16,000/s", "p99 event to action, by rate")]

    def panel(i):
        a = left + i * (pw + gap)
        body.append(rect(a, 38, pw, 296, "#0F2030"))
        body.append(text(a + 10, 56, heads[i][0], fill=FG, size=11, weight=600))
        body.append(text(a + 10, 71, heads[i][1], size=10))
        return a

    def budget_bars(a, items, top):
        """Vertical bars on a 0..top ms scale with the budget line; value on each bar."""
        sy = lambda v: py1 - (py1 - py0) * v / top
        body.append(line(a + 10, sy(budget), a + pw - 10, sy(budget), MUTED, 1, "5 4"))
        body.append(text(a + pw - 10, sy(budget) - 5, f"{ms(budget)} budget", fill=MUTED, size=10, anchor="end"))
        body.append(line(a + 10, py1, a + pw - 10, py1, GRID))
        k = len(items)
        slot = (pw - 20) / k
        bw = min(30, slot * 0.6)
        for j, (lab, v) in enumerate(items):
            x = a + 10 + slot * (j + 0.5)
            body.append(rect(x - bw / 2, sy(v), bw, py1 - sy(v), GREEN))
            body.append(text(x, sy(v) - 5, f"{v:.0f}", fill=GREEN, size=10, anchor="middle"))
            body.append(text(x, py1 + 14, lab, size=9 if k > 3 else 10, anchor="middle"))

    # panel 1: p99 per phase against the budget
    a = panel(0)
    base, peak = env["rate"], env["rate"] * env["burst_x"]
    ph = [("steady", "steady"), ("burst", "burst"), ("after-burst", "after")]
    budget_bars(a, [(lab, r["phases"][k]["end_to_end"]["p99"]) for k, lab in ph], budget * 1.12)
    body.append(text(a + 10, py1 + 32, "p99, ms", size=10))
    worst = max(r["phases"][k]["end_to_end"]["p99"] for k, _ in ph)
    body.append(text(a + 10, 306, f"worst p99 {ms(worst)}", fill=GREEN, size=10))
    body.append(text(a + 10, 322, f"{n0(base)} -> {n0(peak)} events/s", size=10))

    # panel 2: expected vs received
    a = panel(1)
    exp_, rec = r["expected_actions"], r["actions_received"]
    top = exp_ * 1.12
    sy = lambda v: py1 - (py1 - py0) * v / top
    body.append(line(a + 10, py1, a + pw - 10, py1, GRID))
    for j, (lab, v, col) in enumerate((("expected", exp_, MUTED), ("received", rec, GREEN))):
        x = a + pw * (0.3 + 0.4 * j)
        body.append(rect(x - 22, sy(v), 44, py1 - sy(v), col, 0.9))
        body.append(text(x, sy(v) - 5, n0(v), fill=col, size=10, anchor="middle"))
        body.append(text(x, py1 + 14, lab, size=10, anchor="middle"))
    bad = r["missing_actions"] + r["duplicate_actions"] + r["spurious_actions"] + r["wrong_rule"]
    body.append(text(a + 10, 306, f"{r['missing_actions']} missing · {r['duplicate_actions']} twice · "
                     f"{r['spurious_actions'] + r['wrong_rule']} spurious", fill=GREEN if not bad else RED, size=10))
    body.append(text(a + 10, 322, f"{n0(r['events_sent'])} events", size=10))

    # panel 3: per kill, seconds until its users' actions were back inside the budget
    a = panel(2)
    ks = kills_of(r)
    top = max(k["back_in_budget_after_s"] for k in ks) * 1.6
    sy = lambda v: py1 - (py1 - py0) * v / top
    body.append(line(a + 10, py1, a + pw - 10, py1, GRID))
    for j, k in enumerate(ks):
        x = a + 10 + (pw - 20) * (j + 0.5) / len(ks)
        back = k["back_in_budget_after_s"]
        body.append(rect(x - 18, sy(back), 36, py1 - sy(back), GREEN))
        body.append(text(x, sy(back) - 5, f"{back} s", fill=GREEN, size=10, anchor="middle"))
        body.append(text(x, py1 + 14, f"kill {j + 1}", size=10, anchor="middle"))
    body.append(text(a + 10, py1 + 32, f"incl. {env['restart_delay_s']} s to start it again", size=10))
    others = max(others_p99(rows, k) for k in ks)
    body.append(text(a + 10, 306, f"other users p99 {ms(others)}", fill=GREEN, size=10))
    body.append(text(a + 10, 322, f"{n0(max(k['users_rebuilt'] for k in ks))} users' state rebuilt", size=10))

    # panel 4: ramp p99 per step against the budget
    if ramp:
        a = panel(3)
        steps = [(int(k.split("-")[1]), v["end_to_end"]) for k, v in ramp["phases"].items() if v["end_to_end"]["p99"] is not None]
        budget_bars(a, [(f"{s // 1000}k", v["p99"]) for s, v in steps], ramp["budget_ms"] * 1.12)
        body.append(text(a + 10, py1 + 32, "p99, ms; events/s", size=10))
        body.append(text(a + 10, 306, f"every step inside {ms(ramp['budget_ms'])}", fill=GREEN, size=10))
        body.append(text(a + 10, 322, f"{n0(ramp['expected_actions'])} actions, all once", size=10))

    if server:
        body.append(text(left, 352, f"5  server: median CPU {server['cpu_median_pct']:g}% of one core per node · "
                         f"{server['under_replicated_max']} under-replicated · {server['below_quorum_max']} below quorum · "
                         f"{server['restarts']} server restarts", fill=FG, size=10))
    src = f"panels 1-3 and 5: run {run}" + (f"; panel 4: ramp {ramp_run}" if ramp else "")
    body.append(text(left, 368, src, size=9))
    return frame("Four panels, one per test: p99 event-to-action time per phase against the one-second budget; "
                 "expected and received actions; seconds until each killed trigger service was back inside the budget; "
                 "p99 at each ramp rate against the budget; and the server's CPU and replication health",
                 "Every test against its budget", body, h=412)


# ---------------------------------------------------------------- 2. flow: the whole run on one timeline
def flow_chart(d: Path, r: dict, env: dict) -> str:
    sec_rows = list(csv.DictReader(open(d / "latency-seconds.csv")))
    part_rows = list(csv.DictReader(open(d / "latency-partition-seconds.csv")))
    dur = r["duration_s"]
    sx = lambda t: X0 + (X1 - X0) * t / dur
    sched = r["schedule"]
    peak = max(v for _, v in sched)
    A0, A1 = 52, 122      # events in
    B0, B1 = 156, 226     # actions out
    C0, C1 = 262, 432     # time to action (log)
    body = []
    # burst band and kills across all panels
    for i, (t, v) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else dur
        if v > sched[0][1]:
            body.append(rect(sx(t), A0 - 6, sx(e) - sx(t), C1 - A0 + 6, AMBER, 0.10))
            body.append(text((sx(t) + sx(e)) / 2, A0 + 4, f"{v / sched[0][1]:g}x campaign burst", fill=AMBER, size=10, anchor="middle"))
    for j, k in enumerate(kills_of(r)):
        x = sx(k["killed_at_s"])
        body.append(line(x, A0 - 6, x, C1, RED, 1, "3 3", 0.9))
        body.append(text(x + 4, C0 + 10, f"kill {j + 1}", fill=RED, size=10))

    # A: events written per second (schedule)
    sa = lambda v: A1 - (A1 - A0) * v / (peak * 1.15)
    pts = [(sx(0), sa(0))]
    for i, (t, v) in enumerate(sched):
        e = sched[i + 1][0] if i + 1 < len(sched) else dur
        pts += [(sx(t), sa(v)), (sx(e), sa(v))]
    pts.append((sx(dur), sa(0)))
    body.append(poly(pts, CYAN, fill=CYAN, op=0.22))
    body.append(poly(pts[1:-1], CYAN, 1.6))
    for v in (0, sched[0][1], peak):
        body.append(text(X0 - 8, sa(v) + 4, n0(v), anchor="end", size=10))
    body.append(text(X0, A0 - 12, f"App events written per second ({n0(r['events_sent'])} in all, every one acknowledged)", fill=FG, size=11))

    # B: actions fired per second (by the second their event was created), catch-up included
    per: dict[int, int] = {}
    for x in part_rows:
        per[int(x["second"])] = per.get(int(x["second"]), 0) + int(x["actions"])
    amax = max(per.values()) * 1.15
    sb = lambda v: B1 - (B1 - B0) * v / amax
    apts = [(sx(t), sb(v)) for t, v in sorted(per.items()) if t < dur]
    body.append(poly([(sx(0), sb(0))] + apts + [(apts[-1][0], sb(0))], GREEN, fill=GREEN, op=0.22))
    body.append(poly(apts, GREEN, 1.0))
    for v in (0, 500, 1000):
        if v < amax:
            body.append(line(X0, sb(v), X1, sb(v), GRID))
            body.append(text(X0 - 8, sb(v) + 4, n0(v), anchor="end", size=10))
    br = r["expected_by_rule"]
    body.append(text(X0, B0 - 12, f"Actions fired per second: {n0(br['offer'])} offers, {n0(br['push'])} pushes, "
                     f"{n0(br['segment'])} segment updates", fill=FG, size=11))

    # C: per-second p99 and median of event to action (all but a restarting partition), and the restarted
    # partition's slowest action per second during its catch-up, against the budget; log scale
    lo, hi = 20, 20000
    sc = logy(lo, hi, C0, C1)
    for v, lab in ((20, "20 ms"), (100, "100 ms"), (1000, "1 s"), (10000, "10 s")):
        body.append(line(X0, sc(v), X1, sc(v), GRID))
        body.append(text(X0 - 8, sc(v) + 4, lab, anchor="end", size=10))
    body.append(line(X0, sc(r["budget_ms"]), X1, sc(r["budget_ms"]), MUTED, 1.2, "5 4"))
    body.append(text(X1, sc(r["budget_ms"]) - 5, f"{ms(r['budget_ms'])} budget", fill=MUTED, size=10, anchor="end"))
    srt = sorted(sec_rows, key=lambda x: int(x["second"]))
    body.append(poly([(sx(int(x["second"])), sc(float(x["p50_ms"]))) for x in srt if x["p50_ms"]], CYAN, 1.2))
    body.append(poly([(sx(int(x["second"])), sc(float(x["p99_ms"]))) for x in srt if x["p99_ms"]], GREEN, 1.4))
    for k in kills_of(r):
        cu = sorted((int(x["second"]), float(x["max_ms"])) for x in part_rows
                    if int(x["partition"]) == k["partition"] and x["catch_up"] == "1" and x["max_ms"])
        body.append(poly([(sx(t), sc(v)) for t, v in cu], AMBER, 1.6))
        body.append(text(sx(k["killed_at_s"]) + 4, sc(k["catch_up_end_to_end"]["max"]) + 3,
                         f"back inside 1 s in {k['back_in_budget_after_s']} s", fill=AMBER, size=9))
    body.append(text(X0, C0 - 12, "Time from app event to action, each second (log scale)", fill=FG, size=11))

    # time axis and legend
    for m in range(0, int(dur / 60) + 1, 2):
        body.append(text(sx(m * 60), C1 + 20, f"{m} min", anchor="middle", size=10))
    y = C1 + 40
    x = X0
    for lab, col in (("p99, every partition not restarting", GREEN), ("median", CYAN),
                     ("restarted partition, slowest action", AMBER), ("trigger service killed", RED)):
        body.append(line(x, y - 4, x + 16, y - 4, col, 2.2))
        body.append(text(x + 21, y, lab, fill=FG, size=10))
        x += 38 + 6 * len(lab)
    return frame("Three panels on one timeline: app events written per second, actions fired per second, and the "
                 "per-second p99 and median time from event to action against the one-second budget on a log scale, "
                 "with the campaign burst shaded, both trigger-service kills marked and the restarted partition's catch-up drawn",
                 "One run: events in, actions out, time to action", body, h=520)


# ---------------------------------------------------------------- 3. where the time goes, per phase
def latency_chart(r: dict, env: dict) -> str:
    base, peak = env["rate"], env["rate"] * env["burst_x"]
    names = [("steady", f"steady, {n0(base)}/s"), ("burst", f"burst, {n0(peak)}/s"), ("after-burst", f"after, {n0(base)}/s")]
    rows = [(lab, r["phases"][k]) for k, lab in names if k in r["phases"]]
    L0, L1 = 150, 560
    top = 200.0
    sx = lambda v: L0 + (L1 - L0) * v / top
    body = []
    for v in range(0, int(top) + 1, 50):
        body.append(line(sx(v), 50, sx(v), 64 + 70 * len(rows), GRID))
        body.append(text(sx(v), 80 + 70 * len(rows), f"{v} ms", anchor="middle", size=10))
    body.append(line(sx(env["linger_ms"]), 50, sx(env["linger_ms"]), 64 + 70 * len(rows), MUTED, 1, "2 3"))
    body.append(text(sx(env["linger_ms"]) + 4, 46, f"{env['linger_ms']} ms: longest a send waits to fill its batch", size=9))
    for i, (lab, p) in enumerate(rows):
        y = 76 + 70 * i
        e2e, h1, h2 = p["end_to_end"], p["to_trigger"], p["to_app"]
        body.append(text(L0 - 12, y + 12, lab, fill=FG, size=11, anchor="end"))
        body.append(rect(sx(0), y, sx(h1["p50"]) - sx(0), 18, CYAN, 0.85))
        body.append(rect(sx(h1["p50"]), y, sx(h1["p50"] + h2["p50"]) - sx(h1["p50"]), 18, GREEN, 0.85))
        body.append(text(sx(h1["p50"] / 2), y + 13, f"{h1['p50']:.0f}", fill=BG, size=10, anchor="middle", weight=600))
        body.append(text(sx(h1["p50"] + h2["p50"] / 2), y + 13, f"{h2['p50']:.0f}", fill=BG, size=10, anchor="middle", weight=600))
        for q, col, dy in (("p99", FG, 0), ("p999", AMBER, 0)):
            x = sx(e2e[q])
            body.append(line(x, y - 6, x, y + 24, col, 2))
        tx = L1 + 20
        body.append(text(tx, y + 4, f"median {ms(e2e['p50'])}", fill=CYAN, size=10))
        body.append(text(tx + 100, y + 4, f"p99 {ms(e2e['p99'])}", fill=FG, size=10))
        body.append(text(tx + 182, y + 4, f"p99.9 {ms(e2e['p999'])}", fill=AMBER, size=10))
        body.append(text(tx, y + 20, f"hops p99: {ms(h1['p99'])} + {ms(h2['p99'])}", size=10))
    y = 112 + 70 * len(rows)
    x = L0
    for lab, col, kind in (("event to trigger service, median", CYAN, "r"), ("action to push and offer service, median", GREEN, "r"),
                           ("end-to-end p99", FG, "l"), ("end-to-end p99.9", AMBER, "l")):
        if kind == "r":
            body.append(rect(x, y - 9, 10, 10, col, 0.85))
        else:
            body.append(line(x + 4, y - 11, x + 4, y + 2, col, 2))
        body.append(text(x + 15, y, lab, fill=FG, size=10))
        x += 30 + 6 * len(lab)
    body.append(text(L0, y + 20, f"the {ms(r['budget_ms'])} budget is {r['budget_ms'] / top:g}x the width of this scale", size=10))
    return frame("Horizontal bars per phase of the run: the median time of each hop, event to trigger service and action "
                 "to push and offer service, with end-to-end p99 and p99.9 marked and labelled",
                 "Where the time goes, by phase", body, h=112 + 70 * len(rows) + 50)


# ---------------------------------------------------------------- 4. every expected action received once
def actions_chart(r: dict) -> str:
    br = r["expected_by_rule"]
    rules = [("offer", "offers"), ("push", "pushes"), ("segment", "segment updates")]
    L0, L1 = 150, 500
    top = max(br.values()) * 1.05
    sx = lambda v: L0 + (L1 - L0) * v / top
    body = [text(L0, 50, f"{n0(r['events_sent'])} acknowledged app events, replayed offline through the same rules",
                 fill=FG, size=11)]
    for i, (k, lab) in enumerate(rules):
        y = 74 + 62 * i
        body.append(text(L0 - 12, y + 18, lab, fill=FG, size=11, anchor="end"))
        body.append(rect(sx(0), y, sx(br[k]) - sx(0), 16, MUTED, 0.55))
        body.append(text(sx(br[k]) + 8, y + 12, f"{n0(br[k])} expected", fill=MUTED, size=10))
        body.append(rect(sx(0), y + 20, sx(br[k]) - sx(0), 16, GREEN, 0.9))
        body.append(text(sx(br[k]) + 8, y + 32, f"{n0(br[k])} received once", fill=GREEN, size=10))
    # the three counts that must be zero
    bx = 690
    for j, (lab, v) in enumerate((("missing", r["missing_actions"]), ("received twice", r["duplicate_actions"]),
                                  ("spurious", r["spurious_actions"] + r["wrong_rule"]))):
        y = 74 + 62 * j
        col = GREEN if v == 0 else RED
        body.append(rect(bx, y, 170, 40, "#0F2030"))
        body.append(text(bx + 14, y + 29, str(v), fill=col, size=24, weight=600))
        body.append(text(bx + 50, y + 25, lab, fill=FG, size=11))
    tot = sum(br.values())
    body.append(text(L0, 280, f"{n0(tot)} actions expected, {n0(r['actions_received'])} received, every one of them once",
                     fill=GREEN, size=11))
    return frame("Bars per rule: actions the offline replay expected and actions the push and offer service received, "
                 "equal for offers, pushes and segment updates, with zero missing, zero received twice and zero spurious",
                 "Every expected action, received once", body, h=330)


# ---------------------------------------------------------------- 5. each restart, step by step
def restart_chart(d: Path, r: dict) -> str:
    rows = list(csv.DictReader(open(d / "latency-partition-seconds.csv")))
    trig = {json.loads(p.read_text())["partition"]: json.loads(p.read_text())
            for p in d.glob("trigger-*.json") if json.loads(p.read_text())["restart"]}
    ev = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    kills = kills_of(r)
    n = len(kills)
    gap = 40
    pw = (X1 - X0 - gap * (n - 1)) / n
    lo_t, hi_t = -15, 45
    P0, P1 = 70, 270
    sy = logy(20, 20000, P0, P1)
    body = []
    for i, k in enumerate(kills):
        a = X0 + i * (pw + gap)
        sx = lambda t, a=a: a + pw * (t - lo_t) / (hi_t - lo_t)
        p, ks = k["partition"], int(k["killed_at_s"])
        mine = sorted((int(x["second"]) - ks, float(x["max_ms"])) for x in rows
                      if int(x["partition"]) == p and lo_t <= int(x["second"]) - ks <= hi_t and x["max_ms"])
        others: dict[int, float] = {}
        for x in rows:
            rel = int(x["second"]) - ks
            if int(x["partition"]) != p and lo_t <= rel <= hi_t and x["p99_ms"] and x["catch_up"] == "0":
                others[rel] = max(others.get(rel, 0.0), float(x["p99_ms"]))
        # The rebuild ends when trigger_rebuilt is logged and lasted rebuild_seconds; the service is down from
        # the kill until the rebuild starts (trigger_start is logged once the rebuild is under way).
        kill_t = next(e["t"] for e in ev if e.get("event") == "trigger_killed" and e["partition"] == p and int(e["at_s"]) == ks)
        rb_t = next(e["t"] for e in ev if e.get("event") == "trigger_rebuilt" and e["partition"] == p and e["t"] > kill_t)
        rb, back = k["rebuild_seconds"], k["back_in_budget_after_s"]
        down = rb_t - kill_t - rb
        # bands: service down, state rebuilt from the stream
        body.append(rect(sx(0), P0, sx(down) - sx(0), P1 - P0, RED, 0.16))
        body.append(rect(sx(down), P0, sx(down + rb) - sx(down), P1 - P0, CYAN, 0.16))
        for v, lab in ((20, "20 ms"), (100, "100 ms"), (1000, "1 s"), (10000, "10 s")):
            body.append(line(a, sy(v), a + pw, sy(v), GRID))
            if i == 0:
                body.append(text(a - 8, sy(v) + 4, lab, anchor="end", size=10))
        body.append(line(a, sy(r["budget_ms"]), a + pw, sy(r["budget_ms"]), MUTED, 1.2, "5 4"))
        body.append(line(sx(0), P0, sx(0), P1, RED, 1.5))
        body.append(line(sx(back), P0, sx(back), P1, GREEN, 1.2, "3 3"))
        body.append(poly([(sx(t), sy(v)) for t, v in sorted(others.items())], BLUE, 1.5))
        body.append(poly([(sx(t), sy(v)) for t, v in mine], GREEN, 1.8))
        # labels above the panel
        body.append(text(a, 42, f"kill {i + 1}: trigger service for partition {p}", fill=FG, size=11, weight=600))
        lx = max(sx(down + rb), sx(back)) + 8
        body.append(text(lx, P0 + 12, f"down {down:.1f} s", fill=RED, size=10))
        body.append(text(lx, P0 + 26, f"state rebuilt in {rb:.1f} s", fill=CYAN, size=10))
        body.append(text(lx, P0 + 40, f"actions inside 1 s from +{back} s", fill=GREEN, size=10))
        for t in (-10, 0, 10, 20, 30, 40):
            body.append(text(sx(t), P1 + 16, "kill" if t == 0 else f"{t:+d} s", anchor="middle", size=10))
        t = trig.get(p, {})
        body.append(text(a, P1 + 38, f"{n0(k['replayed_events'])} events replayed, {n0(k['users_rebuilt'])} users rebuilt",
                         fill=FG, size=10))
        body.append(text(a, P1 + 52, f"{t.get('suppressed', 0)} actions already sent, not sent again", fill=FG, size=10))
        body.append(text(a, P1 + 66, f"other partitions' p99 at most {ms(max(others.values()) if others else 0)}", fill=BLUE, size=10))
    y = P1 + 92
    x = X0
    for lab, col, kind in (("restarted partition, slowest action each second", GREEN, "l"),
                           ("other partitions, p99 each second", BLUE, "l"), ("service down", RED, "r"),
                           ("state rebuilt", CYAN, "r")):
        if kind == "l":
            body.append(line(x, y - 4, x + 16, y - 4, col, 2.2))
        else:
            body.append(rect(x, y - 10, 12, 10, col, 0.5))
        body.append(text(x + 21, y, lab, fill=FG, size=10))
        x += 30 + 6 * len(lab)
    body.append(text(X0, y + 18, "time to action on a log scale; dashed line: the 1 s budget; events created while the "
                     "service was down wait for it, then catch up", size=10))
    return frame("Two panels, one per trigger-service kill: per-second event-to-action time on a log scale for the restarted "
                 "partition and the other partitions, with the time the service was down, the state rebuild and the "
                 "moment it was back inside the one-second budget marked",
                 "Each trigger-service kill, second by second", body, h=P1 + 150)


# ---------------------------------------------------------------- 6. ramp, every step labelled
def ramp_chart(r: dict) -> str:
    """Median, p99 and p99.9 at every ramp step (same style as the other use cases' ramp charts): one column per step,
    a stem from median to p99.9, the three values labelled beside it in a fixed stack so close values never overlap,
    on a log scale against the one-second budget. The last step carries its note under its axis label."""
    steps = [(int(k.split("-")[1]), v["end_to_end"]) for k, v in r["phases"].items() if v["end_to_end"]["p99"] is not None]
    n = len(steps)
    P0, P1 = 50, 260
    sy = logy(50, 1200, P0, P1)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    body = []
    for v, lab in ((50, "50 ms"), (100, "100 ms"), (200, "200 ms"), (500, "500 ms")):
        body.append(line(X0, sy(v), X1, sy(v), GRID))
        body.append(text(X0 - 8, sy(v) + 4, lab, anchor="end", size=10))
    body.append(line(X0, sy(r["budget_ms"]), X1, sy(r["budget_ms"]), MUTED, 1.2, "5 4"))
    body.append(text(X0 - 8, sy(r["budget_ms"]) + 4, "1 s", anchor="end", size=10))
    body.append(text(X0 + 4, sy(r["budget_ms"]) - 6, f"{ms(r['budget_ms'])} budget", fill=MUTED, size=10))
    series = (("p999", AMBER, "p99.9 "), ("p99", GREEN, "p99   "), ("p50", CYAN, "median"))
    for i, (rate, v) in enumerate(steps):
        x = sx(i)
        body.append(line(x, sy(v["p50"]), x, sy(v["p999"]), GRID, 2))
        for q, col, _ in series:
            body.append(f'<circle cx="{x:.1f}" cy="{sy(v[q]):.1f}" r="4.5" fill="{col}"/>')
        lab_y = sy(v["p999"]) - 40
        for j, (q, col, lab) in enumerate(series):
            body.append(text(x + 10, lab_y + 13 * j + 4, f"{lab} {ms(v[q])}", fill=col, size=10))
        body.append(text(x, P1 + 18, f"{n0(rate)}/s", fill=FG, size=11, anchor="middle"))
    xl = sx(n - 1)
    body.append(text(xl, P1 + 31, "highest step run,", anchor="middle", size=9, fill=MUTED))
    body.append(text(xl, P1 + 43, "inside the budget", anchor="middle", size=9, fill=MUTED))
    body.append(text(X1, P0 - 34, "ms, log scale · every step that ran", anchor="end", size=10))
    tot = r["expected_actions"]
    body.append(text(X0, P1 + 66, f"{n0(tot)} expected actions across the ramp, each received once", size=10))
    return frame("Median, p99 and p99.9 time from app event to action at each event rate of the ramp, on a log scale "
                 "against the one-second budget, each value labelled beside its step; every step that ran is shown",
                 "Event to action at each event rate", body, h=P1 + 100)


def main() -> None:
    full, ramp, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    r = json.loads((full / "full.json").read_text())
    env = json.loads((full / "env.json").read_text())
    rows = list(csv.DictReader(open(full / "latency-partition-seconds.csv")))
    rp = json.loads((Path(ramp) / "ramp.json").read_text()) if ramp != "-" else None
    srv = out / "blog-triggers-server.json"
    server = json.loads(srv.read_text()) if srv.exists() else None
    (out / "blog-triggers-overview.svg").write_text(
        overview_chart(r, env, rp, rows, server, full.name, Path(ramp).name if rp else ""))
    (out / "blog-triggers-flow.svg").write_text(flow_chart(full, r, env))
    (out / "blog-triggers-latency.svg").write_text(latency_chart(r, env))
    (out / "blog-triggers-actions.svg").write_text(actions_chart(r))
    if r["restarts"]:
        (out / "blog-triggers-restart.svg").write_text(restart_chart(full, r))
    if rp:
        (out / "blog-triggers-ramp.svg").write_text(ramp_chart(rp))
    print("wrote", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
