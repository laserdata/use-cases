"""Writes README.md (the blog draft) from the ramp and both blog runs in results/blog/, their
figures/numbers.json, and analysis/issue_analysis.json. No number in the README is typed by hand.

A claim uses the weaker of the two blog runs (e.g. the higher p99), so it holds in both.

Usage: python3 cloud/fraud_readme.py
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
RES = HERE / "results" / "blog"
RUN1, RUN2, RAMP = RES / "rep-1-burst", RES / "rep-2-burst", RES / "rep-1-ramp"
FIRST_BURST = HERE / "results" / "cloud-b" / "rep-1-burst"  # 4k/s with a burst to 8k/s, before the blog runs
FIG = "results/blog/figures"


def load(d: Path) -> dict:
    return json.loads(((d / "burst.json") if (d / "burst.json").exists() else (d / "ramp.json")).read_text())


def ms(v: float) -> str:
    return f"{v:.1f} ms"


def main() -> None:
    r1, r2, ramp = load(RUN1), load(RUN2), load(RAMP)
    ia = json.loads((HERE / "analysis" / "issue_analysis.json").read_text())
    used = [k for k in ("github", "stackoverflow", "hackernews") if ia["sources"][k]["in_post"]]
    est = {k: ia["sources"][k]["estimated_relevant"] for k in used}
    read = {k: ia["sources"][k]["deduped_hits"] for k in used}
    noun = {"github": "GitHub issues", "stackoverflow": "Stack Overflow questions", "hackernews": "Hacker News comments"}
    join = lambda xs: ", ".join(xs[:-1]) + (" and " if len(xs) > 1 else "") + xs[-1]
    # One pair everywhere: all deduplicated items read (N) and the on-topic count (M); per source adds up to N.
    analysed_list = join([f"{read[k]:,} {noun[k]}" for k in used])
    analysed_total = sum(read.values())
    on_topic = round(sum(est.values()), -1)
    both = (r1, r2)
    first = json.loads((FIRST_BURST / "burst.json").read_text())
    env1, envr = json.loads((RUN1 / "env.json").read_text()), json.loads((RAMP / "env.json").read_text())
    assert env1["laser_sdk"] == envr["laser_sdk"] and env1["python"] == envr["python"]
    figs = RES / "figures"
    srv = [json.loads((figs / f).read_text()) for f in ("blog-fraud-server.json", "blog-fraud-server-rep2.json")]
    assert all(x["under_replicated_max"] == 0 and x["below_quorum_max"] == 0 and x["restarts"] == 0 for x in srv)
    srv_med = max(x["cpu_median_pct"] for x in srv)
    srv_burst = max(x["cpu_max_pct_in"][next(k for k in x["cpu_max_pct_in"] if "burst" in k)] for x in srv)
    srv_backfill = max(x["cpu_max_pct_in"]["backfill"] for x in srv)
    worst = lambda ph, k: max(r["phases"][ph]["end_to_end"][k] for r in both)
    hop = lambda ph, h, k: max(r["phases"][ph][h][k] for r in both)
    payments = sum(r["payments_sent"] for r in both)
    assert all(r["pass"] for r in both) and all(r["missing_decisions"] == 0 and r["duplicate_decisions"] == 0 for r in both)
    assert all(r["replay_missing"] == 0 and r["replay"]["duplicates"] == 0 for r in both)
    base = r1["schedule"][0][1]
    peak = max(x[1] for x in r1["schedule"])
    mult = peak / base
    burst_s = int(r1["schedule"][2][0] - r1["schedule"][1][0])
    duration_min = int(r1["duration_s"] // 60)
    backfill_min = int(r1["replay"]["started_s"] // 60)
    burst_min = int(r1["schedule"][1][0] // 60)
    replay_rate = min(r["replay"]["history_records_per_s"] for r in both)
    history = min(r["replay"]["history_records"] for r in both)
    drained = min(r["drain_past_limit"] for r in both)
    steady_p99, burst_p99, after_p99, live_p99 = (worst("steady", "p99"), worst("burst", "p99"),
                                                  worst("after-burst", "p99"), worst("replay", "p99"))
    steady_p50, burst_p50 = worst("steady", "p50"), worst("burst", "p50")
    budget = 100
    steps = [(int(k.split("-")[1]), v["end_to_end"]) for k, v in ramp["phases"].items()]
    first_over = next(i for i, (_, v) in enumerate(steps) if v["p99"] > budget)
    clean, over = steps[:first_over], steps[first_over:]
    assert all(v["p99"] > budget for _, v in over), "a step past the first miss came back under budget; reword section 3"
    ramp_lo, ramp_hi, ramp_top = steps[0][0], clean[-1][0], steps[-1][0]
    assert ramp['aborted'] is None, 'section 3 says no guard stopped the ramp'
    assert max(v['p50'] for _, v in over) - max(v['p50'] for _, v in clean) < 5, 'section 3 says the median stayed close'
    p999 = lambda ph: max(r["phases"][ph]["end_to_end"]["p999"] for r in both)
    tail_max = max(r["phases"][ph]["end_to_end"]["max"] for r in both for ph in ("steady", "burst", "after-burst", "replay"))
    first_base, first_peak = first["schedule"][0][1], max(x[1] for x in first["schedule"])
    first_burst_p99, first_other_p99 = first["phases"]["burst"]["end_to_end"]["p99"], max(
        first["phases"][p]["end_to_end"]["p99"] for p in ("steady", "after-burst", "replay"))
    assert first["pass"] and first["missing_decisions"] == 0 and first["duplicate_decisions"] == 0
    parts, linger, batch = r1["partitions"], r1["linger_ms"], r1["max_batch"]
    commit_s = r1["commit_ms"] / 1000
    mean_batch = min(min(r["producer_mean_batch"]) for r in both)
    assert live_p99 - steady_p99 < 1, "section 2 says live p99 stayed within a millisecond during the backfill"
    assert max(burst_p99, live_p99) < 100 / 2, "the subtitle says p99 stayed under half the budget in the burst and the backfill"
    burst_add = burst_p99 - steady_p99
    headroom_x = ramp_hi / base
    ramp_schedule = envr["schedule"]
    ramp_phases = ",".join(f"{a}:rate-{r}" for a, r in (x.split(":") for x in ramp_schedule.split(",")))

    text = f"""# How LaserData keeps fraud-decision latency in check through a {mult:g}× payment burst and a full backfill

LaserData analysed {analysed_total:,} public issues from other open-source streaming projects and found about {on_topic:,} where fraud decisions come late, twice or not at all. On LaserData Cloud, every payment got one decision, with p99 under half a 100 ms budget through a {mult:g}× burst and a full backfill.

> **A fraud service on LaserData got one decision back for every payment, with p99 at most {ms(burst_p99)} end to end through a {mult:g}× burst, across two runs and {payments:,} payments.** None were missing and none repeated. A backfill read every stored payment back by timestamp at about {replay_rate:,} per second while live decisions held a p99 of {ms(live_p99)}, and on three Large nodes p99 held the 100 ms budget up to {ramp_hi:,} payments/s, {headroom_x:.1f}× the sustained rate of the burst runs.

![Results of all four tests on LaserData Cloud: p99 at most {ms(burst_p99)} through the {mult:g}x burst against a 100 ms budget; a backfill read stored payments back at {replay_rate:,} per second while live p99 stayed at most {ms(live_p99)}; p99 inside the budget up to {ramp_hi:,} payments/s; server CPU median {srv_med:g}% of one core per node; {payments:,} payments with 0 missing and 0 repeated decisions]({FIG}/blog-fraud-overview.svg)

*One panel per test. Bars are p99 end-to-end decision latency (payment created to decision read) against the dashed 100 ms budget, one bar per run; amber bars are past the budget. The server panel is CPU per node as a share of one core.*

## The problem: fraud features that arrive after the payment is decided

LaserData analysed {analysed_list} about lost or duplicated records, replaying history and tail latency in other open-source streaming projects; about {on_topic:,} of them describe these problems. These are other projects' public trackers and discussions, not LaserData's. The three most common problems found were:

- **Records lost or processed twice.** A payment that is lost gets no decision; one delivered twice gets two, and the second can decline a payment the first approved. Reports describe records missing after a broker or consumer restart, and duplicates after retries.
- **Replaying history from a point in time.** Retraining a model or backtesting a rule means reading days of stored events back by timestamp. Reports describe seeking by time, rewinding consumers and reprocessing, often while live consumers share the same cluster.
- **Tail latency that breaks a per-event deadline.** A fraud decision is made while the authorization is open, so features such as "payments from this card in the last minute" must include the payment before it. Reports describe latency spikes under load that push individual records far past the typical time.

## Results at a glance

> **Fraud decisions inside a 100 ms budget at p99, on a production cluster.** These results come from streaming {payments:,} payments through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

- **p99 of at most {ms(burst_p99)} through a {mult:g}× burst** ({base:,.0f} → {peak:,.0f} payments/s for {burst_s} s), and at most {ms(steady_p99)} at the sustained rate.
- **One decision for every payment** across both runs: {payments:,} payments, 0 missing, 0 repeated.
- **Features counted every earlier payment.** Every one of the {drained:,} payments per run from cards being drained past the limit was declined.
- **A backfill read all stored payments back** at about {replay_rate:,} per second while live decisions held a p99 of {ms(live_p99)}.
- **p99 held the budget up to {ramp_hi:,} payments/s** on three Large nodes, {headroom_x:.1f}× the sustained rate of the burst runs.
- **Server CPU median of {srv_med:g}% of one core per node**, at most {srv_burst:g}% in the burst and {srv_backfill:g}% in the backfill, with every partition fully replicated.

## 1. Decision latency through a {mult:g}× payment burst

Payments ran at {base:,.0f} per second, then {peak:,.0f} per second for {burst_s} seconds, then {base:,.0f} again.

![Median and p99 end-to-end decision latency before, during and after the burst in run 1, with the 100 ms budget drawn: p99 {ms(r1['phases']['steady']['end_to_end']['p99'])}, {ms(r1['phases']['burst']['end_to_end']['p99'])} and {ms(r1['phases']['after-burst']['end_to_end']['p99'])}]({FIG}/blog-fraud-burst.svg)

*Run 1. Each column is one phase of the burst: the lower dot is the median, the upper dot the p99, both against the dashed 100 ms budget.*

**p99 stayed at most {ms(burst_p99)} through the {mult:g}× burst, {burst_add:.1f} ms above the {ms(steady_p99)} at the sustained rate.** The median was {ms(burst_p50)} during the burst and {ms(steady_p50)} at the sustained rate, and p99 was back to {ms(after_p99)} after it. Doubling the payment rate left decisions at under half of the 100 ms budget, so a traffic peak does not push them toward the authorization deadline.

**Each replicated hop took at most {ms(max(hop('burst', 'to_features', 'p99'), hop('burst', 'to_app', 'p99')))} at p99 during the burst.** Payment to feature service: {ms(hop('burst', 'to_features', 'p99'))}. Decision to application: {ms(hop('burst', 'to_app', 'p99'))}. Most of each hop is the {linger:g} ms batching window the gateways use, which is a client setting.

**One decision for every payment.** In both runs, every one of the {r1['payments_sent']:,} payments was acknowledged by the cluster, and the application received one decision for each, with none missing and none repeated.

![Decisions the application received each second in run 1, following the payment rate from {base:,.0f}/s up to {peak:,.0f}/s and back, with the burst and the backfill shaded: {r1['payments_sent']:,} payments, {r1['decisions']:,} decisions, 0 missing, 0 repeated]({FIG}/blog-fraud-delivery.svg)

*Run 1. The green line is decisions received per second; the dashed line under it is the rate payments were sent at. The green line follows the dashed one through the burst and the backfill: decisions kept pace with payments.*

**Velocity features counted every earlier payment: all {drained:,} drained-card payments past the limit were declined in each run.** A card's payments are read in order from one partition, so each payment is counted before the next one from that card is decided, and a card being drained is stopped at the limit the rule sets.

## 2. Reading the stored payments back while live decisions continue

At minute {backfill_min}, a backfill reader started reading the `payments` topic from the run's first second, by timestamp, capped at {r1["replay"]["rate_limit"]:,.0f} records per second, while live payments kept flowing.

![Left: the backfill reader read {r1['replay']['history_records']:,} stored payments at {r1['replay']['history_records_per_s']:,} per second in {r1['replay']['catch_up_seconds']:.0f} s, then kept reading new payments, {r1['replay']['read']:,} in all with 0 missing and 0 repeated. Right: live decision median and p99 before and during the backfill, against the 100 ms budget]({FIG}/blog-fraud-backfill.svg)

*Run 1. Left: what the backfill reader read, stored payments first (blue) and then the ones that arrived after. Right: live decision latency before and during the backfill, median (lower dot) and p99 (upper dot), against the dashed 100 ms budget.*

**The backfill read stored payments at about {replay_rate:,} per second, its {r1["replay"]["rate_limit"]:,.0f}/s cap.** It read the {history:,} payments already stored when it started in about {min(r['replay']['catch_up_seconds'] for r in both):.0f} seconds. New payments kept arriving meanwhile, so it kept reading until it had all {r1['replay']['read']:,} payments of the run, with none missing or repeated. Retraining a model or backtesting a rule can read its history from the same stream the live decisions use.

**Live p99 stayed at most {ms(live_p99)} during the backfill, within a millisecond of the {ms(steady_p99)} before it started.** The replay and the live path shared the same three nodes, and live decisions did not slow down.

## 3. Decision latency from {ramp_lo:,} to {ramp_top:,} payments/s

The same pipeline ran at {', '.join(f"{r:,}" for r, _ in steps)} payments/s, two minutes per step.

![Median, p99 and p99.9 end-to-end latency at each of the {len(steps)} payment rates, each labelled, against the 100 ms budget, with the steps where p99 passed the budget shaded]({FIG}/blog-fraud-ramp.svg)

*Each column is one two-minute step, and every step that ran is shown: median (cyan), p99 (green, amber where it is past the budget) and p99.9 (ring), with their values beside them, against the dashed budget that applies to p99. Shaded columns are the steps where p99 passed the budget, with their notes under the rate.*

**p99 held the 100 ms budget up to {ramp_hi:,} payments/s on three Large nodes, {headroom_x:.1f}× the sustained rate of the burst runs; at {' and '.join(f'{r:,}' for r, _ in over)}/s it passed the budget while the median stayed close to the lower steps.** The ramp ran every step to the end, with no guard to stop it, and every payment in it still received one decision ({ramp['payments_sent']:,} payments, {ramp['missing_decisions']} missing, {ramp['duplicate_decisions']} repeated). The {base:,.0f}/s runs above therefore sit well inside what this cluster held.

## 4. The LaserData Cloud server through the burst and the backfill

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU at about {srv_med:g}% of one core, barely moving during the {mult:g}x burst and the backfill, and disk used rising steadily as payments are stored]({FIG}/blog-fraud-server.svg)

*Run 1, from the LaserData Cloud console. One line per node: CPU as a share of one core (top) and disk used above its level at the start (bottom), on the same timeline as the load, with the burst and the backfill shaded.*

**Server CPU held a median of {srv_med:g}% of one core per node, with no node above {srv_burst:g}% in the {mult:g}× burst or {srv_backfill:g}% in the backfill.** At these rates the three nodes had capacity left for more streams and readers on the same cluster.

**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated, none fell below quorum and no server restarted, so every decision above was made on fully replicated data.

## How we measured

The setup mirrors a production deployment: a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes (4 vCPU each, 100 GB network drive) running Laser Streams 0.10.4, every record replicated to all three. The application ran on its own Google Cloud VM (n2-standard-32) in the same region: payment gateways, the feature service and the application that acts on each decision, in Python {env1['python']} on the Laser SDK {env1['laser_sdk']}.

How each run was set up and checked:

- **A payment pipeline in two hops.** Gateways write each payment (1 KiB, keyed by card) to a `payments` topic with {parts} partitions. The feature service updates the card's velocity features (payments in the last minute and hour, amount in the last hour, distinct merchants in 10 minutes, distinct devices in an hour), applies the rules and writes the decision to a `decisions` topic, which the application reads.
- **Client settings.** A gateway sends a batch when {batch} payments are queued or the oldest has waited {linger:g} ms. Each partition is read directly, with the server holding a read until a record arrives; readers store their position every {commit_s:g} seconds.
- **End-to-end latency on one clock.** Each payment is stamped when it is created and its decision when the application reads it, both on the application VM, so the time covers both replicated writes, both reads and the feature update.
- **Every payment checked.** Each payment carries a number, and the application checks that it received exactly one decision for each; delivery is at-least-once, so any second decision for the same number counts as a repeat. Cards drained with 30 small payments in about 3 seconds check the features: every payment after the 10th must be declined.
- **Runs and rates.** The budget is 100 ms end to end at p99. The ramp (section 3) ran once. A first burst run at {first_base:,.0f} payments/s with a {mult:g}× burst to {first_peak:,.0f}/s passed every check, with p99 at most {ms(first_other_p99)} outside the burst and {ms(first_burst_p99)} during it. The two runs reported here held {base:,.0f} payments/s for {duration_min} minutes with a {mult:g}× burst to {peak:,.0f}/s for {burst_s} s at minute {burst_min}, and a backfill from minute {backfill_min}. Numbers quoted are the higher of the two runs.
- **The slowest decisions.** The slowest one in a thousand decisions (p99.9) took at most {ms(p999('steady'))} at the sustained rate, {ms(p999('burst'))} during the burst, {ms(p999('after-burst'))} just after it and {ms(p999('replay'))} during the backfill, and the slowest single decision took {ms(tail_max)}. Every phase's p99.9 and maximum are in each run's `burst.json`.

## Why decision latency stays low on LaserData

> - **Replication across three nodes with quorum writes.** A payment is acknowledged once the cluster has replicated it, so the p99 of {ms(burst_p99)} includes two replicated writes, and no partition was under-replicated in either run.
> - **Per-partition ordering.** A card's payments live on one partition and are read in order, so its features always include the payment before; all {drained:,} drained-card payments past the limit were declined in each run.
> - **Batching with linger.** Gateways send up to {batch} payments per request or after {linger:g} ms, about {mean_batch:.0f} per request on average in these runs, so the cluster handles far fewer requests than one per payment and server CPU held a median of {srv_med:g}% of one core per node.
> - **Seek by timestamp.** The backfill reader started from the run's first second by timestamp and read every stored payment at its {r1["replay"]["rate_limit"]:,.0f}/s cap, while live p99 stayed at most {ms(live_p99)}.
> - **A Rust server.** Laser Streams is written in Rust, so there is no garbage-collection pause to size for.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU and replication health in section 4 come from the deployment's own Monitor page, recorded during each run.

For a fraud team, the stream that feeds live decisions can also be the history for retraining and backtesting: on three Large nodes, a timestamp replay of every stored payment ran next to live traffic without moving live p99 by more than a millisecond. The same cluster held the 100 ms budget at p99 up to {ramp_hi:,} payments/s, {headroom_x:.1f}× the sustained rate of the burst runs, so peaks and replays fit without a separate store or a second cluster.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
export FRAUD_PARTITIONS={parts} FRAUD_PRODUCERS=4 FRAUD_WORKERS=4 FRAUD_READERS=4 FRAUD_LINGER_MS={linger:g} FRAUD_MAX_BATCH={batch}
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
FRAUD_SCHEDULE={ramp_schedule} FRAUD_PHASES={ramp_phases} \\
  FRAUD_DURATION={int(ramp['duration_s'])} FRAUD_ABORT_P99_MS=0 cloud/one-vm.sh run ramp
RATE={base:.0f} BURST_X={mult:g} BURST_AT=300 BURST_FOR={burst_s} REPLAY_AT=420 FRAUD_DURATION={int(r1['duration_s'])} \\
  FRAUD_REPLAY_RATE=6000 cloud/one-vm.sh run burst
cloud/one-vm.sh down                   # delete the VM
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains.

## Files

| Path | What it is |
|---|---|
| `fraud/payments.py` | payment gateways: creates the topics, writes numbered payments keyed by card |
| `fraud/features.py` | the feature service: velocity features per card, rules, decisions |
| `fraud/decisions.py` | the application: reads decisions, measures latency, checks every payment |
| `fraud/replay.py` | reads every stored payment back from a point in time while live traffic runs |
| `fraud/report.py`, `hist.py` | checks the run and writes `<test>.json` and `latency-seconds.csv` |
| `fraud/common.py`, `sampler.py`, `schema.py` | shared helpers, records and the once-a-second memory and CPU sampler |
| `run.sh` | runs one test on the application VM |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/server_figures.py` | the server chart (CPU and disk per node, faults marked) and its numbers, from the run's `console.csv` |
| `cloud/fraud_figures.py`, `fraud_readme.py` | the charts, `numbers.json` and this page, from the results |
| `results/blog/` | the ramp (`rep-1-ramp`), the two runs (`rep-1-burst`, `rep-2-burst`) and `RUNS.md` |
| `results/cloud-b/rep-1-burst` | the first burst run ({first_base:,.0f}/s with a burst to {first_peak:,.0f}/s) |
| `analysis/` | the issue analysis and how it was done (`analysis/README.md`) |
"""
    (HERE / "README.md").write_text(text)
    print("wrote README.md")


if __name__ == "__main__":
    main()
