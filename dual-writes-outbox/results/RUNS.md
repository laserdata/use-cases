# Result sets

No folder was renamed. The blog's "two runs per test" are `rep-1` and `rep-2` in `cloud-large-3node`.

| Folder | What it is | Used in the blog |
|---|---|---|
| `cloud-large-3node/rep-1-outbox-steady` | run 1, 7M orders, nothing broken | yes (delay range, relay memory) |
| `cloud-large-3node/rep-1-outbox-chaos` | run 1, 7M orders with relay/writer kills and network drops | yes (numbers for "the other run") |
| `cloud-large-3node/rep-2-outbox-steady` | run 2, nothing broken | yes (delay chart) |
| `cloud-large-3node/rep-2-outbox-chaos` | run 2, faults | yes (fault chart, server chart, headline counts) |
| `cloud-large-3node/figures` | charts and `numbers.json` from `cloud/blog_figures.py` and `cloud/server_figures.py` | yes |
| `cloud-large-3node-smoke` | 10% scale smoke on the same deployment before the full runs. Its rep-1 chaos failed because the consumer's rebuild raised during a network drop (harness bug, fixed with a retry loop; no verify fields were written) | no |
| `local-mini`, `local-smoke-10pct-*` | 1% and 10% scale runs against a local server while building the harness | no |
| `local-control-1pct` | negative control: the same chaos with the relay's producer identity off (`RELAY_IDEMPOTENT=0`). It must fail, and did: 3,796 extra copies stored, 64 offset gaps | no (internal) |

## Notes on the verify files

- `rep-1-outbox-chaos/verify.json` is as written at run time by the verify.py of that day. Its check "no duplicate event received" failed on the consumer's 975 repeats, so its `pass` is false. On 2026-12-02 it had been rescored in place with run 2's check definition; on 2026-12-03 that edit was reverted, so the file again shows the as-run result.
- `rep-2-*` were written by a later verify.py that reported repeats instead of failing on them.
- `cloud/blog_figures.py` scores every run the same way from the raw fields (`stored_checks`, `received_checks` in `figures/numbers.json`): what the cluster stored, and what the consumer received. Repeats received are reported separately (`repeats_received`).
- Fault counts (relay and writer exits, drops, resends) are recomputed from `events.jsonl` and `relay-events.jsonl` by `outbox/faults.py`. The `relay_kills` field in older `verify.json`/`chaos.json` files counts kill attempts, including kills that found the relay already down; do not quote it.
- Run-state markers (`phase`, `stop`, `committed_count`, `writer-*.done`, `pids/`) were removed on 2026-12-03; they only steered the running harness.
