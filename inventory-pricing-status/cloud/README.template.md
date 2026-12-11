# How LaserData keeps stock, price and order-status views within {{budget}} ms at p99 through a {{px}}× sale-day spike

{{subtitle}}

> {{headline}}

![{{alt_glance}}](results/{{cloudset}}/figures/blog-views-glance.svg)

*{{cap_glance}}*

## The problem: views that show an old price, the wrong stock or a stale order status

{{problem_intro}} The three most common problems found were:

{{problem_cards}}

## Results at a glance

> **Storefront, pricing and order views within {{budget}} ms at p99, on a production cluster.** These results come from streaming {{m(c['changes_total'])}} million stock, price and order-status changes through a replicated 3-node LaserData Cloud cluster, set up the way teams run it in production.

{{glance}}

## 1. Change-to-view time through a {{px}}× sale-day spike

![{{alt_phases}}](results/{{cloudset}}/figures/blog-views-phases.svg)

*{{cap_phases}}*

{{section_spike}}

![{{alt_timeline}}](results/{{cloudset}}/figures/blog-views-timeline.svg)

*{{cap_timeline}}*

## 2. The latest value of every key, in every view

![{{alt_truth}}](results/{{cloudset}}/figures/blog-views-truth.svg)

*{{cap_truth}}*

{{section_truth}}

## 3. Rebuilding a view from the stream after a restart

{{section_rebuild}}

![{{alt_rebuild}}](results/{{cloudset}}/figures/blog-views-rebuild.svg)

*{{cap_rebuild}}*

## 4. Change-to-view time from {{n0(ramp_lo)}} to {{n0(ramp_hi)}} changes/s

![{{alt_ramp}}](results/{{cloudset}}/figures/blog-views-ramp.svg)

*{{cap_ramp}}*

{{section_ramp}}

## 5. The LaserData Cloud server through the spike and the rebuilds

![{{alt_server}}](results/{{cloudset}}/figures/blog-views-server-rep{{chart_run}}.svg)

*{{cap_server}}*

{{section_server}}

## How we measured

{{setup_line}}

{{method_bullets}}

## Why views stay current on LaserData

{{why}}

{{potential}}

## Run it yourself

You need a LaserData Cloud deployment (Standard tier or higher) with an access rule for your client's IP, and a Google Cloud project for the application VM.

```bash
{{run_cmds}}
```

To record the server's per-node metrics while a test runs, open your deployment's Monitor page and run `cloud/console_recorder.js` in that tab, as its header explains.

## Files

| Path | What it is |
|---|---|
| `views/changes.py` | the services that change stock, prices and order status: create the topics, write numbered, versioned changes |
| `views/view.py` | one view process: reads a partition, keeps the latest value per key, checks every version, rebuilds after a restart |
| `views/chaos.py` | kills a view's processes at a set time so it starts again empty and rebuilds from the stream |
| `views/report.py`, `hist.py` | checks the run against the truth and writes `sale.json` / `ramp.json` and `latency-seconds.csv` |
| `views/common.py`, `sampler.py`, `schema.py` | shared helpers, records and the once-a-second memory and CPU sampler |
| `run.sh` | runs one test on the application VM |
| `cloud/one-vm.sh` | creates the application VM, runs a test, fetches results, deletes the VM |
| `cloud/server_figures.py` | the server chart (CPU and disk per node, view restarts marked) and its numbers, from the run's `console.csv` |
| `cloud/views_figures.py`, `render_readme.py`, `README.template.md` | the charts, `numbers.json` and this page, from the results |
| [`results/{{cloudset}}/`](results/{{cloudset}}/) | the connection check (`rep-1-smoke`), the ramp (`rep-1-ramp`), the two sale-day runs (`rep-1-sale`, `rep-2-sale`) and `RUNS.md`, which maps each folder to the blog |
| [`analysis/`](analysis/) | the issue analysis: queries, the deduplicated matches, the hand-classified sample, the counts and how they were made |
