# Runs

All cloud runs used the same LaserData Cloud deployment (Standard, 3 Large nodes, us-central1) and one
n2-standard-64 application VM, on 2026-12-03.

| Folder | What it is | Counted in the post |
|---|---|---|
| `cloud/rep-1-smoke` | connection check before the runs | no |
| `cloud-before-harness-fix/rep-1-live`, `rep-2-live` (was `cloud-smoke10/`) | two 3-minute live runs at 500 updates/s, spikes to 5,000/s. Both failed the checks: readers killed in the reconnect wave skipped 129 and 50 updates on resume, because the readers stored positions for updates they had read but not yet handled. The readers were changed to store a position only after handling an update, with the checker's state saved first, before any counted run. The application VM's CPU reached 86% in the second run (the first did not record it). | no; stated in "How we measured" |
| `cloud/rep-1-ramp` | the step ramp (readers 24 to 200, then 300, 750 and 1,500 updates/s); its guard stopped it 5 s into the 1,500/s step | yes, every step |
| `cloud/rep-1-live` | live run 1 (30 min, 150/s, two 5x spikes, reconnect wave) | yes; charts come from it |
| `cloud/rep-2-live` | live run 2, same settings | yes |
| `local-*` | runs on a laptop against a local server while the harness was written; git-ignored | no |

Run-state marker files (`phase`, `stop`, `stop_readers`, `ready/`, `pids`) were removed from the result
folders on 2026-12-03. `start_ns`, `state/` and `abort` are kept: `fanout/report.py` reads them.

## Not in the repo

The raw per-delivery latency files (`results/**/lat-g*.jsonl`, about 410 MB) are kept out of the repo. `figures/numbers.json` and each run's `latency-seconds.csv` hold what the post uses; `cloud/fanout_figures.py` needs the raw files to rebuild them.
