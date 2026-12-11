# Runs in results/cloud-edge

All four runs: one Arm edge VM (t2a-standard-2, us-central1-a) with the open-source Apache Iggy server
`apache/iggy:0.10.0`, Laser SDK 0.9.1 (Python 3.12), forwarding to one LaserData Cloud Standard deployment
(3 Large nodes, us-central1, Laser Streams 0.10.4 per the console). Start and end times in `full-runs-times.txt`.

| Folder | Outage | Run | In the post |
|---|---|---|---|
| rep-1-outage-10 | 10 min | 1 of 2 | numbers |
| rep-2-outage-10 | 10 min | 2 of 2 | numbers |
| rep-1-outage-30 | 30 min | 1 of 2 | numbers and every chart |
| rep-2-outage-30 | 30 min | 2 of 2 | numbers |

No run was repeated, replaced or rescored. `orchestrator.log` in each folder is the runner's own output
(previously `results/full-outage-<m>-r<n>.log`). `results/cloud-edge-smoke` holds four 10%-scale trial runs
not used in the post; `results/local-*` are local development runs.
