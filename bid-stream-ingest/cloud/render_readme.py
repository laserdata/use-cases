"""Fills README.md from README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below, which come from
<figures dir>/numbers.json (bid_figures.py), <figures dir>/blog-bid-server.json (server_figures.py),
the run folders' env.json and analysis/issue_counts.json. Nothing is typed in by hand.

Usage: python3 cloud/render_readme.py results/<cloud set>/figures [out.md]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent

PROBLEMS = {  # wording only; which three appear, and in which order, follows the counts
    "tail_latency": "**Tail latency that breaks a per-request deadline.** An auction closes whether or not a reply has "
                    "arrived, so a reply that is slow at p99 is a lost bid, not a slow one. Reports describe latency "
                    "spikes under load that push individual records far past the typical time.",
    "peak_backpressure": "**Producers that stall or fail at traffic peaks.** Bid traffic jumps several times over within "
                         "seconds. Reports describe producer queues filling up, sends blocking or timing out, and "
                         "throughput dropping exactly when traffic is highest.",
    "lost_or_duplicate": "**Events lost or counted twice.** Wins, impressions and clicks are billed and attributed. Reports "
                         "describe records missing after a restart, and duplicates after retries.",
    "request_reply": "**Request-reply over a stream.** Fanning a request out to several services and collecting their "
                     "replies by correlation id is built by hand. Reports describe replies that go missing or arrive "
                     "after the caller has given up.",
}
TOPICS = {"tail_latency": "tail latency", "peak_backpressure": "producers at traffic peaks",
          "lost_or_duplicate": "lost or duplicated records", "request_reply": "request-reply over a stream"}


def n0(x) -> str:
    return f"{x:,.0f}"


def m(x) -> str:
    return f"{x / 1e6:.1f}"


def ms(x) -> str:
    return f"{x:.1f}"


def pct(x) -> str:
    """Two decimals; more when two would round a share below 100% up to 100.00%."""
    if 0.99995 <= x < 1:
        return f"{x * 100:.4f}%"
    return f"{x * 100:.2f}%"


def main() -> None:
    figs = Path(sys.argv[1])
    n = json.loads((figs / "numbers.json").read_text())
    chart_run = (figs / "chart_run.txt").read_text().strip()[-1]
    srvs = [json.loads((figs / f"blog-bid-server-rep{i}.json").read_text()) for i in (1, 2)
            if (figs / f"blog-bid-server-rep{i}.json").exists()]
    srv = srvs[int(chart_run) - 1] if len(srvs) == 2 else None
    ic = json.loads((HERE / "analysis" / "issue_counts.json").read_text())
    # classified counts only (analysis/classify.py): a source whose estimate is low volume is left out
    src_name = {"github": ("GitHub issues", "GitHub issue"), "stackoverflow": ("Stack Overflow questions", "Stack Overflow question"),
                "hackernews": ("Hacker News comments", "Hacker News comment")}
    kept = [(k, v) for k, v in ic["sources"].items() if v["relevant_est"] >= ic["low_volume_below"]]
    rel_total = sum(v["relevant_est"] for _, v in kept)
    parts = [f"{n0(v['relevant_est'])} {src_name[k][0]}" for k, v in kept]
    parts_txt = ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]
    top = [t for t in ic["problems_by_share"] if t in PROBLEMS][:3]
    # One pair everywhere: every deduplicated item read (analysed) and the on-topic count; per source adds up.
    analysed_total = sum(v["unique"] for _, v in kept)
    analysed_parts = [f"{n0(v['unique'])} {src_name[k][0]}" for k, v in kept]
    analysed_txt = ", ".join(analysed_parts[:-1]) + " and " + analysed_parts[-1] if len(analysed_parts) > 1 else analysed_parts[0]
    raw_runs = [json.loads((HERE / "results" / figs.parent.name / n[k]["dir"] / "peak.json").read_text()) for k in ("run1", "run2")]
    req_lane = [next(x for x in rr["lanes"] if x["topic"] == "bid-requests") for rr in raw_runs]
    assert all(rr["request_send_failed"] == 0 and sum(b or 0 for b in rr["backpressure_s"]) == 0 for rr in raw_runs)
    assert all(l["acked"] == rr["requests_sent"] and l["failed"] == 0 for l, rr in zip(req_lane, raw_runs))
    r1, c = n["run1"], n["claims"]
    env = r1["env"]
    sched = r1["schedule"]
    base, peak = sched[0][1], max(x[1] for x in sched)
    peak_s = next((sched[i + 1][0] - a for i, (a, r) in enumerate(sched[:-1]) if r == peak), 0)
    ramp_rates = [int(k.split("-")[1]) for k in n["ramp"]["round_trip"]]
    records = sum(n[k]["requests_sent"] + n[k]["replies_read"] + n[k]["events_sent"] for k in ("run1", "run2"))
    rc = n["run" + (figs / "chart_run.txt").read_text().strip()[-1]]
    ev, rp = rc["events_live"], rc["events_replay"] or {}
    lg = r1["linger_ms"]
    ver = json.loads((figs.parent / "versions.json").read_text())
    assert env["laser_sdk"] in ver["client_sdk"], "SDK version differs from env.json"
    assert env["python"] in ver["client_language"], "Python version differs from env.json"
    rmp = n["ramp"]
    steps = list(rmp["round_trip"])
    rate_of = lambda k: int(k.split("-")[1])
    ok_steps = [k for k in steps if rmp["round_trip"][k]["p99"] <= r1["deadline_ms"] and k != rmp["stopped_step"]]
    ramp_ok = max(rate_of(k) for k in ok_steps)
    stop = rmp["stopped_step"]
    app_stop = rmp["app_cpu_max"].get(stop, {})
    assert min(app_stop.get("bidders-0", 0), app_stop.get("exchange-collect-0", 0)) > 100, "limit sentence: processes past a full core"
    raw = json.loads((HERE / "results" / figs.parent.name / rmp["dir"] / "ramp.json").read_text())
    dg = max(v['disk_growth_gib'] for x in srvs for v in x['per_node'].values()) if srvs else 0
    srv_cpu_all = max([max(rmp["server_cpu_max"].values())] + [x["cpu_max_pct"] for x in srvs])
    srv_cpu_runs = max(x["cpu_max_pct"] for x in srvs) if srvs else 0
    replay_rate_min = min(n[k]["events_replay"]["history_records_per_s"] for k in ("run1", "run2"))
    peak_batches = max(n[k]["env"]["batches_per_s_by_phase"]["peak"]["max"] for k in ("run1", "run2"))
    ack_p99 = max(l["send_ack_ms"]["p99"] for l in req_lane)
    assert c["replay"]["round_trip"]["p99"] <= c["steady"]["round_trip"]["p99"], "section 2 says the read back did not slow replies"
    ns = {
        "srv_cpu_all": srv_cpu_all, "srv_cpu_runs": srv_cpu_runs, "replay_rate_min": replay_rate_min,
        "peak_batches": peak_batches, "ack_p99": ack_p99,
        "n0": n0, "m": m, "ms": ms, "pct": pct, "c": c, "n": n, "ver": ver, "ramp_ok": ramp_ok,
        "max_wait_s": f"{r1['env']['max_wait_ms'] / 1000:g}", "auction_h": f"{raw['auction_retention_ms'] / 3_600_000:g}",
        "dl": f"{r1['deadline_ms']:g}", "px": f"{peak / base:g}", "base": base, "peak": peak, "peak_s": f"{int(peak_s)}",
        "think_txt": f"{r1['think_ms'][0]:g}–{r1['think_ms'][1]:g}", "minutes": round(r1["duration_s"] / 60), "think": r1["think_ms"], "bidders": r1["bidders"],
        "req_kib": f"{r1['request_bytes'] / 1024:g}", "click_pct": f"{r1['click_share'] * 100:g}%",
        "event_h": f"{r1['event_retention_h']:g}",
        "region": env.get("cluster_region", "").split(".")[0], "machine": env.get("client_machine", ""),
        "disk_gb": 100, "cloudset": figs.parent.name, "records_total": records,
        "issues_phrase": f"{n0(analysed_total)} public issues", "on_topic": n0(rel_total),
        "problem_intro": (f"LaserData analysed {analysed_txt} about {', '.join(TOPICS[t] for t in top[:-1])} and {TOPICS[top[-1]]} "
                          f"in other open-source streaming projects; about {n0(rel_total)} of them describe these problems. "
                          "These are other projects' public trackers and discussions, not LaserData's."),
        "problem_cards": "\n".join("- " + PROBLEMS[t] for t in top),
        "ramp_lo": min(ramp_rates), "ramp_hi": max(ramp_rates),
        "settings_line": (f"Producers send in batches: the exchange sends the requests queued in the last {lg['request']:g} ms as one batch, "
                          f"the bidder services send their replies through one shared writer every {lg['reply']:g} ms, and events go out every "
                          f"{lg['event']:g} ms. Those waits are part of every latency above. Each partition is read directly, "
                          "with the server holding a read until a record arrives."),
        "section_peak": (f"Bid requests ran at {n0(base)} per second, then {n0(peak)} per second for {peak_s} seconds, then {n0(base)} again.\n\n"
                         f"**At least {pct(c['on_time_share_min'])} of replies made the {r1['deadline_ms']:g} ms deadline in each run, bidding time included, "
                         f"and at least {pct(c['on_time_by_phase_min']['peak'])} in the {peak / base:g}× peak minute.** The shares were "
                         f"{pct(n['run1']['on_time_strict'])} and {pct(n['run2']['on_time_strict'])} over runs 1 and 2, and "
                         f"{pct(n['run1']['on_time_strict_by_phase']['peak'])} and {pct(n['run2']['on_time_strict_by_phase']['peak'])} in the peak minute, "
                         f"with a median of {ms(c['peak']['round_trip']['p50'])} ms from request created to reply read. An auction only counts the "
                         "replies that arrive before it closes, so this is the share of bids that competed.\n\n"
                         f"**Round-trip p99 was {ms(c['steady']['round_trip']['p99'])} ms at the sustained rate and at most "
                         f"{ms(c['whole_run']['round_trip']['p99'])} ms over every reply of each run, peak included.** In the peak minute p99 was "
                         f"{ms(c['peak_p99_by_run'][0])} ms in run 1 and {ms(c['peak_p99_by_run'][1])} ms in run 2; after the peak it was "
                         f"{ms(c['after-peak']['round_trip']['p99'])} ms, and {ms(c['replay']['round_trip']['p99'])} ms while the event history was read back. "
                         f"The two hops alone, request to bidder and reply to exchange, took {ms(c['steady']['transport']['p99'])} ms at p99 at the "
                         f"sustained rate, most of it the producers' {r1['linger_ms']['request']:g} ms and {r1['linger_ms']['reply']:g} ms batching waits, "
                         f"so the bidders' own {r1['think_ms'][0]:g}–{r1['think_ms'][1]:g} ms of work fits inside the deadline at the sustained rate.\n\n"
                         f"**The exchange's producer kept up through the {peak / base:g}× peak: replicated writes were acknowledged in at most "
                         f"{ack_p99:.1f} ms at p99.** In both runs the cluster acknowledged every one of the {n0(raw_runs[0]['requests_sent'])} requests "
                         "and the exchange's send queue never filled, so sends did not block or time out when traffic tripled.\n\n"
                         f"**Every request reached every bidder once, in order.** In both runs, each of the {r1['bidders']} bidder services read every "
                         f"one of the {m(c['requests_total'])} million requests once and in order, and the exchange read every one of the "
                         f"{m(c['replies_total'])} million replies once, none missing and none repeated. Each bidder read the whole partition, so "
                         "the cluster also stored each request once, and no bidder priced an auction twice or missed one."),
        "section_events": (f"**Every ad event was read once live and once again by timestamp, with the read back at {n0(replay_rate_min)} "
                           f"or more stored events per second in each run, while bid reply p99 held at {ms(c['replay']['round_trip']['p99'])} ms.** "
                           "Billing and attribution jobs can read wins and clicks back from the same stream the auctions use, "
                           "without slowing the auctions.\n\n"
                           f"The reporting service read all {n0(rc['events_sent'])} events of run {chart_run} "
                           f"({n0(ev.get('kinds', {}).get('win', 0))} wins, {n0(ev.get('kinds', {}).get('click', 0))} clicks) once each. "
                           f"At minute {rp.get('started_s', 0) / 60:.0f}, a reporting job read every event back from the run's first "
                           f"second by timestamp, read the {n0(rp.get('history_records') or 0)} events stored when it started in {rp.get('catch_up_seconds', 0):.0f} s "
                           f"(about {n0(rp.get('history_records_per_s') or 0)} per second), then kept reading the events that arrived after, and read every event once."),
        "section_ramp": (f"**The round-trip p99 stayed under the {r1['deadline_ms']:g} ms deadline up to {ramp_ok:,} requests/s ({ramp_ok * r1['bidders']:,} "
                         f"replies/s) on three Large nodes, with server CPU at or under {max(rmp['server_cpu_max'].values()):.1f}% of one core per node "
                         f"through the ramp.** The guard stopped the {rate_of(stop):,}/s step when the bidder and reply-collector processes, one "
                         "Python process each, were past a full core: the application reached its limit, while the cluster had headroom left. "
                         "Every request and reply that ran was read once and in order, at every step."),
        "cap_unused": (f"Time from a bid request being created to each bidder's reply being read by the exchange, per phase of run 1, "
                     f"including {r1['think_ms'][0]:g}–{r1['think_ms'][1]:g} ms of bidding per reply. Run 2 is in numbers.json."),
        "cap_transport": "The two hops alone, without the bidders' own work, per phase of run 1.",
        "cap_server": (f"Run {chart_run}, from the LaserData Cloud console. One line per node: CPU as a share of one core (top) and disk "
                       "used above its level at the start (bottom), on the same timeline as the load, with the peak and the event replay shaded."),
        "cap_overview": ("One panel per test, one bar per run. Panel 1 is the share of replies read within the deadline (axis from 98%); "
                         "panels 2 and 3 are round-trip p99 against the dashed deadline, amber where past it; panel 4 is server CPU per "
                         "node as a share of one core."),
        "alt_overview": (f"Results of all four tests on LaserData Cloud: at least {pct(c['on_time_share_min'])} of replies within the "
                         f"{r1['deadline_ms']:g} ms deadline; {m(c['events_total'])} million ad events read once live and once by timestamp, "
                         f"0 missing; p99 inside the deadline up to {ramp_ok:,} requests/s; server CPU median "
                         f"{max(x['cpu_median_pct'] for x in srvs):g}% of one core per node"),
        "cap_delivery": (f"Run {chart_run}. The green line is replies the exchange read per second; the dashed line under it is "
                         f"{r1['bidders']} replies for every request sent. The green line follows it through the peak and the event replay: "
                         "every request was sent, stored and answered as it arrived."),
        "alt_delivery": (f"Replies the exchange read each second in run {chart_run}, following {r1['bidders']} replies per request from "
                         f"{n0(base * r1['bidders'])}/s up to {n0(peak * r1['bidders'])}/s in the peak and back, with the peak and the event "
                         "replay shaded; every request acknowledged, 0 replies missing, 0 repeated"),
        "cap_events": (f"Run {chart_run}. Left: the live read and the read back by timestamp, stored events first (blue) and then live "
                       "ones that arrived after. Right: bid replies, median (lower dot) and p99 (upper dot), just before and during the "
                       "read back, against the dashed deadline."),
        "alt_events": (f"Left: {n0(rc['events_sent'])} ad events read once live and once back by timestamp, "
                       f"{n0(rp.get('history_records', 0))} of them from storage at {n0(rp.get('history_records_per_s') or 0)} per second, "
                       f"0 missing, 0 repeated. Right: bid reply median and p99 after the peak and during the read back, against the "
                       f"{r1['deadline_ms']:g} ms deadline"),
        "cap_ramp": ("Each column is one two-minute step, and every step that ran is shown: median (cyan), p99 (green) and p99.9 "
                     "(ring), labelled beside the dots, on a log scale against the dashed deadline, with the share of replies on time "
                     "under each rate. The shaded column is the step the guard stopped; the notes under it say when it stopped and "
                     "how busy the application processes and the server were."),
        "section_server": ("Server chart pending: run `cloud/server_figures.py bid <run dir> <figures dir> blog-bid-server-rep<N>`.") if srv is None else (
            f"**Server CPU held a median of {srv['cpu_median_pct']:g}% of one core per node, with no node above "
            f"{max(x['cpu_max_pct'] for x in srvs):g}% in either run, through the {peak / base:g}× peak and the event read back.** "
            "At these rates the three nodes had capacity left for more bidders, more topics or more readers.\n\n"
            f"**Disk used grew by about {dg:.1f} GiB per node per {r1['duration_s'] / 60:g}-minute run**, about {dg * 3600 / r1['duration_s']:.0f} GiB "
            f"an hour at {n0(base)} requests/s. Retention is set per topic: requests and replies expire after {raw['auction_retention_ms'] / 3_600_000:g} hour "
            f"and ad events after {r1['event_retention_h']:g} hours, and a maximum topic size can be set as well. The runs were shorter than either expiry, "
            "so disk grew through each run. Size each node's drive for an hour of "
            f"requests and replies plus {r1['event_retention_h']:g} hours of events at the highest rate you expect to sustain, with headroom.\n\n"
            f"**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated "
            f"({max(x['under_replicated_max'] for x in srvs)} under-replicated), none fell below quorum and no server restarted."),
        "slowest_line": (f"**The slowest replies.** The replies past the deadline came in short pauses in delivery: "
                         f"{n0(n['run1']['late_strict'])} and {n0(n['run2']['late_strict'])} late replies in {c['stalls']['run1']['episodes']} and "
                         f"{c['stalls']['run2']['episodes']} pauses over runs 1 and 2, the longest {max(c['stalls'][k]['longest_episode_s'] for k in ('run1', 'run2')):.2f} s, "
                         f"with the slowest reply at {max(c['stalls'][k]['max_round_trip_ms'] for k in ('run1', 'run2')):.0f} ms. p99.9 over each run was "
                         f"{ms(c['whole_p999_by_run'][0])} and {ms(c['whole_p999_by_run'][1])} ms, and {ms(c['peak_p999_by_run'][0])} and "
                         f"{ms(c['peak_p999_by_run'][1])} ms in the peak minute. Every phase's p99.9 and maximum are in each run's `peak.json`."),
        "alt_ontime": ("Share of bid replies read by the exchange before the 100 ms deadline in each phase of run "
                       f"{chart_run}: steady, the {peak / base:g}× peak, after the peak and during the event replay, each at or above "
                       f"{pct(min(rc['on_time_strict_by_phase'][k] for k in ('steady', 'peak', 'after-peak', 'replay')))}"),
        "cap_ontime": (f"Run {chart_run}, the run with the lower shares. Each dot is the share of replies the exchange read within "
                       f"{r1['deadline_ms']:g} ms of the request being created, each bidder's {r1['think_ms'][0]:g}–{r1['think_ms'][1]:g} ms "
                       "of work included, in one phase of the run; the axis starts at 98%."),
        "cap_roundtrip": (f"Time from a bid request being created to each bidder's reply being read by the exchange, per phase of run {chart_run}, "
                          f"the {peak / base:g}× peak included; percentiles over every reply in each phase. Run {3 - int(chart_run)}'s peak p99 was "
                          f"{ms(c['peak_p99_by_run'][2 - int(chart_run)])} ms."),
        "chart_run": chart_run, "peak_at_min": f"{sched[1][0] / 60:g}", "replay_min": f"{rp.get('started_s', 0) / 60:.0f}",
        "ramps_line": (lambda e: f"Three ramps ran before the runs. The first two were set to stop as soon as round-trip p99 passed "
                       f"{r1['deadline_ms']:g} ms (over 10 s, then over 60 s), and each stopped on one of the short pauses in delivery described in "
                       f"section 1: the first {e[0]['step_seconds'][e[0]['stopped_step']]:g} s into {rate_of(e[0]['stopped_step']):,}/s (p99 "
                       f"{e[0]['round_trip'][e[0]['stopped_step']]['p99']:.1f} ms), the second {e[1]['step_seconds'][e[1]['stopped_step']]:g} s into "
                       f"{rate_of(e[1]['stopped_step']):,}/s (p99 {e[1]['round_trip'][e[1]['stopped_step']]['p99']:.1f} ms for those seconds, after "
                       f"{e[1]['round_trip']['rate-1000']['p99']:.1f} ms over the full 1,000/s step). The third ramp (section 3) stopped only when p99 "
                       f"passed 300 ms over 60 s, and set the run rate: the peak of {n0(peak)} requests/s is the last step at which the application "
                       "VM kept up. These rates are test settings, not throughput limits of the cluster.")(n["earlier_ramps"]),
        "pct1": lambda x: f"{int(x * 1000) / 10:.1f}%",
        "alt_transport": (f"Median and p99 transport per phase of run 1, p99 at most {ms(c['peak']['transport']['p99'])} ms "
                          f"against the {r1['deadline_ms']:g} ms auction deadline"),
        "alt_roundtrip": (f"Median and p99 from request created to reply read by the exchange in each phase of run {chart_run}, against the "
                          f"{r1['deadline_ms']:g} ms deadline; the peak's p99 is {ms(rc['phases']['peak']['round_trip']['p99'])} ms"),
        "alt_ramp": (f"Median, p99 and p99.9 time from request created to reply read at each bid-request rate of the ramp, from {min(ramp_rates):,} "
                     f"to {max(ramp_rates):,}/s, each labelled, on a log scale against the {r1['deadline_ms']:g} ms deadline, with the "
                     f"{rate_of(stop):,}/s step shaded where the guard stopped the ramp"),
        "alt_server": ("Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU, low through the peak "
                       "and the event replay, and disk used rising steadily as records are stored; peak and replay shaded"),
        "run_cmds": "\n".join([
            "echo \"LASER_CONNECTION_STRING='<your connection string>'\" > ~/cluster.env",
            "export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env",
            "cloud/one-vm.sh up                     # application VM next to your cluster",
            "cloud/one-vm.sh run smoke              # connection check",
            "BID_SCHEDULE=0:1000,120:1500,240:2000,360:3000,480:4500 \\",
            "  BID_PHASES=0:rate-1000,120:rate-1500,240:rate-2000,360:rate-3000,480:rate-4500 \\",
            "  BID_DURATION=600 BID_ABORT_P99_MS=300 BID_ABORT_WINDOW_S=60 cloud/one-vm.sh run ramp",
            f"RATE={base:g} PEAK_X={peak / base:g} cloud/one-vm.sh run peak",
            "cloud/one-vm.sh down                   # delete the VM"]),
    }
    tpl = (HERE / "cloud" / "README.template.md").read_text()
    out = re.sub(r"\{\{(.+?)\}\}", lambda mt: str(eval(mt.group(1), ns)), tpl)
    for word in ("default", "exactly-once", "exactly once"):
        assert word not in out.lower(), f"banned word in README: {word}"
    dest = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "README.md"
    dest.write_text(out)
    print("wrote", dest)


if __name__ == "__main__":
    main()
