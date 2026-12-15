# How LaserData stored one event for every saved order, through 7 million orders and repeated crashes

LaserData analysed {{f"{issues_analysed:,}"}} public issues from other open-source streaming projects and found about {{f"{issues_on_topic:,}"}} where an event is lost after the database commit or stored twice on a retry. On LaserData Cloud, every committed order was stored as one event, none missing and none twice, through repeated relay, application and network failures.

> **Every saved order reached the stream once: LaserData stored all {{f"{c['verify']['orders_committed']:,}"}} committed orders as one event each, with none missing and no second copy, through {{f['relay_exits']}} relay crashes, {{f['writer_exits']}} application crashes and {{f['network_drops']}} network drops, and the other run ended the same way.** {{f['relay_exits_aborted_after_send']}} of those relay crashes came right after LaserData had stored a batch and before the relay could record it. After each restart the relay sent its unfinished batches again; LaserData already held {{f"{f['batches_resent_already_stored']:,}"}} of the {{f"{f['batches_resent']:,}"}} batches it resent, returned each one's first offset and did not store it a second time.

![Results across the four tests. 1, relay and application crashes: {{f"{c['verify']['orders_committed']:,}"}} orders committed and {{f"{c['verify']['stored_in_topic']:,}"}} stored once, {{c['verify']['missing']}} missing, {{c['verify']['stored_in_topic'] - c['verify']['orders_committed']}} extra copies. 2, network drops: {{f"{c['verify']['events_distinct']:,}"}} orders received by the consumer, {{c['verify']['orders_committed'] - c['verify']['events_distinct']}} lost. 3, publish delay: {{f"{s['verify']['publish_delay_ms']['p50']:.1f}"}} ms median, {{f"{s['verify']['publish_delay_ms']['p90']:.1f}"}} ms for 9 in 10 orders. 4, server: CPU {{f"{srv['cpu_median_pct']:g}"}}% median and {{f"{srv['cpu_max_pct']:g}"}}% highest of one core, {{srv['under_replicated_max']}} under-replicated partitions, {{srv['below_quorum_max']}} below quorum, {{srv['restarts']}} restarts](results/cloud-large-3node/figures/blog-outbox-glance.svg)

*One panel per test below. In panels 1 and 2, equal bars mean every committed order was stored once and received; panel 4's dashed line is one full CPU core.*

## The problem: database saved, event never published

LaserData analysed {{issues_sentence_long}}. These come from public trackers and discussions, not LaserData's. The three most common problems found were:

- **The process dies between the database commit and the publish.** The order is saved, but its event is never sent and nothing sends it later, so downstream services such as billing, shipping and email never hear about the order. This is the most discussed case.
- **Events waiting in the client are lost on a crash, restart or disconnect.** The application hands the event to a producer, which holds it in memory until it is sent. When the process restarts, the connection drops for too long or the send times out, those events are gone.
- **A retried publish stores the event twice.** When an acknowledgement is lost, the producer or the relay sends the event again, and the stream holds two copies. A payment, a shipment or an email can then happen twice.

## 1. Every committed order was stored as one event through relay and application crashes

While 7 million orders were written, the relay was killed every 20 to 60 seconds and made to crash right after LaserData stored a batch, and application writers were killed in the middle of their transactions.

![Bar chart of faults injected and their outcome: relay crashed right after LaserData stored a batch {{f['relay_exits_aborted_after_send']}} times, relay killed while running {{f['relay_exits_killed']}} times, writers killed {{f['writer_exits']}} times, network dropped {{f['network_drops']}} times; {{f['batches_resent']}} unfinished batches sent again after a restart, {{f['batches_resent_already_stored']}} of which LaserData already held and answered with the original offset; 0 extra copies stored; 0 committed orders without an event](results/cloud-large-3node/figures/blog-outbox-faults.svg)

*Red and amber bars are the faults injected in run 2, counted from the processes that exited; cyan bars are the batches a restarted relay sent again; the two green rows, both zero, are what the topic ended up with.*

**Zero committed orders without an event, and zero extra copies stored.** All {{f"{c['verify']['orders_committed']:,}"}} committed orders were stored as one event each, and none of the {{f"{c['verify']['orders_rolled_back']:,}"}} rolled-back orders produced one. In both runs, the topic held exactly as many messages as there were committed orders, and the batch offsets followed one another with no gap and no overlap. For the billing, shipping or email services reading the topic, every saved order is there and no retry has added a second copy.

**Resent batches were stored once.** A restarted relay sends the unfinished batch of each partition again, with the same producer id, epoch and sequence: {{f['batches_resent']}} batches after {{f['relay_exits']}} relay crashes in this run. {{f['batches_resent_already_stored']}} of those batches had already been stored before the crash. LaserData answered each with the offset of the first write and did not store a second copy. The other run behaved the same way ({{f1['batches_resent_already_stored']}} of {{f1['batches_resent']}} resent batches, after {{f1['relay_exits']}} relay crashes). A relay can therefore crash at any point and simply resend what it had not recorded, with no deduplication store of its own.

**Crashed writers lost nothing.** A writer killed mid-transaction left no order and no event behind. It resumed after its last committed order, and the order it was writing was written again in a new transaction.

## 2. Network drops between the application and the cluster

During the same runs, the network between the application VM and the cluster was dropped {{min(f1['network_drops'], f['network_drops'])}} to {{max(f1['network_drops'], f['network_drops'])}} times, for 10 to 30 seconds each time, dropping every connection.

![Orders committed while the network to the cluster was down, per drop: {{', '.join(f"{n:,}" for n in c['drop_orders'])}}; all stored once; {{c['verify']['missing']}} lost, {{c['verify']['stored_in_topic'] - c['verify']['orders_committed']}} stored twice, {{c['verify']['relay_send_retries']}} sends retried, consumer received all {{f"{c['verify']['events_distinct']:,}"}} orders](results/cloud-large-3node/figures/blog-outbox-network.svg)

*Each bar is one network drop in run 2: its length in seconds and the orders the application committed while the cluster was unreachable. Those orders waited in the outbox and were published once the network returned.*

**No event lost or stored twice across {{min(f1['network_drops'], f['network_drops'])}} to {{max(f1['network_drops'], f['network_drops'])}} network drops per run.** Sends caught in a drop had an unknown outcome. The relay sent the same batch again once the network returned ({{c['verify']['relay_send_retries']}} retried sends in this run), LaserData stored each batch once, and the consumer received every order. The application kept taking orders while the cluster was unreachable, so a network outage delays events but does not lose or duplicate them.

**The topic held one copy of every event; a consumer restarted during a network drop received {{c['repeats_received']}} of them a second time and skipped them by order id.** Delivery to a consumer is at least once. During a network drop the consumer heard nothing for 30 seconds and was restarted ({{c1['consumer_rebuilds']}} and {{c['consumer_rebuilds']}} times in the two runs), and it resumed from the last read position it had stored, so events it had handled after that position arrived again. In run 2, where the consumer logged when each repeat arrived, all {{c['repeats_received']}} came together about a minute after the first restart, and the runs without a consumer restart received none. The topic still held one copy of each event. The consumer keeps the order ids it has processed and skips a repeat, which is what any service that charges, ships or emails on an event should do, keyed by the order id.

## 3. Publish delay from commit to acknowledged event

With nothing failing, the relay published 7 million orders at {{f"{s['env']['rate']:,}"}} orders per second.

**Median {{f"{s['verify']['publish_delay_ms']['p50']:.1f}"}} ms from database commit to acknowledged event, at {{f"{s['env']['rate']:,}"}} orders per second.** The delay from the order's database transaction to LaserData acknowledging its event was {{f"{min(s1['verify']['publish_delay_ms']['p50'], s['verify']['publish_delay_ms']['p50']):.1f}"}} to {{f"{max(s1['verify']['publish_delay_ms']['p50'], s['verify']['publish_delay_ms']['p50']):.1f}"}} ms at the median and {{f"{min(s1['verify']['publish_delay_ms']['p90'], s['verify']['publish_delay_ms']['p90']):.1f}"}} to {{f"{max(s1['verify']['publish_delay_ms']['p90'], s['verify']['publish_delay_ms']['p90']):.1f}"}} ms for 9 in 10 orders across the two runs. That includes the relay claiming the row in PostgreSQL, sending its batch to a topic with `persisted` durability, and receiving the acknowledgement, so the event is stored and ready for downstream services tens of milliseconds after the order is saved, with the outbox's extra database round trips included.

![Bar chart: delay from the order's transaction to LaserData acknowledging its event, {{f"{s['verify']['publish_delay_ms']['p50']:.1f}"}} ms typical and {{f"{s['verify']['publish_delay_ms']['p90']:.1f}"}} ms for 9 in 10 orders](results/cloud-large-3node/figures/blog-outbox-delay.svg)

*Bar height is the delay from the order's database commit to LaserData's acknowledgement, measured on the application VM over {{f"{s['verify']['orders_committed']:,}"}} orders: the median, and the delay 9 in 10 orders stayed under.*

**The relay peaked at {{f"{max(s1['relay_peak_mib'], s['relay_peak_mib']):.1f}"}} MiB of memory while publishing {{f"{s['env']['rate']:,}"}} orders per second.** Measured once a second from the operating system; small enough to run on the database host.

## 4. The LaserData Cloud server through every crash

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU, mostly between 5% and 20% of one core, and disk used rising steadily as orders are stored, with every relay crash, application crash and network drop marked](results/cloud-large-3node/figures/blog-outbox-server.svg)

*Each line is one LaserData Cloud node in run 2, from the LaserData Cloud console. Shaded bars are network drops; ticks under the CPU panel are relay (red) and application (cyan) crashes. The disk lines lie on top of each other because every event is replicated to all three nodes.*

**Every partition stayed fully replicated and in quorum on all three nodes, with no server restart.** Through {{srv['faults']['relay crashed']}} relay crashes, {{srv['faults']['application crashed']}} application crashes and {{srv['faults']['network to cluster dropped']}} network drops in the run shown, and {{srv1['faults']['relay crashed']}}, {{srv1['faults']['application crashed']}} and {{srv1['faults']['network to cluster dropped']}} in run 1, all three nodes kept every partition fully replicated ({{max(srv['under_replicated_max'], srv1['under_replicated_max'])}} under-replicated), none fell below quorum and no server restarted. Client failures stayed on the client side; the cluster kept storing and replicating the events that arrived.

**Server CPU held a median of {{f"{srv['cpu_median_pct']:g}"}}% of one core per node, {{f"{srv['cpu_max_pct']:g}"}}% at the highest reading, while storing {{f"{c['env']['rate']:,}"}} orders per second.** Each Large node has 4 vCPU, so the server used a small part of the cluster's CPU throughout the run. Disk grew steadily with the stored events, at most {{f"{disk_max:.2f}"}} GiB per node over a run, the same on all three nodes because every event is replicated to each of them.

## How we measured

The setup mirrors a production deployment:

- **Cluster.** LaserData Cloud Standard on Google Cloud ({{c['env']['cluster_region'].split('.')[0]}}), three Large nodes with 4 vCPU and a 100 GB network drive each, running Laser Streams server 0.10.4 (the version the LaserData Cloud console reports).
- **Application VM.** One Google Cloud VM ({{c['env']['client_machine']}}) in the same region, with PostgreSQL {{c['env']['postgres'].split()[0]}} on the same VM. {{c['env']['writers']}} Python writers insert each order and its 1 KiB event into an `outbox` table in one transaction, {{f"{c['env']['rate']:,}"}} orders per second in total; {{f"{c['env']['rollback_pct']:g}"}}% roll back on purpose.
- **Relay.** Rust, Laser SDK {{rust_sdk}} for Rust. It claims outbox rows into numbered batches of up to {{c['env']['batch']}}, sends each to a {{c['env']['partitions']}}-partition topic (`persisted` durability, no expiry) with its producer id, epoch and sequence, then marks the batch published.
- **Consumer.** One Python consumer on the Laser SDK {{c['env']['laser_sdk_python']}} for Python, handling each order id once.
- **Volumes and runs.** {{f"{c['verify']['orders_attempted']:,}"}} orders per run; each test ran twice. The charts come from run 2, which recorded the most detail.
- **Faults.** Relay killed every 20 to 60 seconds or made to crash right after a send, writers killed mid-transaction, network to the cluster dropped for 10 to 30 seconds. Crashes are counted from the processes that actually exited; {{f1['relay_kill_noops'] + f['relay_kill_noops']}} scheduled relay kills found the relay already down and are not counted.
- **Checks.** Every committed order has exactly one outbox row; the topic holds exactly as many messages as committed orders; batch offsets follow one another with no gap or overlap in every partition; the consumer receives every committed order and no rolled-back one. Events received a second time are counted separately.
- **Rescored run.** In both runs every stored and received check passed. Run 1 of the crash test was written by an earlier check script that also had a "no duplicate event received" check, which failed on the consumer's {{c1['repeats_received']}} repeats; both runs are now scored the same way from their raw result files.

The relay's send:

```rust
// The batch was recorded in PostgreSQL before this send, with its epoch and first sequence.
let producer = BatchProducer::new(producer_id, batch.epoch, batch.base_seq).expect("producer within limits");
let reply = laser.client()
    .send_producer_messages(&stream, &topic, partition, producer, &mut messages)
    .await?;
// A resend of the same batch gets the offset of its first write, so it is never stored twice.
let first_offset = reply.confirmations[0].base_offset;
```

## What to size for in production

- **Topic disk.** The topic in this test had no expiry and no size limit, so nothing bounds its disk: each run added about {{f"{disk_max:.1f}"}} GiB per node for {{f"{c['verify']['orders_committed'] / 1e6:.1f}"}} million 1 KiB events. Set a message expiry or a topic size limit that covers how far back consumers may need to replay, and size each node's drive for it.
- **Outbox table.** Published rows stay in the `outbox` table here, so it grows with every order. Delete or partition-drop rows once they are published. While the relay or the cluster is unreachable, unpublished rows also wait there, so size the database for the longest outage you plan to ride out.
- **Consumer repeats.** Handle each event once by its order id (or another business key), since a restarted consumer receives events after its last stored read position again.

## Why every saved order becomes one stored event on LaserData

The outbox row is part of the order's transaction, so the order and its event are saved together. From there, these LaserData features carried each event into the stream once:

> - **Idempotent producers on every partition.** Laser Streams keeps the last five batches of each producer on each partition. A batch sent again gets the offset of its first write and is not stored a second time, also after a reconnect or a new session, as {{f"{f1['batches_resent_already_stored'] + f['batches_resent_already_stored']:,}"}} resent batches across the two runs showed. A producer stays known for 24 hours after its last batch, and a partition keeps up to 4,096 producers.
> - **Producer identity set by the application.** The Laser SDK for Rust lets the relay send with its own producer id, epoch and sequence, which it keeps in PostgreSQL with the outbox. Each of the {{f['relay_restarts_that_resent']}} relay restarts that resent batches in run 2 did so under the same identity, so the server recognised them.
> - **Sequential offsets in each partition.** Each partition is an append-only log that gives every stored batch the next offsets, so one copy per order can be checked directly: {{f"{c['verify']['batches']:,}"}} acknowledged batches in run 2 followed one another with no gap or overlap.
> - **Replication across three nodes with quorum.** Every event was written to all three nodes: disk grew by the same amount on each, and no partition was under-replicated or below quorum through any crash or network drop.
> - **Read positions stored on the server.** After each of its {{c1['consumer_rebuilds'] + c['consumer_rebuilds']}} restarts across the two runs, the consumer resumed from the position it had stored on the server and received every committed order.
> - **Per-node monitoring in LaserData Cloud.** The CPU, disk and replication figures in section 4 come from the console's per-node metrics, recorded during the run.

For teams running an outbox, this moves retry deduplication into the stream: the relay can be a small process ({{f"{max(s1['relay_peak_mib'], s['relay_peak_mib']):.1f}"}} MiB here) that is restarted freely with no deduplication table of its own, and downstream services need only an order-id check for events read again after a consumer restart. On three Large nodes, a median server CPU of {{f"{srv['cpu_median_pct']:g}"}}% of one core while storing {{f"{c['env']['rate']:,}"}} orders per second leaves headroom on the same cluster.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your application VM's IP, and a Google Cloud project for the VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                      # application VM with PostgreSQL and the relay, next to your cluster
cloud/one-vm.sh run outbox-steady       # 7M orders through the outbox
cloud/one-vm.sh run outbox-chaos        # 7M orders while the relay, the writers and the network fail
cloud/one-vm.sh down                    # delete the VM
```

The per-run results (`verify.json`, `timeline.csv`, the relay's event log and the once-a-second samples) are in [results/cloud-large-3node](results/cloud-large-3node); [RUNS.md](results/RUNS.md) maps each folder to its run. If you run it on your own cluster, share your results (node size, partition count and region) with a pull request to [this folder](./).

## Files

| Path | What it is |
|---|---|
| `outbox/schema.sql` | orders, outbox, and the relay's producer and batch tables |
| `outbox/writer.py` | the application: each order and its event in one transaction |
| `relay/` | the outbox relay (Rust, Laser SDK {{rust_sdk}} for Rust) |
| `outbox/consumer.py` | reads every event and records each order id (Python, Laser SDK {{c['env']['laser_sdk_python']}} for Python) |
| `outbox/chaos.py` | runs the writers and the relay; kills them and drops the network |
| `outbox/verify.py` | checks what the cluster stored and what the consumer received; publish delay; per-second timeline |
| `outbox/faults.py` | counts crashes, network drops and resends from the run's event logs |
| `outbox/common.py`, `sampler.py` | shared helpers and the once-a-second memory and CPU sampler |
| `run.sh`, `cloud/one-vm.sh` | one test on the application VM; VM lifecycle |
| `cloud/blog_figures.py` | the blog's charts (SVG) and `numbers.json`, from the results folders |
| `cloud/server_figures.py` | the server chart (CPU and disk per node, faults marked) and its numbers, from the run's `console.csv` |
| `cloud/render_readme.py`, `cloud/README.template.md` | this README, filled from the results files |
| `cloud/console_recorder.js` | records the console's per-node server metrics during a test |
| `analysis/` | how the public issues were collected, deduplicated and classified |
