# Runs in results/cloud

All runs on one LaserData Cloud deployment (Standard, three Large nodes running Laser Streams 0.10.4,
us-central1), client on an n2-standard-16 VM, Laser SDK 0.9.1 for Python 3.12.3. Folders were not renamed.

| Folder | What it is | Used in the blog |
|---|---|---|
| `rep-1-smoke` | connection check (1,000 records written and read back) | no |
| `rep-1-ramp` | the ramp: 2,000 / 4,000 / 8,000 / 12,000 / 16,000 events/s, 2 min each; all five steps | yes, section 4 |
| `rep-1-full` | first 20-min run. Passed every check, but its restarted trigger service rebuilt state with the one-record-at-a-time read and was back inside the budget only after 40 s and 27 s. Kept as evidence | no (named in "How we measured") |
| `rep-2-full` | 20-min run with the paged rebuild. Passed every check | yes, run A (charts) |
| `rep-3-full` | 20-min run, same settings as rep-2. Passed every check | yes, run B |

`../cloud-smoke10/rep-1-full` is a 10% run (same rates, every time scaled by 0.1) on the same deployment before
the ramp; not used in the blog. Run-state markers (`stop*`, `phase`, `pids/`) were removed on 2026-12-03;
`start_ns` is kept because the report and the server chart read it.
