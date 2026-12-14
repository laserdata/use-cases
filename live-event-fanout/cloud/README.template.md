# How LaserData delivered {{deliveries_m}} million live updates to {{readers}} readers, in order, through spikes and a reconnect wave

{{issue_subtitle}} live updates arrive late, get lost on reconnect or slow down as readers are added. On LaserData Cloud, one live feed reached {{readers}} readers in order with nothing missing, within tens of milliseconds, through spikes and a reconnect wave.

> **{{readers}} readers each received all {{n0(l1['updates'])}} live updates, {{deliveries_m}} million deliveries per run, with none missing and every match's updates in order. From the moment an update was created to the moment each reader had it, p99 stayed within {{c['p99_max_claimed']:.0f}} ms and p99.9 within {{c['p999_max_claimed']:.0f}} ms at a steady rate and through {{goal_x}}x spikes of the update rate.** The {{wave_readers}} readers whose connections dropped at once were back on live updates within {{c['back_on_live_s_max']:.1f}} s, including the {{env['wave_down_s']}} s they were down, with none missing, and the busiest server node used about {{node_pct}}% of its {{vcpu}} vCPU.

![Four panels, one per test: deliveries expected and received; p99 latency at a steady rate and through both {{goal_x}}x spikes against the 100 ms budget; seconds the reconnecting readers were down and until they were back on live updates; and p99 at each reader count against the budget](results/cloud/figures/blog-fanout-overview.svg)

*Each panel is one test, drawn against what it had to meet: the dashed line is the 100 ms budget of a live feed, and "expected" is every update to every reader. Panels 1 to 3 and the server line come from the first live run, panel 4 from the ramp; the text quotes the worse of the two live runs.*

## The problem: live updates that arrive late, out of order or not at all

{{issue_problem}}

Scores, odds, chat and poll results are produced once and read by every gateway that pushes them to screens. Each gateway needs every update, in order for its match, within tens of milliseconds, and the feed is busiest at the moments that matter most in a match. The three most common problems found were:

- **{{iss['problems'][0]['lead']}}** {{iss['problems'][0]['body']}}
- **{{iss['problems'][1]['lead']}}** {{iss['problems'][1]['body']}}
- **{{iss['problems'][2]['lead']}}** {{iss['problems'][2]['body']}}

## Results at a glance

> **Every update to every reader, in order, on a production cluster.** These results come from streaming a live-event feed to {{readers}} readers through a replicated 3-node LaserData Cloud cluster with Large nodes, set up the way teams run it in production.

- **Every update to every reader, in order.** {{deliveries_m}} million deliveries per run to {{readers}} readers, none missing and every match's updates in order, in both runs.
- **p99 {{steady_p99:.0f}} ms at a steady {{n0(rate)}} updates/s and at most {{c['p99_max_spikes']:.0f}} ms through {{goal_x}}x spikes,** from the moment an update was created to the moment each reader had it.
- **{{wave_readers}} readers back on live updates within {{c['back_on_live_s_max']:.1f}} s** of their connections dropping at once, including the {{env['wave_down_s']}} s they were down, with none missing.
- **p99 inside the 100 ms budget with {{readers}} readers up to {{n0(ramp_held_max)}} updates/s** in the ramp, with none missing at any step.
- **Each server node used at most {{cpu_max:.0f}}% of one core, about {{node_pct}}% of its {{vcpu}} vCPU, while the feed ran,** with no partition under-replicated and no restarts.

## 1. Every reader received every update, in order

The feed ran for {{minutes}} minutes at {{n0(rate)}} updates/s across {{matches}} matches, to {{readers}} readers at once.

![Line chart: median and p99 latency per second from update created to read by each of {{readers}} readers over {{minutes}} minutes, steady around {{steady_p50:.0f}} ms median, with the goal spike, the reconnect wave and the final-whistle spike shaded; p99 stays under the 100 ms budget except in the seconds right after the reconnect wave, which are marked above the axis](results/cloud/figures/blog-fanout-timeline.svg)

*The green line is each second's p99 and the lower line its median, across all {{readers}} readers, from update created to read, against the dashed 100 ms budget. Shaded bands are the spikes and the reconnect wave; a triangle at the top marks a second whose p99 is above the axis, with the highest value labelled. First live run.*

**Every reader received every update, none missing and every match in order.** No gateway would have pushed a score that skips an update or goes backwards. In each run all {{readers}} readers received all {{n0(l1['updates'])}} updates: {{n0(l1['deliveries'])}} deliveries, each checked by sequence number and match version. The only updates a reader received twice were the ones re-read after the reconnect wave (section 3).

**Median {{steady_p50:.0f}} ms, p99 {{steady_p99:.0f}} ms at a steady {{n0(rate)}} updates/s.** That is {{n0(rate * readers)}} deliveries per second across the readers, inside the 10 to 100 ms budget of a live-event feed, which leaves most of the budget for the gateway's push to screens.

## 2. A goal and the final whistle: {{goal_x}}x the update rate

![Dot chart on a log scale: median, p99 and p99.9 latency in each phase of the live run, each value labelled under its phase; p99 stays under the 100 ms budget in every phase, and the reconnect wave's p99.9 is {{n0(l1['phases']['reconnect']['p999'])}} ms](results/cloud/figures/blog-fanout-phases.svg)

*Each column is one phase of the first live run, with its update rate; the dots are the median, p99 and p99.9 from update created to read by every reader, on a log scale against the dashed 100 ms budget, and their values are listed under the phase. The reconnect wave's minute is included (section 3).*

**p99 {{c['phase_worst']['goal']['p99']:.0f}} ms and p99.9 {{c['phase_worst']['goal']['p999']:.0f}} ms through the goal spike.** For {{goal_s}} s the feed sent {{n0(spike_rate)}} updates/s, {{n0(spike_rate * readers)}} deliveries per second across the readers.

**p99 {{c['phase_worst']['final']['p99']:.0f}} ms and p99.9 {{c['phase_worst']['final']['p999']:.0f}} ms through the final-whistle spike.** For {{final_s}} s the feed again sent {{n0(spike_rate)}} updates/s. Each update still reached every reader in order. The moments that matter most in a match, when the update rate jumps {{goal_x}}x, got the same tens-of-milliseconds delivery as steady play.

## 3. {{wave_readers}} readers reconnecting at once

At minute {{env['wave_at'] // 60}}, every third gateway process was killed, dropping {{wave_readers}} readers' connections at once. They came back {{env['wave_down_s']}} s later.

![Per-second p99 on a log scale around the reconnect wave: the reconnected readers' p99 rises while their connections are down and they read what they missed, then returns to the other readers' level; the other readers' p99 rises for about 2 s](results/cloud/figures/blog-fanout-reconnect.svg)

*Each line is one group of readers' p99 each second, by the second the update was created, on a log scale against the dashed 100 ms budget. The red band is the time the {{wave_readers}} readers' connections were down, the blue band their catch-up from the cluster, and the dotted line the moment they were back on live updates. First live run.*

**Back on live updates within {{c['back_on_live_s_max']:.1f}} s of the drop, including the {{env['wave_down_s']}} s they were down, none missing and every match in order.** Each reader resumed after the position it had stored on the cluster and read the updates created while it was away from the cluster: {{w2(c['catchup_updates'])}} updates across the {{wave_readers}} readers in the two runs. A gateway that restarts or loses its network comes back without a full reload: the cluster holds what it missed.

**Repeats received after the reconnect, dropped by sequence number.** A reader stores its position every {{env['commit_ms'] / 1000:g}} s, so on resume it also received the updates it had handled since its last stored position: {{w2(c['repeats_received_after_resume'])}} repeats in the two runs. That is at-least-once delivery. Each reader dropped them by sequence number, the way a gateway drops an update whose version it has already pushed to its screens. No update reached a reader twice once it was back on new updates.

**The other {{other_readers}} readers missed no updates, with p99 {{c['wave_others_minute_p99_ms']:.0f}} ms over the wave's minute.** For about 2 s while the {{wave_readers}} readers' connections opened, the other readers' updates were held, the slowest {{c['wave_others_max_ms'] / 1000:.1f}} s from creation, then they were back at their usual pace. Across all {{readers}} readers, that minute had p99 {{c['phase_worst']['reconnect']['p99']:.0f}} ms and p99.9 {{n0(c['phase_worst']['reconnect']['p999'])}} ms, most of it from the reconnecting readers while they caught up.

## 4. Adding readers

![Dot chart on a log scale: median, p99 and p99.9 latency as readers were added in steps from {{ramp_first}} to {{readers}}, then as the update rate rose with all {{readers}} readers on, each value labelled under its step; the {{n0(ramp_vm[0][0])}} updates/s step is marked where the application VM was the limit and the guard stopped the ramp](results/cloud/figures/blog-fanout-ramp.svg)

*Each column is one step of the ramp, and every step that ran is shown: the dots are the median, p99 and p99.9 from update created to read, on a log scale against the dashed budget, with their values under the step. Each step's numbers start 10 s after its readers joined; the line at the bottom gives the first 10 s after each join. The shaded column is the step the guard stopped; the notes under it say when it stopped and how busy the application VM and the server were.*

**p99 stayed inside the 100 ms budget with all {{readers}} readers on up to {{n0(ramp_held_max)}} updates/s, {{n0(ramp_held_max * readers)}} deliveries per second.** Every reader received every update at every step. The guard stopped the {{n0(ramp_vm[0][0])}} updates/s step when the application VM, which runs all {{readers}} readers in Python, reached {{ramp_vm[0][2]:.0f}}% CPU. The server stayed at or below {{ramp_vm[0][3]:.0f}}% of one core per node in that step, about {{ramp_node_pct}}% of each node's {{vcpu}} vCPU, so the ramp measured the application VM, and the cluster had headroom left.

## 5. LaserData Cloud server during the live run

![Line chart: Laser Streams server CPU per node on the three LaserData Cloud nodes through the first live run, with the spikes shaded and the reconnect wave marked; 0 under-replicated partitions while the feed ran, no restarts](results/cloud/figures/blog-fanout-server-rep1.svg)

*Each line is one LaserData Cloud node's Laser Streams CPU (30-second averages, % of one core), from the LaserData Cloud console. Shaded bands are the spikes; the red band and tick mark the reconnect wave. First live run.*

**Serving {{readers}} readers took at most {{cpu_max:.0f}}% of one core per node through both spikes and the reconnect wave, about {{node_pct}}% of each node's {{vcpu}} vCPU.** While the feed ran, in both runs, no partition was under-replicated, no node fell below quorum and no server restarted.{{setup_note}}

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud ({{env['cluster_region'].split('.')[0]}}) with three Large nodes running Laser Streams {{server_version}}, 4 vCPU each, and a 100 GB network drive per node; every update is replicated to all three. The application ran on its own Google Cloud VM in the same region ({{env['client_machine']}}): one feed producer, and {{readers}} readers in {{env['gateways']}} gateway processes, each reader standing for one gateway server that pushes the feed to its screens, all in Python {{env['python']}} with the Laser SDK {{env['laser_sdk']}}.

How each run was set up and checked:

- **One live feed.** Each update is 256 bytes: the match, the update's version for that match, a sequence number and the time it was created. {{matches}} live matches share {{parts}} partitions, and all of a match's updates go to one partition, so they stay in order. The producer sends what it has every {{linger}} ms.
- **Every reader reads every update.** Each reader has its own TLS connection, reads every partition, and stores its position on the cluster every {{env['commit_ms'] / 1000:g}} s, for updates it has handled.
- **Every delivery checked.** Each reader checks every update's sequence number and each match's version. A gap, a repeat once the reader is back on new updates, or a match version out of order fails the run.
- **Latency from creation.** From the moment the producer created an update to the moment each reader had it, on the same VM clock, so the producer's {{linger}} ms of batching is included.
- **Rates sized to the application VM.** The live runs' spikes go to {{n0(spike_rate)}} updates/s ({{goal_x}}x the {{n0(rate)}}/s base), the highest ramp step before the application VM was the limit (section 4), where the application VM stayed at or below {{c['client_cpu_pct_of_vm_max']:.0f}}% CPU. These rates are test settings, not throughput limits of the cluster.
- **{{W2[runs][0]}} live runs.** Same settings, same deployment; every check passed each time. The charts come from the first run; the numbers in the text hold in both. In the second run, {{c['read_errors_before_feed'][1]}} readers' first reads were refused with a retry error while the stream was being set up; the harness reopened them before the feed started, and they received every update.
- **Two earlier runs are not counted.** Two {{earlier[0]['minutes']}}-minute runs at {{n0(earlier[0]['rate'])}} updates/s, before the ramp, failed the check: the readers stored their position for updates they had read but not yet handled, so readers killed in the reconnect wave skipped {{w2([e['counts']['missing'] for e in earlier])}} updates on resume. The readers were then changed to store a position only after handling an update, and the ramp and both counted runs used that version. Every run's files are in [`results/`](results/).

## Why every reader gets every update on LaserData

> - **Consumer offsets stored on the server, one per reader.** Each reader stores its own position on the cluster, so the {{wave_readers}} readers dropped in the wave resumed after it with none missing and were back on live updates within {{c['back_on_live_s_max']:.1f}} s.
> - **Per-partition order.** A match always maps to one of {{parts}} partitions and every update has a fixed offset, so {{deliveries_m}} million deliveries per run arrived with no match out of order.
> - **Retention on the topic.** The topic keeps updates for {{retention_h}} hours, so the reconnecting readers read the {{w2(c['catchup_updates'])}} updates they missed from the cluster, not from the producer.
> - **Replication across three nodes.** Every update is replicated to all three Large nodes; while the feed ran, no partition was under-replicated or below quorum in either run.
> - **A Rust server.** Laser Streams is written in Rust, so there is no garbage-collection pause to size for.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU and replication health in section 5 come from the deployment's Monitor page, recorded through each run.

For teams running live-event feeds, one replicated feed can serve every gateway directly: each gateway keeps its own position on the cluster and reads back what it missed after a reconnect, with no per-gateway buffer or replay service to build. On three Large nodes, serving {{readers}} readers used about {{node_pct}}% of each node's CPU at most, and the ramp stopped at the limit of the single application VM, so the cluster had headroom beyond what this test drove.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the client VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                                   # application VM next to your cluster
RATE={{rate}} cloud/one-vm.sh run ramp                # readers in steps, then the update rate in steps
RATE={{rate}} GOAL_X={{goal_x}} FINAL_X={{final_x}} cloud/one-vm.sh run live 1   # spikes and a reconnect wave
RATE={{rate}} GOAL_X={{goal_x}} FINAL_X={{final_x}} cloud/one-vm.sh run live 2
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
