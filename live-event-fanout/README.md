# How LaserData delivered 62.4 million live updates to 200 readers, in order, through spikes and a reconnect wave

LaserData analysed 185 public issues from other open-source streaming projects and found 61 where live updates arrive late, get lost on reconnect or slow down as readers are added. On LaserData Cloud, one live feed reached 200 readers in order with nothing missing, within tens of milliseconds, through spikes and a reconnect wave.

> **200 readers each received all 312,000 live updates, 62.4 million deliveries per run, with none missing and every match's updates in order. From the moment an update was created to the moment each reader had it, p99 stayed within 26 ms and p99.9 within 56 ms at a steady rate and through 5x spikes of the update rate.** The 68 readers whose connections dropped at once were back on live updates within 2.9 s, including the 2 s they were down, with none missing, and the busiest server node used about 24% of its 4 vCPU.

![Four panels, one per test: deliveries expected and received; p99 latency at a steady rate and through both 5x spikes against the 100 ms budget; seconds the reconnecting readers were down and until they were back on live updates; and p99 at each reader count against the budget](results/cloud/figures/blog-fanout-overview.svg)

*Each panel is one test, drawn against what it had to meet: the dashed line is the 100 ms budget of a live feed, and "expected" is every update to every reader. Panels 1 to 3 and the server line come from the first live run, panel 4 from the ramp; the text quotes the worse of the two live runs.*

## The problem: live updates that arrive late, out of order or not at all

LaserData analysed 185 GitHub issues about bursts, reconnects and many readers on one feed in other open-source streaming projects; 61 of them describe these problems.

Scores, odds, chat and poll results are produced once and read by every gateway that pushes them to screens. Each gateway needs every update, in order for its match, within tens of milliseconds, and the feed is busiest at the moments that matter most in a match. The three most common problems found were:

- **Delivery latency spikes under steady load.** Most records reach readers within milliseconds, but some are held back for a second or more, past a live feed's deadline. One report describes records received within about 10 ms, with some delayed by more than one second.
- **Readers that reconnect at once lose or reorder records.** When many readers reconnect together, records go missing, subscriptions stall, or a key's records arrive after newer ones. One report describes 6,000 consumers whose old connections stayed registered for 30 to 60 seconds after they reconnected.
- **Each added reader slows the others.** Readers share the server's delivery path, so adding readers, or one that falls behind, lowers what every reader receives. One report measured about 30% less incoming throughput with one slow reader connected and about 50% with two.

## Results at a glance

> **Every update to every reader, in order, on a production cluster.** These results come from streaming a live-event feed to 200 readers through a replicated 3-node LaserData Cloud cluster with Large nodes, set up the way teams run it in production.

- **Every update to every reader, in order.** 62.4 million deliveries per run to 200 readers, none missing and every match's updates in order, in both runs.
- **p99 18 ms at a steady 150 updates/s and at most 26 ms through 5x spikes,** from the moment an update was created to the moment each reader had it.
- **68 readers back on live updates within 2.9 s** of their connections dropping at once, including the 2 s they were down, with none missing.
- **p99 inside the 100 ms budget with 200 readers up to 750 updates/s** in the ramp, with none missing at any step.
- **Each server node used at most 95% of one core, about 24% of its 4 vCPU, while the feed ran,** with no partition under-replicated and no restarts.

## 1. Every reader received every update, in order

The feed ran for 30 minutes at 150 updates/s across 200 matches, to 200 readers at once.

![Line chart: median and p99 latency per second from update created to read by each of 200 readers over 30 minutes, steady around 8 ms median, with the goal spike, the reconnect wave and the final-whistle spike shaded; p99 stays under the 100 ms budget except in the seconds right after the reconnect wave, which are marked above the axis](results/cloud/figures/blog-fanout-timeline.svg)

*The green line is each second's p99 and the lower line its median, across all 200 readers, from update created to read, against the dashed 100 ms budget. Shaded bands are the spikes and the reconnect wave; a triangle at the top marks a second whose p99 is above the axis, with the highest value labelled. First live run.*

**Every reader received every update, none missing and every match in order.** No gateway would have pushed a score that skips an update or goes backwards. In each run all 200 readers received all 312,000 updates: 62,400,000 deliveries, each checked by sequence number and match version. The only updates a reader received twice were the ones re-read after the reconnect wave (section 3).

**Median 8 ms, p99 18 ms at a steady 150 updates/s.** That is 30,000 deliveries per second across the readers, inside the 10 to 100 ms budget of a live-event feed, which leaves most of the budget for the gateway's push to screens.

## 2. A goal and the final whistle: 5x the update rate

![Dot chart on a log scale: median, p99 and p99.9 latency in each phase of the live run, each value labelled under its phase; p99 stays under the 100 ms budget in every phase, and the reconnect wave's p99.9 is 1,334 ms](results/cloud/figures/blog-fanout-phases.svg)

*Each column is one phase of the first live run, with its update rate; the dots are the median, p99 and p99.9 from update created to read by every reader, on a log scale against the dashed 100 ms budget, and their values are listed under the phase. The reconnect wave's minute is included (section 3).*

**p99 26 ms and p99.9 45 ms through the goal spike.** For 10 s the feed sent 750 updates/s, 150,000 deliveries per second across the readers.

**p99 26 ms and p99.9 51 ms through the final-whistle spike.** For 60 s the feed again sent 750 updates/s. Each update still reached every reader in order. The moments that matter most in a match, when the update rate jumps 5x, got the same tens-of-milliseconds delivery as steady play.

## 3. 68 readers reconnecting at once

At minute 15, every third gateway process was killed, dropping 68 readers' connections at once. They came back 2 s later.

![Per-second p99 on a log scale around the reconnect wave: the reconnected readers' p99 rises while their connections are down and they read what they missed, then returns to the other readers' level; the other readers' p99 rises for about 2 s](results/cloud/figures/blog-fanout-reconnect.svg)

*Each line is one group of readers' p99 each second, by the second the update was created, on a log scale against the dashed 100 ms budget. The red band is the time the 68 readers' connections were down, the blue band their catch-up from the cluster, and the dotted line the moment they were back on live updates. First live run.*

**Back on live updates within 2.9 s of the drop, including the 2 s they were down, none missing and every match in order.** Each reader resumed after the position it had stored on the cluster and read the updates created while it was away from the cluster: 23,654 and 24,104 updates across the 68 readers in the two runs. A gateway that restarts or loses its network comes back without a full reload: the cluster holds what it missed.

**Repeats received after the reconnect, dropped by sequence number.** A reader stores its position every 2 s, so on resume it also received the updates it had handled since its last stored position: 2,068 and 7,091 repeats in the two runs. That is at-least-once delivery. Each reader dropped them by sequence number, the way a gateway drops an update whose version it has already pushed to its screens. No update reached a reader twice once it was back on new updates.

**The other 132 readers missed no updates, with p99 19 ms over the wave's minute.** For about 2 s while the 68 readers' connections opened, the other readers' updates were held, the slowest 0.9 s from creation, then they were back at their usual pace. Across all 200 readers, that minute had p99 37 ms and p99.9 1,334 ms, most of it from the reconnecting readers while they caught up.

## 4. Adding readers

![Dot chart on a log scale: median, p99 and p99.9 latency as readers were added in steps from 24 to 200, then as the update rate rose with all 200 readers on, each value labelled under its step; the 1,500 updates/s step is marked where the application VM was the limit and the guard stopped the ramp](results/cloud/figures/blog-fanout-ramp.svg)

*Each column is one step of the ramp, and every step that ran is shown: the dots are the median, p99 and p99.9 from update created to read, on a log scale against the dashed budget, with their values under the step. Each step's numbers start 10 s after its readers joined; the line at the bottom gives the first 10 s after each join. The shaded column is the step the guard stopped; the notes under it say when it stopped and how busy the application VM and the server were.*

**p99 stayed inside the 100 ms budget with all 200 readers on up to 750 updates/s, 150,000 deliveries per second.** Every reader received every update at every step. The guard stopped the 1,500 updates/s step when the application VM, which runs all 200 readers in Python, reached 85% CPU. The server stayed at or below 70% of one core per node in that step, about 17% of each node's 4 vCPU, so the ramp measured the application VM, and the cluster had headroom left.

## 5. LaserData Cloud server during the live run

![Line chart: Laser Streams server CPU per node on the three LaserData Cloud nodes through the first live run, with the spikes shaded and the reconnect wave marked; 0 under-replicated partitions while the feed ran, no restarts](results/cloud/figures/blog-fanout-server-rep1.svg)

*Each line is one LaserData Cloud node's Laser Streams CPU (30-second averages, % of one core), from the LaserData Cloud console. Shaded bands are the spikes; the red band and tick mark the reconnect wave. First live run.*

**Serving 200 readers took at most 95% of one core per node through both spikes and the reconnect wave, about 24% of each node's 4 vCPU.** While the feed ran, in both runs, no partition was under-replicated, no node fell below quorum and no server restarted. In the first run, the leader reported 4 partitions under-replicated in one reading while the stream was being created and the readers were connecting, before the feed started; every reading while the feed ran was 0.

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes running Laser Streams 0.10.4, 4 vCPU each, and a 100 GB network drive per node; every update is replicated to all three. The application ran on its own Google Cloud VM in the same region (n2-standard-64): one feed producer, and 200 readers in 50 gateway processes, each reader standing for one gateway server that pushes the feed to its screens, all in Python 3.12.3 with the Laser SDK 0.9.1.

How each run was set up and checked:

- **One live feed.** Each update is 256 bytes: the match, the update's version for that match, a sequence number and the time it was created. 200 live matches share 2 partitions, and all of a match's updates go to one partition, so they stay in order. The producer sends what it has every 20 ms.
- **Every reader reads every update.** Each reader has its own TLS connection, reads every partition, and stores its position on the cluster every 2 s, for updates it has handled.
- **Every delivery checked.** Each reader checks every update's sequence number and each match's version. A gap, a repeat once the reader is back on new updates, or a match version out of order fails the run.
- **Latency from creation.** From the moment the producer created an update to the moment each reader had it, on the same VM clock, so the producer's 20 ms of batching is included.
- **Rates sized to the application VM.** The live runs' spikes go to 750 updates/s (5x the 150/s base), the highest ramp step before the application VM was the limit (section 4), where the application VM stayed at or below 58% CPU. These rates are test settings, not throughput limits of the cluster.
- **Two live runs.** Same settings, same deployment; every check passed each time. The charts come from the first run; the numbers in the text hold in both. In the second run, 3 readers' first reads were refused with a retry error while the stream was being set up; the harness reopened them before the feed started, and they received every update.
- **Two earlier runs are not counted.** Two 3-minute runs at 500 updates/s, before the ramp, failed the check: the readers stored their position for updates they had read but not yet handled, so readers killed in the reconnect wave skipped 129 and 50 updates on resume. The readers were then changed to store a position only after handling an update, and the ramp and both counted runs used that version. Every run's files are in [`results/`](results/).

## Why every reader gets every update on LaserData

> - **Consumer offsets stored on the server, one per reader.** Each reader stores its own position on the cluster, so the 68 readers dropped in the wave resumed after it with none missing and were back on live updates within 2.9 s.
> - **Per-partition order.** A match always maps to one of 2 partitions and every update has a fixed offset, so 62.4 million deliveries per run arrived with no match out of order.
> - **Retention on the topic.** The topic keeps updates for 6 hours, so the reconnecting readers read the 23,654 and 24,104 updates they missed from the cluster, not from the producer.
> - **Replication across three nodes.** Every update is replicated to all three Large nodes; while the feed ran, no partition was under-replicated or below quorum in either run.
> - **A Rust server.** Laser Streams is written in Rust, so there is no garbage-collection pause to size for.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU and replication health in section 5 come from the deployment's Monitor page, recorded through each run.

For teams running live-event feeds, one replicated feed can serve every gateway directly: each gateway keeps its own position on the cluster and reads back what it missed after a reconnect, with no per-gateway buffer or replay service to build. On three Large nodes, serving 200 readers used about 24% of each node's CPU at most, and the ramp stopped at the limit of the single application VM, so the cluster had headroom beyond what this test drove.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the client VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                                   # application VM next to your cluster
RATE=150 cloud/one-vm.sh run ramp                # readers in steps, then the update rate in steps
RATE=150 GOAL_X=5 FINAL_X=5 cloud/one-vm.sh run live 1   # spikes and a reconnect wave
RATE=150 GOAL_X=5 FINAL_X=5 cloud/one-vm.sh run live 2
cloud/one-vm.sh down                                 # delete the VM
python3 cloud/server_figures.py fanout results/<label>/rep-1-live results/<label>/figures blog-fanout-server-rep1
python3 cloud/server_figures.py fanout results/<label>/rep-2-live results/<label>/figures blog-fanout-server-rep2
python3 cloud/server_figures.py fanout results/<label>/rep-1-ramp results/<label>/figures ramp-server
python3 cloud/fanout_figures.py results/<label> results/<label>/figures
python3 cloud/render_readme.py results/<label>/figures
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run [`cloud/console_recorder.js`](cloud/console_recorder.js) in that tab, as its header explains.

The per-run checks, per-second latency and client CPU, and per-node server metrics are in [`results/cloud/`](results/cloud/). If you run it on your own cluster, share your results (node size, readers and region) with a pull request that adds them to [this use case's folder](./).

## Files

| Path | What it is |
|---|---|
| [`fanout/feed.py`](fanout/feed.py) | the update record, the schedule and the feed producer |
| [`fanout/gateway.py`](fanout/gateway.py) | a gateway process: readers that each read every update and check it |
| [`fanout/report.py`](fanout/report.py) | checks every reader; latency per phase and per second, with client CPU |
| [`fanout/hist.py`](fanout/hist.py) | mergeable latency histograms |
| [`fanout/smoke.py`](fanout/smoke.py) | connection check |
| [`footprint/common.py`](footprint/common.py), [`sampler.py`](footprint/sampler.py) | shared helpers and the once-a-second memory and CPU sampler |
| [`run.sh`](run.sh) | runs one test on the application VM |
| [`cloud/one-vm.sh`](cloud/one-vm.sh) | creates the application VM, runs a test, fetches results, deletes the VM |
| [`cloud/server_figures.py`](cloud/server_figures.py) | the server chart (CPU per node, spikes and the wave marked, replication health) from `console.csv` |
| [`cloud/console_recorder.js`](cloud/console_recorder.js) | records the console's per-node server metrics during a test |
| [`cloud/fanout_figures.py`](cloud/fanout_figures.py), [`cloud/blog_figures.py`](cloud/blog_figures.py) | the blog's charts and `numbers.json`, from the results folders |
| [`cloud/render_readme.py`](cloud/render_readme.py), [`cloud/README.template.md`](cloud/README.template.md) | renders this README with every number from the results |
| [`results/cloud/`](results/cloud/) | the ramp and two live runs, with `console.csv` per run; `figures/` holds the charts |
| [`results/RUNS.md`](results/RUNS.md) | every run folder, including the two earlier runs that are not counted, and why |
| [`analysis/`](analysis/) | the issue analysis and its method ([`README.md`](analysis/README.md)): GitHub issue queries, the hand classification (`github_classified.csv`) and the counts |
