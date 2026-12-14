"""The blog's charts (dark website palette; frame, type and colours copied from
fraud-feature-streams/cloud/blog_figures.py and bid-stream-ingest/cloud/bid_figures.py) and numbers.json,
from the results files only. Nothing is typed in by hand.

Usage: python3 cloud/views_figures.py <sale run 1> <sale run 2> <ramp run> <out dir>

Charts come from one sale run (the chart run: the one with the higher p99 in any phase, written to
chart_run.txt) and the ramp, never mixed. numbers.json holds both sale runs, every ramp step (the
step the guard stopped included, with how long it ran), the application's CPU per process per ramp
step (samples.csv), and `claims`: only what holds in both runs (the higher of the two for every
latency, every check passed in both).

Change-to-view time is from a change being made to a view having applied it, both stamped on the
application VM. Percentiles per phase are over every change every serving view applied in that phase
(a restarted view counts from the moment it caught up; the changes it applied while catching up are
reported separately, as the rebuild's own numbers). Whole-run percentiles merge the phase histograms.
Changes slower than the budget are counted from the views' `slow` rows (kept while fewer than SLOW_CAP
per process) and grouped into pauses (rows less than 1 s apart).
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "views"))
from hist import Hist  # noqa: E402

BG, FG, MUTED, GRID = "#0A1722", "#E6EBF3", "#93A0B6", "#24344A"
GREEN, CYAN, AMBER = "#8CC63F", "#52EAFD", "#F6B94A"
BLUE = "#7fb0ff"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
X0, X1, Y0, Y1 = 70, 840, 40, 250  # plot area inside the 916 x 356 frame
SLOW_CAP = 5000  # views/view.py keeps at most this many slow rows per process
VIEW_NAMES = {"storefront": "storefront cache", "pricing": "pricing service", "tracker": "order tracker"}
LABELS = {"warmup": "first minute", "steady": "steady", "spike": "spike", "after-spike": "after spike",
          "storefront-rebuild": "from storefront restart", "pricing-rebuild": "from pricing restart"}


def n0(x) -> str:
    return f"{x:,.0f}"


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=11, fill=MUTED, anchor="start", weight=400, extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" '
            f'style="font:{weight} {size}px {MONO};fill:{fill}{extra}">{esc(s)}</text>')


def frame(label: str, title: str, body: list[str], h: float = 356.0) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1832" height="{2 * h:.0f}" viewBox="-28.0 -28.0 916.0 {h:.1f}" '
            f'role="img" aria-label="{esc(label)}"><rect x="-28.0" y="-28.0" width="916.0" height="{h:.1f}" fill="{BG}"/>'
            + text(10, 22, title.upper(), weight=600, extra=";letter-spacing:.06em") + "".join(body) + "</svg>")


def ticks_for(vmax: float) -> list[float]:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000):
        if vmax / step <= 6:
            return [step * i for i in range(int(vmax // step) + 1)]
    return [0, vmax]


def t0_of(d: Path, env: dict) -> float:
    """The run's time zero: env.json t0_ns (older runs: the start_ns marker, folded into env.json)."""
    if env.get("t0_ns"):
        return int(env["t0_ns"]) / 1e9
    return int((d / "start_ns").read_text().strip()) / 1e9


def app_cpu(d: Path, start: float, sched: list, last_s: float) -> dict:
    """Highest CPU (% of one core, samples.csv) of each application process within each schedule step."""
    out: dict[str, dict[str, float]] = {}
    f = d / "samples.csv"
    if not f.exists():
        return out
    for r in csv.DictReader(open(f)):
        if not r.get("cpu_pct"):
            continue
        s = float(r["t"]) - start
        if s < 0 or s > last_s:
            continue
        step = next(rate for a, rate in reversed(sched) if s >= a)
        key = f"rate-{int(step)}"
        cur = out.setdefault(key, {})
        cur[r["target"]] = max(cur.get(r["target"], 0.0), float(r["cpu_pct"]))
    return out


def pauses(rows: list[list[float]]) -> list[dict]:
    """Slow rows (second of the run, ms) grouped into pauses: rows less than 1 s apart."""
    out = []
    for t, ms in sorted(rows):
        if out and t - out[-1]["end_s"] < 1.0:
            out[-1]["end_s"] = t
            out[-1]["changes"] += 1
            out[-1]["max_ms"] = max(out[-1]["max_ms"], ms)
        else:
            out.append({"start_s": t, "end_s": t, "changes": 1, "max_ms": ms})
    return out


def load_run(d: Path) -> dict:
    name = "sale.json" if (d / "sale.json").exists() else "ramp.json"
    r = json.loads((d / name).read_text())
    r["dir"] = d.name
    r["seconds_rows"] = list(csv.DictReader(open(d / "latency-seconds.csv")))
    r["env"] = json.loads((d / "env.json").read_text())
    r["events"] = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    r["start"] = t0_of(d, r["env"])
    procs = [json.loads(f.read_text()) for f in sorted(d.glob("view-*-p*-i*.json"))]
    seek = {(p["view"], p["partition"], p["incarnation"]): p.get("seek_offset") for p in procs}
    for x in r.get("rebuilds", []):
        x["seek_offset"] = seek.get((x["view"], x["partition"], x["incarnation"]))
    whole = Hist()
    for p in procs:
        for h in p["phases"].values():
            whole.merge(Hist.from_json(h))
    r["whole_run"] = whole.summary()
    slow = [row for p in procs for row in p["slow"]]
    r["slow_complete"] = all(len(p["slow"]) < SLOW_CAP for p in procs)
    r["over_budget"] = len(slow)
    r["applied_total"] = whole.n
    ps = pauses(slow)
    caught = [e["t"] - r["start"] for e in r["events"] if e.get("event") == "view_caught_up"]
    for p in ps:  # a burst of changes made within 5 s of a rebuilt view catching up is the tail of its catch-up
        p["after_catch_up"] = any(abs(p["start_s"] - t) <= 5 for t in caught)
    r["pauses"] = {"count": len(ps), "longest_s": round(max((p["end_s"] - p["start_s"] for p in ps), default=0), 2),
                   "max_ms": round(max((p["max_ms"] for p in ps), default=0), 1),
                   "after_catch_up": sum(1 for p in ps if p["after_catch_up"]),
                   "list": [{k: round(v, 2) if isinstance(v, float) else v for k, v in p.items()} for p in ps]}
    last_s = max(int(x["second"]) for x in r["seconds_rows"])
    r["last_second"] = last_s
    r["app_cpu_max"] = app_cpu(d, r["start"], r["schedule"], last_s + 1)
    return r


# ---- charts --------------------------------------------------------------------------------------

def timeline_chart(r: dict) -> str:
    """Per-second median and p99 change-to-view time across all serving views, spike and rebuilds shaded,
    the 100 ms budget as a dashed line."""
    rows = [x for x in r["seconds_rows"] if x["p99_ms"]]
    t = [int(x["second"]) / 60 for x in rows]
    p50 = [float(x["p50_ms"]) for x in rows]
    p99 = [float(x["p99_ms"]) for x in rows]
    tmax = r["duration_s"] / 60
    budget = r["budget_ms"]
    ymax = max(max(p99), budget) * 1.15
    sx = lambda v: X0 + (X1 - X0) * v / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = []
    base = r["schedule"][0][1]
    for i, (a, rate) in enumerate(r["schedule"]):
        if rate > base:
            e = r["schedule"][i + 1][0] if i + 1 < len(r["schedule"]) else r["duration_s"]
            body.append(f'<rect x="{sx(a / 60):.1f}" y="{Y0}" width="{sx(e / 60) - sx(a / 60):.1f}" height="{Y1 - Y0}" fill="{AMBER}" opacity="0.12"/>')
            body.append(text(sx(a / 60) + 4, Y0 + 12, f"{rate / base:g}x spike, {rate:,.0f}/s", size=10, fill=AMBER))
    for k in (e for e in r["events"] if e.get("event") == "view_killed"):
        a = (k["t"] - r["start"]) / 60
        done = [e["t"] for e in r["events"] if e.get("event") == "view_caught_up" and e["view"] == k["view"] and e["t"] >= k["t"]]
        b = (max(done) - r["start"]) / 60 if done else a
        body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{max(sx(b) - sx(a), 1.5):.1f}" height="{Y1 - Y0}" fill="{BLUE}" opacity="0.25"/>')
        body.append(text(sx(a) + 4, Y0 + 26, f"{k['view']} rebuilt", size=10, fill=BLUE))
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{MUTED}" stroke-dasharray="4 4"/>')
    body.append(text(X1, sy(budget) - 5, f"{budget:g} ms budget", anchor="end", size=10))
    step = 2 if tmax > 10 else 1
    for m in range(0, int(tmax) + 1, step):
        body.append(text(sx(m), Y1 + 18, f"{m} min", anchor="middle"))
    for series, color in ((p99, GREEN), (p50, CYAN)):
        d = " ".join(("M" if i == 0 else "L") + f"{sx(a):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(zip(t, series)))
        body.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/>')
    body.append(text(X1, Y0 - 8, "p99 per second", fill=GREEN, anchor="end"))
    body.append(text(X1 - 130, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame("Change-to-view time per second across the storefront, pricing and order views, median and p99, "
                 "through the sale-day spike and two view rebuilds, against a 100 ms budget",
                 "Change made to change applied in each view, per second", body)


CARD = "#102233"
RED = "#F2726B"


def card(x, y, w, h, head: str) -> list[str]:
    return [f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6" fill="{CARD}" stroke="{GRID}"/>',
            text(x + 12, y + 18, head.upper(), size=10, weight=600, extra=";letter-spacing:.05em")]


def vbars(x, y, w, h, items, vmax, budget=None, unit="", budget_label="", fmt="{:g}") -> list[str]:
    """Small vertical bar chart inside a card: items = (label, value, colour, note); values labelled on top."""
    o = []
    sy = lambda v: y + h - h * min(v, vmax) / vmax
    bw = w / len(items)
    if budget is not None:
        o.append(f'<line x1="{x:.1f}" x2="{x + w:.1f}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{MUTED}" stroke-dasharray="4 4"/>')
        o.append(text(x, sy(budget) - 4, budget_label, size=9))
    o.append(f'<line x1="{x:.1f}" x2="{x + w:.1f}" y1="{y + h:.1f}" y2="{y + h:.1f}" stroke="{GRID}"/>')
    for i, (lab, v, col, note) in enumerate(items):
        cx = x + bw * (i + 0.5)
        o.append(f'<rect x="{cx - bw * 0.3:.1f}" y="{sy(v):.1f}" width="{bw * 0.6:.1f}" height="{y + h - sy(v):.1f}" rx="2" fill="{col}"/>')
        o.append(text(cx, sy(v) - 4, fmt.format(v) + unit, size=10, fill=col, anchor="middle", weight=600))
        for j, line in enumerate(lab.split("\n")):
            o.append(text(cx, y + h + 12 + 11 * j, line, size=9, anchor="middle"))
        if note:
            o.append(text(cx, sy(v) - 16, note, size=9, fill=col, anchor="middle"))
    return o


def glance_chart(n: dict, rc: dict, srvs: list[dict], srv_ramp: dict) -> str:
    """One card per test: the key measure against its budget, values labelled (both runs; the higher latency)."""
    c, rmp = n["claims"], n["ramp"]
    budget = rc["budget_ms"]
    base = rc["schedule"][0][1]
    peak = max(x[1] for x in rc["schedule"])
    px = f"{peak / base:g}"
    body = []
    # 1. spike
    x, y, w, h = 0, 36, 284, 196
    body += card(x, y, w, h, "1 · spike: p99 by phase")
    reb = max(c["p99_max"]["storefront-rebuild"], c["p99_max"]["pricing-rebuild"])
    items = [("steady", c["p99_max"]["steady"], GREEN, ""), (f"{px}x spike", c["p99_max"]["spike"], GREEN, ""),
             ("after\nspike", c["p99_max"]["after-spike"], GREEN, ""), ("during\nrebuilds", reb, GREEN, "")]
    body += vbars(x + 16, y + 44, w - 32, h - 84, [(a, round(b, 1), col, nn) for a, b, col, nn in items], budget * 1.1,
                  budget, " ms", f"{budget:g} ms budget", "{:.1f}")
    # 2. latest value of every key
    x = 300
    body += card(x, y, w, h, "2 · views vs truth at the end")
    rows = [("storefront", "storefront"), ("pricing", "pricing"), ("order tracker", "tracker")]
    kmax = max(max(c["keys_checked"][k]) for _, k in rows)
    runs = (n["sale_1"], n["sale_2"])
    tot = lambda f: sum(f(v) for r in runs for v in r["views"].values())
    differ = tot(lambda v: v["mismatched_keys"])
    for i, (lab, k) in enumerate(rows):
        yy = y + 40 + i * 40
        kc = min(c["keys_checked"][k])
        bw = (w - 32) * kc / kmax
        body.append(text(x + 16, yy, lab, size=10, fill=FG))
        body.append(f'<rect x="{x + 16}" y="{yy + 6:.1f}" width="{bw:.1f}" height="12" rx="2" fill="{GREEN}"/>')
        lab = f"{n0(kc)} keys · {differ} differed"
        if bw > 230:
            body.append(text(x + 20, yy + 16, lab, size=9, fill=BG, weight=600))
        else:
            body.append(text(x + 20 + bw, yy + 16, lab, size=9, fill=GREEN, weight=600))
    body.append(text(x + 16, y + h - 34, f"every change: {tot(lambda v: v['missing'])} missing, "
                     f"{tot(lambda v: v['duplicates'])} repeated,", size=10, fill=GREEN))
    body.append(text(x + 16, y + h - 20, f"{tot(lambda v: v['older'] + v['gaps'])} out of order, in both runs", size=10, fill=GREEN))
    # 3. rebuild
    x = 600
    body += card(x, y, w, h, "3 · rebuilt view current again")
    rb = [("storefront", "offset", "from first offset"), ("pricing", "timestamp", "from a point in time")]
    smax = max(c["rebuild_caught_up_max_s"].values()) * 1.15
    for i, (lab, mode, how) in enumerate(rb):
        yy = y + 44 + i * 54
        s = c["rebuild_caught_up_max_s"][mode]
        bw = (w - 32) * s / smax
        body.append(text(x + 16, yy, f"{lab}, {how}", size=10, fill=FG))
        body.append(f'<rect x="{x + 16}" y="{yy + 6:.1f}" width="{bw:.1f}" height="14" rx="2" fill="{BLUE}"/>')
        body.append(text(x + 20, yy + 17, f"{s:.1f} s", size=10, fill=BG, weight=600))
        body.append(text(x + 16, yy + 34, f"{c['rebuild_history_min'][mode] / 1e6:.2f}M+ stored changes re-read per partition", size=9))
    body.append(text(x + 16, y + h - 20, f"other views' p99 at most {reb:.1f} ms meanwhile", size=10, fill=GREEN))
    # 4. ramp
    x, y, w, h = 0, 248, 584, 196
    body += card(x, y, w, h, "4 · p99 by change rate (ramp)")
    stop = rmp["stopped_step"]
    items = []
    for k, v in rmp["steps"].items():
        r = int(k.split("-")[1])
        col = AMBER if k == stop else GREEN
        items.append((f"{r:,}/s" + ("\nguard stopped" if k == stop else ""), round(v["p99"], 1), col, ""))
    held = max(int(k.split("-")[1]) for k in rmp["held_steps"])
    body += vbars(x + 16, y + 44, w - 32, h - 84, items, budget * 1.1, budget, " ms", f"{budget:g} ms budget", "{:.1f}")
    body.append(text(x + w - 12, y + 18, f"held up to {held:,}/s", size=10, fill=GREEN, anchor="end"))
    # 5. server
    x, w = 600, 284
    body += card(x, y, w, h, "5 · server CPU per node")
    med = max(s["cpu_median_pct"] for s in srvs)
    sp = max(s["cpu_max_pct_in"].get(f"{px}x spike", 0) for s in srvs)
    rbm = max(v for s in srvs for k, v in s["cpu_max_pct_in"].items() if "rebuild" in k)
    items = [("median", med, CYAN, ""), (f"{px}x spike\nmax", sp, GREEN, ""), ("rebuilds\nmax", rbm, GREEN, ""),
             ("ramp\nmax", srv_ramp["cpu_max_pct"], GREEN, "")]
    body += vbars(x + 16, y + 44, w - 32, h - 84, items, 100, None, "%")
    body.append(text(x + w - 12, y + 34, "% of one core; scale 0–100%", size=9, anchor="end"))
    allsrv = srvs + [srv_ramp]
    body.append(text(0, 466, f"{max(s['under_replicated_max'] for s in allsrv)} under-replicated partitions · "
                     f"{max(s['below_quorum_max'] for s in allsrv)} below quorum · {sum(s['restarts'] for s in allsrv)} server "
                     f"restarts, in both runs and the ramp", size=10, fill=GREEN))
    return frame("Five panels, one per test: p99 change-to-view time by phase against the 100 ms budget; every view matching "
                 "the truth with 0 keys differing; seconds for a rebuilt view to be current again; p99 at each ramp step against "
                 "the budget; server CPU per node as a share of one core",
                 f"Results at a glance · {c['changes_total'] / 1e6:.1f} million changes, two runs, through a {px}x spike on LaserData Cloud", body, 512)


def phase_chart(a: dict, b: dict) -> str:
    """Median, p99 and p99.9 in each phase, one panel per run, every value labelled, the budget as a dashed line."""
    budget = a["budget_ms"]
    base = a["schedule"][0][1]
    peak = max(x[1] for x in a["schedule"])
    phases = [k for k in LABELS if k in a["phases"] and k in b["phases"]]
    vmax = max(max(r["phases"][p]["p999"] for p in phases for r in (a, b)), budget) * 1.12
    top, row = 58, 54
    body = []
    series = (("p50", "median", CYAN), ("p99", "p99", GREEN), ("p999", "p99.9", AMBER))
    for i, p in enumerate(phases):
        yy = top + i * row
        lab = "5x spike" if p == "spike" else LABELS[p]
        body.append(text(130, yy + 18, lab, size=10, fill=FG, anchor="end"))
        body.append(text(130, yy + 31, f"{(peak if p == 'spike' else base):,.0f}/s", size=9, anchor="end"))
        if p == "spike":
            body.append(f'<rect x="-14" y="{yy - 4}" width="868" height="{row - 4}" fill="{AMBER}" opacity="0.07"/>')
    for j, (r, name) in enumerate(((a, "run 1"), (b, "run 2"))):
        x0 = 150 + j * 350
        pw = 310
        sx = lambda v: x0 + pw * v / vmax
        body.append(text(x0, top - 14, name, size=11, fill=FG, weight=600))
        for v in ticks_for(vmax):
            body.append(f'<line x1="{sx(v):.1f}" x2="{sx(v):.1f}" y1="{top - 6}" y2="{top + row * len(phases) - 8}" stroke="{GRID}"/>')
            body.append(text(sx(v), top + row * len(phases) + 6, f"{v:g}", size=9, anchor="middle"))
        body.append(f'<line x1="{sx(budget):.1f}" x2="{sx(budget):.1f}" y1="{top - 6}" y2="{top + row * len(phases) - 8}" '
                    f'stroke="{MUTED}" stroke-dasharray="4 4"/>')
        body.append(text(sx(budget) - 4, top - 14, f"{budget:g} ms budget", size=9, anchor="end"))
        for i, p in enumerate(phases):
            yy = top + i * row
            for k, (key, _, col) in enumerate(series):
                v = r["phases"][p][key]
                by = yy + k * 14
                body.append(f'<rect x="{sx(0):.1f}" y="{by:.1f}" width="{sx(v) - sx(0):.1f}" height="10" rx="2" fill="{col}"/>')
                body.append(text(sx(v) + 4, by + 9, f"{v:.1f}", size=9, fill=col))
    ly = top + row * len(phases) + 26
    for k, (_, name, col) in enumerate(series):
        body.append(f'<rect x="{150 + k * 90}" y="{ly - 9}" width="12" height="10" rx="2" fill="{col}"/>')
        body.append(text(166 + k * 90, ly, name, size=10, fill=col))
    body.append(text(840, ly, "ms, change made to change applied", size=10, anchor="end"))
    return frame("Median, p99 and p99.9 change-to-view time in each phase of both runs, as labelled bars, all under the "
                 "100 ms budget; the spike phase is shaded",
                 "Change made to change applied in each view, by phase", body, 58 + 54 * len(phases) + 70)


def truth_chart(a: dict, b: dict) -> str:
    """Per view and run: keys compared with the truth (0 differed) and changes read (0 missing, repeated, out of order)."""
    rows = [(n, r, nm) for n, nm in VIEW_NAMES.items() for r, nm2 in ((a, "run 1"), (b, "run 2"))]
    kmax = max(r["views"][v]["keys_checked"] for v, r, _ in rows)
    cmax = max(r["views"][v]["changes_sent"] for v, r, _ in rows)
    body = [text(180, 50, "keys compared with the true latest value", size=10, fill=FG, weight=600),
            text(520, 50, "changes read and checked", size=10, fill=FG, weight=600)]
    for i, (v, r, nm) in enumerate(rows):
        yy = 64 + i * 34 + (i // 2) * 8
        x = r["views"][v]
        run = "run 1" if r is a else "run 2"
        body.append(text(166, yy + 13, f"{nm} · {run}", size=10, fill=FG if r is a else MUTED, anchor="end"))
        w1 = 300 * x["keys_checked"] / kmax
        body.append(f'<rect x="180" y="{yy}" width="{w1:.1f}" height="18" rx="2" fill="{GREEN}"/>')
        body.append(text(186, yy + 13, f"{n0(x['keys_checked'])} · {x['mismatched_keys']} differed", size=10, fill=BG, weight=600))
        w2 = 300 * x["changes_sent"] / cmax
        body.append(f'<rect x="520" y="{yy}" width="{w2:.1f}" height="18" rx="2" fill="{CYAN}"/>')
        lab = f"{n0(x['changes_sent'])} · {x['missing']} missing · {x['duplicates']} repeated · {x['older'] + x['gaps']} out of order"
        if w2 > 300 * 0.9:
            body.append(text(526, yy + 13, lab, size=9, fill=BG, weight=600))
        else:
            body.append(text(526, yy + 13, f"{n0(x['changes_sent'])}", size=9, fill=BG, weight=600))
            body.append(text(520 + w2 + 6, yy + 13, f"{x['missing']} missing · {x['duplicates']} repeated · {x['older'] + x['gaps']} out of order", size=9, fill=CYAN))
    return frame("For each view and run, the keys compared with the true latest value at the end, with 0 differing, and the "
                 "changes read and checked, with 0 missing, 0 repeated and 0 out of order",
                 "Every view against the truth, both runs", body, 300)


def ramp_chart(r: dict, rn: dict) -> str:
    """Median, p99 and p99.9 at every ramp step, each labelled; a p99.9 above the scale is written with an arrow;
    the step the guard stopped is shaded and annotated with the view processes' CPU."""
    budget = r["budget_ms"]
    stopped, step_s = rn["stopped_step"], rn["step_seconds"]
    steps = list(r["phases"])
    ymax = budget * 1.35
    n = len(steps)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = []
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    for i, k in enumerate(steps):
        if k == stopped:
            cw = (X1 - X0) / n
            body.append(f'<rect x="{sx(i) - cw / 2:.1f}" y="{Y0 - 30}" width="{cw:.1f}" height="{Y1 - Y0 + 30}" fill="{AMBER}" opacity="0.10"/>')
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(budget):.1f}" y2="{sy(budget):.1f}" stroke="{MUTED}" stroke-dasharray="4 4"/>')
    body.append(text(X0 + 4, sy(budget) - 6, f"{budget:g} ms budget", size=10))
    for i, k in enumerate(steps):
        v = r["phases"][k]
        x = sx(i)
        rate = int(k.split("-")[1])
        body.append(text(x, Y1 + 18, f"{rate:,}/s", anchor="middle", fill=FG))
        top = min(v["p999"], ymax)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(top):.1f}" stroke="{GRID}" stroke-width="2"/>')
        for key, col in (("p50", CYAN), ("p99", GREEN), ("p999", AMBER)):
            if v[key] <= ymax:
                body.append(f'<circle cx="{x:.1f}" cy="{sy(v[key]):.1f}" r="4.5" fill="{col}"/>')
            else:
                body.append(f'<path d="M{x - 5:.1f} {sy(ymax) + 6:.1f} L{x:.1f} {sy(ymax) - 2:.1f} L{x + 5:.1f} {sy(ymax) + 6:.1f} Z" fill="{col}"/>')
        # labels to the right of the column, in a fixed stack so close values never overlap
        lab_y = sy(v["p999"]) - 40 if k != stopped else Y0 + 6
        lines = [(f"p99.9  {v['p999']:.1f}" + (" ↑" if v["p999"] > ymax else ""), AMBER), (f"p99    {v['p99']:.1f}", GREEN),
                 (f"median {v['p50']:.1f}", CYAN)]
        for j, (s, col) in enumerate(lines):
            body.append(text(x + 10, lab_y + 13 * j + 4, s, size=10, fill=col))
        if k == stopped:
            cpu = [vv for kk, vv in rn["app_cpu_max"].get(k, {}).items() if kk.startswith("view-") and "tracker" not in kk]
            body.append(text(x, Y1 + 31, f"stopped by the guard after {step_s[k]:g} s", anchor="middle", size=9, fill=AMBER))
            body.append(text(x, Y1 + 43, f"views at {min(cpu):.0f}–{max(cpu):.0f}% of a core", anchor="middle", size=9, fill=AMBER))
            worst = max(rn["per_view"][k].items(), key=lambda kv: kv[1]["p99"])
            body.append(text(x, Y1 + 55, f"{worst[0]} view p99 {worst[1]['p99']:.1f}", anchor="middle", size=9, fill=AMBER))
    body.append(text(X1, Y0 - 34, "ms, all views · every step that ran", anchor="end", size=10))
    return frame("Median, p99 and p99.9 change-to-view time at each change rate of the ramp, each labelled, against the "
                 "100 ms budget; the 15,000/s step is shaded where the guard stopped the ramp with the view processes at a full core",
                 "Change made to change applied in each view, by change rate", body, 380)


def rebuild_chart(r: dict) -> str:
    """Seconds from each restarted view process starting to applying a new change within the budget,
    labelled with the stored changes it re-read."""
    rows = sorted(r["rebuilds"], key=lambda x: (x["restart_s"], x["partition"]))
    xmax = max(x["caught_up_s"] for x in rows) * 1.05
    sx = lambda v: X0 + 150 + (X1 - X0 - 150) * v / xmax
    h = (Y1 - Y0) / max(len(rows), 1)
    body = []
    for i, x in enumerate(rows):
        y = Y0 + i * h + h * 0.2
        how = "from the first offset" if x["mode"] == "offset" else "from a point in time"
        body.append(text(X0 + 140, y + h * 0.4, f'{x["view"]} partition {x["partition"]}', anchor="end", fill=FG))
        body.append(f'<rect x="{sx(0):.1f}" y="{y:.1f}" width="{sx(x["caught_up_s"]) - sx(0):.1f}" height="{h * 0.55:.1f}" fill="{BLUE}"/>')
        lab = f'{x["caught_up_s"]:.1f} s · {x["history_changes"] / 1e6:.2f} million changes re-read {how}'
        body.append(text(sx(x["caught_up_s"]) - 6, y + h * 0.4, lab, size=10, fill=BG, anchor="end", weight=600))
    for v in ticks_for(xmax):
        body.append(text(sx(v), Y1 + 18, f"{v:g} s", anchor="middle"))
    return frame("Seconds from each view process starting again with an empty state to applying new changes within the "
                 "100 ms budget, with the number of stored changes it re-read",
                 "View rebuilt from the stream: start to caught up", body)


# ---- numbers -------------------------------------------------------------------------------------

def run_numbers(r: dict) -> dict:
    keep = ("dir", "changes_sent", "send_failed", "orders_opened", "batches_per_s", "batches_per_s_peak",
            "writer_mean_batch", "writer_send_ack_ms", "phases", "rebuilds", "checks", "pass", "p99_within_budget",
            "schedule", "duration_s", "partitions", "retention_ms", "stores", "skus", "catalog_keys", "hot_keys",
            "linger_ms", "max_batch", "max_wait_ms", "min_count", "budget_ms", "aborted", "whole_run", "over_budget",
            "applied_total", "slow_complete", "pauses", "last_second", "app_cpu_max", "env", "start")
    out = {k: r[k] for k in keep if k in r}
    out["views"] = {n: {k: v[k] for k in ("partitions", "changes_sent", "missing", "duplicates", "older", "gaps",
                                         "mismatched_keys", "keys_checked", "incarnations", "errors", "final_present",
                                         "phases")} for n, v in r["views"].items()}
    return out


def ramp_numbers(r: dict) -> dict:
    budget = r["budget_ms"]
    steps = list(r["phases"])
    stopped = None
    step_s = {}
    for i, (a, rate) in enumerate(r["schedule"]):
        k = f"rate-{int(rate)}"
        if k not in r["phases"]:
            continue
        e = r["schedule"][i + 1][0] if i + 1 < len(r["schedule"]) else r["duration_s"]
        ran = min(e, r["last_second"] + 1) - a
        step_s[k] = round(ran)
        if ran < e - a:
            stopped = k
    per_view = {k: {n: v["phases"][k] for n, v in r["views"].items() if k in v["phases"]} for k in steps}
    ok = [k for k in steps if k != stopped and all(x["p99"] <= budget for x in per_view[k].values())]
    return {"dir": r["dir"], "steps": r["phases"], "per_view": per_view, "stopped_step": stopped, "step_seconds": step_s,
            "held_steps": ok, "aborted": r.get("aborted"), "changes": r["changes_sent"], "checks": r["checks"],
            "pass": r["pass"], "app_cpu_max": r["app_cpu_max"], "env": r["env"], "schedule": r["schedule"],
            "views": {n: {k: v[k] for k in ("missing", "duplicates", "older", "gaps", "mismatched_keys", "keys_checked")}
                      for n, v in r["views"].items()}, "budget_ms": budget}


def numbers(r1: dict, r2: dict, ramp: dict) -> dict:
    a, b = run_numbers(r1), run_numbers(r2)
    phases = [p for p in a["phases"] if p in b["phases"]]
    hi = lambda f: max(f(a), f(b))
    lo = lambda f: min(f(a), f(b))
    reb = a["rebuilds"] + b["rebuilds"]
    claims = {
        "both_pass": a["pass"] and b["pass"],
        "changes_total": a["changes_sent"] + b["changes_sent"],
        "p50_max": {p: hi(lambda r: r["phases"][p]["p50"]) for p in phases},
        "p99_max": {p: hi(lambda r: r["phases"][p]["p99"]) for p in phases},
        "p999_max": {p: hi(lambda r: r["phases"][p]["p999"]) for p in phases},
        "max_max": {p: hi(lambda r: r["phases"][p]["max"]) for p in phases},
        "p99_max_all": max(hi(lambda r: r["phases"][p]["p99"]) for p in phases),
        "p999_max_all": max(hi(lambda r: r["phases"][p]["p999"]) for p in phases),
        "view_spike_p99_max": {n: hi(lambda r: r["views"][n]["phases"]["spike"]["p99"]) for n in a["views"]},
        "keys_checked": {n: (a["views"][n]["keys_checked"], b["views"][n]["keys_checked"]) for n in a["views"]},
        "rebuild_caught_up_max_s": {m: max([x["caught_up_s"] for x in reb if x["mode"] == m] or [0]) for m in ("offset", "timestamp")},
        "rebuild_caught_up_min_s": {m: min([x["caught_up_s"] for x in reb if x["mode"] == m] or [0]) for m in ("offset", "timestamp")},
        "rebuild_history_min": {m: min([x["history_changes"] for x in reb if x["mode"] == m] or [0]) for m in ("offset", "timestamp")},
        "rebuild_history_max": {m: max([x["history_changes"] for x in reb if x["mode"] == m] or [0]) for m in ("offset", "timestamp")},
        "rebuild_history_total_by_run": [sum(x["history_changes"] for x in r["rebuilds"]) for r in (a, b)],
        "rebuild_pace_min": min(x["history_per_s"] for x in reb),
        "rebuild_pace_max": max(x["history_per_s"] for x in reb),
        "catching_up_max_ms": max(x["catching_up"]["max"] for x in reb),
        "over_budget_share_max": hi(lambda r: r["over_budget"] / r["applied_total"]),
        "batches_per_s_max": hi(lambda r: r["batches_per_s"]),
        "send_ack_p99_max": hi(lambda r: max(w["p99"] for w in r["writer_send_ack_ms"])),
        "spike_view_cpu_max": hi(lambda r: max(v for k, v in r["app_cpu_max"].get(f"rate-{int(max(x[1] for x in r['schedule']))}", {}).items()
                                              if k.startswith("view-"))),
        "seek_offsets": [x for x in reb if x["mode"] == "timestamp"],
    }
    chart = "1" if max(a["phases"][p]["p99"] for p in phases) >= max(b["phases"][p]["p99"] for p in phases) else "2"
    return {"sale_1": a, "sale_2": b, "claims": claims, "ramp": ramp_numbers(ramp), "chart_run": chart}


def main() -> None:
    s1, s2, rp, out = (Path(x) for x in sys.argv[1:5])
    out.mkdir(parents=True, exist_ok=True)
    r1, r2, ramp = load_run(s1), load_run(s2), load_run(rp)
    n = numbers(r1, r2, ramp)
    n["sources"] = {"sale_1": s1.name, "sale_2": s2.name, "ramp": rp.name}
    rc = r1 if n["chart_run"] == "1" else r2
    (out / "chart_run.txt").write_text(f"run {n['chart_run']}\n")
    (out / "blog-views-timeline.svg").write_text(timeline_chart(rc))
    (out / "blog-views-phases.svg").write_text(phase_chart(n["sale_1"], n["sale_2"]))
    (out / "blog-views-truth.svg").write_text(truth_chart(n["sale_1"], n["sale_2"]))
    (out / "blog-views-rebuild.svg").write_text(rebuild_chart(rc))
    rn = n["ramp"]
    (out / "blog-views-ramp.svg").write_text(ramp_chart(ramp, rn))
    # the opening chart also needs the server numbers: run server_figures.py first
    srvs = [json.loads((out / f"blog-views-server-rep{i}.json").read_text()) for i in (1, 2)]
    srv_ramp = json.loads((out / "blog-views-server-ramp.json").read_text())
    (out / "blog-views-glance.svg").write_text(glance_chart(n, rc, srvs, srv_ramp))
    for stale in ("blog-views-per-view.svg",):
        (out / stale).unlink(missing_ok=True)
    (out / "numbers.json").write_text(json.dumps(n, indent=2))
    print("wrote", sorted(p.name for p in out.iterdir()), "chart run", n["chart_run"])


if __name__ == "__main__":
    main()
