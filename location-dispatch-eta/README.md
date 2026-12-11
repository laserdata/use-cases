# How LaserData delivered every driver ping to dispatch, in order, through rush hour and a dispatch restart

LaserData analysed 2,948 public issues from other open-source streaming projects and found about 510 where records arrive out of order, fall behind in bursts or are lost on a restart. On LaserData Cloud, dispatch received every driver's GPS pings in order, none missing, well inside its latency budget through a 2.5× rush hour.

> **Dispatch received every driver's GPS pings in order, with none missing, at a p99 of at most 83 ms through a 2.5× rush hour to 125,000 drivers online, against a 500 ms budget, in both runs.** After the whole dispatch service was killed, it was applying new pings again within 6.6 s, with all 50,000 online drivers' positions restored from its stored position and the stream. The runs streamed 39.0 million GPS pings through a replicated 3-node LaserData Cloud cluster.

![Five panels, one per test: p99 ping-to-dispatch latency by phase against the 500 ms budget; seconds from the dispatch kill to applying new pings again; the rush hour read back in seconds; p99 at each ramp step against the budget; server CPU per node as a share of one core](results/cloud-dispatch/figures/blog-dispatch-glance.svg)

*Read each panel against its target: latency bars under the dashed line are within the 500 ms budget (the higher of the two runs); red ramp bars are steps over it; server CPU is drawn on a scale of one full core.*

## The problem: pings that arrive late, out of order, or are lost on a restart

LaserData analysed 1,842 GitHub issues and 1,106 Hacker News comments about per-key ordering, consumer lag under bursts and consumer restarts in other open-source streaming projects; about 510 of them describe these problems. They come from those projects' public issue trackers and discussions, not LaserData's. The three most common problems found were:

- **Records for one key processed out of order.** A driver's pings must be applied in the order they were sent, or dispatch places the driver where it was a few seconds ago. Reports describe ordering lost on retries, on rebalances and when one key's records spread over several partitions.
- **Consumers falling behind when traffic bursts.** Rush hour brings two to three times the drivers online at once. Reports describe consumer lag and latency climbing during traffic spikes, so positions reach dispatch seconds late.
- **A restarted consumer that loses its place or its state.** A dispatch service keeps every driver's latest position in memory. Reports describe consumers that resume from the wrong position after a restart, skipping records or reading far more than their last few again, and state that takes minutes to rebuild.

## Results at a glance

> **Pings to dispatch inside a 500 ms budget, on a production cluster.** These results come from streaming 39.0 million GPS pings through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

![Reported in public issues compared with measured on LaserData: under a traffic burst, latency spikes of up to 1 s reported against a p99 of 83 ms from ping to dispatch with 125,000 drivers online; after a consumer start, 1 to 2 minutes reported against 6.6 s from the kill until dispatch applied new pings within 100 ms; records out of order after retries reported against 0 of 38,999,966 pings out of order](results/cloud-dispatch/figures/blog-dispatch-compare.svg)

*Rings are values reported in public GitHub issues of other open-source streaming projects, each on that team's own setup and workload; dots are the worse of the two runs on LaserData, from the tests below. The scale is logarithmic: each grid line is ten times the one before.*

## 1. Ping-to-dispatch latency through rush hour

![Median and p99 from ping to dispatch per second through run 1, with rush hour and the replay shaded and the dispatch restart marked](results/cloud-dispatch/figures/blog-dispatch-latency.svg)

*Each point is one second of pings, by when the ping was created, measured on the application VM (run 1). The seconds around the restart are shown in section 2.*

![Median, p99 and p99.9 from ping to dispatch in each phase of both runs, as labelled bars, all under the 500 ms budget; rush hour shaded](results/cloud-dispatch/figures/blog-dispatch-phases.svg)

*One panel per run; each phase has three bars, median, p99 and p99.9, in milliseconds. The dashed line is the 500 ms budget; the shaded row is rush hour.*

**p99 stayed at or under 83 ms during rush hour, with 2.5× the drivers online.** With a ping from each driver every 5 seconds, that keeps ride matching on each driver's latest ping, rush hour included. The median was 36 ms during rush hour and 27 ms before it; p99 was at most 45 ms before rush hour and 75 ms after it.

Outside the restart, the slowest ping in either run reached dispatch in 298 ms, inside the 500 ms budget, and p99.9 during rush hour was at most 163 ms.

**Every ping reached dispatch, in order.** In both runs, all 38,999,966 pings were stored and applied by dispatch with none missing, and no driver's pings were applied out of order or with a gap. The only pings dispatch received twice were those it read again after the restart (section 2).

**Every driver's position matched its last ping.** At the end of each run, dispatch held the exact position from the last ping of every driver it was tracking, 50,000 drivers.

## 2. Restarting the whole dispatch service

At minute 18, every dispatch process was killed without a shutdown and started again 2 s later, as a supervisor would.

![Median and p99 from ping to dispatch per second, 30 s before to 60 s after the restart, log scale, with the time until dispatch was live again shaded](results/cloud-dispatch/figures/blog-dispatch-restart.svg)

*Pings created while dispatch was down are applied once it is back, so their latency is the downtime; the shaded span ends when dispatch applied new pings within 100 ms again (run 1).*

**Dispatch was live again 6.6 s after the kill, with every online driver's position restored.** The restarted service read its stored position from the cluster, read the last 30 seconds of pings back by timestamp in pages, restored all 50,000 online drivers, and was applying new pings within 100 ms again 4.5 s after it started. The rest of that time is the 2 s the supervisor waits before starting it again. A dispatch service can be restarted or redeployed in the middle of the day and get its place and its drivers back from the cluster, with no separate state store.

The 75,000 drivers that had gone offline when rush hour ended, more than 30 seconds before the kill, are not rebuilt: dispatch only needs drivers that are online.

**No ping was lost across the restart.** Pings up to the stored position only rebuilt the state, and every ping after it, including those sent while the service was down, was applied. The service stores its position once a second, so when it was killed it had already applied pings past its last stored position. After the restart those pings, 6,222 in run 1 and 4,746 in run 2, were delivered again and applied a second time, as at-least-once delivery from a stored position does. Applying a ping sets the driver's position to that ping, and the repeated pings arrive in order after the state rebuilt up to the stored position, so each driver passes through the same positions again and ends at its last one; dispatch needs no extra step to handle them. Until those pings are applied, within the 4.5 s catch-up, a driver shows the position from the stored position, at most about a second older than at the kill. A service whose updates are not idempotent, such as one that counts trips, would keep each driver's last applied ping number and skip pings at or below it.

## 3. Replaying rush hour for ETA model checks

While live pings kept flowing, a reader read the 5-minute rush hour back by timestamp.

![For each run, the 5-minute rush hour as it happened against the seconds it took to read back by timestamp, with 0 missing and 0 repeated, and live p99 to dispatch before rush hour and during the replay against the 500 ms budget](results/cloud-dispatch/figures/blog-dispatch-replay.svg)

*Left: the grey bar is the rush hour as it happened, the blue bar the time to read it back. Right: live pings' p99 to dispatch before rush hour and while the replay ran, against the dashed 500 ms budget.*

**It read 7,499,760 rush-hour pings back in 27 s, none missing or repeated**, while live pings reached dispatch at a p99 of 46 ms. A team can check an ETA model against a real rush hour, read back from the same stream, without slowing live dispatch. This read also checks what the cluster stored, apart from what dispatch received: every rush-hour ping was stored once.

## 4. Ping-to-dispatch latency as more drivers come online

![Median, p99 and p99.9 from ping to dispatch at each of the five ramp steps, each labelled, log scale, with the 500 ms budget: inside it up to 150,000 drivers, over it above that, where the dispatch processes were at a full core](results/cloud-dispatch/figures/blog-dispatch-ramp.svg)

*Each column is one two-minute step of the ramp, run before the main runs, and every step that ran is shown: the dots are the median (cyan), p99 (green, red when over the budget) and p99.9 (amber), on a log scale with their values beside them, against the dashed budget. Shaded columns are over the budget; the notes under each step give the dispatch processes' average CPU on the application VM and, for shaded steps, the server's CPU.*

**p99 stayed inside the 500 ms budget up to 150,000 drivers online (30,000 pings/s), while server CPU stayed at or under 14% of one core per node through the whole ramp.** At 200,000 and 250,000 drivers the 8 Python dispatch processes on the application VM were each at a full core and p99 went over the budget, so the ceiling in this setup was the application's processes, not the cluster. No ping went missing or was repeated at any step.

## 5. The LaserData Cloud server through rush hour, the restart and the replay

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU and disk used per node, with rush hour and the replay shaded and the dispatch restart marked](results/cloud-dispatch/figures/blog-dispatch-server-run1.svg)

*Laser Streams server CPU (share of one core) and disk used on each LaserData Cloud node through run 1, from the LaserData Cloud console; rush hour and the replay are shaded and the dispatch restart is marked on the same timeline.*

**Server CPU had a median of 8% of one core per node, and no node went above 11% during rush hour.** While the rush hour was replayed no node went above 15%, and no reading in either run went above 61%. On 4-vCPU nodes, that leaves most of each node's CPU unused at rush hour.

**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated, none fell below quorum and no server restarted.

**Disk is bounded by the topic's 6-hour retention.** Each node's disk grew by at most 4.1 GiB in a run, about 225 bytes per ping on each node. Nothing was deleted during the runs, since no ping was 6 hours old. Kept for 6 hours, 50,000 drivers' pings take about 45 GiB per node. At the rush-hour rate held for 6 hours they would take about 113 GiB. Size each node's drive for the peak rate times the retention, with headroom, or set a size limit on the topic as well.

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes running Laser Streams 0.10.4, 4 vCPU each, on a 100 GB network drive, every record replicated to all three. The application ran on its own Google Cloud VM (n2-standard-16) in the same region, written in Python 3.12.3 with the Laser SDK for Python 0.9.1: location gateways that receive the driver apps' pings, and the dispatch service.

- **Pings.** Each online driver sends a 128-byte GPS ping every 5 seconds. Gateways write it to a `pings` topic with 8 partitions, keyed by driver, kept for 6 hours. A gateway sends a batch at 1,000 pings or 40 ms.
- **Dispatch.** 8 processes, each reading one partition and storing its position on the cluster every 1 s; it also matches ride requests to the nearest driver.
- **What was measured and checked.** Each ping is stamped when it is created and when dispatch has applied it, both on the application VM. Each ping carries a number, so dispatch checks every driver's pings arrive in order with no gap; at the end every driver's position is compared with the last ping that driver sent.
- **Rates and faults.** 50,000 drivers online, then 125,000 for 5 minutes of rush hour, below the 150,000 drivers the ramp (section 4, run first) held. Every dispatch process was killed at minute 18, and rush hour was read back at minute 20.
- **Runs.** Two full runs with the same settings, [`run-1`](results/cloud-dispatch/run-1/) and [`run-2`](results/cloud-dispatch/run-2/); every number quoted holds in both. Two earlier full runs with the same settings were voided because of bugs in the test's own checks, not in what it measured: in one, the final position check also counted the 75,000 drivers that went offline when rush hour ended, which dispatch does not rebuild after a restart; in the other, the pings one dispatch process read again after the restart were counted as repeats instead of re-reads. Their files are in [`results/cloud-dispatch/voided/`](results/cloud-dispatch/voided/), and [`results/RUNS.md`](results/RUNS.md) lists every run.

## Why every ping reaches dispatch in order on LaserData

> - **Per-partition ordering.** A driver's pings go to one partition, and Laser Streams stores and returns a partition in the order it was written, so dispatch applies each driver's pings in the order they were sent: 0 of 38,999,966 pings out of order or with a gap, in both runs.
> - **Consumer positions stored on the server.** Each dispatch process stored its position on the cluster, so after every process was killed it resumed from there: no ping lost, and new pings applied again within 6.6 s of the kill.
> - **Seek by timestamp.** Any reader can start from a point in time. The restarted service rebuilt all 50,000 online drivers from the last 30 seconds of pings, and a replay read the 5-minute rush hour back in 27 s with none missing or repeated, while live p99 stayed at 46 ms.
> - **Replication across three nodes.** Every partition is replicated to all three nodes; through rush hour, the restart and the replay none was under-replicated, none fell below quorum and no server restarted.

For teams running dispatch, fleet tracking or ETA services, the stream can hold both the live feed and the state behind it: positions come back from stored offsets and recent pings, and a past rush hour stays readable for model checks without a second store. On three Large nodes, 150,000 drivers online (30,000 pings/s) used at most 14% of one core per node, so in these runs the headroom was on the cluster and the ceiling was in the application.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
cloud/one-vm.sh run ramp
DRIVERS=50000 RUSH_X=2.5 cloud/one-vm.sh run run
cloud/one-vm.sh down                   # delete the VM
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains.

## Files

| Path | What it is |
|---|---|
| `dispatch/gateway.py` | location gateways: creates the topic, writes each online driver's ping every 5 s, keyed by driver |
| `dispatch/dispatch.py` | the dispatch service: latest position per driver, nearest-driver matching, restart rebuild by timestamp |
| `dispatch/chaos.py` | kills every dispatch process at a set time |
| `dispatch/replay.py` | reads a past window of pings back by timestamp while live pings flow |
| `dispatch/report.py`, `hist.py` | checks the run and writes `<test>.json`, `lives.json` and `latency-seconds.csv` |
| `dispatch/common.py`, `sampler.py`, `schema.py` | shared helpers, records and the once-a-second memory and CPU sampler |
| `run.sh` | runs one test on the application VM |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/server_figures.py` | the server chart (CPU and disk per node, restart marked) and its numbers, from the run's `console.csv` |
| `cloud/dispatch_numbers.py`, `dispatch_figures.py`, `render_readme.py` | `numbers.json`, the charts and this page, from the results |
| [`results/cloud-dispatch/`](results/cloud-dispatch/) | the ramp (`ramp`) and the two runs (`run-1`, `run-2`), each with its `console.csv`; `deployment.json`; two voided runs in `voided/` |
| [`results/RUNS.md`](results/RUNS.md) | every run, old and new folder names, why two were voided, what was trimmed |
| [`analysis/`](analysis/) | the issue analysis: keyword queries, de-duplicated hits, the hand-classified sample and the counts |
