# results/cloud: which folder is which run

All on one LaserData Cloud deployment (Standard, 3 Large nodes, us-central1), application VM n2-standard-16, 2026-12-03 UTC. No folder was renamed or replaced.

| folder | in the blog as | what ran |
|---|---|---|
| `rep-1-smoke` | not quoted | connection check, 1,000 records |
| `rep-1-ramp` | "How we measured" (first ramp) | ramp 1,000 → 6,000/s, guard: stop when the 10 s round-trip p99 passes 100 ms. Stopped at second 30 of the 1,000/s step (p99 138 ms over 10 s, one delivery stall). |
| `rep-2-ramp` | "How we measured" (second ramp) | same ramp, guard over 60 s. Stopped about 9 s into 2,000/s (60 s p99 149 ms). |
| `rep-3-ramp` | section 3, every step | ramp 1,000 / 1,500 / 2,000 / 3,000 / 4,500 per s, two minutes per step, guard 300 ms over 60 s. Stopped about 4 s into 4,500/s, when the application's Python processes saturated. |
| `rep-1-peak` | run 1 | 15 min at 1,000/s, 3x peak for 60 s at minute 7, event replay from minute 10 |
| `rep-2-peak` | run 2 (charts) | same as run 1 |
| `figures/` | charts and `numbers.json` | from `cloud/bid_figures.py` and `cloud/server_figures.py` |
| `versions.json` | "How we measured" | server and client versions that ran |
