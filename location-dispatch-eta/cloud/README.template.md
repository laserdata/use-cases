# How LaserData delivered every driver ping to dispatch, in order, through rush hour and a dispatch restart

LaserData analysed {{issues_sub}} where records arrive out of order, fall behind in bursts or are lost on a restart. On LaserData Cloud, dispatch received every driver's GPS pings in order, none missing, well inside its latency budget through a {{rush_x:g}}× rush hour.

> **Dispatch received every driver's GPS pings in order, with none missing, at a p99 of at most {{ms(n['p99_max_all'])}} through a {{rush_x:g}}× rush hour to {{n0(n['drivers_rush'])}} drivers online, against a {{n0(env['budget_ms'])}} ms budget, in both runs.** After the whole dispatch service was killed, it was applying new pings again within {{r['down_s_max'] + r['live_s_max']:.1f}} s, with all {{n0(r['drivers_online_min'])}} online drivers' positions restored from its stored position and the stream. The runs streamed {{pings_m}} million GPS pings through a replicated 3-node LaserData Cloud cluster.

![{{alt_glance}}](results/cloud-dispatch/figures/blog-dispatch-glance.svg)

*{{cap_glance}}*

## The problem: pings that arrive late, out of order, or are lost on a restart

LaserData analysed {{issues_body}} about per-key ordering, consumer lag under bursts and consumer restarts in other open-source streaming projects; about {{issues_on_topic}} of them describe these problems. They come from those projects' public issue trackers and discussions, not LaserData's. The three most common problems found were:

- **Records for one key processed out of order.** A driver's pings must be applied in the order they were sent, or dispatch places the driver where it was a few seconds ago. Reports describe ordering lost on retries, on rebalances and when one key's records spread over several partitions.
- **Consumers falling behind when traffic bursts.** Rush hour brings two to three times the drivers online at once. Reports describe consumer lag and latency climbing during traffic spikes, so positions reach dispatch seconds late.
- **A restarted consumer that loses its place or its state.** A dispatch service keeps every driver's latest position in memory. Reports describe consumers that resume from the wrong position after a restart, skipping records or reading far more than their last few again, and state that takes minutes to rebuild.

## Results at a glance

> **Pings to dispatch inside a {{n0(env['budget_ms'])}} ms budget, on a production cluster.** These results come from streaming {{pings_m}} million GPS pings through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

![Reported in public issues compared with measured on LaserData: under a traffic burst, latency spikes of up to 1 s reported against a p99 of {{ms(p99['rush-hour'])}} from ping to dispatch with {{n0(n['drivers_rush'])}} drivers online; after a consumer start, 1 to 2 minutes reported against {{r['down_s_max'] + r['live_s_max']:.1f}} s from the kill until dispatch applied new pings within 100 ms; records out of order after retries reported against 0 of {{n0(n['pings_total'])}} pings out of order](results/cloud-dispatch/figures/blog-dispatch-compare.svg)

*Rings are values reported in public GitHub issues of other open-source streaming projects, each on that team's own setup and workload; dots are the worse of the two runs on LaserData, from the tests below. The scale is logarithmic: each grid line is ten times the one before.*

## 1. Ping-to-dispatch latency through rush hour

![Median and p99 from ping to dispatch per second through run 1, with rush hour and the replay shaded and the dispatch restart marked](results/cloud-dispatch/figures/blog-dispatch-latency.svg)

*Each point is one second of pings, by when the ping was created, measured on the application VM (run 1). The seconds around the restart are shown in section 2.*

![{{alt_phases}}](results/cloud-dispatch/figures/blog-dispatch-phases.svg)

*{{cap_phases}}*

**p99 stayed at or under {{ms(p99['rush-hour'])}} during rush hour, with {{rush_x:g}}× the drivers online.** With a ping from each driver every {{n['ping_interval_s']:g}} seconds, that keeps ride matching on each driver's latest ping, rush hour included. The median was {{ms(p50['rush-hour'])}} during rush hour and {{ms(p50['steady'])}} before it; p99 was at most {{ms(p99['steady'])}} before rush hour and {{ms(p99['after-rush'])}} after it.

Outside the restart, the slowest ping in either run reached dispatch in {{ms(n['live_max_ms'])}}, inside the {{n0(env['budget_ms'])}} ms budget, and p99.9 during rush hour was at most {{ms(n['phase_p999_max']['rush-hour'])}}.

**Every ping reached dispatch, in order.** In both runs, all {{n0(n['pings_total'])}} pings were stored and applied by dispatch with none missing, and no driver's pings were applied out of order or with a gap. The only pings dispatch received twice were those it read again after the restart (section 2).

**Every driver's position matched its last ping.** At the end of each run, dispatch held the exact position from the last ping of every driver it was tracking, {{n0(n['drivers_checked_min'])}} drivers.

## 2. Restarting the whole dispatch service

At minute {{env['restart_at'] // 60}}, every dispatch process was killed without a shutdown and started again {{env['restart_delay_s']}} s later, as a supervisor would.

![Median and p99 from ping to dispatch per second, 30 s before to 60 s after the restart, log scale, with the time until dispatch was live again shaded](results/cloud-dispatch/figures/blog-dispatch-restart.svg)

*Pings created while dispatch was down are applied once it is back, so their latency is the downtime; the shaded span ends when dispatch applied new pings within 100 ms again (run 1).*

**Dispatch was live again {{r['down_s_max'] + r['live_s_max']:.1f}} s after the kill, with every online driver's position restored.** The restarted service read its stored position from the cluster, read the last {{env['rebuild_s']:g}} seconds of pings back by timestamp in pages, restored all {{n0(r['drivers_online_min'])}} online drivers, and was applying new pings within 100 ms again {{r['live_s_max']:.1f}} s after it started. The rest of that time is the {{env['restart_delay_s']}} s the supervisor waits before starting it again. A dispatch service can be restarted or redeployed in the middle of the day and get its place and its drivers back from the cluster, with no separate state store.

The {{n0(r['drivers_offline_not_held'][0])}} drivers that had gone offline when rush hour ended, more than {{env['rebuild_s']:g}} seconds before the kill, are not rebuilt: dispatch only needs drivers that are online.

**No ping was lost across the restart.** Pings up to the stored position only rebuilt the state, and every ping after it, including those sent while the service was down, was applied. The service stores its position once a second, so when it was killed it had already applied pings past its last stored position. After the restart those pings, {{n0(r['reread_per_run'][0])}} in run 1 and {{n0(r['reread_per_run'][1])}} in run 2, were delivered again and applied a second time, as at-least-once delivery from a stored position does. Applying a ping sets the driver's position to that ping, and the repeated pings arrive in order after the state rebuilt up to the stored position, so each driver passes through the same positions again and ends at its last one; dispatch needs no extra step to handle them. Until those pings are applied, within the {{r['live_s_max']:.1f}} s catch-up, a driver shows the position from the stored position, at most about a second older than at the kill. A service whose updates are not idempotent, such as one that counts trips, would keep each driver's last applied ping number and skip pings at or below it.

## 3. Replaying rush hour for ETA model checks

While live pings kept flowing, a reader read the {{rp['window_min']}}-minute rush hour back by timestamp.

![{{alt_replay}}](results/cloud-dispatch/figures/blog-dispatch-replay.svg)

*{{cap_replay}}*

**It read {{n0(rp['in_window_min'])}} rush-hour pings back in {{rp['seconds_max']:.0f}} s, none missing or repeated**, while live pings reached dispatch at a p99 of {{ms(p99['during-replay'])}}. A team can check an ETA model against a real rush hour, read back from the same stream, without slowing live dispatch. This read also checks what the cluster stored, apart from what dispatch received: every rush-hour ping was stored once.

## 4. Ping-to-dispatch latency as more drivers come online

![Median, p99 and p99.9 from ping to dispatch at each of the five ramp steps, each labelled, log scale, with the 500 ms budget: inside it up to {{n0(rmp['held_max_drivers'])}} drivers, over it above that, where the dispatch processes were at a full core](results/cloud-dispatch/figures/blog-dispatch-ramp.svg)

*Each column is one two-minute step of the ramp, run before the main runs, and every step that ran is shown: the dots are the median (cyan), p99 (green, red when over the budget) and p99.9 (amber), on a log scale with their values beside them, against the dashed budget. Shaded columns are over the budget; the notes under each step give the dispatch processes' average CPU on the application VM and, for shaded steps, the server's CPU.*

{{ramp_line}}

## 5. The LaserData Cloud server through rush hour, the restart and the replay

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU and disk used per node, with rush hour and the replay shaded and the dispatch restart marked](results/cloud-dispatch/figures/blog-dispatch-server-run1.svg)

*Laser Streams server CPU (share of one core) and disk used on each LaserData Cloud node through run 1, from the LaserData Cloud console; rush hour and the replay are shaded and the dispatch restart is marked on the same timeline.*

**Server CPU had a median of {{max(x['cpu_median_pct'] for x in srv):.0f}}% of one core per node, and no node went above {{max(x['cpu_max_pct_in'][k] for x in srv for k in x['cpu_max_pct_in'] if k.startswith('rush hour,')):.0f}}% during rush hour.** While the rush hour was replayed no node went above {{max(x['cpu_max_pct_in']['rush hour replayed'] for x in srv):.0f}}%, and no reading in either run went above {{max(x['cpu_max_pct'] for x in srv):.0f}}%. On 4-vCPU nodes, that leaves most of each node's CPU unused at rush hour.

**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated, none fell below quorum and no server restarted.

**Disk is bounded by the topic's {{dsk['retention_h']:g}}-hour retention.** Each node's disk grew by at most {{dsk['growth_gib_max_per_node']:.1f}} GiB in a run, about {{dsk['bytes_per_ping_per_node']}} bytes per ping on each node. Nothing was deleted during the runs, since no ping was {{dsk['retention_h']:g}} hours old. Kept for {{dsk['retention_h']:g}} hours, {{n0(n['drivers_base'])}} drivers' pings take about {{dsk['gib_at_base_full_retention']:.0f}} GiB per node. At the rush-hour rate held for {{dsk['retention_h']:g}} hours they would take about {{dsk['gib_at_rush_full_retention']:.0f}} GiB. Size each node's drive for the peak rate times the retention, with headroom, or set a size limit on the topic as well.

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud {{dep['tier']}} deployment on Google Cloud ({{dep['region']}}) with three {{dep['node_size']}} nodes running {{dep['server']}} {{dep['server_version']}}, {{dep['node_vcpu']}} vCPU each, on a {{dep['node_disk_gb']}} GB network drive, every record replicated to all three. The application ran on its own Google Cloud VM ({{env['client_machine']}}) in the same region, written in Python {{env['python']}} with the Laser SDK for Python {{env['laser_sdk']}}: location gateways that receive the driver apps' pings, and the dispatch service.

- **Pings.** Each online driver sends a 128-byte GPS ping every {{n['ping_interval_s']:g}} seconds. Gateways write it to a `pings` topic with {{env['partitions']}} partitions, keyed by driver, kept for {{dsk['retention_h']:g}} hours. A gateway sends a batch at {{n0(env['max_batch'])}} pings or {{env['linger_ms']:g}} ms.
- **Dispatch.** {{env['dispatchers']}} processes, each reading one partition and storing its position on the cluster every {{env['commit_ms'] / 1000:g}} s; it also matches ride requests to the nearest driver.
- **What was measured and checked.** Each ping is stamped when it is created and when dispatch has applied it, both on the application VM. Each ping carries a number, so dispatch checks every driver's pings arrive in order with no gap; at the end every driver's position is compared with the last ping that driver sent.
- **Rates and faults.** {{n0(n['drivers_base'])}} drivers online, then {{n0(n['drivers_rush'])}} for {{env['rush_for'] // 60}} minutes of rush hour, below the {{n0(rmp['held_max_drivers'])}} drivers the ramp (section 4, run first) held. Every dispatch process was killed at minute {{env['restart_at'] // 60}}, and rush hour was read back at minute {{n['per_run'][0]['replay']['started_s'] // 60:.0f}}.
- **Runs.** Two full runs with the same settings, [`run-1`](results/cloud-dispatch/run-1/) and [`run-2`](results/cloud-dispatch/run-2/); every number quoted holds in both. Two earlier full runs with the same settings were voided because of bugs in the test's own checks, not in what it measured: in one, the final position check also counted the {{n0(r['drivers_offline_not_held'][0])}} drivers that went offline when rush hour ended, which dispatch does not rebuild after a restart; in the other, the pings one dispatch process read again after the restart were counted as repeats instead of re-reads. Their files are in [`results/cloud-dispatch/voided/`](results/cloud-dispatch/voided/), and [`results/RUNS.md`](results/RUNS.md) lists every run.

## Why every ping reaches dispatch in order on LaserData

> - **Per-partition ordering.** A driver's pings go to one partition, and Laser Streams stores and returns a partition in the order it was written, so dispatch applies each driver's pings in the order they were sent: 0 of {{n0(n['pings_total'])}} pings out of order or with a gap, in both runs.
> - **Consumer positions stored on the server.** Each dispatch process stored its position on the cluster, so after every process was killed it resumed from there: no ping lost, and new pings applied again within {{r['down_s_max'] + r['live_s_max']:.1f}} s of the kill.
> - **Seek by timestamp.** Any reader can start from a point in time. The restarted service rebuilt all {{n0(r['drivers_online_min'])}} online drivers from the last {{env['rebuild_s']:g}} seconds of pings, and a replay read the {{rp['window_min']}}-minute rush hour back in {{rp['seconds_max']:.0f}} s with none missing or repeated, while live p99 stayed at {{ms(p99['during-replay'])}}.
> - **Replication across three nodes.** Every partition is replicated to all three nodes; through rush hour, the restart and the replay none was under-replicated, none fell below quorum and no server restarted.

For teams running dispatch, fleet tracking or ETA services, the stream can hold both the live feed and the state behind it: positions come back from stored offsets and recent pings, and a past rush hour stays readable for model checks without a second store. On three Large nodes, {{rmp['held_max_drivers']:,}} drivers online ({{rmp['held_max_pings_per_s']:,}} pings/s) used at most {{rmp['server_cpu_max_pct']:.0f}}% of one core per node, so in these runs the headroom was on the cluster and the ceiling was in the application.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
cloud/one-vm.sh run ramp
DRIVERS={{n['drivers_base']}} RUSH_X={{rush_x:g}} cloud/one-vm.sh run run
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
