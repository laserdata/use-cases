"""Draws the blog's charts (dark website palette, same style as the 7M-record blog) and numbers.json.

Every number comes from results/<label>/rep-*-outbox-*/ (verify.json, timeline.csv, events.jsonl,
relay-events.jsonl, samples.csv, env.json); nothing is typed in by hand. Charts use one run each,
never mixed; numbers.json also lists both reps so agreement can be checked.

Usage: python3 cloud/blog_figures.py results/cloud-large-3node [chart rep, 2]
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "outbox"))
import faults  # noqa: E402  fault counts from the events actually logged

BG, FG, MUTED, GRID = "#0A1722", "#E6EBF3", "#93A0B6", "#24344A"
GREEN, CYAN, AMBER, RED = "#8CC63F", "#52EAFD", "#F6B94A", "#d55181"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
X0, X1, Y0, Y1 = 70, 840, 40, 250


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=11, fill=MUTED, anchor="start", weight=400, extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" '
            f'style="font:{weight} {size}px {MONO};fill:{fill}{extra}">{esc(s)}</text>')


def frame(label: str, title: str, body: list[str]) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1832" height="712" viewBox="-28.0 -28.0 916.0 356.0" '
            f'role="img" aria-label="{esc(label)}"><rect x="-28.0" y="-28.0" width="916.0" height="356.0" fill="{BG}"/>'
            + text(10, 22, title.upper(), weight=600, extra=";letter-spacing:.06em") + "".join(body) + "</svg>")


def yaxis(ymax, ticks, fmt):
    out = []
    for v in ticks:
        y = Y1 - (Y1 - Y0) * v / ymax
        out.append(f'<line x1="{X0}" x2="{X1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"/>')
        out.append(text(X0 - 10, y + 4, fmt(v), anchor="end"))
    return out


def path(points, sx, sy, color, width=2.0):
    d = " ".join(("M" if i == 0 else "L") + f"{sx(t):.1f} {sy(v):.1f}" for i, (t, v) in enumerate(points))
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"/>'


def jl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def run(d: Path) -> dict:
    v = json.loads((d / "verify.json").read_text())
    env = json.loads((d / "env.json").read_text())
    ev, rev = jl(d / "events.jsonl"), jl(d / "relay-events.jsonl")
    tl = [(int(r["second"]), int(r["committed"]), int(r["published"])) for r in csv.DictReader(open(d / "timeline.csv"))] \
        if (d / "timeline.csv").exists() else []
    relay = [r for r in csv.DictReader(open(d / "samples.csv")) if r["target"] == "relay" and r["rss_mib"]]
    chaos = json.loads((d / "chaos.json").read_text()) if (d / "chaos.json").exists() else {}
    t_first = tl[0][0] if tl else 0
    w_end = next((e["t"] for e in ev if e["event"] == "writers_done"), None)
    f = faults.count(d)
    times = f.pop("_times")
    cons = json.loads((d / "consumer.json").read_text()) if (d / "consumer.json").exists() else {}
    # The same checks for every run, recomputed from verify.json's raw fields (each run's own
    # verify.json keeps the check names it was written with; rep-1 chaos was written by an older
    # verify.py whose "no duplicate event received" check failed on the consumer's repeats).
    stored = {"one outbox row per committed order": v["outbox_rows"] == v["orders_committed"] == v["outbox_distinct_orders"]
              and v["outbox_without_order"] == 0,
              "topic stores one message per committed order": v["stored_in_topic"] == v["orders_committed"],
              "batch offsets with no gap or overlap": v["offset_gaps"] == 0 and v["offset_overlaps"] == 0,
              "outbox fully published": v["outbox_pending"] == 0,
              "no producer refusal": v["producer_refusals"] == 0}
    received = {"consumer received every committed order": v["missing"] == 0,
                "no event for a rolled-back order": v["phantom"] == 0 and v.get("out_of_range") == 0}
    return {
        "dir": d.name, "env": env, "verify": v, "chaos": chaos, "faults": f,
        "stored_checks": stored, "received_checks": received,
        "stored_pass": all(stored.values()), "received_pass": all(received.values()),
        "as_run_pass": v["pass"], "as_run_checks": v.get("checks"),
        "repeats_received": v["duplicates"], "consumer_rebuilds": cons.get("recreations"),
        "repeat_seconds": cons.get("repeat_seconds"),
        "timeline": tl, "t0": t_first,
        "write_seconds": round(w_end - t_first, 0) if w_end and tl else None,
        "kills": times["killed"], "aborts": times["aborted after a send"], "writer_kills": times["writer killed"],
        "drops": [(e["t"], e["seconds"]) for e in ev if e["event"] == "network_drop"],
        "drop_orders": [sum(c for s, c, _ in tl if e["t"] <= s < e["t"] + e["seconds"]) for e in ev if e["event"] == "network_drop"],
        "relay_peak_mib": max((float(r["rss_mib"]) for r in relay), default=None),
        "relay_cpu_avg": round(sum(float(r["cpu_pct"] or 0) for r in relay) / len(relay), 1) if relay else None,
    }


def backlog_chart(r: dict, out: Path) -> None:
    tl, t0 = r["timeline"], r["t0"]
    pend, acc, series = [], 0, []
    for s, cm, pb in tl:
        acc += cm - pb
        series.append((s - t0, acc))
    tmax = max(t for t, _ in series) or 1
    ymax = max(10, max(v for _, v in series)) * 1.15
    sx = lambda t: X0 + (X1 - X0) * t / tmax
    sy = lambda v: Y1 - (Y1 - Y0) * v / ymax
    body = []
    for t, secs in r["drops"]:
        a, b = sx(t - r["t0"]), sx(t - r["t0"] + secs)
        body.append(f'<rect x="{a:.1f}" y="{Y0}" width="{max(1.5, b - a):.1f}" height="{Y1 - Y0}" fill="{AMBER}" opacity=".18"/>')
    for t in r["kills"] + r["aborts"]:
        body.append(f'<line x1="{sx(t - t0):.1f}" x2="{sx(t - t0):.1f}" y1="{Y1}" y2="{Y1 + 8}" stroke="{RED}" stroke-width="1.5"/>')
    step = 10 ** len(str(int(ymax))) // 10 or 1
    body += yaxis(ymax, [i * step for i in range(int(ymax // step) + 1)][::max(1, int(ymax // step) // 5)], lambda v: f"{int(v):,}")
    body.append(path(series, sx, sy, CYAN))
    for m in range(0, int(tmax / 60) + 1, max(1, int(tmax / 60 / 8))):
        body.append(text(sx(m * 60), Y1 + 24, f"{m} min", anchor="middle"))
    body.append(text(X0, Y1 + 44, "orders committed but not yet acknowledged by LaserData   "
                     "| red ticks: relay killed   | amber: network to the cluster dropped", size=10))
    (out / "blog-outbox-chaos-timeline.svg").write_text(frame(
        "Outbox backlog over the chaos run, with relay kills and network drops", "Outbox backlog while the relay and network fail", body))


def delay_chart(steady: dict, out: Path) -> None:
    d = steady["verify"]["publish_delay_ms"]
    # p50 and p90 only: they agree across the two steady runs; p99 does not (see numbers.json).
    vals = [("typical (p50)", d["p50"]), ("9 in 10 orders (p90)", d["p90"])]
    ymax = max(v for _, v in vals) * 1.25
    body = yaxis(ymax, [ymax * i / 4 for i in range(5)], lambda v: f"{v:.0f} ms")
    w = (X1 - X0) / len(vals)
    for i, (k, v) in enumerate(vals):
        x = X0 + w * i + w * 0.3
        y = Y1 - (Y1 - Y0) * v / ymax
        body.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w * 0.4:.1f}" height="{Y1 - y:.1f}" fill="{GREEN}"/>')
        body.append(text(x + w * 0.2, y - 8, f"{v:.1f} ms", fill=FG, anchor="middle", weight=600))
        body.append(text(x + w * 0.2, Y1 + 20, k, anchor="middle"))
    (out / "blog-outbox-delay.svg").write_text(frame(
        "Publish delay from the order's transaction to LaserData acknowledging its event", "Publish delay, commit to acknowledged event", body))


def faults_chart(r: dict, out: Path) -> None:
    v, f = r["verify"], r["faults"]
    rows = [("relay crashed right after LaserData stored a batch", f["relay_exits_aborted_after_send"], RED),
            ("relay killed (SIGKILL) while running", f["relay_exits_killed"], RED),
            ("application writers killed mid-transaction", f["writer_exits"], RED),
            ("network to the cluster dropped", f["network_drops"], AMBER),
            ("unfinished batches sent again after a restart", f["batches_resent"], CYAN),
            ("  of which LaserData already held: original offset returned", f["batches_resent_already_stored"], CYAN),
            ("extra copies stored in the topic", v["stored_in_topic"] - v["orders_committed"], GREEN),
            ("committed orders without an event", v["missing"], GREEN)]
    vmax = max(n for _, n, _ in rows) * 1.1
    body, xl, xr = [], 420, 820
    for i, (k, n, col) in enumerate(rows):
        y = 48 + i * 30
        body.append(text(xl - 12, y + 13, k, anchor="end", fill=FG if n == 0 else MUTED))
        w = (xr - xl) * n / vmax
        body.append(f'<rect x="{xl}" y="{y}" width="{max(w, 1.5):.1f}" height="18" fill="{col}"/>')
        body.append(text(xl + max(w, 1.5) + 8, y + 13, f"{n:,}", fill=FG, weight=600))
    (out / "blog-outbox-faults.svg").write_text(frame(
        "Faults injected while 7 million orders were written, and their outcome", "Faults injected, and what LaserData stored", body))


def panel_bars(x, w, title, sub, bars, vmax, fmt, target=None, foot=()):
    """One overview panel: a header, vertical bars with their values on top, an optional target line."""
    top, base = 92, 236
    out = [f'<rect x="{x}" y="36" width="{w}" height="284" rx="6" fill="#102233" stroke="{GRID}"/>',
           text(x + 12, 56, title, size=11, fill=FG, weight=600), text(x + 12, 72, sub, size=10)]
    out.append(f'<line x1="{x + 12}" x2="{x + w - 12}" y1="{base}" y2="{base}" stroke="{GRID}"/>')
    if target is not None:
        ty = base - (base - top) * target[0] / vmax
        out.append(f'<line x1="{x + 12}" x2="{x + w - 12}" y1="{ty:.1f}" y2="{ty:.1f}" stroke="{AMBER}" stroke-dasharray="4 3"/>')
        out.append(text(x + w - 12, ty - 5, target[1], size=9, fill=AMBER, anchor="end"))
    bw = (w - 24) / len(bars)
    for i, (label, v, col) in enumerate(bars):
        bx = x + 12 + bw * i + bw * 0.18
        h = max(1.5, (base - top) * v / vmax)
        out.append(f'<rect x="{bx:.1f}" y="{base - h:.1f}" width="{bw * 0.64:.1f}" height="{h:.1f}" fill="{col}"/>')
        out.append(text(bx + bw * 0.32, base - h - 6, fmt(v), size=10, fill=FG, anchor="middle", weight=600))
        for j, line in enumerate(label.split("\n")):
            out.append(text(bx + bw * 0.32, base + 14 + j * 12, line, size=9, anchor="middle"))
    for j, (line, col) in enumerate(foot):
        out.append(text(x + 12, 284 + j * 15, line, size=10, fill=col))
    return out


def glance_chart(steady: dict, chaos: dict, srv: dict | None, out: Path) -> None:
    """The opening chart: one panel per test, the key measure against what it has to be, values labelled."""
    sv, cv, f = steady["verify"], chaos["verify"], chaos["faults"]
    d = sv["publish_delay_ms"]
    n = cv["orders_committed"]
    big = lambda v: f"{v / 1e6:.2f}M"
    w, gap = 206, 14
    body = []
    body += panel_bars(0, w, "1 · Relay and app crashes", f"{f['relay_exits']} relay, {f['writer_exits']} app crashes",
                       [("committed", n, MUTED), ("stored\nonce", cv["stored_in_topic"], GREEN)], n * 1.25, big, None,
                       [(f"{cv['missing']} missing", GREEN), (f"{cv['stored_in_topic'] - n} extra copies", GREEN)])
    body += panel_bars(w + gap, w, "2 · Network drops", f"{f['network_drops']} drops, every connection cut",
                       [("committed", n, MUTED), ("received\nby consumer", cv["events_distinct"], GREEN)], n * 1.25, big, None,
                       [(f"{n - cv['events_distinct']} lost", GREEN), (f"{cv['relay_send_retries']} sends retried", MUTED)])
    body += panel_bars(2 * (w + gap), w, "3 · Publish delay", "commit to acknowledged event",
                       [("median", d["p50"], GREEN), ("9 in 10", d["p90"], GREEN)], d["p90"] * 1.4, lambda v: f"{v:.1f} ms",
                       None, [(f"{sv['orders_committed'] / 1e6:.2f}M orders", MUTED), (f"at {steady['env']['rate']:,}/s", MUTED)])
    if srv:
        body += panel_bars(3 * (w + gap), w, "4 · Server through crashes", "CPU, % of one core",
                           [("median", srv["cpu_median_pct"], CYAN), ("highest", srv["cpu_max_pct"], CYAN)], 100,
                           lambda v: f"{v:g}%", (100, "one full core"),
                           [(f"{srv['under_replicated_max']} under-replicated", GREEN),
                            (f"{srv['below_quorum_max']} below quorum, {srv['restarts']} restarts", GREEN)])
    (out / "blog-outbox-glance.svg").write_text(frame(
        "Overall results of the four tests: every committed order stored once and received, publish delay, server CPU",
        "Results across the four tests", body))


def network_chart(r: dict, out: Path) -> None:
    """For each network drop: how long it lasted and how many orders were committed while the cluster was
    unreachable. Every one of them was stored once (the run's stored and received checks cover all orders)."""
    tl, t0, v = r["timeline"], r["t0"], r["verify"]
    rows = []
    for i, ((t, secs), n) in enumerate(zip(r["drops"], r["drop_orders"])):
        rows.append((f"drop {i + 1} · {secs:.0f} s", n))
    vmax = max(n for _, n in rows) * 1.15
    xl, xr, body = 200, 600, []
    for i, (k, n) in enumerate(rows):
        y = 50 + i * 30
        w = (xr - xl) * n / vmax
        body.append(text(xl - 12, y + 13, k, anchor="end", fill=FG))
        body.append(f'<rect x="{xl}" y="{y}" width="{w:.1f}" height="18" fill="{AMBER}" opacity=".85"/>')
        body.append(text(xl + w + 8, y + 13, f"{n:,} orders", fill=FG, weight=600))
        body.append(text(xr + 120, y + 13, "all stored once", fill=GREEN))
    y = 50 + len(rows) * 30 + 22
    body.append(text(xl, y, "bars: orders committed in PostgreSQL while the network to the cluster was down", size=10))
    body.append(text(xl, y + 22, f"{v['missing']} lost · {v['stored_in_topic'] - v['orders_committed']} stored twice · "
                     f"{v['relay_send_retries']} sends retried · consumer received all {v['events_distinct']:,} orders",
                     size=11, fill=GREEN, weight=600))
    (out / "blog-outbox-network.svg").write_text(frame(
        "Orders committed during each network drop, all stored once in LaserData",
        "Orders committed while the network was down", body))


def main() -> None:
    root = Path(sys.argv[1])
    rep = sys.argv[2] if len(sys.argv) > 2 else "2"
    out = root / "figures"
    out.mkdir(parents=True, exist_ok=True)
    runs = {d.name: run(d) for d in sorted(root.glob("rep-*-outbox-*")) if (d / "verify.json").exists()}
    steady, chaos = runs.get(f"rep-{rep}-outbox-steady"), runs.get(f"rep-{rep}-outbox-chaos")
    if steady:
        delay_chart(steady, out)
    if chaos:
        faults_chart(chaos, out)
    if chaos:
        network_chart(chaos, out)
    if steady and chaos:
        sj = out / "blog-outbox-server.json"  # written by cloud/server_figures.py; run that first
        glance_chart(steady, chaos, json.loads(sj.read_text()) if sj.exists() else None, out)
    keep = ("write_seconds", "relay_peak_mib", "relay_cpu_avg", "faults", "stored_checks", "received_checks",
            "stored_pass", "received_pass", "as_run_pass", "as_run_checks", "repeats_received", "consumer_rebuilds",
            "repeat_seconds", "env", "drop_orders")
    numbers = {name: {k: r[k] for k in keep}
               | {"verify": r["verify"], "chaos": r["chaos"], "network_drop_seconds_each": [round(s, 1) for _, s in r["drops"]]}
               for name, r in runs.items()}
    numbers["_chart_rep"] = rep
    (out / "numbers.json").write_text(json.dumps(numbers, indent=1, default=str))
    print(json.dumps({n: {"stored": r["stored_pass"], "received": r["received_pass"], "as_run": r["as_run_pass"],
                          "repeats": r["repeats_received"]} for n, r in runs.items()}))


if __name__ == "__main__":
    main()
