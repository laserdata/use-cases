# How LaserData kept {{pct(c['on_time_share_min'])}} of bid replies inside a {{dl}} ms auction deadline through a {{px}}× traffic peak

LaserData analysed {{issues_phrase}} from other open-source streaming projects and found about {{on_topic}} where records are lost, counted twice or late at traffic peaks. On LaserData Cloud, at least {{pct(c['on_time_share_min'])}} of bid replies came back inside a {{dl}} ms auction deadline through a {{px}}× traffic peak, none lost or repeated.

> **An exchange on LaserData fanned {{m(c['requests_total'])}} million bid requests out to {{bidders}} bidder services and got at least {{pct(c['on_time_share_min'])}} of their {{m(c['replies_total'])}} million replies back inside a {{dl}} ms auction deadline, bidding time included, across two runs with a {{px}}× traffic peak.** Every bidder read every request once and in order, and p99 over every reply of each run was at most {{ms(c['whole_run']['round_trip']['p99'])}} ms. Every one of {{m(c['events_total'])}} million win and click events was read once live and once again by timestamp, and server CPU stayed at or under {{f"{srv_cpu_all:.1f}"}}% of one core per node in every test.

![{{alt_overview}}](results/{{cloudset}}/figures/blog-bid-overview.svg)

*{{cap_overview}}*

## The problem: records that miss the deadline that needed them

{{problem_intro}} The three most common problems found were:

{{problem_cards}}

## Results at a glance

> **Bid replies inside the auction deadline, on a production cluster.** These results come from streaming {{m(records_total)}} million records through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

- **At least {{pct(c['on_time_share_min'])}} of replies before the {{dl}} ms deadline** in each run, and at least {{pct(c['on_time_by_phase_min']['peak'])}} during the {{px}}× peak ({{n0(peak)}} requests/s for {{peak_s}} s), each bidder's {{think_txt}} ms of work included.
- **p99 of {{ms(c['steady']['round_trip']['p99'])}} ms at the sustained {{n0(base)}} requests/s**, and at most {{ms(c['whole_run']['round_trip']['p99'])}} ms over every reply of each run, peak included.
- **Every bidder read every request once and in order, and the exchange read every reply once**: {{m(c['requests_total'])}} million requests and {{m(c['replies_total'])}} million replies, none missing, none repeated.
- **Every win and click event was read once live, and once again by timestamp** while the auctions continued: {{m(c['events_total'])}} million events.
- **The round-trip p99 stayed under the {{dl}} ms deadline up to {{n0(ramp_ok)}} requests/s** in the ramp, on three Large nodes.
- **Server CPU at or under {{f"{srv_cpu_runs:g}"}}% of one core per node** through the peak and the event read back, with every partition fully replicated.

## 1. Bid replies through a {{px}}× traffic peak

![{{alt_ontime}}](results/{{cloudset}}/figures/blog-bid-ontime.svg)

*{{cap_ontime}}*

{{section_peak}}

![{{alt_roundtrip}}](results/{{cloudset}}/figures/blog-bid-roundtrip.svg)

*{{cap_roundtrip}}*

![{{alt_delivery}}](results/{{cloudset}}/figures/blog-bid-delivery.svg)

*{{cap_delivery}}*

## 2. Ad events read live and read back by timestamp

{{section_events}}

![{{alt_events}}](results/{{cloudset}}/figures/blog-bid-events.svg)

*{{cap_events}}*

## 3. Bid replies from {{n0(ramp_lo)}} to {{n0(ramp_hi)}} requests/s

![{{alt_ramp}}](results/{{cloudset}}/figures/blog-bid-ramp.svg)

*{{cap_ramp}}*

{{section_ramp}}

## 4. The LaserData Cloud server through the peak and the event replay

![{{alt_server}}](results/{{cloudset}}/figures/blog-bid-server-rep{{chart_run}}.svg)

*{{cap_server}}*

{{section_server}}

## How we measured

The setup mirrors a production deployment: a LaserData Cloud Standard deployment on Google Cloud ({{region}}) with three Large nodes, 4 vCPU each, on a {{disk_gb}} GB network drive per node, every record replicated to all three, running {{ver['server']}}. The application ran on its own Google Cloud VM ({{machine}}) in the same region, written in {{ver['client_language']}} on the {{ver['client_sdk']}}: an exchange, {{bidders}} bidder services and a reporting service.

How each run was set up and checked:

- **Bid requests fanned out to bidder services.** The exchange writes each bid request ({{req_kib}} KiB) to a `bid-requests` topic. Each of {{bidders}} bidder services reads every request on its own connection and at its own position, prices it in {{think_txt}} ms and writes a bid or a no-bid to a `bid-replies` topic, keyed by auction id. The exchange reads the replies and closes each auction when every bidder has replied or {{dl}} ms after the request was created, whichever comes first.
- **Ad events kept for hours.** For every auction with a winning bid, the exchange writes a win-and-impression event, and a click for {{click_pct}} of them, to an `ad-events` topic that keeps its records for {{event_h}} hours. A reporting service reads every event as it arrives.
- **Production client settings.** {{settings_line}}
- **Latency on one clock.** Every stamp is taken on the application VM: request created, read by the bidder, reply written, reply read by the exchange. A reply counts as on time when the exchange reads it within {{dl}} ms of the request being created. Percentiles are taken over every reply read: per phase, and over the whole run.
- **Every record checked.** Each request carries a number; each bidder reads the whole `bid-requests` partition and checks it read every number once and in order, so a request stored twice would show up as a repeat. The exchange checks it got one reply per bidder for every request. Each event carries a number, checked live and on the replay.
- **Rates.** {{ramps_line}} Each run held {{n0(base)}} requests/s for {{minutes}} minutes with a {{px}}× peak to {{n0(peak)}} requests/s for {{peak_s}} s at minute {{peak_at_min}}, and a reporting job read the event history back from minute {{replay_min}}. Two runs, same settings; every number quoted holds in both (the higher latency, the lower share) unless both runs are given, and the charts come from run {{chart_run}}, the one with the lower share.
- {{slowest_line}}

## Why bid replies make the deadline on LaserData

> - **Replication across three nodes with quorum writes.** Each request was acknowledged once the cluster had replicated it, in at most {{f"{ack_p99:.1f}"}} ms at p99 through the {{px}}× peak, and no partition was under-replicated in either run.
> - **One write, many readers, each at its own position.** The {{bidders}} bidder services read the same stored requests with server-stored positions, so {{m(c['requests_total'])}} million requests were stored once and read {{bidders}} times; adding a bidder adds a reader, not another copy of the traffic.
> - **Per-partition ordering.** Each bidder read every request once and in order, checked by number in both runs.
> - **Batching with linger.** Producers sent at most {{peak_batches}} write batches per second in total during the peak while carrying {{n0(peak)}} requests and {{n0(peak * bidders)}} replies a second, and server CPU stayed at or under {{f"{srv_cpu_runs:g}"}}% of one core.
> - **Seek by timestamp.** The reporting job started from the run's first second by timestamp and read the event history back at {{n0(replay_rate_min)}} or more events per second while the auctions continued.
> - **Managed LaserData Cloud with per-node monitoring.** The CPU, disk and replication health in section 4 come from the deployment's own Monitor page, recorded during each run.

For an exchange or bidding platform, adding a bidder service means adding a reader on the requests already stored, and the same cluster serves win and click events back by timestamp for billing and attribution while the auctions run. On three Large nodes, server CPU stayed at or under {{f"{srv_cpu_all:.1f}"}}% of one core per node at every rate tested, so the cluster had headroom beyond what one Python process per role could drive.

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
{{run_cmds}}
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
| `results/{{cloudset}}/` | the ramps (`rep-1-ramp` to `rep-3-ramp`), the two runs (`rep-1-peak`, `rep-2-peak`) and `RUNS.md`, which maps each folder to the blog |
| `analysis/` | the issue analysis and how it was done (`analysis/README.md`) |
