# How LaserData keeps stock, price and order-status views within 100 ms at p99 through a 5× sale-day spike

LaserData analysed 3,087 public issues from other open-source streaming projects and found about 700 where rebuilt views are slow or wrong, changes apply out of order or views lag in a spike. On LaserData Cloud, the views stayed within 100 ms at p99 through a 5× sale-day spike and rebuilt themselves from the stream.

> **Storefront, pricing and order views applied each stock, price and status change within 47.6 ms at p99 through a 5× sale-day spike to 12,000 changes/s, in both runs.** Every view ended on the true latest value of every key, with none missing, none repeated and none out of order; p99.9 was at most 58.6 ms in any phase. A view killed and started again with an empty state rebuilt itself from the stream, re-reading 1.04 million or more stored changes per partition, and was current again within 27.3 s of starting. The runs streamed 8.0 million changes through a replicated 3-node LaserData Cloud cluster.

![Five panels, one per test: p99 by phase against the 100 ms budget, every view matching the truth with 0 keys differing, seconds for a rebuilt view to be current again, p99 at each ramp step against the budget with the guard-stopped step marked, and server CPU per node as a share of one core](results/cloud-views/figures/blog-views-glance.svg)

*Read each panel against its target: latency bars under the dashed line are within the 100 ms budget (the higher of the two runs); the amber bar is the ramp step the guard stopped; server CPU is drawn on a scale of one full core.*

## The problem: views that show an old price, the wrong stock or a stale order status

LaserData analysed 815 GitHub issues, 1,195 Stack Overflow questions and 1,077 Hacker News comments about rebuilding views and state from a stream, per-key ordering and readers falling behind under load in other open-source streaming projects; about 700 of them describe these problems (150 GitHub issues, 440 Stack Overflow questions and 110 Hacker News comments). They come from those projects' public trackers and discussions, not LaserData's. The three most common problems found were:

- **Rebuilding a view from the stream after a restart.** A cache node that restarts or is replaced has to load the current value of every key again. Reports describe replays from the beginning or from a point in time that are slow, skip records, or end on a different state than before the restart.
- **A key's changes applied out of order.** A storefront cache, a pricing service and an order tracker each keep the latest value per key. When two changes to one SKU's stock or one order's status are applied in the wrong order, the view keeps the older one: a sold-out item shows as in stock, or a delivered order shows as shipped. Reports describe retries and rebalances that reorder records, and ordering lost across partitions.
- **Readers falling behind during a traffic spike.** Sale-day traffic multiplies the number of stock and price changes. Reports describe consumer lag that grows during the spike and latency that jumps under load, so the views show values seconds or minutes old.

## Results at a glance

> **Storefront, pricing and order views within 100 ms at p99, on a production cluster.** These results come from streaming 8.0 million stock, price and order-status changes through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

- **p99 of at most 47.6 ms through a 5× spike** (2,400 → 12,000 changes/s for 120 s), the highest p99 of any phase in either run; p99.9 at most 58.6 ms.
- **Every view matched the truth.** At the end of both runs, the storefront and pricing views held the true latest stock and price of every store+SKU key that changed, and the order view the true status of every order.
- **Every key's changes in order, each change once.** Each view checked the version and number of every change: none missing, none repeated, none out of order, in both runs.
- **A view killed and started again empty was current again within 27.3 s of starting**, rebuilt from the stream from the first offset or from a point in time.
- **p99 held 100 ms up to 12,000 changes/s** in the ramp, with server CPU at or below 13.1% of one core per node; the ceiling was the application's one Python process per view partition reaching a full core at 15,000/s.

## 1. Change-to-view time through a 5× sale-day spike

![Median, p99 and p99.9 change-to-view time in each phase of both runs, as labelled bars: first minute, steady, the 5× spike, after the spike and from each view restart, all under the 100 ms budget](results/cloud-views/figures/blog-views-phases.svg)

*One panel per run; each phase has three bars, median, p99 and p99.9, in milliseconds across all three views. The dashed line is the 100 ms budget; the shaded row is the 5× spike.*

Changes ran at 2,400 per second, then 12,000 per second for 120 seconds from minute 5, then 2,400 again.

**p99 stayed within 100 ms in every phase of both runs, at most 47.6 ms during the 5× spike** and at most 24.7 ms at the sustained rate. p99.9 was at most 58.6 ms in any phase. For a shop, that keeps sale-day prices and sold-out flags on the storefront less than a tenth of a second behind the change at p99, at five times the normal rate of changes. During the spike, p99 per view was at most 48.1 ms for the storefront cache, 47.6 ms for the pricing service and 28.4 ms for the order tracker; each view process was then using up to 85% of one core on the application VM.

**At least 99.99% of view updates were applied within 100 ms in each run.** 548 and 121 of 7.1 million took longer, in runs 1 and 2. They came in short bursts, the longest 0.38 s: 2 and 0 short pauses in delivery, and 1 and 1 right after a rebuilt view had caught up, while it applied its last few late changes (section 3). The writers kept a send-to-acknowledgement p99 of at most 2.4 ms and server CPU stayed low (section 5).

![Line chart of change-to-view time per second in run 1, median and p99 across all three views, with the 5× spike and the two view rebuilds shaded and a 100 ms budget line; p99 per second stays under the line through the spike, with a few single seconds above it during short bursts](results/cloud-views/figures/blog-views-timeline.svg)

*Time from a change being made to each view applying it, per second of run 1, across the storefront, pricing and order views. The amber band is the 5× spike; the blue bands run from each view being killed to it being current again (the restarted view's own catch-up is not in these lines). The single seconds above the line are the short bursts described above.*

## 2. The latest value of every key, in every view

![For each view and run, keys compared with the true latest value with 0 differing, and changes read with 0 missing, 0 repeated and 0 out of order](results/cloud-views/figures/blog-views-truth.svg)

*Each row is one view in one run. Green bars are the keys compared with the true latest value at the end; cyan bars are the changes the view read, each checked by number and key version.*

**Every view ended on the true latest value.** At the end of each run, each view's value for every key was compared with the true latest value kept by the services that made the changes. The storefront cache and the pricing service held the true stock and price of every store+SKU key that changed (896,096 in run 1, 896,095 in run 2), and the order tracker the true status of every order (161,279 and 161,279): 0 keys differed, in either run, including the two views that had been killed and rebuilt. No view was left showing a sold-out item as in stock or a delivered order as shipped.

**Every key's changes were applied in order, none skipped.** Each change carries its key's version, and a view applies it only if it is exactly one more than the version it holds. A key always goes to the same partition, and each partition has one writer that sends a batch and waits for the cluster's acknowledgement before the next. Across both runs, no view met a change older than the one it held, and none skipped a version, so no view ever replaced a newer value with an older one.

**Each change was stored once and read once.** Every change made, 4,016,168 in run 1 and 4,016,146 in run 2, was acknowledged by the cluster, and every view read its whole partition and found each change's number once: none missing, none repeated. Because each view reads the whole partition, a change stored twice would have shown up as a repeat. A rebuilt view reads again changes its killed process had already applied; those re-reads are the rebuild itself, counted in section 3, not repeats.

## 3. Rebuilding a view from the stream after a restart

At minute 10, both storefront processes (one per partition) were killed without a clean shutdown and started again 5 s later with an empty state. Each rebuilt itself by reading its partition from the first stored offset, then carried on reading live changes. At minute 14, the pricing service was killed the same way and rebuilt itself from a point in time: it asked the cluster for the first change stored at or after one minute before the run began, which stands in for "the last 3 days" in a real service, and read on from there (the cluster answered with the partition's first offset, since nothing was stored before that time).

**The storefront view was current again 21.8–22.6 s after starting again**, having re-read 1.04 million stored changes per partition from the first offset. **The pricing service was current again 26.3–27.3 s after starting again**, having re-read 1.27 million per partition from the point in time. "Current again" means the first change made after the restart was applied within 100 ms. A replaced cache node can load its state back from the stream it already reads, with no snapshot or second store to restore. This works while the topic still holds every key's latest change; a key that has not changed within the expiry needs a periodic snapshot or a re-send. In all, the rebuilds re-read 4.6 million stored changes in each run.

**The rebuild pace was set by the view, not the cluster.** Each restarted process read stored changes in pages and capped itself at 50,000 changes/s, so a rebuild shares the cluster with live traffic the way a production rebuild would; it read 46,099–48,374 changes/s, close to that cap. While it rebuilt, the restarted view itself was behind: the changes made meanwhile were applied as it caught up, after up to 26.9 s. Both rebuilt views then matched the truth at the end of the run (section 2).

**The views that were not restarted kept their latency.** Across all views, p99 was at most 31.3 ms from the storefront restart to the pricing restart, and 25.4 ms from the pricing restart to the end of the run.

![Bars: seconds from each restarted view process starting with an empty state to being current again, labelled with the stored changes it re-read, from the first offset or from a point in time](results/cloud-views/figures/blog-views-rebuild.svg)

*Seconds from each view process starting again with an empty state (5 s after it was killed) to applying a new change within 100 ms, run 1. The rebuild read was capped at 50,000 changes/s per process.*

## 4. Change-to-view time from 3,000 to 15,000 changes/s

![Median, p99 and p99.9 change-to-view time at each change rate of the ramp, from 3,000 to 15,000/s, each labelled, against the 100 ms budget, with the 15,000/s step shaded where the guard stopped the ramp](results/cloud-views/figures/blog-views-ramp.svg)

*Each column is one two-minute step, and every step that ran is shown: the dots are the median (cyan), p99 (green) and p99.9 (amber) across all views, with their values beside them, against the dashed budget. The shaded column is the step the guard stopped; the notes under its rate say when it stopped, how busy the view processes were and the slowest view's p99.*

**p99 held the 100 ms budget up to 12,000 changes/s while server CPU stayed at or below 13.1% of one core per node.** At 15,000/s the application's views, one Python process per partition, reached a full core each and the guard stopped the step; it stops the ramp when any view process's p99 over 10 s passes 100 ms. Every partition stayed fully replicated, so the ceiling in this test was the views' own CPU, not the cluster. Every change that ran, 3.9 million, reached every view once and in order, and every view matched the truth.

## 5. The LaserData Cloud server through the spike and the rebuilds

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU, low through the spike and the rebuilds, and disk used rising steadily as changes are stored; spike and rebuilds shaded, each view kill marked](results/cloud-views/figures/blog-views-server-rep1.svg)

*Laser Streams server CPU and disk used on each LaserData Cloud node through run 1, from the LaserData Cloud console, with the 5× spike and the two view rebuilds shaded and each view kill marked. CPU is a share of one core; disk is above each node's level at the start.*

**Server CPU stayed at or below 13.1% of one core per node through the spike and the rebuilds.** The median was 7% of one core per node in each run, and the highest reading during the 5× spike was 13.1%. While the two rebuilds read back 4.6 million stored changes in each run, no node went above 13%. On 4-vCPU nodes, that leaves most of each node's CPU unused at the sale-day peak.

**Disk used grew by 1.29 GiB per node per 20-minute run**, about 0.32 GiB per million changes. The topics were created with a 3-day message expiry, and that is what bounds disk: no size limit was set, and the runs were far shorter than the expiry, so expiry deleting records was not exercised. At a sustained 2,400 changes/s, 3 days of changes is about 200 GiB per node. Size each node's drive for the expiry at the highest rate you expect to sustain, with headroom, or set a size limit on the topic as well.

**Every partition stayed fully replicated.** In both runs and in the ramp, all three nodes kept every partition replicated (0 under-replicated), none fell below quorum and no server restarted.

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes, 4 vCPU each, on a 100 GB network drive per node, every record replicated to all three, running Laser Streams 0.10.4. The application ran on its own Google Cloud VM (n2-standard-16) in the same region, written in Python 3.12.3 on the Laser SDK 0.9.1 for Python (laser-sdk on PyPI): the services that change stock, prices and orders, and the three views, each view as one Python process per partition.

- **Changes.** Stock and price changes go to a `catalog` topic keyed by store+SKU (200 stores × 5,000 SKUs, 2 partitions), 30% of them to 10,000 sale items; order-status changes go to an `orders` topic keyed by order id (1 partition). Each change is 256 bytes and carries its key's version. Both topics keep changes for 3 days.
- **Writers and views.** One writer per partition sends a batch at 100 changes or 20 ms and waits for the cluster's acknowledgement before the next. Each view runs one Python process per partition.
- **What was measured and checked.** Change-to-view time is stamped when a change is made and when a view has applied it, both on the application VM. Every change's sequence number and key version were checked in every view, and at the end each view's value for every key was compared with the true latest value kept by the writers.
- **Rates, runs and faults.** The ramp (section 4) ran first; the sale-day spike was set to 12,000 changes/s, the highest step that held, on a base of 2,400 changes/s. Each run held the base rate for 20 minutes with the spike for 120 s at minute 5; the storefront view was killed at minute 10 and the pricing view at minute 14. Two runs with the same settings on the same deployment; no run was rerun, replaced or rescored. Numbers hold in both runs (the higher latency of the two) unless both are given; the timeline, rebuild and server charts come from run 1, the run with the higher p99.

## Why views stay current on LaserData

> - **Per-partition ordering.** A key always goes to the same partition, and Laser Streams stores and returns a partition in the order it was written, so a service that sends a key's changes in order gets them to every view in order: 0 changes out of order and 0 keys differing from the truth, in both runs.
> - **Seek by offset or by timestamp.** Any reader can start from a stored offset or from a point in time. Here one view rebuilt from the first offset (1.04 million changes per partition) and one from a timestamp, and both were current again within 27.3 s and ended on the true value of every key.
> - **Replication across three nodes.** Every change was acknowledged by the replicated cluster before its writer sent the next batch, with a send-to-acknowledgement p99 of at most 2.4 ms, and all three nodes kept every partition replicated through the spike and both rebuilds.
> - **A Rust server that runs one shard per core, monitored per node.** Laser Streams served the spike, the live views and two full-partition rebuilds at no more than 13.1% of one core per node, as the LaserData Cloud console recorded for each node.

For teams running storefront, pricing or order views, the stream can be the place a view is rebuilt from: a view killed and started empty was current again within 27.3 s, from stored changes alone. On three Large nodes, the highest rate the single-process Python views held, 12,000 changes/s, used at most 13.1% of one core per node, so in these runs the headroom was on the cluster and the ceiling was in the application.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
VIEWS_SCHEDULE=0:3000,120:6000,240:9000,360:12000,480:15000,600:20000,720:30000 \
  cloud/one-vm.sh run ramp             # 2 min per step, stops when a view's 10 s p99 passes 100 ms
RATE=2400 SPIKE_X=5 SPIKE_AT=300 SPIKE_FOR=120 RESTART1_AT=600 RESTART2_AT=840 cloud/one-vm.sh run sale
cloud/one-vm.sh down                   # delete the VM
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains.

## Files

| Path | What it is |
|---|---|
| `views/changes.py` | the services that change stock, prices and order status: create the topics, write numbered, versioned changes |
| `views/view.py` | one view process: reads a partition, keeps the latest value per key, checks every version, rebuilds after a restart |
| `views/chaos.py` | kills a view's processes at a set time so it starts again empty and rebuilds from the stream |
| `views/report.py`, `hist.py` | checks the run against the truth and writes `sale.json` / `ramp.json` and `latency-seconds.csv` |
| `views/common.py`, `sampler.py`, `schema.py` | shared helpers, records and the once-a-second memory and CPU sampler |
| `run.sh` | runs one test on the application VM |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/server_figures.py` | the server chart (CPU and disk per node, view restarts marked) and its numbers, from the run's `console.csv` |
| `cloud/views_figures.py`, `render_readme.py`, `README.template.md` | the charts, `numbers.json` and this page, from the results |
| [`results/cloud-views/`](results/cloud-views/) | the connection check (`rep-1-smoke`), the ramp (`rep-1-ramp`), the two sale-day runs (`rep-1-sale`, `rep-2-sale`) and `RUNS.md`, which maps each folder to the blog |
| [`analysis/`](analysis/) | the issue analysis: queries, the deduplicated matches, the hand-classified sample, the counts and how they were made |
