# How LaserData turned app events into offers and push notifications within a second, through a campaign burst and a service restart

LaserData analysed 2,261 public issues from other open-source streaming projects and found about 376 where actions fire late, twice or not at all, often after a restart. On LaserData Cloud, every offer and push fired once, within a second through a 3× campaign burst, and a killed service was back on time within seconds.

> **Across two 20-minute runs and 11,519,955 app events, LaserData delivered every one of 949,043 expected offers, pushes and segment updates with a p99 of at most 146 ms from event to action, including a 3× campaign burst.** None were missing, received twice or spurious through 4 trigger-service kills, each restarted service was back inside the one-second budget within 9 s, and no server node went above 14.9% of one core during the burst.

![Four panels, one per test: p99 time from app event to action in each phase of the run against the one-second budget; every expected action received; seconds until each killed trigger service's users were back inside the budget; and p99 at each ramp rate against the budget](results/cloud/figures/blog-triggers-overview.svg)

*Each panel is one test, drawn against what it had to meet: the dashed line is the one-second budget, and "expected" is what an offline replay of the rules fired. Panels 1 to 3 and the server line come from `rep-2-full`, panel 4 from the ramp `rep-1-ramp`; the text quotes the worse of the two full runs.*

## The problem: triggers that fire late, twice, or not at all

LaserData analysed 1,041 GitHub issues and 1,220 Hacker News comments about consumer lag and latency spikes, duplicated or lost records, and state lost or slow to rebuild after a restart in other open-source streaming projects; about 376 of them describe these problems. The three most common problems found were:

- **Events that reach the trigger service late.** An offer is worth sending while the user is still in the session, so the action has a deadline of about a second. Reports describe consumer lag, delivery that takes many seconds, and consumers that stall while records wait.
- **Actions fired twice or not at all after a restart.** A trigger service that stops between sending an action and storing its position reads those events again and sends the push a second time; one that stores its position first and then stops loses the action. Reports describe records processed twice after a restart or rebalance, and records lost.
- **Per-user state lost when the service restarts.** Rules such as "third view of the same product in five minutes" need each user's recent events. Kept only in memory, that state starts empty after a restart, so rules fire late or not at all until it fills again. A few reports describe state stores that are lost or slow to restore after a restart.

## Results at a glance

> **Actions inside a one-second budget on a production cluster.** These results come from streaming 11,519,955 app events from 1,000,000 users through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

- **p99 of at most 146 ms through a 3× campaign burst** (4,000 → 12,000 events/s for 120 s), and at most 105 ms at the sustained rate; p99.9 at most 154 ms in the burst. Apart from the users of a restarting trigger service, no action took longer than 312 ms.
- **Every expected action delivered once.** 949,043 offers, pushes and segment updates, checked against an offline replay of the rules over every acknowledged event: none missing, none repeated, none spurious.
- **A killed trigger service was back inside the budget within 9 s,** 5 s of which was the time to start it again. It rebuilt the state of up to 22,317 users from the stream in at most 3.43 s.
- **The other users' actions stayed on time during each restart:** the other partitions' p99 stayed at most 131 ms in every second of the minute after each kill.
- **p99 at most 146 ms at every ramp step up to 16,000 events/s**, 4× the sustained rate, with every expected action delivered once.
- **Server CPU at a median of 7.0% of one core per node**, at most 14.9% during the burst, with every partition fully replicated on all three nodes.

## 1. Event-to-action time through a 3× campaign burst

Events ran at 4,000 per second, then 12,000 per second for 120 seconds, then 4,000 again.

![Three panels on one timeline: app events written per second with the 3x burst, actions fired per second rising with it, and the per-second p99 and median time from event to action staying near 100 ms, far under the one-second budget, apart from the restarted partition's catch-up after each kill](results/cloud/figures/blog-triggers-flow.svg)

*Read top to bottom: events go in (top), the rules fire actions (middle), and each action's time from event to push and offer service is plotted per second on a log scale (bottom), against the dashed one-second budget. The amber band is the burst and the red dashed lines are the two trigger-service kills; the amber spikes are the restarted partition catching up, covered in section 3. Run `rep-2-full`.*

**p99 stayed at most 146 ms through a 3× burst to 12,000 events/s, against a one-second budget.** For an engagement app, an offer or push sent this fast lands while the user is still in the session, even when a campaign triples traffic. The median was 100 ms during the burst and 81 ms at the sustained rate; p99 was at most 146 ms during the burst, 105 ms before it and 105 ms after it. p99.9 was at most 154 ms during the burst and 112 ms outside it.

![Horizontal bars per phase: median time of the hop from event to trigger service and the hop from action to push and offer service, with the end-to-end p99 and p99.9 marked; p99 at most 146 ms](results/cloud/figures/blog-triggers-latency.svg)

*Each bar is a phase's median, split into its two hops; the white and amber ticks are the end-to-end p99 and p99.9, labelled on the right. The dotted line is the 50 ms a send may wait to fill its batch. Run `rep-2-full`.*

**Most of each hop's time is the 50 ms batching wait, a setting of the application.** Event to trigger service: p99 at most 96 ms during the burst; action to push and offer service: p99 at most 53 ms. Each hop includes the 50 ms a send may wait to fill its batch, which trades a little latency for fewer, larger writes: the app events went out as about 110 batches a second, 43.6 events each on average.

## 2. Every expected action delivered once, checked against an offline replay

![Bars per rule: offers, pushes and segment updates expected by the offline replay and received by the push and offer service, equal for every rule, with zero missing, zero received twice and zero spurious](results/cloud/figures/blog-triggers-actions.svg)

*Grey bars are the actions an offline replay of every acknowledged event expected, green bars the actions the push and offer service received; the boxes on the right count the actions that were missing, received twice or not expected. Run `rep-2-full`; `rep-3-full` matched as well.*

**Received actions matched the ground truth exactly.** No user got the same push twice or missed an offer the rules owed them. Across both runs, 949,043 actions were expected: 752,103 offers, 144,192 pushes and 52,748 segment updates. The push and offer service received every one once: none was missing, none arrived twice, and none was an action the rules would not have fired. It does not drop repeats, so any action written twice to the `actions` topic would have been received twice and counted.

**Per-user order made the rules exact.** A user's events are read in order from one partition, so every rule saw every earlier event from that user, including during the burst and after each restart.

## 3. A trigger service killed mid-run, resuming from its stored offset

![Two panels, one per kill: the restarted partition's slowest action each second rises while the service is down and its state is rebuilt, then drops back under the one-second budget; the other partitions' p99 stays near 100 ms](results/cloud/figures/blog-triggers-restart.svg)

*Each panel is one kill, on a log scale. The red band is the time the service was down, the teal band the state rebuild, and the dotted green line the first second whose events were all acted on inside the dashed one-second budget. The green line is the restarted partition's slowest action each second, the blue line the other partitions' p99. Run `rep-2-full`.*

At minutes 12 and 16, the trigger service for one partition was killed with no warning (SIGKILL: no shutdown, nothing stored, queued actions lost) and started again 5 s later, as a supervisor would.

**It resumed where it stopped.** On start it read its stored offset from the cluster and the last action it had written, then read its partition back from 5 minutes before that offset, by timestamp, to rebuild every user's state: up to 341,549 events and 22,317 users in at most 3.43 s. The topic itself held the state, so there was no separate store to restore. It wrote actions only for events after the last one it had sent, so nothing was sent twice and nothing was skipped. This path ran at every restart: each restarted service found its last action 47 to 564 events past its stored offset, and did not resend the 112 actions, across all restarts, that it had already sent.

**Its users' actions were back inside the budget within 9 s of the kill,** 5 s of which was the time to start the service again. Actions for events created while it was down waited until it was back, then caught up.

**Other users were not affected.** The other partitions' p99 stayed at most 131 ms in every second of the minute after each kill. The rebuild is the trigger service's busiest moment: each Python trigger-service process peaked at 145 MiB of memory and 97% of one core, measured from the operating system once a second, while no server node went above 32.2% of one core in either run.

## 4. Event-to-action time from 2,000 to 16,000 events/s

![Median, p99 and p99.9 event-to-action time at each event rate of the ramp, from 2,000 to 16,000 per second, each labelled, on a log scale against the one-second budget](results/cloud/figures/blog-triggers-ramp.svg)

*Each column is one two-minute step of ramp `rep-1-ramp`, and every step that ran is shown: the dots are the median (cyan), p99 (green) and p99.9 (amber), with their values beside them, on a log scale against the dashed one-second budget.*

**p99 stayed at most 146 ms at every step up to 16,000 events/s, 4× the full runs' sustained rate.** 16,000 events/s was the highest step run and did not reach the cluster's limit; every expected action was delivered once. Traffic at 4× the sustained rate stayed well inside the one-second budget on three Large nodes.

## 5. The LaserData Cloud server through the burst and the restarts

![Laser Streams server CPU per node for the three LaserData Cloud nodes on one timeline, steady at about 7.0% of one core, with the campaign burst shaded and both trigger-service kills marked](results/cloud/figures/blog-triggers-server.svg)

*Each line is one node's Laser Streams CPU, as a share of one core, from the LaserData Cloud console. The shaded band is the burst and the dashed red lines are the two trigger-service kills, on the console's clock. Run `rep-2-full`.*

**Server CPU ran at a median of 7.0% of one core per node and at most 14.9% during the 3× burst.** The highest single reading in either run was 32.2%. Each Large node has 4 vCPU, so the burst used a small part of the cluster's CPU, leaving headroom for more traffic or more services on the same cluster.

**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated, none fell below quorum and no server restarted.

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes running Laser Streams 0.10.4, 4 vCPU each, on a 100 GB network drive, every record replicated to all three. The application ran on its own Google Cloud VM (n2-standard-16) in the same region: the app backends that write events, the trigger service, and the push and offer service that acts on each action, all in Python 3.12.3 with the Laser SDK 0.9.1.

How each run was set up and checked:

- **App events keyed by user.** 200-byte events (session start, product view, add-to-cart, purchase) from 1,000,000 users, written by user to 6 partitions of an `app-events` topic, so each user's events are read in order.
- **Three rules on each user's last 5 minutes.** An offer on the third view of the same product, a push on the third add-to-cart with no purchase, and a segment update when spend passes $200. The trigger service writes each action to an `actions` topic that the push and offer service reads.
- **Production client settings.** Sends go out at 100 records or after 50 ms. The trigger service stores its offset on the cluster every second, only up to events whose actions are acknowledged. Both topics keep 24 hours of records.
- **Event-to-action time on one clock.** Each event is stamped when the app creates it and its action when the push and offer service reads it, both on the application VM, so the time covers both replicated writes, both reads and the rules.
- **Every action checked against a ground truth.** After each run, every acknowledged event is replayed offline through the same rules in each user's order, and the actions received must match it exactly.
- **Rates and faults.** 4,000 events/s for 20 minutes, a quarter of the highest ramp step, with a 3× burst to 12,000/s for 120 s at minute 6 and trigger-service kills at minutes 12 and 16. These rates are test settings for this cluster size, not throughput limits.
- **Restart catch-up reported on its own.** The per-phase numbers leave out a restarted partition from 5 s before its kill until its slowest action is back under 300 ms for 30 s in a row; section 3 reports that catch-up.
- **Runs.** The ramp is `rep-1-ramp`; the two full runs are `rep-2-full` and `rep-3-full`, same settings, and numbers quoted are the worse of the two. An earlier full run, `rep-1-full`, passed every check but is not used: its trigger service rebuilt state by reading one record at a time. The trigger service now rebuilds with the Laser SDK's paged replay read, 5,000 records a page, and `rep-2-full` and `rep-3-full` ran with that change on the same cluster.

## Why actions stay on time and fire once on LaserData

> - **Per-partition order.** Events are written by user id to one of 6 partitions and read back in order, so every rule saw every earlier event from that user: all 949,043 actions matched the offline replay.
> - **Consumer offsets stored on the server.** The trigger service stored its position on the cluster only after its actions were acknowledged, and each of the 4 killed services resumed from it with nothing skipped.
> - **Reads by timestamp and from the last record.** A restarted service read its partition back from 5 minutes before its offset, rebuilding up to 22,317 users in at most 3.43 s, and read the last action it wrote, so it held back the 112 actions it had already sent.
> - **Replication across three nodes.** Every record was replicated to all three Large nodes, and through the burst and the 4 kills no partition was under-replicated or below quorum.
> - **Batch writes.** The Laser SDK writes up to 100 records in one send, so 4,000 to 12,000 events/s reached the cluster as about 110 batches a second on average.
> - **A Rust server.** Laser Streams is written in Rust, so there is no garbage-collection pause to size for.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU and replication health in section 5 come from the deployment's Monitor page, recorded through each run.

For teams running engagement triggers, the stream can double as the trigger service's state store: a restarted service rebuilt its users from the topic in seconds, with no separate database to back up or restore. Once-only actions came from the trigger service using two server features, stored offsets and reading back the last record, with no separate deduplication store. And on three Large nodes the server stayed at a median of 7.0% of one core per node, leaving headroom on the cluster for higher rates or more services.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
cloud/one-vm.sh run ramp               # event-to-action time at rising rates
RATE=4000 BURST_X=3 cloud/one-vm.sh run full 1
cloud/one-vm.sh down                   # delete the VM
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run [`cloud/console_recorder.js`](cloud/console_recorder.js) in that tab, as its header explains.

## Files

| Path | What it is |
|---|---|
| [`triggers/events.py`](triggers/events.py) | app backends: create the topics, write session-shaped events keyed by user, log every acknowledged event |
| [`triggers/trigger.py`](triggers/trigger.py) | the trigger service: per-user state, rules, actions, offset storing and the restart rebuild |
| [`triggers/rules.py`](triggers/rules.py) | the three rules, shared by the trigger service and the ground truth |
| [`triggers/app.py`](triggers/app.py) | the push and offer service: reads actions, measures event-to-action time, records every action |
| [`triggers/chaos.py`](triggers/chaos.py) | kills the trigger service on schedule |
| [`triggers/report.py`](triggers/report.py), [`hist.py`](triggers/hist.py) | ground truth, checks, latency per phase and per partition, restart catch-up |
| [`triggers/common.py`](triggers/common.py), [`sampler.py`](triggers/sampler.py), [`schema.py`](triggers/schema.py), [`smoke.py`](triggers/smoke.py) | shared helpers, records, the once-a-second memory and CPU sampler, connection check |
| [`run.sh`](run.sh) | runs one test on the application VM |
| [`cloud/one-vm.sh`](cloud/one-vm.sh) | creates the application VM, runs a test, fetches results, deletes the VM |
| [`cloud/server_figures.py`](cloud/server_figures.py) | the server chart (CPU per node, burst shaded, kills marked, replication health) from the run's `console.csv` |
| [`cloud/triggers_figures.py`](cloud/triggers_figures.py), [`render_readme.py`](cloud/render_readme.py), [`README.template.md`](cloud/README.template.md) | the charts and this page, from the results |
| [`results/cloud/`](results/cloud/) | the ramp (`rep-1-ramp`), the two runs (`rep-2-full`, `rep-3-full`), the earlier run not used (`rep-1-full`) and the charts (`figures/`); [`RUNS.md`](results/cloud/RUNS.md) maps each folder |
| [`analysis/`](analysis/) | the issue analysis and its method ([`README.md`](analysis/README.md)): queries, keyword hits, deduplicated hits and the hand-classified sample |
