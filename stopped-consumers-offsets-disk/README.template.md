# How LaserData kept every unread record through a two-hour stop

LaserData analysed {{issues_total}} public issues from other open-source streaming projects and found about {{issues_relevant}} where a stopped consumer loses its place or unread records, or the disk fills. On LaserData Cloud, a consumer group stopped for two hours resumed at its exact offset and read every record, none missing and none twice.

> **A consumer group on LaserData stopped for two hours, resumed at the next record on every partition and received all {{records}} records, none missing and none twice, in both runs.** Retention removed nothing the group had not read while {{during_stop_m}} million records arrived, disk was back within the topic's size limit {{back_min}} minutes after the group caught up, and server CPU stayed at most {{cpu_max}}% of one core per node with every record on all three nodes.

![Results of the three tests on LaserData Cloud, one panel per test, both runs: a consumer group stopped for two hours resumed at the next offset on both partitions in both runs, 0 missing and 0 received twice of {{records}} records, caught up in {{catch_up_min}} minutes; disk per node while stopped reached {{disk_resume}} GiB above its starting level and was back within the topic's limit {{back_min}} minutes after the group caught up; with no consumer group, disk peaked at {{ret_peak}} GiB, within the limit; server CPU at most {{cpu_max}}% of one core per node, 0 under-replicated partitions and 0 restarts](results/cloud-3node/figures-overview/blog-stopped-overview.svg)

*Panels 1 to 3 match the numbered sections below, with both runs; the fourth is the server through both stopped runs. The dashed line in panels 2 and 3 is the topic's 2 GiB size limit plus one 1 GiB segment being written per partition; amber bars are disk held for the stopped group.*

## The problem: stopped and slow consumers lose their place or fill the disk

LaserData analysed {{issues_total}} GitHub issues about offsets out of range, retention and disk space in other open-source streaming projects; about {{issues_relevant}} of them describe these problems. The three most common problems found were:

- **The log fills the broker disk.** Retained log data fills the drive, often because retention was raised to protect slow consumers or old data was not removed; brokers then stop accepting writes or crash, and the usual fixes are emergency retention cuts that delete data, or adding disk under pressure.
- **A stopped consumer's stored position expires or resets.** The broker drops a consumer group's stored offsets after a period with no commits, or the stored offset is out of range, so the consumer comes back with no position and starts from the oldest or the newest record, re-reading or skipping data.
- **Retention deletes records the consumer has not read yet.** Time or size retention runs regardless of consumer progress, so a consumer that falls behind by more than the retention window finds its position out of range and the records in between gone.

## 1. A consumer group stopped for two hours resumes at its exact stored offset

A consumer group read the topic live for {{before_min}} minutes, was stopped for two hours while the producer kept writing, then started again and caught up.

![Line chart over the run: the newest record written rises steadily to {{records}}; the consumer group's position follows it for the live read, stays flat at its stored offsets through the two-hour stop, resumes at the next record on both partitions and meets the newest record when the group catches up after the stop; the oldest record still on the topic stays at offset 0 through the whole stop and rises in steps only after the group has read past it; {{records}} of {{records}} records received, 0 missing, 0 received twice](results/cloud-3node/figures-rep-1/blog-stopped-offsets.svg)

*Records on the topic, both partitions added together, from the first run. The green line is the group's position: measured at the stop, at resume and when it caught up, and dotted while it read the backlog. The grey line is the oldest record still on the topic, from the server: it stays at offset 0 through the stop, so retention removed nothing the group had not read. Data: [rep-1-stopped](results/cloud-3node/rep-1-stopped/).*

**Resumed at the record after its stored offset on both partitions, in both runs.** A service stopped for a deploy or an incident picks up where it left off, with no offset reset and nothing skipped. When the group stopped in the first run, the server had stored offsets {{r1_stored_0}} and {{r1_stored_1}} for its two partitions. On resume, the first records it received were at offsets {{r1_first_0}} and {{r1_first_1}}. In the second run the stored offsets were {{r2_stored_0}} and {{r2_stored_1}}, and the first records received were {{r2_first_0}} and {{r2_first_1}}.

**The cluster stored every confirmed record, and the consumer received each one once.** In each run the cluster confirmed {{records}} records to the producer, and the consumer received all {{records}}, none missing and none twice: about {{before_stop_m}} million before the stop and the rest after it. Because the group stored its position after each poll it had handled and was stopped cleanly, nothing was delivered again. A consumer that is killed between handling a poll and storing its position receives that poll again on restart, as with any at-least-once delivery; this test's consumer would flag such repeats by record number, and an application skips them the same way, by a key it has already handled.

**Retention removed nothing the group had not read: the first available record stayed at offset 0 on both partitions through both two-hour stops.** The records written during the stop were older than the {{expiry_min}}-minute expiry and far larger than the {{max_topic_gib}} GiB limit, yet none was deleted. Laser Streams deletes old segments by age or size only up to the lowest offset a consumer or consumer group has stored on that partition, so a consumer that falls behind by more than the retention window still finds its position on the topic.

**Caught up in {{catch_up_min}} minutes, with consumer memory at most {{consumer_peak}} MiB.** One Python consumer process read the {{during_stop_m}} million records that arrived during the stop, plus the records that kept arriving at {{rate}}/s, in {{catch_up_min}} minutes across the two runs; that is the pace of this one reader, while server CPU stayed at most {{cpu_max}}% of one core per node.

## 2. Disk while the consumer group was stopped, and after it caught up

![Line chart: disk used per node grows steadily from 0 to about 16 GiB above its starting level while the consumer group is stopped for two hours, then drops in steps as the group reads, and stays below the 2 GiB topic size limit plus one 1 GiB active segment per partition from about two minutes after the group catches up](results/cloud-3node/figures-rep-1/blog-stopped-disk.svg)

*One line per node: disk used above its level at the start of the run, from the LaserData Cloud console, first run. The shaded band is the two-hour stop and the dashed line the topic's size limit plus one active segment per partition; the drop after the band is retention removing each segment the group has read. Data: [rep-1-stopped/console.csv](results/cloud-3node/rep-1-stopped/console.csv).*

**Disk held every unread record: {{disk_resume}} GiB per node above its starting level when the group resumed.** The expiry and the size limit both marked the oldest segments for deletion, but each of those segments ends above the offset the stopped group had stored, so the server kept them. With every record replicated to all three nodes, each node held the whole topic. Disk used on each node grew steadily through the stop, by {{growth}} GiB per hour of stop, {{disk_ratio}} times the size of the 1 KiB records written so far, including their indexes. While the group stays stopped, disk grows with the write rate times the length of the stop, which makes the disk a planned stop needs straightforward to size (see the planning notes below).

**Disk dropped as the group read, one segment at a time.** Each 1 GiB segment the group finished reading was older than the expiry, so retention removed it at its next pass, and disk came down in steps through the catch-up.

**Back within the topic's limit within {{back_min}} minutes of the group catching up.** From then on, disk on every node stayed below the {{max_topic_gib}} GiB limit plus one active segment per partition. The disk a stopped consumer holds is released on its own once it catches up, with no clean-up by an operator.

![Line chart: server CPU per node stays below about 15% of one core through the live read, the two-hour stop and the catch-up, with 0 under-replicated partitions, 0 below quorum and 0 server restarts](results/cloud-3node/figures-rep-1/blog-stopped-cpu.svg)

*One line per node, percent of one core, from the LaserData Cloud console, on the same timeline as the disk chart; the shaded band is the two-hour stop and the dashed line marks when the group caught up. Data: [rep-1-stopped/console.csv](results/cloud-3node/rep-1-stopped/console.csv).*

**Server CPU stayed at most {{cpu_max}}% of one core per node through both runs, with no under-replicated partitions and no restarts.** Holding a two-hour backlog and serving its catch-up read alongside live writes left the 4-vCPU nodes with headroom.

## 3. With no consumer group holding records, retention keeps disk within the limit

The same producer wrote to the same topic configuration for an hour, with no consumer group.

![Line chart: disk used per node rises to about 3.3 GiB above its starting level, drops to about 1.2 GiB when retention removes a segment, and repeats every 17 minutes, below the 2 GiB topic size limit plus one 1 GiB active segment per partition](results/cloud-3node/figures-rep-1/blog-retention-disk.svg)

*One line per node: disk used above its level at the start of the run, from the LaserData Cloud console. Each drop is retention removing the oldest segment; the dashed line is the topic's size limit plus one active segment per partition. Data: [rep-1-retention/console.csv](results/cloud-3node/rep-1-retention/console.csv).*

**Disk stayed within the topic's size limit for the whole run, peaking at {{ret_peak}} GiB per node.** With no group behind, retention keeps the topic to its configured size without an operator. That peak, above each node's starting level, is below the {{max_topic_gib}} GiB limit plus one active segment per partition, and disk fell back to about {{ret_low}} GiB each time retention removed the oldest segment. The first available record moved forward to offset {{ret_log_start}} on each partition as old segments were removed.

## How we measured

The setup mirrors a production deployment. The cluster was a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes, 4 vCPU each, a {{drive_gb}} GB network drive per node, and every record replicated to all three, running Laser Streams server {{server_version}} as the LaserData Cloud console reports it. The application ran on its own Google Cloud VM ({{client_machine}}) in the same region, using the Laser SDK {{laser_sdk}} for Python {{python}}.

How each run was set up and checked:

- **Retention on.** The topic had {{partitions}} partitions, message expiry of {{expiry_min}} minutes and a topic size limit of {{max_topic_gib}} GiB, with 1 GiB segments. Retention deletes whole sealed segments, so the disk a topic uses at its limit is the {{max_topic_gib}} GiB of sealed segments plus the segment each partition is writing, up to 1 GiB each.
- **A steady write rate.** One Laser SDK producer wrote 1 KiB records in batches of 100 at {{rate}} records/s for the whole run. This rate is a test setting, not a throughput limit.
- **Positions stored on the server.** The consumer was a Laser SDK group consumer that stores its position on the server after each poll it has handled. It was stopped cleanly, the way a service is stopped for a deploy.
- **Every record checked.** Each record carries a number. The consumer checks that none is missing and none arrives twice across its run before and after the stop, and that the first record after resume is the one after the position the server stored for its group on each partition. The producer counts the records the cluster confirmed.
- **Runs.** The stopped-consumer test ran twice on the same deployment ([rep-1-stopped](results/cloud-3node/rep-1-stopped/), [rep-2-stopped](results/cloud-3node/rep-2-stopped/)), with the same result; the section charts come from the first run. The retention-only run ([rep-1-retention](results/cloud-3node/rep-1-retention/)) was ended after {{ret_minutes}} minutes, once disk had repeated the same pattern for more than 30 minutes. A 10% trial and connection checks ran first ([cloud-3node-smoke](results/cloud-3node-smoke/)).
- **Where the numbers come from.** Client memory comes from a sampler on the application VM, once a second. Disk, CPU and replication health per node come from the LaserData Cloud console. [RUNS.md](results/RUNS.md) maps each results folder to this post.

## Why a stopped consumer loses nothing on LaserData

> - **Consumer group offsets stored on the server.** The group stored its position on the cluster after each poll it had handled, so after two hours it needed no saved position of its own: it resumed at offsets {{r1_first_0}} and {{r1_first_1}} against stored offsets {{r1_stored_0}} and {{r1_stored_1}} in the first run, and the same way in the second.
> - **Retention that waits for the slowest stored position.** Message expiry ({{expiry_min}} minutes) and the topic size limit ({{max_topic_gib}} GiB) delete old segments only up to the lowest offset a consumer or group has stored. The first available record stayed at offset 0 through both stops while {{during_stop_m}} million records arrived, and 0 records went missing.
> - **Retention by age and size when no group holds records.** With no consumer group, the same limits kept disk at most {{ret_peak}} GiB per node and moved the first available record forward to offset {{ret_log_start}} on each partition.
> - **Replication across three nodes.** Every record was replicated to all three nodes, with 0 under-replicated partitions, no node below quorum and no server restarts through both {{records}}-record runs.
> - **Per-node monitoring in LaserData Cloud.** The console showed disk, CPU and replication health for each node through the stop and the catch-up; every server chart in this post comes from it.

For teams that stop consumers for deploys, incidents or a nightly batch window, the stored position and the retention barrier mean a consumer that comes back resumes where it left off, with no records lost to retention and no offset reset to manage. On three Large nodes, server CPU stayed at most {{cpu_max}}% of one core per node through a {{during_stop_m}}-million-record catch-up on top of live writes, so the cluster has headroom for the catch-up read; the disk the backlog needs is set by the write rate and the longest stop, which the notes below size.

## Planning disk for stopped consumers on LaserData

> - **Retention follows the slowest stored position.** Message expiry and the topic size limit delete old segments only up to the lowest offset a consumer or consumer group has stored. A group that stops keeps its unread records on disk until it reads them.
> - **Size disk for the longest stop you plan to absorb.** Disk used while a group is stopped is the topic's limit plus the write rate times the length of the stop: here {{growth}} GiB per node for each hour of stop at {{rate}} records/s of 1 KiB records. At that rate a {{drive_gb}} GB drive holds about {{hours_fill}} hours of stop.
> - **Watch disk and stalled groups.** Laser Streams never deletes records that a stored position still needs, even to make room, so keep the drive sized as above and alert on disk used per node (shown per node in the LaserData Cloud console) and on a group whose stored offset has stopped moving.
> - **Delete a group you have retired.** A consumer group's stored position holds records until the group reads them or is deleted. Deleting a group you no longer run lets retention trim the topic back to its limit at the next cleaner pass.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the client VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                               # application VM next to your cluster
cloud/one-vm.sh run smoke                        # connection check
cloud/one-vm.sh run stopped                      # consumer group stopped for two hours, then resumed
cloud/one-vm.sh run retention                    # the same topic with no consumer group
cloud/one-vm.sh down                             # delete the VM
```

To record the server's per-node disk and CPU while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains. Save the recording as `console.csv` in the run's results folder, then draw the charts with `python3 cloud/stopped_figures.py <stopped results> <retention results> <out dir>` and render this page with `python3 cloud/render_readme.py`. The opening chart comes from both runs: `python3 cloud/stopped_figures.py --overview <run-1 numbers.json> <run-2 numbers.json> results/<label>/figures-overview/blog-stopped-overview.svg`.

If you run it on your own cluster, [share your results](./) for this use case (node size, write rate and region); ours are in [results/cloud-3node/](results/cloud-3node/).

## Files

| Path | What it is |
|---|---|
| `footprint/stopped.py` | the tests (Laser SDK {{laser_sdk}}, Python) |
| `footprint/common.py`, `sampler.py`, `smoke.py` | shared helpers, the once-a-second memory and CPU sampler, the connection check |
| `run.sh` | runs one test on the application VM and writes `env.json`, `samples.csv`, `events.jsonl`, `log-start.csv` |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/console_recorder.js` | records the console's per-node server metrics during a test |
| `cloud/stopped_figures.py` | the blog's charts (SVG) and `numbers.json`, from the results folders |
| `cloud/render_readme.py` | renders this page from `README.template.md` and the results |
| `results/cloud-3node/rep-1-stopped`, `rep-2-stopped` | the two stopped-consumer runs; charts and numbers in `figures-rep-1`, `figures-rep-2`; the opening chart in `figures-overview` |
| `results/cloud-3node/rep-1-retention` | the retention-only run |
| `results/RUNS.md` | which folder holds which run |
| `analysis/` | how the issue counts were made ([analysis/README.md](analysis/README.md)): the queries, the deduplicated hits and the hand-classified sample |
