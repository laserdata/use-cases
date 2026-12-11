# How a usage meter on LaserData bills to the unit through re-sends and restarts, under a 7.2M-event load

LaserData analysed 442 public issues from other open-source streaming projects and found about 177 where records are counted twice or hard to read back. On LaserData Cloud, a usage meter billed 7.2 million events to the unit through cuts and crashes, every bill auditable from the stream.

> **A usage meter on LaserData billed 7.2 million events from 1,000 tenants with 0 units of difference from the ground truth in both runs, through 2 network cuts, a gateway crash and 5 meter crashes.** Every re-sent copy was dropped by event id and none was billed. With no faults, usage reached the meter within 213 ms at p99, and a past window, a single disputed tenant-minute and the whole hour were each rebuilt from the cluster and matched the bill to the unit.

![Results of the four tests on LaserData Cloud, one panel per test: billing through faults, 7,200,000 events billed once and 144,440 repeat copies dropped, 0 units of difference from the ground truth; send to billing meter p99 per rate, at most 213 ms at the meter; three audits replayed from the cluster, each with 0 differences; Laser Streams server per node, CPU peak 20% of one core, 1.3 GiB memory, 0 under-replicated partitions, 0 restarts](results/cloud-metering/figures/blog-metering-overview.svg)

*One panel per test below, numbered as the sections are. Green is the measured result; in panel 1 the amber end of the bar is the repeat copies the meter read and dropped.*

## The problem: usage counted twice, or not provable

LaserData analysed 442 GitHub issues about duplicate, redelivered and replayed records in other open-source streaming projects; about 177 of them describe these problems. 84 report records delivered or stored twice (40 after a consumer restart, rebalance or redelivery, 19 after a producer re-send or retry, 25 with no cause named), and 93 are about reading past records back by offset or timestamp. The three most common problems found were:

- **A retried or re-sent batch stores the same records twice.** When a send times out or the connection drops before the confirmation arrives, the producer cannot tell whether the records were stored, so it sends them again. A consumer that sums usage then bills those events twice.
- **A restarted consumer reads records it already processed.** A consumer that stops between handling records and storing its offset reads them again when it comes back, and adds them to the totals a second time. Storing the offset first instead loses the records if it stops.
- **Past records are hard to read back for an audit.** Finding the records for a given hour means resetting offsets by hand or working them out from timestamps. A disputed invoice cannot be rebuilt from the raw usage.

![Three problems reported in public issues, each with what was measured on LaserData: a retried or re-sent batch counted twice, 144,440 re-sent copies stored on the cluster and dropped by the meter by event id, 7,199,534,681 units billed with 0 units of difference; a restarted consumer reading records again, 7,200,000 of 7,200,000 events each billed once with the meter killed 5 times and the gateway once; past usage hard to read back, 1,200,013 events replayed from a timestamp in 149 s with 0 differences](results/cloud-metering/figures/blog-metering-compare.svg)

*Each row pairs a problem found in public GitHub issues of other open-source streaming projects (amber ring, each on that team's own setup and workload) with what the meter on LaserData measured for it in the billing run and audit below (green).*

## How the meter and LaserData split the work

**The meter drops repeats by event id.** Every usage event carries an id that a re-send keeps. The cluster stores every copy it receives, re-sends included, as an at-least-once log does. The meter records each id once in its own store, so a second copy of an event, from a re-sent batch or a re-read after a restart, adds nothing to the totals.

**The meter stores its offsets after it commits its totals.** It writes what it read to its store in one transaction, and only then stores its consumer offsets on the cluster. If it stops at any point, it resumes from the last stored offset and the records it reads again are already counted.

**LaserData provides the ordered, replayable, retained log.** A tenant's usage stays in order on one partition. Consumer offsets are stored on the cluster when the meter says so. Records stay on the cluster until the topic's retention removes them, a per-topic setting for how long or how much to keep, and any reader can start from an offset or a point in time to rebuild the bill.

## 1. Every usage event billed once through re-sends and crashes

The gateway sent 7.2 million usage events at 2,000 per second for 60 minutes. Along the way it re-sent 2% of its batches, as a client that never saw the confirmation would. It also lost the network twice for 10 seconds and was killed once, and the billing meter was killed five times.

![Line chart: events billed per second over the hour, steady at about 2,000; at each meter kill billing pauses for a few seconds and then catches up; the gateway kill and the network cuts barely show; repeat copies dropped per second stay near the bottom throughout](results/cloud-metering/figures/blog-metering-faults.svg)

*The green line is events added to the bill per second (10-second averages) and the amber line the repeat copies dropped; shaded bands mark each crash and network cut where it happened. A dip at a band followed by a spike is the meter catching up. Data: [rep-1-billing](results/cloud-metering/rep-1-billing/).*

**Billed totals matched the ground truth to the unit for every tenant.** All 7,199,534,681 units were billed to the right tenant and minute, with 0 units of difference across 61,000 tenant-minutes. All 7,200,000 events were billed, none twice, and the second billing run matched the same way. For a usage-based product, that is an invoice that needs no correction run afterwards.

**The cluster stored every re-sent copy, and the meter dropped each one by event id.** The full audit found 144,440 extra copies in the log, and the meter read all 144,440 and added none of them to the totals. 143,422 came from batches the gateway re-sent on purpose, and 1,018 from the gateway re-sending after it restarted from its last checkpoint. Because the log keeps every copy it received, the audit can show exactly which re-sends happened and that none reached the bill.

**The meter resumed from its offset on the cluster after each of 5 kills and lost no usage.** Each time, it was back reading within 5 seconds and caught up with the gateway. A billing service can crash or be redeployed mid-hour without a reconciliation job afterwards. In this run no record had to be read again after a restart: the meter's repeats match the extra copies in the log one for one. In the second billing run, the meter read 189 records again after a restart and billed none of them twice.

**The Laser SDK held the gateway's sends through each 10-second network cut: 0 failed sends in either run.** The sends were delivered when the network came back, so a short network drop at the gateway costs no usage events.

## 2. Usage reaches the billing meter in a fraction of a second

With no faults, the gateway sent at 1,000, 2,000 and 5,000 events/s for 5 minutes each. The meter timed every event from send until it reached the meter and until it was in the bill.

![Bar chart: p50 and p99 from send until the event reached the meter and until it was in the bill, at 1,000, 2,000 and 5,000 events/s; at the meter p50 29 to 81 ms and p99 59 to 213 ms; in the bill p50 96 to 119 ms and p99 127 to 264 ms](results/cloud-metering/figures/blog-metering-delay.svg)

*Blue bars are the time from send until the event reached the billing meter, green bars until it was in the bill; darker is p50, lighter is p99, measured on the application VM for every event. Data: [rep-2-delay](results/cloud-metering/rep-2-delay/).*

**Usage reached the meter within 213 ms at p99 at every rate, and was in the bill within 264 ms at p99.** Spend alerts, quota checks and live usage dashboards that read these totals see usage less than a third of a second old. The median to the meter was 29 ms at 1,000 events/s and 81 ms at 5,000 events/s, and the meter commits its totals every 100 ms. The meter is one Python process that writes every event to SQLite; server CPU stayed at most 20% of one core per node in these runs. Every event was billed once in all 6 runs.

## 3. Replaying past usage for an audit

After the billing run, an audit read raw usage back from the cluster three ways, recounted it with the meter's rule (one count per event id), and compared it with the bill and the ground truth.

![Bar chart of three audits: by timestamp, minutes 20 to 30, 1,468,263 records read in 148.6 s, 1,200,013 events, 0 differences; by offset, one disputed tenant-minute, 13,021 records read in 1.5 s, 3,882 events, 0 differences; from the first offset, the whole hour, 7,344,440 records read, 7,200,000 events, 0 differences](results/cloud-metering/figures/blog-metering-audit.svg)

*Bar length is the records each audit read back from the cluster; each audit recounted them with the meter's rule, one count per event id, and compared the result with the bill. Data: [rep-1-billing](results/cloud-metering/rep-1-billing/).*

**A past window replayed by timestamp matched the bill for all 10,000 tenant-minutes.** Every partition was read from a point in time a minute before minutes 20 to 30 of the run, so the audit needed no offsets. One Python audit process read 1,468,263 records in 149 s.

**A disputed tenant-minute replayed from its offsets in 1.5 s, matching the bill to the unit.** The busiest tenant's usage for one minute was read back from its first to its last offset: 3,882 events. A billing dispute is answered from the raw usage on the cluster, not from a separate archive.

**The whole hour replayed from the first offset matched the bill for all 61,000 tenant-minutes.** The audit read all 7,344,440 records and found every one of the 7,200,000 events. The audits read under their own consumer names and stored no offsets, so the meter's position on the cluster was never touched.

## 4. Server and client resources during the billing run

![Line chart: Laser Streams server CPU on each of the three LaserData Cloud nodes, steady at about 10% of one core with short dips while the meter restarts, with every meter kill, gateway kill and network cut marked](results/cloud-metering/figures/blog-metering-server-rep1.svg)

*One line per LaserData Cloud node, from the LaserData Cloud console; the shaded area is the hour usage was sent, the two darker bands are the network cuts, and the ticks under the chart mark each meter kill and the gateway kill on the same timeline. Data: [rep-1-billing/console.csv](results/cloud-metering/rep-1-billing/console.csv).*

**Server CPU peaked at 20% of one core per node, with 0 under-replicated partitions and no restarts through every fault.** The median was at most 9% of one core in both runs on these 4-vCPU nodes, no node fell below quorum, and the Laser Streams server used at most 1.3 GiB of memory per node. On the application VM, the gateway and the meter each stayed under 60 MiB of memory.

## How we measured

The setup mirrors a production deployment: streaming 7.2 million usage events from 1,000 tenants through a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes, 4 vCPU each, on a 100 GB network drive per node, running Laser Streams server 0.10.4 (the version the LaserData Cloud console reports). Every record is replicated to all three. The application ran on its own Google Cloud VM (n2-standard-8) in the same region, in Python 3.12.3 with the Laser SDK 0.9.1: an API gateway that sends usage events, a billing meter that reads them and keeps per-tenant totals, and an audit that reads past usage back.

![Setup mirroring a production deployment: one Google Cloud application VM running the gateway, billing meter and audit, and a three-node LaserData Cloud cluster in the same region; usage topic with 12 partitions, replicated to all 3 nodes](results/cloud-metering/figures/blog-metering-setup.svg)

*Left, the application VM and what runs on it; right, the three cluster nodes it sends to over TCP in the same region. Client memory and CPU come from the operating system once a second; server CPU, memory and replication health per node come from the LaserData Cloud console.*

How each run was set up and checked:

- **Usage keyed by tenant.** Each usage event is 200 bytes: an event id, the tenant, the units used, the kind of usage and the time it happened. All of a tenant's usage goes to one of 12 partitions, so it stays in order.
- **A known bill, checked to the unit.** Each event's tenant and units follow from its event id, so the exact bill is known before the run starts. After each run, the meter's totals are compared with it for each of the 61,000 tenant-minutes; a single unit of difference fails the run.
- **Faults on a schedule.** In the billing test the gateway re-sent 2% of its batches, lost the network twice for 10 seconds and was killed once, and the meter was killed five times.
- **Rates.** Before the billing tests, one producer ramped from 2,000 to 40,000 records/s with no errors. The billing test then sent 2,000 events/s, and the delay test 1,000, 2,000 and 5,000 events/s. These rates are test settings, not throughput limits.
- **Two runs of each test.** The billing and delay tests each ran twice on the same deployment. The charts and numbers come from the first billing run and the second delay run; the latency claims are the highest across both delay runs.
- **One audit rerun.** The billing stream was kept after the first run, so the second run wrote to the same stream. The second run's first full audit read from the first offset, read both runs' 14,687,772 records and did not match the bill. It was rerun scoped to the offsets the second run's meter stored: 7,343,332 records, all of the second run's and none of the first's, matching the bill for all 61,000 tenant-minutes. Every billing run now starts on a fresh stream.

The per-run checks, per-second series, audits and per-node server metrics are in [results/cloud-metering/](results/cloud-metering/), and [RUNS.md](results/cloud-metering/RUNS.md) maps each folder to this post.

## Why the bill stays exact on LaserData

The meter drops repeats by event id. These LaserData features did the rest in this run:

> - **Consumer offsets stored on the cluster, when the application says so.** With automatic commits off, the meter stored its position only after its totals were committed. After each of 5 kills it resumed from that offset, and in the second run the 189 records it read again were billed 0 times.
> - **Per-partition ordering with fixed offsets.** A tenant's usage always lands on the same one of 12 partitions, in order, so a disputed tenant-minute is one offset range: 13,021 records read back in 1.5 s, matching the bill to the unit.
> - **Seek by timestamp or offset on a retained log.** Records stay on the cluster until the topic's retention removes them, and any reader can start from a point in time or an offset. The audit replayed minutes 20 to 30 by timestamp and all 7,344,440 records from the first offset with 0 differences.
> - **Replication across three nodes.** Every record was replicated to all three nodes, with 0 under-replicated partitions and no node below quorum through 5 meter crashes, a gateway crash and 2 network cuts.
> - **A Laser SDK producer that holds sends through a network drop.** The SDK held the gateway's sends through each 10-second cut and delivered them when the network returned: 0 failed sends in either run.

For a team metering usage, the stream on LaserData is both the input to the bill and its audit trail: for as long as the topic's retention keeps it, any hour or any tenant-minute can be rebuilt from the raw usage, with no separate usage archive to keep in sync. The billing load used at most 20% of one core per node on three Large nodes, so the cluster has headroom for more tenants and a higher event rate than this meter sent.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the client VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                                   # application VM next to your cluster
cloud/one-vm.sh run ramp                             # send time and throughput, step by step
cloud/one-vm.sh run billing                          # usage events with re-sends, network cuts and crashes, then the audits
cloud/one-vm.sh run delay                            # send-to-meter time at each rate
AUDIT_OF=/opt/fp/out-billing-r1 cloud/one-vm.sh run audit   # the audits again, later
cloud/one-vm.sh down                                 # delete the VM
python3 cloud/server_figures.py metering results/<label>/rep-1-billing results/<label>/figures blog-metering-server-rep1
python3 cloud/metering_figures.py results/<label> results/<label>/figures
python3 cloud/render_readme.py results/<label>/figures
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains.

If you run it on your own cluster, [share your results](./) for this use case (node size, partitions and region); ours are in [results/cloud-metering/](results/cloud-metering/).

## Files

| Path | What it is |
|---|---|
| `metering/usage.py` | the usage event, tenants and the ground-truth bill |
| `metering/emitter.py` | the gateway: sends every event, re-sends on purpose, restarts from a checkpoint |
| `metering/meter.py` | the billing meter: drops repeats by event id, stores offsets after committing its totals |
| `metering/chaos.py` | network cuts and process kills on a schedule |
| `metering/verify.py` | compares the bill with the ground truth; delay percentiles and per-second series |
| `metering/audit.py` | replays usage by timestamp, by offset and in full, and recounts it |
| `footprint/common.py`, `sampler.py`, `ramp.py` | shared helpers, the once-a-second memory and CPU sampler, the rate ramp |
| `run.sh` | runs one test on the application VM |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/server_figures.py` | the server chart (CPU and disk per node, faults marked) and its numbers, from the run's `console.csv` |
| `cloud/console_recorder.js` | records the console's per-node server metrics during a test |
| `cloud/metering_figures.py` | the blog's charts and `numbers.json`, from the results folders |
| `cloud/render_readme.py`, `cloud/README.template.md` | renders this README with every number from the results |
| `results/cloud-metering/` | ramp, two billing runs with their audits, two delay runs, with `console.csv` per run; `RUNS.md` maps each folder to the post; `figures/` holds the charts |
| `analysis/` | how the issue counts were made ([analysis/README.md](analysis/README.md)): the GitHub queries, the noise filter and the hand classification of every matched issue |
