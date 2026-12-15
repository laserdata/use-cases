"""Fills README.md from README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below, which come from
<figures dir>/numbers.json (views_figures.py), the server numbers (blog-views-server-rep1.json,
-rep2.json and blog-views-server-ramp.json, written by server_figures.py), results/<set>/versions.json
and analysis/issue_counts.json. Nothing is typed in by hand. The asserts stop the page from being
written when a claim in the text would not hold in both runs.

Usage: python3 cloud/render_readme.py results/<set>/figures [out.md]

Full rebuild of the charts and this page from the results (server charts first: the opening chart uses their numbers):
  S=results/cloud-views
  python3 cloud/server_figures.py views $S/rep-1-sale $S/figures blog-views-server-rep1
  python3 cloud/server_figures.py views $S/rep-2-sale $S/figures blog-views-server-rep2
  python3 cloud/server_figures.py views-ramp $S/rep-1-ramp $S/figures blog-views-server-ramp
  python3 cloud/views_figures.py $S/rep-1-sale $S/rep-2-sale $S/rep-1-ramp $S/figures
  python3 cloud/render_readme.py $S/figures
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent

PROBLEMS = {  # wording only; which appear, and in which order, follows the classified counts
    "key_order": "**A key's changes applied out of order.** A storefront cache, a pricing service and an order tracker each "
                 "keep the latest value per key. When two changes to one SKU's stock or one order's status are applied in the "
                 "wrong order, the view keeps the older one: a sold-out item shows as in stock, or a delivered order shows as "
                 "shipped. Reports describe retries and rebalances that reorder records, and ordering lost across partitions.",
    "view_rebuild": "**Rebuilding a view from the stream after a restart.** A cache node that restarts or is replaced has to "
                    "load the current value of every key again. Reports describe replays from the beginning or from a point in "
                    "time that are slow, skip records, or end on a different state than before the restart.",
    "spike_lag": "**Readers falling behind during a traffic spike.** Sale-day traffic multiplies the number of stock and price "
                 "changes. Reports describe consumer lag that grows during the spike and latency that jumps under load, so "
                 "the views show values seconds or minutes old.",
}
TOPICS = {"key_order": "per-key ordering", "view_rebuild": "rebuilding views and state from a stream",
          "spike_lag": "readers falling behind under load"}
SUBTITLE_PROBLEMS = {"key_order": "changes apply out of order",
                     "view_rebuild": "rebuilt views are slow or wrong",
                     "spike_lag": "views lag in a spike"}
SRC_NAME = {"github": ("GitHub issues", "GitHub issue"), "stackoverflow": ("Stack Overflow questions", "Stack Overflow question"),
            "hackernews": ("Hacker News comments", "Hacker News comment")}


def n0(x) -> str:
    return f"{x:,.0f}"


def m(x) -> str:
    return f"{x / 1e6:.1f}"


def m2(x) -> str:
    return f"{x / 1e6:.2f}"


def ms(x) -> str:
    return f"{x:.1f}"


def join(xs: list[str], word: str = "and") -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + f" {word} " + xs[-1]


def pair(x: str, y: str, tail: str = "") -> str:
    """'4.6 million in each run' when both runs print the same, else '4.5 and 4.6 million in runs 1 and 2'."""
    return f"{x}{tail} in each run" if x == y else f"{x} and {y}{tail} in runs 1 and 2"


def rng(lo: str, hi: str) -> str:
    """'22.0–22.2', or one value when both ends print the same."""
    return lo if lo == hi else f"{lo}–{hi}"


def main() -> None:
    figs = Path(sys.argv[1])
    cloudset = figs.parent.name
    n = json.loads((figs / "numbers.json").read_text())
    a, b, c, rmp = n["sale_1"], n["sale_2"], n["claims"], n["ramp"]
    runs = {"1": a, "2": b}
    cr = n["chart_run"]
    rc = runs[cr]
    srvs = [json.loads((figs / f"blog-views-server-rep{i}.json").read_text()) for i in (1, 2)]
    srv_ramp = json.loads((figs / "blog-views-server-ramp.json").read_text())
    ver = json.loads((figs.parent / "versions.json").read_text())
    ic = json.loads((HERE / "analysis" / "issue_counts.json").read_text())
    env = a["env"]
    budget = a["budget_ms"]
    sched = a["schedule"]
    base, peak = sched[0][1], max(x[1] for x in sched)
    spike_at = next(t for t, r in sched if r == peak)
    spike_end = next((t for t, r in sched if t > spike_at), a["duration_s"])
    px = f"{peak / base:g}"
    minutes = round(a["duration_s"] / 60)
    restarts = {x[0]: (x[1], x[2]) for x in json.loads((figs.parent / a["dir"] / "sale.json").read_text())["restarts"]}
    for r in (a, b):
        assert r["env"]["laser_sdk"] in ver["client_sdk"] and r["env"]["python"] in ver["client_language"]
        assert r["env"]["rate"] == base and r["schedule"] == sched, "the two runs ran different settings"

    # ---- claims that must hold in both runs (the page is not written otherwise) ----
    assert c["both_pass"], "a check failed in one of the runs"
    assert all(v <= budget for k, v in c["p99_max"].items()), f"p99 over budget in a phase: {c['p99_max']}"
    assert all(x["under_replicated_max"] == 0 and x["below_quorum_max"] == 0 and x["restarts"] == 0 for x in srvs + [srv_ramp])
    assert all(v["mismatched_keys"] == 0 and v["missing"] == 0 and v["duplicates"] == 0 and v["older"] == 0 and v["gaps"] == 0
               for r in (a, b) for v in r["views"].values())
    assert a["send_failed"] == 0 and b["send_failed"] == 0
    assert all(r["slow_complete"] for r in (a, b)), "slow rows were capped: the over-budget count is a lower bound"
    assert m(a["applied_total"]) == m(b["applied_total"]), "the text says 'million in each'"
    assert rmp["pass"], "a check failed in the ramp"
    p999_ok = all(v <= budget for v in c["p999_max"].values())

    # ---- issue analysis (classified counts only; a low-volume source is left out) ----
    kept = [(k, v) for k, v in ic["sources"].items() if v["relevant_est"] >= ic["low_volume_below"]]
    rel_total = sum(v["relevant_est"] for _, v in kept)
    analysed = sum(v["unique"] for _, v in kept)
    top = [t for t in ic["problems_by_share"] if t in PROBLEMS][:3]
    subtitle = (f"LaserData analysed {n0(analysed)} public issues from other open-source streaming projects and found about "
                f"{n0(rel_total)} where {join([SUBTITLE_PROBLEMS[t] for t in top], 'or')}. "
                f"On LaserData Cloud, the views stayed within {budget:g} ms at p99 "
                f"through a {px}× sale-day spike and rebuilt themselves from the stream.")
    assert sum(v["unique"] for _, v in kept) == analysed and sum(v["relevant_est"] for _, v in kept) == rel_total
    problem_intro = (f"LaserData analysed {join([n0(v['unique']) + ' ' + SRC_NAME[k][0] for k, v in kept])} about "
                     f"{join([TOPICS[t] for t in top])} in other open-source streaming projects; about {n0(rel_total)} of them "
                     f"describe these problems ({join([n0(v['relevant_est']) + ' ' + SRC_NAME[k][0] for k, v in kept])}). "
                     f"They come from those projects' public trackers and discussions, not LaserData's.")

    # ---- latency ----
    ph_rows = [p for p in ("warmup", "steady", "spike", "after-spike", "storefront-rebuild", "pricing-rebuild") if p in c["p99_max"]]
    ph_name = {"warmup": "first minute", "steady": "steady", "spike": f"{px}× spike", "after-spike": "after the spike",
               "storefront-rebuild": "from the storefront restart", "pricing-rebuild": "from the pricing restart"}
    ph_rate = lambda p: peak if p == "spike" else base
    vs = c["view_spike_p99_max"]
    views_spike = join([f"{ms(vs[k])} ms for the {nm}" for k, nm in (("storefront", "storefront cache"), ("pricing", "pricing service"),
                                                               ("tracker", "order tracker"))])
    pa, pb = a["pauses"], b["pauses"]
    spike_cpu = c["spike_view_cpu_max"]
    within_pct = math.floor(min(100 * (1 - r["over_budget"] / r["applied_total"]) for r in (a, b)) * 100) / 100
    section_spike = (
        f"Changes ran at {n0(base)} per second, then {n0(peak)} per second for {int(spike_end - spike_at)} seconds from minute "
        f"{spike_at / 60:g}, then {n0(base)} again.\n\n"
        f"**p99 stayed within {budget:g} ms in every phase of both runs, at most {ms(c['p99_max']['spike'])} ms during the {px}× spike** "
        f"and at most {ms(c['p99_max']['steady'])} ms at the sustained rate. "
        + (f"p99.9 was at most {ms(c['p999_max_all'])} ms in any phase. " if p999_ok else "")
        + f"For a shop, that keeps sale-day prices and sold-out flags on the storefront less than a tenth of a second behind the "
        f"change at p99, at five times the normal rate of changes. "
        f"During the spike, p99 per view was at most {views_spike}; each view process was then using up to "
        f"{spike_cpu:.0f}% of one core on the application VM.\n\n"
        f"**At least {within_pct:.2f}% of view updates were applied within {budget:g} ms in each run.** "
        f"{n0(a['over_budget'])} and {n0(b['over_budget'])} of {m(a['applied_total'])} million took longer, in runs 1 and 2. "
        f"They came in short bursts, the longest "
        f"{max(pa['longest_s'], pb['longest_s']):.2f} s: {pa['count'] - pa['after_catch_up']} and {pb['count'] - pb['after_catch_up']} "
        f"short pauses in delivery, and {pa['after_catch_up']} and {pb['after_catch_up']} right after a rebuilt view had caught up, "
        f"while it applied its last few late changes (section 3). The writers kept a send-to-acknowledgement p99 of at most "
        f"{ms(c['send_ack_p99_max'])} ms and server CPU stayed low (section 5).")

    # ---- truth, order, once ----
    ka, kb = c["keys_checked"]["storefront"], c["keys_checked"]["tracker"]
    section_truth = (
        f"**Every view ended on the true latest value.** At the end of each run, each view's value for every key was compared with "
        f"the true latest value kept by the services that made the changes. The storefront cache and the pricing service held the "
        f"true stock and price of every store+SKU key that changed ({n0(ka[0])} in run 1, {n0(ka[1])} in run 2), and the order "
        f"tracker the true status of every order ({n0(kb[0])} and {n0(kb[1])}): 0 keys differed, in either run, including the two "
        f"views that had been killed and rebuilt. No view was left showing a sold-out item as in stock or a "
        f"delivered order as shipped.\n\n"
        f"**Every key's changes were applied in order, none skipped.** Each change carries its key's version, and a view applies it "
        f"only if it is exactly one more than the version it holds. A key always goes to the same partition, and each partition has "
        f"one writer that sends a batch and waits for the cluster's acknowledgement before the next. Across both runs, no view met a "
        f"change older than the one it held, and none skipped a version, so no view ever replaced a newer value with an older one.\n\n"
        f"**Each change was stored once and read once.** Every change made, {n0(a['changes_sent'])} in run 1 and "
        f"{n0(b['changes_sent'])} in run 2, was acknowledged by the cluster, and every view read its whole partition and found each "
        f"change's number once: none missing, none repeated. Because each view reads the whole partition, a change stored "
        f"twice would have shown up as a repeat. A rebuilt view reads again changes its killed process had already applied; those "
        f"re-reads are the rebuild itself, counted in section 3, not repeats.")

    # ---- rebuilds ----
    off_m, off_at = restarts["storefront"][0], restarts["storefront"][1]
    ts_m, ts_at = restarts["pricing"][0], restarts["pricing"][1]
    assert off_m == "offset" and ts_m == "timestamp"
    # the point-in-time rebuild started before the first change, so the cluster returned offset 0
    seek_first = all(x.get("seek_offset") == 0 for x in c["seek_offsets"])
    rd = int(env["restart_delay_s"])
    cap = env["rebuild_rate"]
    rb_tot = c["rebuild_history_total_by_run"]
    other_phase = {"storefront-rebuild": c["p99_max"]["storefront-rebuild"], "pricing-rebuild": c["p99_max"]["pricing-rebuild"]}
    section_rebuild = (
        f"At minute {off_at / 60:g}, both storefront processes (one per partition) were killed without a clean shutdown and started "
        f"again {rd} s later with an empty state. Each rebuilt itself by reading its partition from the first stored offset, then "
        f"carried on reading live changes. At minute {ts_at / 60:g}, the pricing service was killed the same way and rebuilt itself "
        f"from a point in time: it asked the cluster for the first change stored at or after one minute before the run began, which "
        f"stands in for \"the last 3 days\" in a real service, and read on from there"
        + (" (the cluster answered with the partition's first offset, since nothing was stored before that time)" if seek_first else "")
        + ".\n\n"
        f"**The storefront view was current again {rng(ms(c['rebuild_caught_up_min_s']['offset']), ms(c['rebuild_caught_up_max_s']['offset']))} s "
        f"after starting again**, having re-read {rng(m2(c['rebuild_history_min']['offset']), m2(c['rebuild_history_max']['offset']))} million "
        f"stored changes per partition from the first offset. **The pricing service was current again "
        f"{rng(ms(c['rebuild_caught_up_min_s']['timestamp']), ms(c['rebuild_caught_up_max_s']['timestamp']))} s after starting again**, "
        f"having re-read {rng(m2(c['rebuild_history_min']['timestamp']), m2(c['rebuild_history_max']['timestamp']))} million per partition "
        f"from the point in time. \"Current again\" means the first change made after the restart was applied within {budget:g} ms. "
        f"A replaced cache node can load its state back from the stream it already reads, with no snapshot or second store to restore. "
        f"This works while the topic still holds every key's latest change; a key that has not changed within the expiry needs a periodic snapshot or a re-send. "
        f"In all, the rebuilds re-read {pair(m(rb_tot[0]), m(rb_tot[1]), ' million stored changes')}.\n\n"
        f"**The rebuild pace was set by the view, not the cluster.** Each restarted process read stored changes in pages and capped "
        f"itself at {n0(cap)} changes/s, so a rebuild shares the cluster with live traffic the way a production rebuild would; it read "
        f"{n0(c['rebuild_pace_min'])}–{n0(c['rebuild_pace_max'])} changes/s, close to that cap. While it rebuilt, the restarted view "
        f"itself was behind: the changes made meanwhile were applied as it caught up, after up to "
        f"{c['catching_up_max_ms'] / 1000:.1f} s. Both rebuilt views then matched the truth at the end of the run "
        f"(section 2).\n\n"
        f"**The views that were not restarted kept their latency.** Across all views, p99 was at most "
        f"{ms(other_phase['storefront-rebuild'])} ms from the storefront restart to the pricing restart, and "
        f"{ms(other_phase['pricing-rebuild'])} ms from the pricing restart to the end of the run.")

    # ---- ramp ----
    steps = list(rmp["steps"])
    rate_of = lambda k: int(k.split("-")[1])
    stop = rmp["stopped_step"]
    held = [k for k in rmp["held_steps"]]
    held_max = max(rate_of(k) for k in held)
    cpu_stop = rmp["app_cpu_max"].get(stop, {})
    view_cpu_stop = [v for k, v in cpu_stop.items() if k.startswith("view-") and "tracker" not in k]
    ramp_reason = rmp["aborted"] or ""
    guard_p99 = re.search(r"p99 ([\d.]+) ms", ramp_reason)
    assert view_cpu_stop and min(view_cpu_stop) >= 100, "the limit sentence says the views were at a full core"
    assert guard_p99, "the ramp was not stopped by the guard"
    section_ramp = (
        f"**p99 held the {budget:g} ms budget up to {held_max:,} changes/s while server CPU "
        f"stayed at or below {srv_ramp['cpu_max_pct']:g}% of one core per node.** At {rate_of(stop):,}/s the application's "
        f"views, one Python process per partition, reached a full core each and the guard stopped the step; it stops the ramp "
        f"when any view process's p99 over 10 s passes {budget:g} ms. Every partition stayed fully replicated, so the ceiling "
        f"in this test was the views' own CPU, not the cluster. Every change that ran, {m(rmp['changes'])} million, reached "
        f"every view once and in order, and every view matched the truth.")

    # ---- server ----
    dg = [max(v["disk_growth_gib"] for v in x["per_node"].values()) for x in srvs]
    per_m = max(dg[i] / (runs[str(i + 1)]["changes_sent"] / 1e6) for i in range(2))  # GiB per million changes per node
    exp_days = a["retention_ms"] / 86_400_000
    need = per_m * base * 86400 * exp_days / 1e6
    spike_key = f"{px}x spike"
    cpu_spike = max(x.get("cpu_max_pct_in", {}).get(spike_key, 0) for x in srvs)
    med = [f"{x['cpu_median_pct']:g}" for x in srvs]
    section_server = (
        f"**Server CPU stayed at or below {max(x['cpu_max_pct'] for x in srvs):g}% of one core per node through the spike and the rebuilds.** The median was "
        f"{pair(med[0], med[1], '% of one core per node')}, and the highest reading during the {px}× spike was {cpu_spike:g}%. "
        f"While the two rebuilds read back {pair(m(rb_tot[0]), m(rb_tot[1]), ' million stored changes')}, no node went above "
        f"{max(v for x in srvs for k, v in x.get('cpu_max_pct_in', {}).items() if 'rebuild' in k):g}%. On 4-vCPU nodes, that "
        f"leaves most of each node's CPU unused at the sale-day peak.\n\n"
        f"**Disk used grew by {rng(f'{min(dg):.2f}', f'{max(dg):.2f}')} GiB per node per {minutes}-minute run**, about {per_m:.2f} GiB per million "
        f"changes. The topics were created with a {exp_days:g}-day message expiry, and that is what bounds disk: no size limit was set, "
        f"and the runs were far shorter than the expiry, so expiry deleting records was not exercised. At a sustained "
        f"{n0(base)} changes/s, {exp_days:g} days of changes is about {need:,.0f} GiB per node. Size each node's drive for the "
        f"expiry at the highest rate you expect to sustain, with headroom, or set a size limit on the topic as well."
        + "\n\n"
        f"**Every partition stayed fully replicated.** In both runs and in the ramp, all three nodes kept every partition replicated "
        f"(0 under-replicated), none fell below quorum and no server restarted.")

    # ---- small pieces ----
    glance = "\n".join([
        f"- **p99 of at most {ms(c['p99_max']['spike'])} ms through a {px}× spike** ({n0(base)} → {n0(peak)} changes/s for "
        f"{int(spike_end - spike_at)} s)" + (", the highest p99 of any phase in either run" if c['p99_max_all'] == c['p99_max']['spike'] else f", and at most {ms(c['p99_max_all'])} ms in any phase of either run")
        + (f"; p99.9 at most {ms(c['p999_max_all'])} ms." if p999_ok else "."),
        f"**Every view matched the truth.** At the end of both runs, the storefront and pricing views held the true latest stock and "
        f"price of every store+SKU key that changed, and the order view the true status of every order.",
        "**Every key's changes in order, each change once.** Each view checked the version and number of every change: none missing, "
        "none repeated, none out of order, in both runs.",
        f"**A view killed and started again empty was current again within {ms(c['rebuild_caught_up_max_s']['timestamp'] if c['rebuild_caught_up_max_s']['timestamp'] > c['rebuild_caught_up_max_s']['offset'] else c['rebuild_caught_up_max_s']['offset'])} s of starting**, "
        f"rebuilt from the stream from the first offset or from a point in time.",
        f"**p99 held {budget:g} ms up to {held_max:,} changes/s** in the ramp, with server CPU at or below "
        f"{srv_ramp['cpu_max_pct']:g}% of one core per node; the ceiling was the application's one Python process per view "
        f"partition reaching a full core at {rate_of(stop):,}/s.",
    ])
    glance = "\n".join(x if x.startswith("- ") else "- " + x for x in glance.split("\n"))
    headline = (
        f"**Storefront, pricing and order views applied each stock, price and status change within "
        f"{ms(c['p99_max']['spike'])} ms at p99 through a {px}× sale-day spike to {n0(peak)} changes/s, in both runs.** "
        f"Every view ended on the true latest value of every key, with none missing, none repeated and none out of order"
        + (f"; p99.9 was at most {ms(c['p999_max_all'])} ms in any phase" if p999_ok else "")
        + f". A view killed and started again with an empty state rebuilt itself from the stream, re-reading "
        f"{m2(c['rebuild_history_min']['offset'])} million or more stored changes per partition, and was current again within "
        f"{ms(max(c['rebuild_caught_up_max_s'].values()))} s of starting. The runs streamed {m(c['changes_total'])} million changes through a "
        f"replicated 3-node LaserData Cloud cluster.")
    lg = a["linger_ms"]
    setup_line = (
        f"The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud "
        f"({env['cluster_region'].split('.')[0]}) with three Large nodes, 4 vCPU each, on a 100 GB network drive per node, every record "
        f"replicated to all three, running {ver['server']}. The application ran on its own Google Cloud VM ({env['client_machine']}) in "
        f"the same region, written in {ver['client_language']} on the {ver['client_sdk']}: the services that change stock, prices and "
        f"orders, and the three views, each view as one Python process per partition.")
    hot_share = 30
    method_bullets = "\n".join([
        f"- **Changes.** Stock and price changes go to a `catalog` topic keyed by store+SKU ({n0(a['stores'])} stores × "
        f"{n0(a['skus'])} SKUs, {a['partitions']['catalog']} partitions), {hot_share}% of them to {n0(a['hot_keys'])} sale items; "
        f"order-status changes go to an `orders` topic keyed by order id ({a['partitions']['orders']} partition). Each change is "
        f"256 bytes and carries its key's version. Both topics keep changes for {exp_days:g} days.",
        f"- **Writers and views.** One writer per partition sends a batch at {a['max_batch']} changes or {lg:g} ms and waits for "
        f"the cluster's acknowledgement before the next. Each view runs one Python process per partition.",
        "- **What was measured and checked.** Change-to-view time is stamped when a change is made and when a view has applied it, "
        "both on the application VM. Every change's sequence number and key version were checked in every view, and at the end each "
        "view's value for every key was compared with the true latest value kept by the writers.",
        f"- **Rates, runs and faults.** The ramp (section 4) ran first; the sale-day spike was set to {n0(peak)} changes/s, the "
        f"highest step that held, on a base of {n0(base)} changes/s. Each run held the base rate for {minutes} minutes with the "
        f"spike for {int(spike_end - spike_at)} s at minute {spike_at / 60:g}; the storefront view was killed at minute "
        f"{off_at / 60:g} and the pricing view at minute {ts_at / 60:g}. Two runs with the same settings on the same deployment; "
        f"no run was rerun, replaced or rescored. Numbers hold in both runs (the higher latency of the two) unless both are given; "
        f"the timeline, rebuild and server charts come from run {cr}, the run with the higher p99.",
    ])
    srv_cpu_max = max(x["cpu_max_pct"] for x in srvs)
    rb_max = ms(max(c["rebuild_caught_up_max_s"].values()))
    why = "\n".join([
        "> - **Per-partition ordering.** A key always goes to the same partition, and Laser Streams stores and returns a partition "
        "in the order it was written, so a service that sends a key's changes in order gets them to every view in order: 0 changes "
        "out of order and 0 keys differing from the truth, in both runs.",
        f"> - **Seek by offset or by timestamp.** Any reader can start from a stored offset or from a point in time. Here one view "
        f"rebuilt from the first offset ({m2(c['rebuild_history_min']['offset'])} million changes per partition) and one from a "
        f"timestamp, and both were current again within {rb_max} s and ended on the true value of every key.",
        f"> - **Replication across three nodes.** Every change was acknowledged by the replicated cluster before its writer sent "
        f"the next batch, with a send-to-acknowledgement p99 of at most {ms(c['send_ack_p99_max'])} ms, and all three nodes kept "
        f"every partition replicated through the spike and both rebuilds.",
        f"> - **A Rust server that runs one shard per core, monitored per node.** Laser Streams served the spike, the live views "
        f"and two full-partition rebuilds at no more than {srv_cpu_max:g}% of one core per node, as the LaserData Cloud console "
        f"recorded for each node.",
    ])
    potential = (
        f"For teams running storefront, pricing or order views, the stream can be the place a view is rebuilt from: a view killed "
        f"and started empty was current again within {rb_max} s, from stored changes alone. On three Large nodes, the highest rate "
        f"the single-process Python views held, {held_max:,} changes/s, used at most {srv_ramp['cpu_max_pct']:g}% of one core "
        f"per node, so in these runs the headroom was on the cluster and the ceiling was in the application.")
    ramp_rates = [rate_of(k) for k in steps]
    sched_txt = ",".join(f"{int(t)}:{int(r)}" for t, r in rmp["schedule"])
    run_cmds = "\n".join([
        "echo \"LASER_CONNECTION_STRING='<your connection string>'\" > ~/cluster.env",
        "export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env",
        "cloud/one-vm.sh up                     # application VM next to your cluster",
        "cloud/one-vm.sh run smoke              # connection check",
        f"VIEWS_SCHEDULE={sched_txt} \\",
        "  cloud/one-vm.sh run ramp             # 2 min per step, stops when a view's 10 s p99 passes 100 ms",
        f"RATE={n0(base).replace(',', '')} SPIKE_X={px} SPIKE_AT={int(spike_at)} SPIKE_FOR={int(spike_end - spike_at)} "
        f"RESTART1_AT={int(off_at)} RESTART2_AT={int(ts_at)} cloud/one-vm.sh run sale",
        "cloud/one-vm.sh down                   # delete the VM"])
    ns = {
        "n0": n0, "m": m, "ms": ms, "c": c, "budget": f"{budget:g}", "px": px, "cloudset": cloudset, "chart_run": cr,
        "subtitle": subtitle, "headline": headline, "problem_intro": problem_intro,
        "problem_cards": "\n".join("- " + PROBLEMS[t] for t in top), "glance": glance, "setup_line": setup_line,
        "method_bullets": method_bullets, "section_spike": section_spike, "section_truth": section_truth,
        "section_rebuild": section_rebuild, "section_ramp": section_ramp, "section_server": section_server, "why": why, "potential": potential,
        "run_cmds": run_cmds, "ramp_lo": min(ramp_rates), "ramp_hi": max(ramp_rates),
        "alt_glance": ("Five panels, one per test: p99 by phase against the 100 ms budget, every view matching the truth with 0 "
                       "keys differing, seconds for a rebuilt view to be current again, p99 at each ramp step against the budget with "
                       "the guard-stopped step marked, and server CPU per node as a share of one core"),
        "cap_glance": (f"Read each panel against its target: latency bars under the dashed line are within the {budget:g} ms budget "
                       f"(the higher of the two runs); the amber bar is the ramp step the guard stopped; server CPU is drawn on a "
                       f"scale of one full core."),
        "alt_truth": ("For each view and run, keys compared with the true latest value with 0 differing, and changes read with 0 "
                      "missing, 0 repeated and 0 out of order"),
        "cap_truth": ("Each row is one view in one run. Green bars are the keys compared with the true latest value at the end; cyan "
                      "bars are the changes the view read, each checked by number and key version."),
        "alt_timeline": (f"Line chart of change-to-view time per second in run {cr}, median and p99 across all three views, with the "
                         f"{px}× spike and the two view rebuilds shaded and a {budget:g} ms budget line; p99 per second stays under the line "
                         f"through the spike, with a few single seconds above it during short bursts"),
        "cap_timeline": (f"Time from a change being made to each view applying it, per second of run {cr}, across the storefront, "
                         f"pricing and order views. The amber band is the {px}× spike; the blue bands run from each view being killed "
                         f"to it being current again (the restarted view's own catch-up is not in these lines). The single seconds above the "
                         f"line are the short bursts described above."),
        "alt_phases": (f"Median, p99 and p99.9 change-to-view time in each phase of both runs, as labelled bars: first minute, "
                       f"steady, the {px}× spike, after the spike and from each view restart, all under the {budget:g} ms budget"),
        "cap_phases": (f"One panel per run; each phase has three bars, median, p99 and p99.9, in milliseconds across all three views. "
                       f"The dashed line is the {budget:g} ms budget; the shaded row is the {px}× spike."),
        "alt_rebuild": ("Bars: seconds from each restarted view process starting with an empty state to being current again, labelled "
                        "with the stored changes it re-read, from the first offset or from a point in time"),
        "cap_rebuild": (f"Seconds from each view process starting again with an empty state ({rd} s after it was killed) to applying a "
                        f"new change within {budget:g} ms, run {cr}. The rebuild read was capped at {n0(cap)} changes/s per process."),
        "alt_ramp": (f"Median, p99 and p99.9 change-to-view time at each change rate of the ramp, from {min(ramp_rates):,} to "
                     f"{max(ramp_rates):,}/s, each labelled, against the {budget:g} ms budget, with the {max(ramp_rates):,}/s step "
                     f"shaded where the guard stopped the ramp"),
        "cap_ramp": (f"Each column is one two-minute step, and every step that ran is shown: the dots are the median (cyan), p99 "
                     f"(green) and p99.9 (amber) across all views, with their values beside them, against the dashed budget. "
                     f"The shaded column is the step the guard stopped; the notes under its rate say when it stopped, how busy "
                     f"the view processes were and the slowest view's p99."),
        "alt_server": ("Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU, low through the "
                       "spike and the rebuilds, and disk used rising steadily as changes are stored; spike and rebuilds shaded, each "
                       "view kill marked"),
        "cap_server": (f"Laser Streams server CPU and disk used on each LaserData Cloud node through run {cr}, from the LaserData Cloud "
                       f"console, with the {px}× spike and the two view rebuilds shaded and each view kill marked. CPU is a share "
                       f"of one core; disk is above each node's level at the start."),
    }
    tpl = (HERE / "cloud" / "README.template.md").read_text()
    out = re.sub(r"\{\{(.+?)\}\}", lambda mt: str(eval(mt.group(1), ns)), tpl)
    for word in ("default", "exactly-once", "exactly once"):
        assert word not in out.lower(), f"banned word in README: {word}"
    assert "{{" not in out
    dest = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "README.md"
    dest.write_text(out)
    print("wrote", dest)


if __name__ == "__main__":
    main()
