# How LaserData keeps fraud-decision latency in check through a 2× payment burst and a full backfill

LaserData analysed 2,223 public issues from other open-source streaming projects and found about 460 where fraud decisions come late, twice or not at all. On LaserData Cloud, every payment got one decision, with p99 under half a 100 ms budget through a 2× burst and a full backfill.

> **A fraud service on LaserData got one decision back for every payment, with p99 at most 49.5 ms end to end through a 2× burst, across two runs and 4,722,948 payments.** None were missing and none repeated. A backfill read every stored payment back by timestamp at about 5,968 per second while live decisions held a p99 of 47.6 ms, and on three Large nodes p99 held the 100 ms budget up to 8,000 payments/s, 2.7× the sustained rate of the burst runs.

![Results of all four tests on LaserData Cloud: p99 at most 49.5 ms through the 2x burst against a 100 ms budget; a backfill read stored payments back at 5,968 per second while live p99 stayed at most 47.6 ms; p99 inside the budget up to 8,000 payments/s; server CPU median 11.1% of one core per node; 4,722,948 payments with 0 missing and 0 repeated decisions](results/blog/figures/blog-fraud-overview.svg)

*One panel per test. Bars are p99 end-to-end decision latency (payment created to decision read) against the dashed 100 ms budget, one bar per run; amber bars are past the budget. The server panel is CPU per node as a share of one core.*

## The problem: fraud features that arrive after the payment is decided

LaserData analysed 881 GitHub issues and 1,342 Hacker News comments about lost or duplicated records, replaying history and tail latency in other open-source streaming projects; about 460 of them describe these problems. These are other projects' public trackers and discussions, not LaserData's. The three most common problems found were:

- **Records lost or processed twice.** A payment that is lost gets no decision; one delivered twice gets two, and the second can decline a payment the first approved. Reports describe records missing after a broker or consumer restart, and duplicates after retries.
- **Replaying history from a point in time.** Retraining a model or backtesting a rule means reading days of stored events back by timestamp. Reports describe seeking by time, rewinding consumers and reprocessing, often while live consumers share the same cluster.
- **Tail latency that breaks a per-event deadline.** A fraud decision is made while the authorization is open, so features such as "payments from this card in the last minute" must include the payment before it. Reports describe latency spikes under load that push individual records far past the typical time.

## Results at a glance

> **Fraud decisions inside a 100 ms budget at p99, on a production cluster.** These results come from streaming 4,722,948 payments through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

- **p99 of at most 49.5 ms through a 2× burst** (3,000 → 6,000 payments/s for 60 s), and at most 47.1 ms at the sustained rate.
- **One decision for every payment** across both runs: 4,722,948 payments, 0 missing, 0 repeated.
- **Features counted every earlier payment.** Every one of the 14,320 payments per run from cards being drained past the limit was declined.
- **A backfill read all stored payments back** at about 5,968 per second while live decisions held a p99 of 47.6 ms.
- **p99 held the budget up to 8,000 payments/s** on three Large nodes, 2.7× the sustained rate of the burst runs.
- **Server CPU median of 11.1% of one core per node**, at most 15.1% in the burst and 17.4% in the backfill, with every partition fully replicated.

## 1. Decision latency through a 2× payment burst

Payments ran at 3,000 per second, then 6,000 per second for 60 seconds, then 3,000 again.

![Median and p99 end-to-end decision latency before, during and after the burst in run 1, with the 100 ms budget drawn: p99 47.1 ms, 49.0 ms and 47.1 ms](results/blog/figures/blog-fraud-burst.svg)

*Run 1. Each column is one phase of the burst: the lower dot is the median, the upper dot the p99, both against the dashed 100 ms budget.*

**p99 stayed at most 49.5 ms through the 2× burst, 2.4 ms above the 47.1 ms at the sustained rate.** The median was 39.0 ms during the burst and 36.4 ms at the sustained rate, and p99 was back to 47.6 ms after it. Doubling the payment rate left decisions at under half of the 100 ms budget, so a traffic peak does not push them toward the authorization deadline.

**Each replicated hop took at most 25.7 ms at p99 during the burst.** Payment to feature service: 25.7 ms. Decision to application: 25.2 ms. Most of each hop is the 20 ms batching window the gateways use, which is a client setting.

**One decision for every payment.** In both runs, every one of the 2,361,474 payments was acknowledged by the cluster, and the application received one decision for each, with none missing and none repeated.

![Decisions the application received each second in run 1, following the payment rate from 3,000/s up to 6,000/s and back, with the burst and the backfill shaded: 2,361,474 payments, 2,361,474 decisions, 0 missing, 0 repeated](results/blog/figures/blog-fraud-delivery.svg)

*Run 1. The green line is decisions received per second; the dashed line under it is the rate payments were sent at. The green line follows the dashed one through the burst and the backfill: decisions kept pace with payments.*

**Velocity features counted every earlier payment: all 14,320 drained-card payments past the limit were declined in each run.** A card's payments are read in order from one partition, so each payment is counted before the next one from that card is decided, and a card being drained is stopped at the limit the rule sets.

## 2. Reading the stored payments back while live decisions continue

At minute 7, a backfill reader started reading the `payments` topic from the run's first second, by timestamp, capped at 6,000 records per second, while live payments kept flowing.

![Left: the backfill reader read 1,454,195 stored payments at 5,968 per second in 244 s, then kept reading new payments, 2,361,474 in all with 0 missing and 0 repeated. Right: live decision median and p99 before and during the backfill, against the 100 ms budget](results/blog/figures/blog-fraud-backfill.svg)

*Run 1. Left: what the backfill reader read, stored payments first (blue) and then the ones that arrived after. Right: live decision latency before and during the backfill, median (lower dot) and p99 (upper dot), against the dashed 100 ms budget.*

**The backfill read stored payments at about 5,968 per second, its 6,000/s cap.** It read the 1,454,195 payments already stored when it started in about 244 seconds. New payments kept arriving meanwhile, so it kept reading until it had all 2,361,474 payments of the run, with none missing or repeated. Retraining a model or backtesting a rule can read its history from the same stream the live decisions use.

**Live p99 stayed at most 47.6 ms during the backfill, within a millisecond of the 47.1 ms before it started.** The replay and the live path shared the same three nodes, and live decisions did not slow down.

## 3. Decision latency from 2,000 to 14,000 payments/s

The same pipeline ran at 2,000, 5,000, 8,000, 11,000, 14,000 payments/s, two minutes per step.

![Median, p99 and p99.9 end-to-end latency at each of the 5 payment rates, each labelled, against the 100 ms budget, with the steps where p99 passed the budget shaded](results/blog/figures/blog-fraud-ramp.svg)

*Each column is one two-minute step, and every step that ran is shown: median (cyan), p99 (green, amber where it is past the budget) and p99.9 (ring), with their values beside them, against the dashed budget that applies to p99. Shaded columns are the steps where p99 passed the budget, with their notes under the rate.*

**p99 held the 100 ms budget up to 8,000 payments/s on three Large nodes, 2.7× the sustained rate of the burst runs; at 11,000 and 14,000/s it passed the budget while the median stayed close to the lower steps.** The ramp ran every step to the end, with no guard to stop it, and every payment in it still received one decision (4,817,874 payments, 0 missing, 0 repeated). The 3,000/s runs above therefore sit well inside what this cluster held.

## 4. The LaserData Cloud server through the burst and the backfill

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU at about 11.1% of one core, barely moving during the 2x burst and the backfill, and disk used rising steadily as payments are stored](results/blog/figures/blog-fraud-server.svg)

*Run 1, from the LaserData Cloud console. One line per node: CPU as a share of one core (top) and disk used above its level at the start (bottom), on the same timeline as the load, with the burst and the backfill shaded.*

**Server CPU held a median of 11.1% of one core per node, with no node above 15.1% in the 2× burst or 17.4% in the backfill.** At these rates the three nodes had capacity left for more streams and readers on the same cluster.

**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated, none fell below quorum and no server restarted, so every decision above was made on fully replicated data.

## How we measured

The setup mirrors a production deployment: a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes (4 vCPU each, 100 GB network drive) running Laser Streams 0.10.4, every record replicated to all three. The application ran on its own Google Cloud VM (n2-standard-32) in the same region: payment gateways, the feature service and the application that acts on each decision, in Python 3.12.3 on the Laser SDK 0.9.1.

How each run was set up and checked:

- **A payment pipeline in two hops.** Gateways write each payment (1 KiB, keyed by card) to a `payments` topic with 4 partitions. The feature service updates the card's velocity features (payments in the last minute and hour, amount in the last hour, distinct merchants in 10 minutes, distinct devices in an hour), applies the rules and writes the decision to a `decisions` topic, which the application reads.
- **Client settings.** A gateway sends a batch when 100 payments are queued or the oldest has waited 20 ms. Each partition is read directly, with the server holding a read until a record arrives; readers store their position every 5 seconds.
- **End-to-end latency on one clock.** Each payment is stamped when it is created and its decision when the application reads it, both on the application VM, so the time covers both replicated writes, both reads and the feature update.
- **Every payment checked.** Each payment carries a number, and the application checks that it received exactly one decision for each; delivery is at-least-once, so any second decision for the same number counts as a repeat. Cards drained with 30 small payments in about 3 seconds check the features: every payment after the 10th must be declined.
- **Runs and rates.** The budget is 100 ms end to end at p99. The ramp (section 3) ran once. A first burst run at 4,000 payments/s with a 2× burst to 8,000/s passed every check, with p99 at most 48.5 ms outside the burst and 127.4 ms during it. The two runs reported here held 3,000 payments/s for 12 minutes with a 2× burst to 6,000/s for 60 s at minute 5, and a backfill from minute 7. Numbers quoted are the higher of the two runs.
- **The slowest decisions.** The slowest one in a thousand decisions (p99.9) took at most 97.4 ms at the sustained rate, 150.9 ms during the burst, 182.3 ms just after it and 135.3 ms during the backfill, and the slowest single decision took 259.7 ms. Every phase's p99.9 and maximum are in each run's `burst.json`.

## Why decision latency stays low on LaserData

> - **Replication across three nodes with quorum writes.** A payment is acknowledged once the cluster has replicated it, so the p99 of 49.5 ms includes two replicated writes, and no partition was under-replicated in either run.
> - **Per-partition ordering.** A card's payments live on one partition and are read in order, so its features always include the payment before; all 14,320 drained-card payments past the limit were declined in each run.
> - **Batching with linger.** Gateways send up to 100 payments per request or after 20 ms, about 18 per request on average in these runs, so the cluster handles far fewer requests than one per payment and server CPU held a median of 11.1% of one core per node.
> - **Seek by timestamp.** The backfill reader started from the run's first second by timestamp and read every stored payment at its 6,000/s cap, while live p99 stayed at most 47.6 ms.
> - **A Rust server.** Laser Streams is written in Rust, so there is no garbage-collection pause to size for.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU and replication health in section 4 come from the deployment's own Monitor page, recorded during each run.

For a fraud team, the stream that feeds live decisions can also be the history for retraining and backtesting: on three Large nodes, a timestamp replay of every stored payment ran next to live traffic without moving live p99 by more than a millisecond. The same cluster held the 100 ms budget at p99 up to 8,000 payments/s, 2.7× the sustained rate of the burst runs, so peaks and replays fit without a separate store or a second cluster.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
export FRAUD_PARTITIONS=4 FRAUD_PRODUCERS=4 FRAUD_WORKERS=4 FRAUD_READERS=4 FRAUD_LINGER_MS=20 FRAUD_MAX_BATCH=100
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
FRAUD_SCHEDULE=0:2000,120:5000,240:8000,360:11000,480:14000 FRAUD_PHASES=0:rate-2000,120:rate-5000,240:rate-8000,360:rate-11000,480:rate-14000 \
  FRAUD_DURATION=600 FRAUD_ABORT_P99_MS=0 cloud/one-vm.sh run ramp
RATE=3000 BURST_X=2 BURST_AT=300 BURST_FOR=60 REPLAY_AT=420 FRAUD_DURATION=720 \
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
| `results/cloud-b/rep-1-burst` | the first burst run (4,000/s with a burst to 8,000/s) |
| `analysis/` | the issue analysis and how it was done (`analysis/README.md`) |
