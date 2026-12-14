# How LaserData kept 99.70% of bid replies inside a 100 ms auction deadline through a 3× traffic peak

LaserData analysed 1,584 public issues from other open-source streaming projects and found about 550 where records are lost, counted twice or late at traffic peaks. On LaserData Cloud, at least 99.70% of bid replies came back inside a 100 ms auction deadline through a 3× traffic peak, none lost or repeated.

> **An exchange on LaserData fanned 2.0 million bid requests out to 3 bidder services and got at least 99.70% of their 6.1 million replies back inside a 100 ms auction deadline, bidding time included, across two runs with a 3× traffic peak.** Every bidder read every request once and in order, and p99 over every reply of each run was at most 76.0 ms. Every one of 1.9 million win and click events was read once live and once again by timestamp, and server CPU stayed at or under 13.0% of one core per node in every test.

![Results of all four tests on LaserData Cloud: at least 99.70% of replies within the 100 ms deadline; 1.9 million ad events read once live and once by timestamp, 0 missing; p99 inside the deadline up to 3,000 requests/s; server CPU median 7% of one core per node](results/cloud/figures/blog-bid-overview.svg)

*One panel per test, one bar per run. Panel 1 is the share of replies read within the deadline (axis from 98%); panels 2 and 3 are round-trip p99 against the dashed deadline, amber where past it; panel 4 is server CPU per node as a share of one core.*

## The problem: records that miss the deadline that needed them

LaserData analysed 927 GitHub issues and 657 Hacker News comments about lost or duplicated records, producers at traffic peaks and tail latency in other open-source streaming projects; about 550 of them describe these problems. These are other projects' public trackers and discussions, not LaserData's. The three most common problems found were:

- **Events lost or counted twice.** Wins, impressions and clicks are billed and attributed. Reports describe records missing after a restart, and duplicates after retries.
- **Producers that stall or fail at traffic peaks.** Bid traffic jumps several times over within seconds. Reports describe producer queues filling up, sends blocking or timing out, and throughput dropping exactly when traffic is highest.
- **Tail latency that breaks a per-request deadline.** An auction closes whether or not a reply has arrived, so a reply that is slow at p99 is a lost bid, not a slow one. Reports describe latency spikes under load that push individual records far past the typical time.

## Results at a glance

> **Bid replies inside the auction deadline, on a production cluster.** These results come from streaming 10.1 million records through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

- **At least 99.70% of replies before the 100 ms deadline** in each run, and at least 98.99% during the 3× peak (3,000 requests/s for 60 s), each bidder's 10–30 ms of work included.
- **p99 of 70.2 ms at the sustained 1,000 requests/s**, and at most 76.0 ms over every reply of each run, peak included.
- **Every bidder read every request once and in order, and the exchange read every reply once**: 2.0 million requests and 6.1 million replies, none missing, none repeated.
- **Every win and click event was read once live, and once again by timestamp** while the auctions continued: 1.9 million events.
- **The round-trip p99 stayed under the 100 ms deadline up to 3,000 requests/s** in the ramp, on three Large nodes.
- **Server CPU at or under 11.1% of one core per node** through the peak and the event read back, with every partition fully replicated.

## 1. Bid replies through a 3× traffic peak

![Share of bid replies read by the exchange before the 100 ms deadline in each phase of run 2: steady, the 3× peak, after the peak and during the event replay, each at or above 98.99%](results/cloud/figures/blog-bid-ontime.svg)

*Run 2, the run with the lower shares. Each dot is the share of replies the exchange read within 100 ms of the request being created, each bidder's 10–30 ms of work included, in one phase of the run; the axis starts at 98%.*

Bid requests ran at 1,000 per second, then 3,000 per second for 60.0 seconds, then 1,000 again.

**At least 99.70% of replies made the 100 ms deadline in each run, bidding time included, and at least 98.99% in the 3× peak minute.** The shares were 99.95% and 99.70% over runs 1 and 2, and 99.84% and 98.99% in the peak minute, with a median of 64.1 ms from request created to reply read. An auction only counts the replies that arrive before it closes, so this is the share of bids that competed.

**Round-trip p99 was 70.2 ms at the sustained rate and at most 76.0 ms over every reply of each run, peak included.** In the peak minute p99 was 83.1 ms in run 1 and 101.4 ms in run 2; after the peak it was 68.8 ms, and 68.8 ms while the event history was read back. The two hops alone, request to bidder and reply to exchange, took 43.1 ms at p99 at the sustained rate, most of it the producers' 15 ms and 20 ms batching waits, so the bidders' own 10–30 ms of work fits inside the deadline at the sustained rate.

**The exchange's producer kept up through the 3× peak: replicated writes were acknowledged in at most 2.7 ms at p99.** In both runs the cluster acknowledged every one of the 1,019,999 requests and the exchange's send queue never filled, so sends did not block or time out when traffic tripled.

**Every request reached every bidder once, in order.** In both runs, each of the 3 bidder services read every one of the 2.0 million requests once and in order, and the exchange read every one of the 6.1 million replies once, none missing and none repeated. Each bidder read the whole partition, so the cluster also stored each request once, and no bidder priced an auction twice or missed one.

![Median and p99 from request created to reply read by the exchange in each phase of run 2, against the 100 ms deadline; the peak's p99 is 101.4 ms](results/cloud/figures/blog-bid-roundtrip.svg)

*Time from a bid request being created to each bidder's reply being read by the exchange, per phase of run 2, the 3× peak included; percentiles over every reply in each phase. Run 1's peak p99 was 83.1 ms.*

![Replies the exchange read each second in run 2, following 3 replies per request from 3,000/s up to 9,000/s in the peak and back, with the peak and the event replay shaded; every request acknowledged, 0 replies missing, 0 repeated](results/cloud/figures/blog-bid-delivery.svg)

*Run 2. The green line is replies the exchange read per second; the dashed line under it is 3 replies for every request sent. The green line follows it through the peak and the event replay: every request was sent, stored and answered as it arrived.*

## 2. Ad events read live and read back by timestamp

**Every ad event was read once live and once again by timestamp, with the read back at 13,105 or more stored events per second in each run, while bid reply p99 held at 68.8 ms.** Billing and attribution jobs can read wins and clicks back from the same stream the auctions use, without slowing the auctions.

The reporting service read all 961,055 events of run 2 (942,432 wins, 18,623 clicks) once each. At minute 10, a reporting job read every event back from the run's first second by timestamp, read the 678,606 events stored when it started in 50 s (about 13,433 per second), then kept reading the events that arrived after, and read every event once.

![Left: 961,055 ad events read once live and once back by timestamp, 678,606 of them from storage at 13,433 per second, 0 missing, 0 repeated. Right: bid reply median and p99 after the peak and during the read back, against the 100 ms deadline](results/cloud/figures/blog-bid-events.svg)

*Run 2. Left: the live read and the read back by timestamp, stored events first (blue) and then the ones that arrived after. Right: bid replies, median (lower dot) and p99 (upper dot), just before and during the read back, against the dashed deadline.*

## 3. Bid replies from 1,000 to 4,500 requests/s

![Median, p99 and p99.9 time from request created to reply read at each bid-request rate of the ramp, from 1,000 to 4,500/s, each labelled, on a log scale against the 100 ms deadline, with the 4,500/s step shaded where the guard stopped the ramp](results/cloud/figures/blog-bid-ramp.svg)

*Each column is one two-minute step, and every step that ran is shown: median (cyan), p99 (green) and p99.9 (ring), labelled beside the dots, on a log scale against the dashed deadline, with the share of replies on time under each rate. The shaded column is the step the guard stopped; the notes under it say when it stopped and how busy the application processes and the server were.*

**The round-trip p99 stayed under the 100 ms deadline up to 3,000 requests/s (9,000 replies/s) on three Large nodes, with server CPU at or under 13.0% of one core per node through the ramp.** The guard stopped the 4,500/s step when the bidder and reply-collector processes, one Python process each, were past a full core: the application reached its limit, while the cluster had headroom left. Every request and reply that ran was read once and in order, at every step.

## 4. The LaserData Cloud server through the peak and the event replay

![Two line charts on one timeline for the three LaserData Cloud nodes: Laser Streams server CPU, low through the peak and the event replay, and disk used rising steadily as records are stored; peak and replay shaded](results/cloud/figures/blog-bid-server-rep2.svg)

*Run 2, from the LaserData Cloud console. One line per node: CPU as a share of one core (top) and disk used above its level at the start (bottom), on the same timeline as the load, with the peak and the event replay shaded.*

**Server CPU held a median of 7% of one core per node, with no node above 11.1% in either run, through the 3× peak and the event read back.** At these rates the three nodes had capacity left for more bidders, more topics or more readers.

**Disk used grew by about 2.5 GiB per node per 15-minute run**, about 10 GiB an hour at 1,000 requests/s. Retention is set per topic: requests and replies expire after 1 hour and ad events after 6 hours, and a maximum topic size can be set as well. The runs were shorter than either expiry, so disk grew through each run. Size each node's drive for an hour of requests and replies plus 6 hours of events at the highest rate you expect to sustain, with headroom.

**Every partition stayed fully replicated.** In both runs all three nodes kept every partition replicated (0 under-replicated), none fell below quorum and no server restarted.

## How we measured

The setup mirrors a production deployment: a LaserData Cloud Standard deployment on Google Cloud (us-central1) with three Large nodes, 4 vCPU each, on a 100 GB network drive per node, every record replicated to all three, running Laser Streams 0.10.4. The application ran on its own Google Cloud VM (n2-standard-16) in the same region, written in Python 3.12.3 on the Laser SDK 0.9.1 for Python (laser-sdk on PyPI): an exchange, 3 bidder services and a reporting service.

How each run was set up and checked:

- **Bid requests fanned out to bidder services.** The exchange writes each bid request (1.5 KiB) to a `bid-requests` topic. Each of 3 bidder services reads every request on its own connection and at its own position, prices it in 10–30 ms and writes a bid or a no-bid to a `bid-replies` topic, keyed by auction id. The exchange reads the replies and closes each auction when every bidder has replied or 100 ms after the request was created, whichever comes first.
- **Ad events kept for hours.** For every auction with a winning bid, the exchange writes a win-and-impression event, and a click for 2% of them, to an `ad-events` topic that keeps its records for 6 hours. A reporting service reads every event as it arrives.
- **Production client settings.** Producers send in batches: the exchange sends the requests queued in the last 15 ms as one batch, the bidder services send their replies through one shared writer every 20 ms, and events go out every 100 ms. Those waits are part of every latency above. Each partition is read directly, with the server holding a read until a record arrives.
- **Latency on one clock.** Every stamp is taken on the application VM: request created, read by the bidder, reply written, reply read by the exchange. A reply counts as on time when the exchange reads it within 100 ms of the request being created. Percentiles are taken over every reply read: per phase, and over the whole run.
- **Every record checked.** Each request carries a number; each bidder reads the whole `bid-requests` partition and checks it read every number once and in order, so a request stored twice would show up as a repeat. The exchange checks it got one reply per bidder for every request. Each event carries a number, checked live and on the replay.
- **Rates.** Three ramps ran before the runs. The first two were set to stop as soon as round-trip p99 passed 100 ms (over 10 s, then over 60 s), and each stopped on one of the short pauses in delivery described in section 1: the first 33.5 s into 1,000/s (p99 93.6 ms), the second 8.6 s into 2,000/s (p99 260.9 ms for those seconds, after 70.2 ms over the full 1,000/s step). The third ramp (section 3) stopped only when p99 passed 300 ms over 60 s, and set the run rate: the peak of 3,000 requests/s is the last step at which the application VM kept up. These rates are test settings, not throughput limits of the cluster. Each run held 1,000 requests/s for 15 minutes with a 3× peak to 3,000 requests/s for 60 s at minute 7, and a reporting job read the event history back from minute 10. Two runs, same settings; every number quoted holds in both (the higher latency, the lower share) unless both runs are given, and the charts come from run 2, the one with the lower share.
- **The slowest replies.** The replies past the deadline came in short pauses in delivery: 1,507 and 9,121 late replies in 6 and 15 pauses over runs 1 and 2, the longest 0.83 s, with the slowest reply at 286 ms. p99.9 over each run was 90.0 and 189.7 ms, and 106.5 and 243.3 ms in the peak minute. Every phase's p99.9 and maximum are in each run's `peak.json`.

## Why bid replies make the deadline on LaserData

> - **Replication across three nodes with quorum writes.** Each request was acknowledged once the cluster had replicated it, in at most 2.7 ms at p99 through the 3× peak, and no partition was under-replicated in either run.
> - **One write, many readers, each at its own position.** The 3 bidder services read the same stored requests with server-stored positions, so 2.0 million requests were stored once and read 3 times; adding a bidder adds a reader, not another copy of the traffic.
> - **Per-partition ordering.** Each bidder read every request once and in order, checked by number in both runs.
> - **Batching with linger.** Producers sent at most 110 write batches per second in total during the peak while carrying 3,000 requests and 9,000 replies a second, and server CPU stayed at or under 11.1% of one core.
> - **Seek by timestamp.** The reporting job started from the run's first second by timestamp and read the event history back at 13,105 or more events per second while the auctions continued.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU, disk and replication health in section 4 come from the deployment's own Monitor page, recorded during each run.

For an exchange or bidding platform, adding a bidder service means adding a reader on the requests already stored, and the same cluster serves win and click events back by timestamp for billing and attribution while the auctions run. On three Large nodes, server CPU stayed at or under 13.0% of one core per node at every rate tested, so the cluster had headroom beyond what one Python process per role could drive.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
echo "LASER_CONNECTION_STRING='<your connection string>'" > ~/cluster.env
export PROJECT=your-gcp-project ZONE=us-central1-a CLUSTER_ENV=~/cluster.env
cloud/one-vm.sh up                     # application VM next to your cluster
cloud/one-vm.sh run smoke              # connection check
BID_SCHEDULE=0:1000,120:1500,240:2000,360:3000,480:4500 \
  BID_PHASES=0:rate-1000,120:rate-1500,240:rate-2000,360:rate-3000,480:rate-4500 \
  BID_DURATION=600 BID_ABORT_P99_MS=300 BID_ABORT_WINDOW_S=60 cloud/one-vm.sh run ramp
RATE=1000 PEAK_X=3 cloud/one-vm.sh run peak
cloud/one-vm.sh down                   # delete the VM
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains.

## Files

| Path | What it is |
|---|---|
| `bid/exchange.py` | the exchange: creates the topics, writes bid requests, collects replies, closes auctions, writes ad events |
| `bid/bidder.py` | the bidder services: read every request, price it, write a reply keyed by auction id |
| `bid/events.py` | the reporting service (live) and the reporting job that reads events back by timestamp |
| `bid/report.py`, `stalls.py`, `hist.py` | checks the run and writes `<test>.json` and `latency-seconds.csv` |
| `bid/common.py`, `lane.py`, `sampler.py`, `schema.py` | shared helpers, the send queue, records and the once-a-second memory and CPU sampler |
| `run.sh` | runs one test on the application VM |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/server_figures.py` | the server chart (CPU and disk per node) and its numbers, from the run's `console.csv` |
| `cloud/bid_figures.py`, `render_readme.py`, `README.template.md` | the charts, `numbers.json` and this page, from the results |
| `results/cloud/` | the ramps (`rep-1-ramp` to `rep-3-ramp`), the two runs (`rep-1-peak`, `rep-2-peak`) and `RUNS.md`, which maps each folder to the blog |
| `analysis/` | the issue analysis and how it was done (`analysis/README.md`) |
