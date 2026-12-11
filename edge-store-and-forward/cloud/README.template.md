# How LaserData keeps every edge record through an uplink outage

LaserData analysed {{f"{gh:,}"}} public issues from other open-source streaming projects and found about {{f"{gh_rel:,}"}} where records written during a network outage are lost, duplicated or reordered. On LaserData Cloud, every edge record arrived once and in order after each uplink outage.

> **Every record the devices wrote reached LaserData Cloud once and in order, through every uplink outage: {{f"{total:,}"}} records written across {{nruns}} runs, {{lost}} lost, {{dup}} stored twice and {{ooo}} out of order.** Devices on the edge kept writing at {{f"{rate:,}"}} records/s with a typical acknowledgement of {{f"{ack_out:.1f}"}} ms while the uplink was down, and a backlog of {{f"{o30_backlog / 1e6:.1f}"}} million records reached the cloud within {{fmt_s(max(o30_catch))}} of the link returning.

![Results across the five tests. 1, device writes: {{f"{ack_before:.1f}"}} ms median acknowledgement with the uplink up and {{f"{ack_out:.1f}"}} ms with it down, {{dev_err}} writes failed. 2, edge memory: {{f"{rss_all:.0f}"}} MiB peak while {{f"{o30_backlog / 1e6:.1f}"}} million records waited on disk. 3, catch-up: {{", ".join(f"{x:.0f}" for x in o10_catch + o30_catch)}} seconds after the link returned. 4, every record once: {{f"{total:,}"}} written and read back, {{lost}} missing, {{dup}} twice, {{ooo}} out of order. 5, LaserData Cloud: CPU up to {{f"{max(r['cloud']['cpu_max_pct'] for r in runs):g}"}}% of one core per node, {{max(r['cloud']['under_replicated_max'] for r in runs)}} under-replicated partitions, {{sum(r['cloud']['restarts'] for r in runs)}} restarts](results/cloud-edge/figures/blog-edge-glance.svg)

*One panel per test below, across all {{nruns}} runs. Panel 3 has one bar per run, labelled with how many minutes the uplink was down; in panel 4, equal bars mean every record written on the edge was read back from LaserData Cloud once; panel 5's dashed line is one full CPU core.*

## The problem: records written while the uplink is down

LaserData analysed {{f"{gh:,}"}} GitHub issues about outages, reconnects and intermittent edge links in other open-source streaming projects; about {{f"{gh_rel:,}"}} of them describe these problems. These come from public trackers, not LaserData's. The two most common problems found were:

- **Records written during an outage are lost or block the application.** While the cluster is unreachable, the client holds unsent records in a memory buffer. When the buffer fills, sends block or fail, and records still in memory are lost if the process restarts. One long-running request asked for the client's unsent queue to be kept on disk so it could survive longer outages.
- **The catch-up after a reconnect duplicates or reorders records.** A batch that was in flight when the link dropped is reported as failed, then delivered anyway or sent again, so the receiving side sees it twice or out of order.

## 1. Devices keep writing at full rate while the uplink is down

The devices wrote {{f"{rate:,}"}} records/s to the edge server before, during and after each outage, and every batch was timed until the edge server acknowledged it.

![Line chart: time for the edge server to acknowledge each batch of 100 records, flat before, during and after the uplink outage](results/cloud-edge/figures/blog-edge-acks-cloud-edge-{{prim['dir']}}.svg)

*Each point is one second on the edge VM: the median (green) and slowest 1% (cyan) time from sending a batch of 100 records until the edge server acknowledged it on disk. The shaded band is the time the uplink was down.*

**Local writes were acknowledged in {{f"{ack_out:.1f}"}} ms at the median while the uplink was down, and {{f"{ack_before:.1f}"}} ms with it up.** In a typical second of the outage, the slowest 1% of batches took {{f"{ack_out_p99:.1f}"}} ms. The devices never wait for the cloud: they write to the edge server on the same site, and no device write failed in any run. An uplink outage does not slow or block the application on the site.

## 2. The backlog stays on the edge server's disk, with steady memory

![Line chart: edge server (Apache Iggy {{edge_ver}}) resident memory flat at about {{f"{rss_all:.0f}"}} MiB or less while the records held on the edge grow to {{f"{prim['peak_backlog_records']:,}"}} and drain](results/cloud-edge/figures/blog-edge-server-cloud-edge-{{prim['dir']}}.svg)

*The green line (left axis) is the edge server's resident memory; the purple area (right axis) is the records held on the edge and not yet in LaserData Cloud. Memory stays flat while the backlog rises and drains.*

**Edge server memory stayed at {{f"{rss_all:.0f}"}} MiB or less while it held a {{f"{o30_backlog / 1e6:.1f}"}}-million-record backlog.** The backlog lives in the log on disk, not in memory: resident memory did not grow with it. CPU stayed at {{srv_cpu_out}}% of one core at the median during the outage. A longer outage needs more disk on the edge, not more memory.

**The backlog used {{disk_per_data}} × the record size on disk.** With the uplink down for 30 minutes at {{f"{rate:,}"}} records/s, the backlog added {{f"{o30_disk_gib:.1f}"}} GiB, including indexes. The edge topic's maximum size, 40 GB here, sets how long an outage the site can ride out: at this rate, about {{f"{40e9 / (rate * 1024 * disk_per_data) / 3600:.1f}"}} hours. The cap works like retention and keeps the newest 40 GB, so size it (and the disk) for the longest outage the site must ride out.

## 3. Catch-up after the uplink returns

![Area chart: records held on the edge rise to {{f"{prim['peak_backlog_records']:,}"}} while the uplink is down and fall to zero {{fmt_s(prim['catch_up_s'])}} after the link returns, while devices keep writing {{f"{rate:,}"}} records/s](results/cloud-edge/figures/blog-edge-backlog-cloud-edge-{{prim['dir']}}.svg)

*The green area is the records written on the edge and not yet in LaserData Cloud. It rises while the uplink is down (shaded) and falls to zero at the dashed line, when the forwarder has caught up.*

**A {{f"{o30_backlog / 1e6:.1f}"}}-million-record backlog reached LaserData Cloud within {{fmt_s(max(o30_catch))}} of the link returning** ({{" and ".join(f"{x:.0f}" for x in o30_catch)}} seconds in the two runs with the uplink down for 30 minutes; {{" and ".join(f"{x:.0f}" for x in o10_catch)}} seconds with it down for 10 minutes), while the devices kept writing. The forwarder peaked at {{f"{o30_rate_peak:,}"}} records/s. Services reading in the region see the outage's records shortly after the link is back, without anyone replaying them by hand.

**The forwarder peaked at {{f"{fwd_mem:.0f}"}} MiB of memory.** It reads the edge log in pages of a bounded size, so the size of the backlog does not change its memory.

## 4. Every record in LaserData Cloud once, in order

![Bar chart: in each of the {{nruns}} runs the records read back from LaserData Cloud equal the records written on the edge; {{f"{total:,}"}} records in all, {{lost}} missing, {{dup}} stored twice, {{ooo}} out of order](results/cloud-edge/figures/blog-edge-records.svg)

*Each pair of bars is one run: grey is what the devices wrote on the edge, green is what was read back from LaserData Cloud, counted once and in order. Equal bars mean nothing was lost or repeated.*

**{{f"{total:,}"}} records across {{nruns}} runs: {{lost}} missing, {{dup}} stored twice, {{ooo}} out of order.** Every record was read back from LaserData Cloud after each run. Within each partition the edge offsets carried by the records ran without a gap or a repeat, so the cloud holds the edge log exactly as it was written.

**No record was stored twice after a reconnect.** The forwarder sends with the SDK's retries turned off and treats LaserData Cloud as its checkpoint: after a failed send it reconnects, reads the last record stored in each cloud partition and resumes right after it. In each of the {{nruns}} runs the send in flight when the link dropped failed ({{failed_sends}} failed sends in all), and on reconnect the last record in every cloud partition matched what the forwarder had confirmed, so it resumed exactly where it had stopped.

## 5. LaserData Cloud while the backlog arrives

![Line chart: Laser Streams server CPU on each of the three LaserData Cloud nodes, low before and during the uplink outage, rising while the backlog arrives, then back down](results/cloud-edge/figures/blog-edge-cloud-cpu-cloud-edge-{{prim['dir']}}.svg)

*Each line is one LaserData Cloud node, from the LaserData Cloud console. CPU stays low while the uplink is down (shaded) and rises only while the backlog arrives.*

**The cluster took in each backlog at up to {{f"{max(r['cloud']['cpu']['catch-up']['max_pct'] for r in runs):.0f}"}}% of one core per node.** While a backlog of up to {{f"{o30_backlog / 1e6:.1f}"}} million records arrived at up to {{f"{o30_rate_peak:,}"}} records/s, server CPU was {{f"{min(r['cloud']['cpu']['catch-up']['median_pct'] for r in runs):.0f}"}} to {{f"{max(r['cloud']['cpu']['catch-up']['median_pct'] for r in runs):.0f}"}}% of one core at the median, on 4-vCPU nodes. It was {{f"{max(r['cloud']['cpu']['before']['median_pct'] for r in runs):.0f}"}}% with the edge sending {{f"{rate:,}"}} records/s live. Even the highest catch-up reading was under half of one of each node's 4 vCPU.

**Every partition stayed fully replicated and in quorum, with no node restart.** No partition was under-replicated or below write quorum at any point in any run ({{max(r['cloud']['under_replicated_max'] + r['cloud']['below_quorum_max'] for r in runs)}} in every sample), and no node restarted.

## How we measured

The setup mirrors a production deployment: an edge site with its own open-source Apache Iggy server, forwarding to LaserData Cloud over the site's uplink.

![Setup: devices and a forwarder on an Arm edge VM with a local open-source Apache Iggy server, forwarding over the uplink to a three-node LaserData Cloud cluster](results/cloud-edge/figures/blog-edge-setup.svg)

- **Edge site.** One Google Cloud Arm VM ({{env['edge_machine']}}: 2 vCPU, 8 GB) in {{env['edge_zone']}}, running the open-source Apache Iggy server from the published `{{env['edge_server']}}` image for linux/arm64, on a 50 GB balanced persistent disk. The edge topic is `persisted` (each write is on disk before it is acknowledged) and capped at 40 GB.
- **Devices.** One producer on the Laser SDK {{env['laser_sdk']}} for Python writes {{f"{rate:,}"}} records/s of 1 KiB, in batches of 100, across 64 devices and 4 partitions, for the whole run.
- **Forwarder.** An application on the same Laser SDK reads the edge topic and sends each partition, in order, to the same partition in LaserData Cloud, in batches of up to 1,000 records, each record carrying its edge offset.
- **Cloud.** LaserData Cloud Standard on Google Cloud (us-central1), three Large nodes with 4 vCPU and a 100 GB network drive each, running Laser Streams {{cloud_version}} (as the LaserData Cloud console reports it); every record is replicated to all three.
- **Outage and runs.** After 5 minutes of normal running, all traffic between the edge VM and the cluster was dropped for 10 or 30 minutes, then restored, while the devices kept writing. Each outage length ran twice ({{nruns}} runs, {{f"{total:,}"}} records); no run was repeated or replaced. The charts come from run 1 with the uplink down for 30 minutes.
- **Checks.** After each run, every record was read back from LaserData Cloud: none missing, none repeated, and in order within its partition. Memory, CPU and disk on the edge VM were sampled once a second from the operating system; the cloud nodes' CPU and replication health come from the LaserData Cloud console.

## How the forwarder works

The forwarder is application code on the Laser SDK, in [`edge/store_forward.py`](edge/store_forward.py). Its core, simplified (the full code sends up to 1,000 records per batch and the partitions in parallel):

```python
# Resume right after the last record LaserData Cloud holds in each partition.
st.forwarded = [await cloud_resume_offset(cloud, p) for p in range(PARTITIONS)]
cursor = src.replay(batch=500, from_offsets=list(st.forwarded))
...
page = await cursor.poll()                       # a bounded page of edge records
parts = {}
for m in page:
    parts.setdefault(m.id.partition_id, []).append(m)
for p, ms in parts.items():                      # sent to the same partition, in edge order
    await producers[p].send_batch([(m.payload, {"edge_offset": m.id.offset}) for m in ms], partition=p)
```

## Why the edge keeps every record on LaserData

> - **One streaming server from the edge to the region.** The edge site runs the open-source Apache Iggy server (`{{env['edge_server']}}`, published for linux/arm64) as a single process on a 2-vCPU Arm VM; LaserData Cloud runs Laser Streams {{cloud_version}} with the same streams, topics and partitions. One Laser SDK connects to both.
> - **On disk before the acknowledgement.** A `persisted` edge topic acknowledges a write once it is on disk, at {{f"{ack_out:.1f}"}} ms median while the uplink was down, so the backlog waits safely on the edge's disk while the uplink is down.
> - **The backlog is the log on disk.** Records wait in the topic's segments, not in memory: the edge server stayed at {{f"{rss_all:.0f}"}} MiB or less while it held {{f"{o30_backlog / 1e6:.1f}"}} million records. A maximum topic size (40 GB here) sets the disk budget.
> - **Replay from any offset, in bounded pages.** The forwarder reads the edge log from the offsets it last forwarded, in pages of a bounded size, which carried {{f"{o30_rate_peak:,}"}} records/s to the cloud at {{f"{fwd_mem:.0f}"}} MiB of forwarder memory.
> - **Ordering within each partition.** Each edge partition is sent, in order, to the same partition in LaserData Cloud, and after each reconnect the forwarder resumed right after the cloud's last stored record: {{ooo}} records out of order and {{dup}} stored twice in all {{nruns}} runs.
> - **Replication across three nodes with quorum, monitored per node.** Every record was replicated to all three LaserData Cloud nodes with no partition under-replicated or below quorum, and the console's per-node metrics recorded the CPU and replication health in section 5.

For teams running edge sites, the buffer for an unreliable uplink can be a streaming log rather than a separate store: a 2-vCPU Arm VM held a {{f"{o30_backlog / 1e6:.1f}"}}-million-record backlog with steady memory, and the same SDK carried it into the cloud once and in order. On three Large nodes, LaserData Cloud took in each catch-up at a median of {{f"{min(r['cloud']['cpu']['catch-up']['median_pct'] for r in runs):.0f}"}} to {{f"{max(r['cloud']['cpu']['catch-up']['median_pct'] for r in runs):.0f}"}}% of one core per node, leaving headroom on the cluster.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for the edge VM's IP, and a Google Cloud project for the edge VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                                   # Arm edge VM with a local Apache Iggy server
cloud/one-vm.sh run outage-10                        # uplink cut for 10 minutes
cloud/one-vm.sh run outage-30                        # uplink cut for 30 minutes
cloud/one-vm.sh down                                 # delete the VM
```

To run it on one machine without a cloud account: `LOCAL=1 IGGY_SERVER_BIN=<iggy-server> IGGY_CLI_BIN=<iggy> TEST=outage-1 ./run.sh`. A second local server stands in for LaserData Cloud behind a proxy that drops all traffic during the outage.

The raw per-second samples, run logs and the numbers behind every chart are in [results/cloud-edge](results/cloud-edge); [RUNS.md](results/cloud-edge/RUNS.md) maps each folder to its run. If you run it on your own edge site, share your results (edge machine, outage length and region) with a pull request to [this folder](./).

## Files

| Path | What it is |
|---|---|
| `edge/store_forward.py` | the devices, the forwarder, the uplink cut, the read-back check and cleanup (Laser SDK {{env["laser_sdk"]}}, Python) |
| `edge/common.py`, `edge/sampler.py` | shared helpers and the once-a-second memory, CPU and disk sampler |
| `edge/uplink_proxy.py` | local runs only: stands in for the uplink and drops all traffic during the outage |
| `run.sh` | runs one test on the edge VM and writes `env.json`, `samples.csv`, `device_acks.csv`, `forwarder.csv`, `events.jsonl` |
| `cloud/one-vm.sh` | creates the Arm edge VM, runs a test, fetches results, deletes the VM |
| `cloud/edge_figures.py`, `cloud/render_readme.py` | the blog's charts, `numbers.json` and this page, from the results |
| `analysis/issue_counts.py` | the issue search; queries and de-duplicated keyword matches in `analysis/issue_counts.json` |
| `analysis/classify_sample.py` | the relevance check of the matched issues (`analysis/classified_sample.csv`, `analysis/classify_summary.json`) |
