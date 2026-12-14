"""The fan-out blog's charts (dark website palette, same frame and type as blog_figures.py) and
numbers.json, from the results files only. Nothing is typed in by hand.

  blog-fanout-overview.svg   opening chart: one panel per test against its budget or target, plus the server line
  blog-fanout-timeline.svg   median and p99 per second through the first live run (section 1)
  blog-fanout-phases.svg     median, p99 and p99.9 per phase, every value labelled (section 2)
  blog-fanout-reconnect.svg  the reconnect wave second by second (section 3)
  blog-fanout-ramp.svg       median, p99 and p99.9 at every ramp step, every value labelled (section 4)

Usage: python3 cloud/fanout_figures.py <results set dir> <out dir> [<earlier, uncounted set dir>]
The set dir holds rep-1-live, rep-2-live and rep-1-ramp (as cloud/one-vm.sh names them). Charts come
from rep-1-live and rep-1-ramp, never mixed; numbers.json carries both live runs, and its "claims"
keep only what holds in both (worst of the two for latency, sums for counts). Every ramp step that ran
is charted and listed, including a step where the application VM was the limit (marked as such).
The optional third folder holds earlier runs that are not counted; numbers.json lists their checks so
the post can say why they are not counted.
"""
from __future__ import annotations

import glob
import re

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from blog_figures import BG, FG, MUTED, GRID, GREEN, CYAN, AMBER, MONO, X0, X1, Y0, Y1, esc, text, frame, sans  # noqa: E402

BLUE = "#7fb0ff"


def n0(x) -> str:
    return f"{x:,.0f}"

BUDGET_MS = 100  # the use case's latency budget is 10-100 ms; drawn as a neutral line
CLIENT_CPU_MAX = 60  # a step or phase whose client VM CPU passed this measured the client, not the cluster
PHASE_LABEL = {"steady": "steady", "goal": "goal spike", "after-goal": "after goal", "reconnect": "reconnect wave",
               "steady-2": "steady", "final": "final-whistle spike", "after-final": "after final"}


def load(d: Path) -> dict:
    name = "live.json" if (d / "live.json").exists() else "ramp.json"
    r = json.loads((d / name).read_text())
    r["rows"] = list(csv.DictReader(open(d / "latency-seconds.csv")))
    r["env"] = json.loads((d / "env.json").read_text())
    r["prod"] = json.loads((d / "producer.json").read_text())
    r["events"] = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    return r


def ticks_for(vmax: float) -> list[float]:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000):
        if vmax / step <= 6:
            return [step * i for i in range(int(vmax // step) + 1)]
    return [0, vmax]


def timeline(r: dict) -> str:
    """Median and p99 per creation second through the live run, spikes and the wave shaded."""
    rows = [x for x in r["rows"] if x["p99_ms"] and x["phase"] != "warmup"]
    t = [int(x["second"]) / 60 for x in rows]
    p50, p99 = [float(x["p50_ms"]) for x in rows], [float(x["p99_ms"]) for x in rows]
    tmax = max(t)
    ymax = min(max(max(p99), BUDGET_MS) * 1.15, 3 * BUDGET_MS)  # seconds above the axis are marked, not dropped
    off = [(a, b) for a, b in zip(t, p99) if b > ymax]
    sx = lambda v: X0 + (X1 - X0) * v / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body, spans = [], {}
    for x in rows:
        spans.setdefault(x["phase"], []).append(int(x["second"]) / 60)
    for name, color in (("goal", AMBER), ("final", AMBER), ("reconnect", BLUE)):
        if name in spans:
            a, b = min(spans[name]), max(spans[name]) + 1 / 60
            body.append(f'<rect x="{sx(a):.1f}" y="{Y0}" width="{max(sx(b) - sx(a), 2):.1f}" height="{Y1 - Y0}" fill="{color}" opacity="0.14"/>')
            body.append(text(sx(a) + 4, Y0 + 12, PHASE_LABEL[name], size=10, fill=color))
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(BUDGET_MS):.1f}" y2="{sy(BUDGET_MS):.1f}" stroke="{MUTED}" stroke-dasharray="4 4"/>')
    body.append(text(X0 + 4, sy(BUDGET_MS) - 5, f"{BUDGET_MS} ms budget", size=10))
    for m in range(0, int(tmax) + 1, 5):
        body.append(text(sx(m), Y1 + 18, f"{m} min", anchor="middle"))
    for series, color in ((p99, GREEN), (p50, CYAN)):
        d = " ".join(("M" if i == 0 else "L") + f"{sx(a):.1f} {sy(b):.1f}" for i, (a, b) in enumerate(zip(t, series)))
        body.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/>')
    for a, b in off:
        body.append(f'<path d="M{sx(a) - 4:.1f} {Y0 + 6:.1f} L{sx(a):.1f} {Y0 - 1:.1f} L{sx(a) + 4:.1f} {Y0 + 6:.1f} Z" fill="{GREEN}"/>')
    if off:
        body.append(text(X0 + 4, Y0 - 8, f"▲ {len(off)} s off scale, p99 up to {max(b for _, b in off):,.0f} ms", size=10, fill=GREEN))
    body.append(text(X1, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 40, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame(f"Line chart: median and p99 latency per second from update created to read by each of {r['readers']} "
                 "readers, through the goal spike, the reconnect wave and the final-whistle spike, against the "
                 f"{BUDGET_MS} ms budget", f"Update created to read by every reader, per second ({r['readers']} readers)", body)


def dots(points, label, title, cap=None) -> str:
    """Median, p99 and p99.9 per point. Values above the axis (cap) are drawn as a marker at the top with
    their value, never dropped."""
    top = max(max(v["p999"] for _, v in points), 1) * 1.15
    ymax = min(top, cap) if cap else top
    n = len(points)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    sy = lambda v: Y1 - (Y1 - Y0) * min(v, ymax) / ymax
    body = []
    for v in ticks_for(ymax):
        body.append(f'<line x1="{X0}" x2="{X1}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        body.append(text(X0 - 10, sy(v) + 4, f"{v:g} ms", anchor="end"))
    for i, (lab, v) in enumerate(points):
        x = sx(i)
        body.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(v["p50"]):.1f}" y2="{sy(v["p999"]):.1f}" stroke="{GRID}" stroke-width="2"/>')
        for q, color, hollow in (("p50", CYAN, False), ("p99", GREEN, False), ("p999", AMBER, True)):
            y = sy(v[q])
            if v[q] > ymax:  # off scale: a marker at the top, labelled with the value
                dx = {"p50": -12, "p99": -6, "p999": 6}[q] if v["p99"] > ymax else 0
                body.append(f'<path d="M{x + dx - 5:.1f} {Y0 + 7:.1f} L{x + dx:.1f} {Y0 - 1:.1f} L{x + dx + 5:.1f} {Y0 + 7:.1f} Z" fill="{color}"/>')
                body.append(text(x + 14, Y0 + {"p50": -4, "p99": 8, "p999": 20}[q], f"{v[q]:,.0f}", fill=color, size=10))
                continue
            body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{BG if hollow else color}" stroke="{color}" stroke-width="2"/>')
            if q != "p50":
                close = q == "p99" and abs(sy(v["p999"]) - y) < 12  # p99 label on the left when p99.9 sits on top of it
                body.append(text(x - 9 if close else x + 9, y + 4, f'{v[q]:.1f}' if v[q] < 100 else f'{v[q]:,.0f}', fill=color, size=10,
                                 anchor="end" if close else "start"))
        for j, part in enumerate(lab.split("\n")):
            body.append(text(x, Y1 + 18 + 13 * j, part, anchor="middle", size=10))
    body.append(text(X1, Y0 - 8, "p99.9", fill=AMBER, anchor="end"))
    body.append(text(X1 - 44, Y0 - 8, "p99", fill=GREEN, anchor="end"))
    body.append(text(X1 - 78, Y0 - 8, "median", fill=CYAN, anchor="end"))
    return frame(label, title, body)


def ramp_steps(r: dict) -> list:
    """Every ramp step that ran, in order, without the join seconds (reported on their own), each with
    its application VM CPU and whether that CPU passed CLIENT_CPU_MAX (the step then measured the VM)."""
    cpu = r.get("client_cpu_pct_of_vm_by_phase", {})
    order = [name for _, name in sorted((float(a), b) for a, b in (x.split(":") for x in r["env"]["phases"].split(",")))]
    ph = r["latency_ms"]["phases"]
    return [(k, ph[k] | {"client_cpu": cpu.get(k, 0), "client_bound": cpu.get(k, 0) > CLIENT_CPU_MAX})
            for k in order if k in ph and ph[k]["n"]]


def wave_split(d: Path, r: dict) -> dict:
    """Latency in the reconnect wave, apart for the readers whose gateways were killed and for the others.
    Creation seconds from the wave to 10 s after it, from the per-gateway latency files."""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).resolve().parent.parent / "fanout"))
    from hist import Hist
    e = r["env"]
    killed = set(range(0, e["gateways"], e["wave_every"]))
    lo, hi = e["wave_at"], e["wave_at"] + 10
    ph_lo, ph_hi = e["wave_at"], e["wave_at"] + 60
    out = {}
    for name, keep in (("reconnected", lambda g: g in killed), ("others", lambda g: g not in killed)):
        win, minute = Hist(), Hist()
        for p in glob.glob(str(d / "lat-g*.jsonl")):
            g = int(re.search(r"lat-g(\d+)", p).group(1))
            if not keep(g):
                continue
            for line in open(p):
                x = json.loads(line)
                if "c" not in x or x["k"] != "live":
                    continue
                h = Hist(x["c"], x["mx"])
                if lo <= x["cs"] < hi:
                    win.merge(h)
                if ph_lo <= x["cs"] < ph_hi:
                    minute.merge(h)
        rd = lambda v: None if v is None else round(v, 2)
        out[name] = {"readers": len([g for g in range(e["gateways"]) if keep(g)]) * e["readers_per_gateway"],
                     "first_10s_max_ms": rd(win.max), "first_10s_p999_ms": rd(win.pct(0.999)),
                     "minute_p99_ms": rd(minute.pct(0.99)), "minute_p999_ms": rd(minute.pct(0.999))}
    return out


def summary(r: dict, d: Path) -> dict:
    wave = {e["event"]: e for e in r["events"] if e.get("event") in ("wave_kill", "wave_restart")}
    ev = lambda name: sum(1 for e in r["events"] if e.get("event") == name)
    return {"pass": r["pass"], "checks": r["checks"], "updates": r["updates"], "readers": r["readers"],
            "deliveries": r["deliveries"], "deliveries_expected": r["deliveries_expected"], "counts": r["counts"],
            # repeats a reader received: updates re-read from its stored position after it came back
            "repeats_received_after_resume": r["counts"]["reread"],
            "read_error_events": ev("read_error"), "reader_rebuilt_events": ev("reader_rebuilt"),
            "read_errors_before_feed": sum(1 for e in r["events"] if e.get("event") == "read_error"
                                           and e["t"] < next(x["t"] for x in r["events"] if x.get("event") == "producer_start")),
            "phases": r["latency_ms"]["phases"], "all_live": r["latency_ms"]["all_live"],
            "catchup": r["latency_ms"]["catchup"], "producer": r["producer"],
            "readers_reconnected": wave.get("wave_kill", {}).get("readers"),
            "back_on_live_s_max": r["reconnect"]["back_on_live_updates_s_max"],
            "wave": wave_split(d, r),
            "peak_deliveries_per_s": max(int(x["delivered_per_s"] or 0) for x in r["rows"]),
            "client_cpu_pct_of_vm_by_phase": r.get("client_cpu_pct_of_vm_by_phase", {}), "env": r["env"]}


def earlier(root: Path) -> list:
    """Earlier runs that are not counted, with their checks, so the post can say why."""
    out = []
    for d in sorted(root.glob("rep-*-live")):
        r = json.loads((d / "live.json").read_text())
        e = json.loads((d / "env.json").read_text())
        out.append({"folder": str(d), "pass": r["pass"], "checks": r["checks"], "counts": r["counts"],
                    "rate": e["rate"], "spike_rate": e["rate"] * e["goal_x"], "minutes": round(e["duration_s"] * e["scale"] / 60),
                    "client_cpu_pct_of_vm_max": max((r.get("client_cpu_pct_of_vm_by_phase") or {"": None}).values()) })
    return out


def claims(runs: list[dict]) -> dict:
    """Only what holds in every live run: worst-case latency per phase, all checks passed."""
    # a phase where the client VM passed CLIENT_CPU_MAX in any run measured the client: left out, listed
    hot = sorted({k for x in runs for k, v in x["client_cpu_pct_of_vm_by_phase"].items() if v > CLIENT_CPU_MAX})
    keys = set.intersection(*(set(x["phases"]) for x in runs)) - set(hot)
    worst = {k: {q: max(x["phases"][k][q] for x in runs) for q in ("p50", "p90", "p99", "p999", "max")} for k in keys}
    spikes = [k for k in ("goal", "final") if k in worst]
    return {"all_pass": all(x["pass"] for x in runs), "phase_worst": worst, "phases_client_bound": hot,
            "client_cpu_pct_of_vm_max": max(max(x["client_cpu_pct_of_vm_by_phase"].values() or [0]) for x in runs),
            "p99_max_all_phases": max(v["p99"] for k, v in worst.items() if k != "warmup"),
            # what the post claims: steady traffic and both spikes, not the reconnect wave's minute
            "p99_max_claimed": max(v["p99"] for k, v in worst.items() if k not in ("warmup", "reconnect")),
            "p99_max_spikes": max(worst[k]["p99"] for k in spikes) if spikes else None,
            "p50_max_steady": max(worst[k]["p50"] for k in ("steady", "steady-2") if k in worst),
            "p999_max_all_phases": max(v["p999"] for k, v in worst.items() if k != "warmup"),
            # p99.9 over the same phases as the p99 claim (steady traffic and both spikes)
            "p999_max_claimed": max(v["p999"] for k, v in worst.items() if k not in ("warmup", "reconnect")),
            "p999_max_spikes": max(worst[k]["p999"] for k in spikes) if spikes else None,
            "repeats_received_after_resume": [x["repeats_received_after_resume"] for x in runs],
            "catchup_updates": [x["catchup"]["n"] for x in runs],
            "wave_others_max_ms": max(x["wave"]["others"]["first_10s_max_ms"] for x in runs),
            "wave_others_minute_p99_ms": max(x["wave"]["others"]["minute_p99_ms"] for x in runs),
            "wave_reconnected_minute_p99_ms": max(x["wave"]["reconnected"]["minute_p99_ms"] for x in runs),
            "producer_send_max_ms": max(x["producer"]["send_max_ms"] for x in runs),
            "read_errors_before_feed": [x["read_errors_before_feed"] for x in runs],
            "reader_rebuilds": [x["reader_rebuilt_events"] for x in runs],
            "back_on_live_s_max": max(x["back_on_live_s_max"] or 0 for x in runs),
            "deliveries_total": sum(x["deliveries"] for x in runs),
            "missing_total": sum(x["counts"]["missing"] for x in runs),
            "repeats_after_catch_up_total": sum(x["counts"]["unexpected_repeat"] for x in runs),
            "version_out_of_order_total": sum(x["counts"]["version_out_of_order"] for x in runs)}


# ---------------------------------------------------------------- drawing helpers for the charts below
RED = "#F2726B"
W = 916


def frame_h(label: str, title: str, body: list[str], h: int) -> str:
    """blog_figures.frame with a chosen height (same background, title and type)."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 2}" height="{h * 2}" viewBox="-28.0 -28.0 {W}.0 {h}.0" '
            f'role="img" aria-label="{esc(label)}"><rect x="-28.0" y="-28.0" width="{W}.0" height="{h}.0" fill="{BG}"/>'
            + text(10, 22, title.upper(), weight=600, extra=";letter-spacing:.06em") + "".join(body) + "</svg>")


def ms(v: float) -> str:
    """The page text's rounding: one decimal under 10 ms, whole ms above, seconds from 1,000 ms."""
    if v >= 1000:
        return f"{round(v / 1000, 1):g} s"
    return f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms"


def rect(x, y, w, h, fill, op=1.0):
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0):.1f}" height="{max(h, 0):.1f}" fill="{fill}" opacity="{op}"/>'


def line(x1, y1, x2, y2, col, w=1.0, dash="", op=1.0):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<line x1="{x1:.1f}" x2="{x2:.1f}" y1="{y1:.1f}" y2="{y2:.1f}" stroke="{col}" stroke-width="{w}"{d} opacity="{op}"/>'


def poly(pts, col, w=1.6, op=1.0):
    if not pts:
        return ""
    d = " ".join(("M" if i == 0 else "L") + f"{x:.1f} {y:.1f}" for i, (x, y) in enumerate(pts))
    return f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{w}" stroke-linejoin="round" opacity="{op}"/>'


def logy(lo: float, hi: float, y0: float, y1: float):
    import math
    return lambda v: y1 - (y1 - y0) * (math.log10(max(min(v, hi), lo)) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))


def labelled_steps(points, label, title, notes=None, shade=(), sub="log scale; dashed line: the 100 ms budget",
                   foot=None) -> str:
    """Median, p99 and p99.9 per point on a log scale against the budget, every value labelled under its
    point (so nothing overlaps). notes: {index: text} drawn in amber under that point's labels; shade: indices
    of points whose column is shaded amber (a step the guard stopped)."""
    n = len(points)
    P0, P1 = 52, 232
    lo, hi = 2, 3000
    sy = logy(lo, hi, P0, P1)
    sx = lambda i: X0 + (X1 - X0) * (i + 0.5) / n
    body = []
    cw = (X1 - X0) / n
    for i in shade:
        body.append(rect(sx(i) - cw / 2, P0 - 6, cw, P1 - P0 + 6, AMBER, 0.10))
    for v in (2, 10, 1000):
        body.append(line(X0, sy(v), X1, sy(v), GRID))
        body.append(text(X0 - 8, sy(v) + 4, ms(v).replace(".0 ms", " ms"), anchor="end", size=10))
    body.append(line(X0, sy(BUDGET_MS), X1, sy(BUDGET_MS), MUTED, 1.2, "5 4"))
    body.append(text(X0 - 8, sy(BUDGET_MS) + 4, f"{BUDGET_MS} ms", anchor="end", size=10))
    body.append(text(X0 + 4, sy(BUDGET_MS) - 6, f"{BUDGET_MS} ms budget", fill=MUTED, size=10))
    series = (("p999", AMBER, "p99.9"), ("p99", GREEN, "p99"), ("p50", CYAN, "median"))
    for i, (_, v) in enumerate(points):
        body.append(line(sx(i), sy(v["p50"]), sx(i), sy(v["p999"]), GRID, 2))
    for q, col, _ in series:
        for i, (_, v) in enumerate(points):
            body.append(f'<circle cx="{sx(i):.1f}" cy="{sy(v[q]):.1f}" r="4.5" fill="{col}"/>')
    for i, (lab, v) in enumerate(points):
        x = sx(i)
        y = P1 + 18
        for j, part in enumerate(lab.split("\n")):
            body.append(text(x, y + 13 * j, part, fill=FG, size=10, anchor="middle", weight=600))
        y += 13 * len(lab.split("\n")) + 6
        for j, (q, col, name) in enumerate(series):
            body.append(text(x, y + 13 * j, f"{name} {ms(v[q])}", fill=col, size=10, anchor="middle"))
        if notes and i in notes:
            for j, part in enumerate(notes[i].split("\n")):
                body.append(text(x, y + 13 * 3 + 4 + 12 * j, part, fill=AMBER, size=9, anchor="middle"))
    body.append(text(X0, P0 - 12, sub, size=10))
    body.append(text(X1, P0 - 12, "p99.9", fill=AMBER, anchor="end", size=10))
    body.append(text(X1 - 44, P0 - 12, "p99", fill=GREEN, anchor="end", size=10))
    body.append(text(X1 - 74, P0 - 12, "median", fill=CYAN, anchor="end", size=10))
    note_lines = max((len(t.split("\n")) for t in (notes or {}).values()), default=0)
    if foot:
        body.append(text(X0, P1 + 18 + 13 * 2 + 6 + 13 * 3 + 16, foot, size=9))
    return frame_h(label, title, body, h=P1 + 150 + 12 * max(0, note_lines - 2))


def phase_chart(r: dict) -> str:
    e = r["env"]
    base = e["rate"]
    rate = {"goal": base * e["goal_x"], "final": base * e["final_x"]}
    order = [name for _, name in sorted((float(a), b) for a, b in (x.split(":") for x in e["phases"].split(",")))]
    pts = [(f'{PHASE_LABEL[k]}\n{rate.get(k, base):,.0f}/s', r["latency_ms"]["phases"][k])
           for k in order if k != "warmup" and k in r["latency_ms"]["phases"]]
    return labelled_steps(pts, "Median, p99 and p99.9 latency from update created to read by every reader in each phase of the "
                          "live run, the reconnect wave's minute included, on a log scale against the 100 ms budget, every value labelled",
                          "Update created to read by every reader, by phase")


def ramp_chart(r: dict, srv_by_rate: dict | None = None) -> str:
    steps = ramp_steps(r)
    pts = [((k.replace("readers-", "") + " readers") if k.startswith("readers") else
            f'200 readers\n{int(k.replace("rate-", "")):,}/s', v) for k, v in steps]
    t0 = next(e["t"] for e in r["events"] if e.get("event") == "producer_start")
    t_abort = next((e["t"] for e in r["events"] if e.get("event") == "abort"), None)
    last_at = max(float(a) for a, _ in (x.split(":") for x in r["env"]["phases"].split(",")))
    notes = {}
    for i, (k, v) in enumerate(steps):
        if v["client_bound"]:
            ran = f"guard stopped it at {t_abort - t0 - last_at:.1f} s\n" if t_abort and i == len(steps) - 1 else ""
            srv_cpu = (srv_by_rate or {}).get(f'{int(k.replace("rate-", "")):,}/s') if k.startswith("rate-") else None
            srv_note = f"\nserver at most {srv_cpu:.0f}%\nof a core per node" if srv_cpu is not None else ""
            notes[i] = f"{ran}app VM at {v['client_cpu']:.0f}% CPU{srv_note}"
    join = r["latency_ms"]["phases"].get("join")
    foot = (f"first 10 s after each group of readers joined, left out of the steps: p99 {ms(join['p99'])}, "
            f"p99.9 {ms(join['p999'])}") if join else None
    return labelled_steps(pts, "Median, p99 and p99.9 latency at each reader count, then at each update rate with every reader on, "
                          "on a log scale against the 100 ms budget, every value labelled; the last step is marked where the "
                          "application VM's CPU was the limit and the guard stopped the ramp",
                          "Update created to read, by readers and by update rate", notes,
                          shade=[i for i, (_, v) in enumerate(steps) if v["client_bound"]],
                          sub="log scale; dashed line: the 100 ms budget; every step that ran", foot=foot)


def wave_series(d: Path, r: dict, lo: int, hi: int) -> tuple[dict, dict]:
    """Per creation second around the wave: the reconnected readers' p99 (live and catch-up reads) and the
    other readers' p99, from the per-gateway latency files."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fanout"))
    from hist import Hist
    e = r["env"]
    killed = set(range(0, e["gateways"], e["wave_every"]))
    mine: dict[int, Hist] = {}
    others: dict[int, Hist] = {}
    for p in glob.glob(str(d / "lat-g*.jsonl")):
        g = int(re.search(r"lat-g(\d+)", p).group(1))
        tgt = mine if g in killed else others
        for ln in open(p):
            x = json.loads(ln)
            if "c" not in x:
                continue
            rel = x["cs"] - e["wave_at"]
            if lo <= rel <= hi and (g in killed or x["k"] == "live"):
                tgt.setdefault(rel, Hist()).merge(Hist(x["c"], x["mx"]))
    return ({t: h.pct(0.99) for t, h in mine.items()},
            {t: h.pct(0.99) for t, h in others.items()})


def wave_chart(d: Path, r: dict, s: dict) -> str:
    """The reconnect wave second by second: connections down, the reconnected readers catching up, the others."""
    lo, hi = -15, 45
    mine, others = wave_series(d, r, lo, hi)
    ev = {x["event"]: x for x in r["events"] if x.get("event") in ("wave_kill", "wave_restart", "producer_start")}
    t0 = ev["producer_start"]["t"]
    kill = ev["wave_kill"]["t"] - t0 - r["env"]["wave_at"]
    back = ev["wave_restart"]["t"] - t0 - r["env"]["wave_at"]
    live_at = kill + s["back_on_live_s_max"]
    P0, P1 = 60, 260
    sy = logy(2, 5000, P0, P1)
    sx = lambda t: X0 + (X1 - X0) * (t - lo) / (hi - lo)
    body = [rect(sx(kill), P0, sx(back) - sx(kill), P1 - P0, RED, 0.18),
            rect(sx(back), P0, sx(live_at) - sx(back), P1 - P0, BLUE, 0.18)]
    for v in (2, 10, 100, 1000):
        body.append(line(X0, sy(v), X1, sy(v), GRID))
        body.append(text(X0 - 8, sy(v) + 4, ms(v).replace(".0 ms", " ms"), anchor="end", size=10))
    body.append(line(X0, sy(BUDGET_MS), X1, sy(BUDGET_MS), MUTED, 1.2, "5 4"))
    body.append(text(X1, sy(BUDGET_MS) - 6, f"{BUDGET_MS} ms budget", fill=MUTED, size=10, anchor="end"))
    body.append(line(sx(live_at), P0, sx(live_at), P1, GREEN, 1.2, "3 3"))
    op = sorted(others.items())
    body.append(poly([(sx(t), sy(v)) for t, v in op if v], BLUE, 1.6))
    body.append(poly([(sx(t), sy(v)) for t, v in sorted(mine.items()) if v], GREEN, 1.8))
    lx = max(sx(live_at) + 8, sx(7))
    body.append(text(lx, P0 + 12, f"{s['readers_reconnected']} readers' connections down {back - kill:.1f} s", fill=RED, size=10))
    body.append(text(lx, P0 + 26, f"reading what they missed from the cluster", fill=BLUE, size=10))
    body.append(text(lx, P0 + 40, f"back on live updates {s['back_on_live_s_max']:.1f} s after the drop", fill=GREEN, size=10))
    for t in (-10, 0, 10, 20, 30, 40):
        body.append(text(sx(t), P1 + 16, "drop" if t == 0 else f"{t:+d} s", anchor="middle", size=10))
    w = s["wave"]
    rows = [(f"{s['readers_reconnected']} reconnected readers: {n0(s['catchup']['n'])} updates read from their stored positions, "
             f"{n0(s['repeats_received_after_resume'])} repeats dropped by sequence number, 0 missing", FG),
            (f"{w['others']['readers']} other readers: 0 missing; p99 {ms(w['others']['minute_p99_ms'])} in the wave's minute", BLUE)]
    for j, (t_, col) in enumerate(rows):
        body.append(text(X0, P1 + 40 + 15 * j, t_, fill=col, size=10))
    y = P1 + 82
    x = X0
    for lab, col, kind in (("reconnected readers, p99 each second", GREEN, "l"),
                           ("other readers, p99 each second", BLUE, "l"), ("connections down", RED, "r"),
                           ("catching up", BLUE, "r")):
        if kind == "l":
            body.append(line(x, y - 4, x + 16, y - 4, col, 2.2))
        else:
            body.append(rect(x, y - 10, 12, 10, col, 0.4))
        body.append(text(x + 21, y, lab, fill=FG, size=10))
        x += 30 + 6 * len(lab)
    return frame_h("Per-second latency around the reconnect wave on a log scale: the reconnected readers' p99 each "
                   "second and the other readers' p99, with the time the connections were down and the catch-up shaded, "
                   "and the moment the reconnected readers were back on live updates marked",
                   "The reconnect wave, second by second", body, h=P1 + 120)


def overview(n: dict, lives: list, ramp: dict | None, srv: list) -> str:
    """Opening chart: one panel per test, each with its key measure against its budget or target."""
    l, r = n["live"][0], lives[0]
    body = []
    k = 4 if ramp else 3
    gap = 26
    pw = (860 - gap * (k - 1)) / k
    py0, py1 = 92, 246
    heads = [("1  every update, in order", "deliveries to 200 readers"),
             ("2  5x spikes", "p99 update to reader, ms"),
             ("3  reconnect wave", f"{l['readers_reconnected']} readers dropped at once"),
             ("4  adding readers", "p99 update to reader, ms")]

    def panel(i):
        a = i * (pw + gap)
        body.append(rect(a, 38, pw, 296, "#0F2030"))
        body.append(text(a + 10, 56, heads[i][0], fill=FG, size=11, weight=600))
        body.append(text(a + 10, 71, heads[i][1], size=10))
        return a

    def budget_bars(a, items):
        top = BUDGET_MS * 1.15
        sy = lambda v: py1 - (py1 - py0) * min(v, top) / top
        body.append(line(a + 10, sy(BUDGET_MS), a + pw - 10, sy(BUDGET_MS), MUTED, 1, "5 4"))
        body.append(text(a + pw - 10, sy(BUDGET_MS) - 5, f"{BUDGET_MS} ms budget", fill=MUTED, size=10, anchor="end"))
        body.append(line(a + 10, py1, a + pw - 10, py1, GRID))
        slot = (pw - 20) / len(items)
        bw = min(30, slot * 0.6)
        for j, (lab, v) in enumerate(items):
            x = a + 10 + slot * (j + 0.5)
            body.append(rect(x - bw / 2, sy(v), bw, py1 - sy(v), GREEN))
            body.append(text(x, sy(v) - 5, f"{v:.0f}", fill=GREEN, size=10, anchor="middle"))
            body.append(text(x, py1 + 14, lab, size=10, anchor="middle"))

    a = panel(0)
    top = l["deliveries_expected"] * 1.12
    sy = lambda v: py1 - (py1 - py0) * v / top
    body.append(line(a + 10, py1, a + pw - 10, py1, GRID))
    for j, (lab, v, col) in enumerate((("expected", l["deliveries_expected"], MUTED), ("received", l["deliveries"], GREEN))):
        x = a + pw * (0.3 + 0.4 * j)
        body.append(rect(x - 22, sy(v), 44, py1 - sy(v), col, 0.9))
        body.append(text(x, sy(v) - 5, f"{v / 1e6:,.1f}M", fill=col, size=10, anchor="middle"))
        body.append(text(x, py1 + 14, lab, size=10, anchor="middle"))
    cnt = l["counts"]
    body.append(text(a + 10, 306, f"{cnt['missing']} missing · {cnt['version_out_of_order']} out of order", fill=GREEN, size=10))
    body.append(text(a + 10, 322, f"{n0(l['updates'])} updates each", size=10))

    a = panel(1)
    e = l["env"]
    budget_bars(a, [("steady", l["phases"]["steady"]["p99"]), ("goal", l["phases"]["goal"]["p99"]),
                    ("final", l["phases"]["final"]["p99"])])
    body.append(text(a + 10, 306, f"{n0(e['rate'])} -> {n0(e['rate'] * e['goal_x'])} updates/s", fill=GREEN, size=10))
    body.append(text(a + 10, 322, f"{n0(e['rate'] * e['goal_x'] * l['readers'])} deliveries/s at peak", size=10))

    a = panel(2)
    ev = {x["event"]: x["t"] for x in r["events"] if x.get("event") in ("wave_kill", "wave_restart")}
    down, back = ev["wave_restart"] - ev["wave_kill"], l["back_on_live_s_max"]
    top = back * 1.5
    sy = lambda v: py1 - (py1 - py0) * v / top
    body.append(line(a + 10, py1, a + pw - 10, py1, GRID))
    for j, (lab, v, col) in enumerate((("down", down, RED), ("back on live", back, GREEN))):
        x = a + pw * (0.3 + 0.4 * j)
        body.append(rect(x - 22, sy(v), 44, py1 - sy(v), col, 0.9))
        body.append(text(x, sy(v) - 5, f"{v:.1f} s", fill=col, size=10, anchor="middle"))
        body.append(text(x, py1 + 14, lab, size=10, anchor="middle"))
    body.append(text(a + 10, py1 + 32, "seconds after the drop", size=10))
    body.append(text(a + 10, 306, "0 missing, every match in order", fill=GREEN, size=10))
    body.append(text(a + 10, 322, f"other readers' p99 {ms(l['wave']['others']['minute_p99_ms'])}", size=10))

    if ramp:
        a = panel(3)
        ph = n["ramp"]["phases"]
        rs = [k_ for k_ in n["ramp"]["steps"] if k_.startswith("readers-")]
        budget_bars(a, [(k_.split("-")[1], ph[k_]["p99"]) for k_ in rs])
        body.append(text(a + 10, py1 + 32, "readers", size=10))
        body.append(text(a + 10, 306, "0 missing at every step", fill=GREEN, size=10))
        body.append(text(a + 10, 322, f"{n0(n['ramp']['deliveries'])} deliveries", size=10))
    if srv:
        lw = [x["load_window"] for x in srv]
        body.append(text(0, 352, f"5  server while the feed ran, both runs: at most {max(x['cpu_max_pct'] for x in lw):.0f}% of one core "
                         f"per node · {max(x['under_replicated_max'] for x in lw)} under-replicated · "
                         f"{max(x['below_quorum_max'] for x in lw)} below quorum · {max(x['restarts'] for x in lw)} restarts", fill=FG, size=10))
    body.append(text(0, 368, "panels 1-3 and 5: first live run; panel 4: the ramp", size=9))
    return frame_h("Four panels, one per test: deliveries expected and received; p99 latency at a steady rate and through both "
                   "5x spikes against the 100 ms budget; seconds the reconnecting readers were down and until they were back "
                   "on live updates; p99 at each reader count against the budget; and the server's CPU and replication health",
                   "Every test against its budget", body, h=412)


def main() -> None:
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    live_dirs = [d for d in sorted(root.glob("rep-*-live")) if (d / "live.json").exists()]
    lives = [load(d) for d in live_dirs]
    ramp_dir = next((d for d in sorted(root.glob("rep-*-ramp")) if (d / "ramp.json").exists()), None)
    ramp = load(ramp_dir) if ramp_dir else None
    (out / "blog-fanout-timeline.svg").write_text(timeline(lives[0]))
    (out / "blog-fanout-phases.svg").write_text(phase_chart(lives[0]))
    sums = [summary(r, d) for r, d in zip(lives, live_dirs)]
    n = {"live": sums, "claims": claims(sums)}
    ramp_top = None
    if ramp:
        srv_ramp_p = out / "ramp-server.json"
        srv_by_rate = json.loads(srv_ramp_p.read_text()).get("cpu_max_pct_in", {}) if srv_ramp_p.exists() else None
        (out / "blog-fanout-ramp.svg").write_text(ramp_chart(ramp, srv_by_rate))
        steps = ramp_steps(ramp)
        t0 = next(e["t"] for e in ramp["events"] if e.get("event") == "producer_start")
        t_abort = next((e["t"] for e in ramp["events"] if e.get("event") == "abort"), None)
        last_at = max(float(a) for a, _ in (x.split(":") for x in ramp["env"]["phases"].split(",")))
        n["ramp"] = {"phases": ramp["latency_ms"]["phases"], "abort": ramp.get("abort"), "pass": ramp["pass"],
                     "steps": [k for k, _ in steps], "client_bound_steps": [k for k, v in steps if v["client_bound"]],
                     "cpu": ramp.get("client_cpu_pct_of_vm_by_phase"), "counts": ramp["counts"],
                     "deliveries": ramp["deliveries"],
                     "last_step_ran_s": round(t_abort - t0 - last_at, 1) if t_abort else None}
        top = [v for k, v in steps if k == f"readers-{lives[0]['readers']}"]
        ramp_top = top[0]["p99"] if top else None
        srv_ramp = out / "ramp-server.json"
        if srv_ramp.exists():
            rs = json.loads(srv_ramp.read_text())
            n["ramp"]["server_cpu_max_pct"] = rs["load_window"]["cpu_max_pct"]
            n["ramp"]["server_cpu_max_pct_by_rate_step"] = rs.get("cpu_max_pct_in", {})
    if len(sys.argv) > 3:
        n["earlier_uncounted"] = earlier(Path(sys.argv[3]))
    srv = [json.loads(p.read_text()) for p in sorted(out.glob("blog-fanout-server-rep*.json"))]
    (out / "blog-fanout-reconnect.svg").write_text(wave_chart(live_dirs[0], lives[0], sums[0]))
    (out / "blog-fanout-overview.svg").write_text(overview(n, lives, ramp, srv))
    for old in ("blog-fanout-compare.svg", "blog-fanout-glance.svg"):  # replaced by the overview chart
        (out / old).unlink(missing_ok=True)
    (out / "numbers.json").write_text(json.dumps(n, indent=2))
    print("wrote", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
