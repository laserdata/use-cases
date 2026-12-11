# results/cloud-views: which folder is which run

All on one LaserData Cloud deployment (Standard, 3 Large nodes, GCP us-central1, Laser Streams 0.10.4 as the console
reports it), application VM n2-standard-16 in us-central1-a, Laser SDK 0.9.1, Python 3.12.3, 2026-12-05 UTC.
No folder was renamed or replaced, and no run was rerun or rescored.

| folder | in the blog as | what ran |
|---|---|---|
| `rep-1-smoke` | not quoted | connection check (10:37Z): 1,000 records written, 1,000 read (`run.log`) |
| `rep-1-ramp` | section 4, every step | ramp from 10:39Z: 3,000 / 6,000 / 9,000 / 12,000 / 15,000 changes/s, 2 min per step (the schedule also lists 20,000 and 30,000/s, never reached), guard: stop when a view process's 10 s p99 passes 100 ms. The guard stopped it in the 15,000/s step (`ramp.json` `aborted`: "view-storefront-p1: 10 s p99 224.7 ms over 100 ms at second 502"). Every check passed. |
| `rep-1-sale` | run 1 | from 10:48Z: 20 min at RATE=2400 changes/s, 5x spike to 12,000/s for 120 s at 300 s, storefront view killed at 600 s and rebuilt from the first stored offset, pricing view killed at 840 s and rebuilt from a point in time |
| `rep-2-sale` | run 2 | same settings as run 1 |
| `figures/` | charts, `numbers.json`, `chart_run.txt` | from `cloud/views_figures.py`; server charts and numbers (`blog-views-server-rep1/-rep2/-ramp`) from `cloud/server_figures.py` |
| `versions.json` | "How we measured" | the server and client versions that ran, and where each comes from |

Each run folder holds `env.json` (settings, measured batches/s, and `t0_ns`, the run's time zero), `samples.csv`
(client memory and CPU per process, once a second), `events.jsonl`, `run.log`, `<test>.json` (`ramp.json` /
`sale.json`: checks, latency per phase and per view, rebuilds), `latency-seconds.csv`, `console.csv` (the LaserData
Cloud console recording, saved by the lead), one JSON per writer and view process, and the processes' logs.

Cleanup on 2026-12-05: run-state markers (`phase`, `stop`, `stop_views`, `abort`, `start_ns`, `restart-*`, `pids/`)
were removed from every run folder. `start_ns` was first copied into `env.json` as `t0_ns` (same value); the ramp's
`abort` reason is kept in `ramp.json` (`aborted`) and `events.jsonl`. `run.sh` now does the same at the end of a run.
