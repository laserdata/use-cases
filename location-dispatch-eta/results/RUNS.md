# Runs in this folder

All cloud runs used one LaserData Cloud deployment (`cloud-dispatch/deployment.json`: Standard, three Large
nodes, Laser Streams 0.10.4, us-central1) and one application VM (n2-standard-16, us-central1-a,
Python 3.12.3, Laser SDK for Python 0.9.1). Times are UTC on 2026-12-03.

## The runs the post quotes

| Folder (now) | Old name | What it is | Result |
|---|---|---|---|
| `cloud-dispatch/ramp` | `rep-6-ramp` | the ramp: 50,000 to 250,000 drivers online, five 2-minute steps | all five steps in the post; p99 inside 500 ms up to 150,000 drivers, 5.9 s at 200,000 and 40.5 s at 250,000 |
| `cloud-dispatch/run-1` | `rep-8-run` | full run 1, 25 minutes (11:44 to 12:09) | every check passed |
| `cloud-dispatch/run-2` | `rep-10-run` | full run 2, 25 minutes (12:39 to 13:05) | every check passed |

## Voided runs (same settings, kept for the record)

| Folder | Why it was voided |
|---|---|
| `cloud-dispatch/voided/rep-7-run` | Harness check bug. The final position check compared all 125,000 drivers with their last ping, but dispatch rebuilds only drivers that pinged in the 30 s before a restart, so the 75,000 drivers that went offline when rush hour ended were not in its state (`wrong_last_ping: 75000`). From rep-8 on, the check covers the drivers online at the restart and reports the others as `drivers_offline_before_restart_not_held`. Every other check passed: 0 missing, 0 duplicates, 0 order violations. |
| `cloud-dispatch/voided/rep-9-run` | Harness classification bug. Process 1 was killed after it saved its applied-ping record and before it stored its position on the cluster. That harness version did not save the offsets the record covered, so the 1,312 pings it read again after the restart were counted as `duplicates` instead of `reread` (that process shows `reread: 0`; the other seven show 0 to 1,090 rereads and 0 duplicates). From rep-10 on, each process saves those offsets (`ckpt-dispatch-*.json`, not kept here) so a re-read after a restart is told apart from a repeat. 0 missing, 0 order violations, every final position matched. |

Note: the post's run 1 (rep-8) ran the harness without that checkpoint file; its classification could only
have mislabelled re-reads as duplicates, and it reported 0 duplicates.

## Development runs (`dev-runs/`, not quoted)

Short runs while the harness was built and the client settings chosen. Not comparable with the post's runs.

| Folder | Old name | What it is |
|---|---|---|
| `dev-runs/local-rep-1-run` | `local-smoke10/rep-1-run` | 10%-time run on a laptop against a local server (its `env.json` `cluster` label is wrong: it was not LaserData Cloud) |
| `dev-runs/cloud-rep-1-smoke` | `cloud-dispatch/rep-1-smoke` | connection check, 1,000 records |
| `dev-runs/cloud-rep-2-run` | `cloud-dispatch/rep-2-run` | 10%-time run, 4 partitions and 4 dispatch processes |
| `dev-runs/cloud-rep-3-diag` | `cloud-dispatch-diag/rep-3-run` | 10%-time diagnostic run, 4 partitions and 4 dispatch processes, no restart or replay: p99 9.7 s with 125,000 drivers (profiles of the dispatch processes kept). The later runs use 8 partitions and 8 dispatch processes |
| `dev-runs/cloud-rep-4-run` | `cloud-dispatch/rep-4-run` | 10%-time run, 8 partitions and 8 dispatch processes: p99 after the restart 1,082 ms, over the 500 ms budget (status 1) |
| `dev-runs/cloud-rep-5-run` | `cloud-dispatch/rep-5-run` | 10%-time run, same settings as rep-4: every check passed (p99 after the restart 50 ms) |

In a 10%-time run every phase is 10% as long, so the restart comes before drivers that went offline after
rush hour have aged out of the 30 s rebuild window; that is why those runs restore 125,000 drivers.

## What was trimmed (2026-12-03)

The raw per-run folders were ~150 MB. Removed: the verifier's per-ping bitmaps and state dumps
(`state-*.bin`, `sent-*.bin`, `bits-*`), per-process high-water and checkpoint files (`hw-*`, `ckpt-*`),
run-state markers (`*.finished`, `*.lives`, `stop`, `stop_dispatch`, `phase`, `pids/`), and the per-process
result files `dispatch-<i>-life<n>.json`. Their per-second latency histograms are already summed in
`latency-seconds.csv` and their counts in `run.json`; every other field of each life is kept in
`lives.json`. Kept in every run: `env.json`, `run.json` or `ramp.json` (the checks), `lives.json`,
`events.jsonl`, `run.log`, `samples.csv`, `latency-seconds.csv`, `gateway-*.json`, `replay.json`,
`console.csv` (cloud runs from rep-6 on) and `start_ns` (the run's time zero, used by the charts).
`run.json` in these runs names the repeat check `every_ping_applied_once`; `dispatch/report.py` now calls
it `every_ping_applied_no_repeat_except_restart_reread` (same test: re-reads after a restart are counted
apart and do not fail it, any other repeat does).
