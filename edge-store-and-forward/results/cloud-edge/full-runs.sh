#!/usr/bin/env bash
# Full runs in sequence; each line of results/cloud-edge/full-runs-times.txt is: label start end (UTC).
cd "$(dirname "$0")/../.."
for spec in "outage-10 1" "outage-30 1" "outage-10 2" "outage-30 2"; do
  set -- $spec
  s=$(date -u +%FT%TZ)
  PROJECT=gtm-tools-513915 LABEL=cloud-edge cloud/one-vm.sh run $1 $2 > results/cloud-edge/rep-$2-$1.orchestrator.log 2>&1
  echo "cloud-edge/rep-$2-$1 $s $(date -u +%FT%TZ)" >> results/cloud-edge/full-runs-times.txt
done
echo all-done >> results/cloud-edge/full-runs-times.txt
