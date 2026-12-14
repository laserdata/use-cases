# Runs in this folder

All runs used the same LaserData Cloud deployment (3 Large nodes, us-central1) and the same application VM.

| Folder | Test | Used in the post for |
|---|---|---|
| `rep-1-ramp` | rate ramp, one producer, before the billing tests | "A safe rate first" |
| `rep-1-billing` | billing run 1 (fresh stream), with its three audits | section 1 charts and numbers, section 3 audits, section 4 server chart |
| `rep-2-billing` | billing run 2, appended to run 1's stream (see below) | second-run checks in `numbers.json` |
| `rep-2-billing/audit-rerun` | the three audits of run 2, rerun with the full audit scoped to run 2's offsets | second-run audit checks |
| `rep-1-delay`, `rep-2-delay` | no-fault delay runs at 1,000, 2,000 and 5,000 events/s | section 2 (rep-2) and the worst-of-both-runs claims |

## Billing run 2 and its audits

`run.sh` kept the billing stream after run 1 (for later audits), so run 2 appended to the same stream.
Run 2's meter read only run 2's events (its consumer group resumed after run 1's stored offsets), so
`rep-2-billing/verify.json`, `audit-window.json` (read by timestamp) and `audit-dispute.json` (read by
offset) are run 2's own and passed.

`rep-2-billing/audit-full.json` is the first full audit of run 2. It read the stream from offset 0, so it
read both runs' records (14,687,772) and counted every tenant-minute under both runs' minutes: 122,000 of
122,000 tenant-minutes mismatched. It is kept as recorded.

`rep-2-billing/audit-rerun/` is the same three audits run again on 2026-12-02 13:32 UTC, with the full
audit reading each partition only between the lowest and highest offset run 2's meter stored. It read
7,343,332 records: exactly 14,687,772 minus run 1's 7,344,440, so it read all of run 2's records and none
of run 1's. 0 mismatches. `audit-rerun/env.json` is that audit's environment; `audit-rerun/window.json`
still carries the old label `rep-2-audit`.

`run.sh` now deletes the stream before each billing run, so a later run cannot read an earlier run's data.

## Renamed or removed on 2026-12-03

- `rep-2-audit/` → `rep-2-billing/audit-rerun/`. Its other 19 files were byte-identical copies of
  `rep-2-billing/` and were removed.
- Run-state markers removed from every run folder: `emit_done`, `meter_finished`, `phase`, `stop`,
  `emit_checkpoint`, `pids/`.
