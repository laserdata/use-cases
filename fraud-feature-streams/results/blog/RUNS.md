# Runs behind the blog (deployment p2-fraud-features-b, 2026-12-02)

All runs: LaserData Cloud Standard, 3 Large nodes (4 vCPU), us-central1; console reports server 0.10.4.
Client: Laser SDK 0.9.1, Python 3.12.3, on one n2-standard-32 VM in us-central1-a.
Blog client shape: 4 partitions per topic, 4 gateways / 4 feature workers / 4 readers, linger 20 ms or 100 records,
direct partition reads with a server wait (`min_count=1`, `max_wait_ms=1000`), positions stored every 5 s.

| folder (now) | old folder | launcher name | what it is |
|---|---|---|---|
| `rep-1-ramp` | `results/cloud-b/rep-6-ramp` | ramp-r6 | ramp, five steps: 2k, 5k, 8k, 11k, 14k payments/s, 2 min each |
| `rep-1-burst` | `results/cloud-b/rep-11-burst` | burst-r11 | blog run 1: 3k/s, 2x burst to 6k/s for 60 s at 5 min, backfill from 7 min |
| `rep-2-burst` | `results/cloud-b/rep-12-burst` | burst-r12 | blog run 2: same settings as run 1 |
| `figures/` | `results/cloud-b/figures` | | charts and `numbers.json` generated from the three folders above |

Each folder's `console.csv` is the LaserData Cloud console recording for that run's window
(formerly `results/console/blog-r1.csv`, `blog-r2.csv`, `ramp-r6.csv`).

Other runs with the blog's client shape, kept in `results/cloud-b/` and named in the blog's "How we measured":
- `results/cloud-b/rep-1-burst` (burst-r1): 4k/s with a 2x burst to 8k/s. Every check passed; p99 was 127.4 ms
  during the burst, so the blog runs use 3k/s with a burst to 6k/s.
- `results/cloud-b/rep-34-ramp` (ramp-r34): 2k/s only, the A/B that picked this shape.

Everything else in `results/cloud-b/` used other client shapes (12 or 24 partitions, 0 to 2 ms linger) while
isolating the read stall and the server memory growth. `rep-5-ramp-partial` was a byte-identical copy
of `rep-5-ramp` and was removed. Run-state markers (`phase`, `pids`, `stop`, `stop_*`, `done_partial`) were removed
from every results folder; `start_ns` (the run's time zero) and `abort` (the reason a guard stopped a run) are kept.
