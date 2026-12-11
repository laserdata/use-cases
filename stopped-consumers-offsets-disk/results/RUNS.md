# Runs

| Folder | What ran | In the post |
|---|---|---|
| `cloud-3node/rep-1-stopped` | stopped-consumer test, run 1 (2026-12-02 10:21–13:42 UTC) | yes, run 1; charts from this run |
| `cloud-3node/rep-2-stopped` | stopped-consumer test, run 2 (14:44–18:05 UTC), same deployment | yes, run 2 |
| `cloud-3node/rep-1-retention` | retention-only run (13:43–14:44 UTC), ended by hand after 61 min once disk had repeated its pattern for 30+ min (exit status 1, no `produced.json`) | yes |
| `cloud-3node/figures-rep-1`, `figures-rep-2` | charts and `numbers.json` per stopped run (`cloud/stopped_figures.py`) | rep-1 charts shown; both feed the README |
| `cloud-3node/figures-overview` | the opening chart, from both runs' `numbers.json` (`cloud/stopped_figures.py --overview`) | yes |
| `cloud-3node-smoke/rep-1-smoke` | connection check; failed (access rule still applying) | no |
| `cloud-3node-smoke/rep-2-smoke`, `rep-3-smoke` | connection checks; passed | no |
| `cloud-3node-smoke/trial-stopped-10pct` | stopped-consumer test at 10% durations; passed (0 missing, 0 duplicates) | named as "a 10% trial" |
| `local-smoke`, `local-smoke-retention` | local open-source Apache Iggy server 0.10.0 checks | no |

Renamed on 2026-12-03 (review item 11): `cloud-3node/figures` → `figures-rep-1`, `cloud-3node/figures-rep2` → `figures-rep-2`,
`cloud-3node-smoke/rep-2-stopped` → `trial-stopped-10pct`. Removed: `results/console/` (byte-identical copies of each run's
`console.csv`) and the run-state markers `phase`, `stop`, `stop_consumer`, `pids/`, `seen-before.bin` (`run.sh` now deletes them
at the end of a run).
