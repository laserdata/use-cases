#!/usr/bin/env bash
# One client VM next to a LaserData Cloud cluster, used for every test in turn.
#
#   cloud/one-vm.sh up                       create the VM, copy the kit and the cluster file, install
#   cloud/one-vm.sh run <test> [rep]         run one test (ramp, billing, delay, audit), fetch results
#   cloud/one-vm.sh down                     delete the VM
#
# Env: PROJECT, CLUSTER_ENV (file with LASER_CONNECTION_STRING), ZONE (us-central1-a; use a zone in your cluster's region),
# MACHINE (n2-standard-8), LABEL (results/<label>), FOOTPRINT_SCALE (0.1 for the smoke run), RATE,
# RUN_SECONDS, RESEND_RATE, METER_KILLS, EMITTER_KILLS, CUTS, CUT_SECONDS, DELAY_RATES, DELAY_SECONDS,
# RAMP_STEPS, AUDIT_OF (for audit: the VM path of a billing run, e.g. /opt/fp/out-billing-r1).
# The meter's SQLite store (meter.db) stays on the VM, for later audits; everything else is fetched.
set -euo pipefail
HERE=${KIT_DIR:-$(cd "$(dirname "$0")/.." && pwd)}
PROJECT=${PROJECT:?set PROJECT}; ZONE=${ZONE:-us-central1-a}; MACHINE=${MACHINE:-n2-standard-8}
VM=${VM:-p2-usage-metering-audit-client}; LABEL=${LABEL:-cloud-metering}
g() { gcloud --project "$PROJECT" --quiet "$@"; }
sshv() { g compute ssh "$VM" --zone "$ZONE" --command "$*"; }
case "${1:-}" in
  up)
    CLUSTER_ENV=${CLUSTER_ENV:?set CLUSTER_ENV}
    g compute instances create "$VM" --zone "$ZONE" --machine-type "$MACHINE" \
      --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud --boot-disk-size 30GB \
      --labels purpose=laserdata-p2-usage-metering-audit --metadata startup-script='#!/bin/bash
apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv iptables && touch /opt/apt-ready' >/dev/null
    until sshv "test -f /opt/apt-ready" >/dev/null 2>&1; do sleep 10; done
    KIT=$(mktemp -d)/kit.tgz; tar czf "$KIT" -C "$HERE" --exclude results --exclude __pycache__ --exclude _src --exclude analysis .
    g compute scp --zone "$ZONE" "$KIT" "$CLUSTER_ENV" "$VM:/tmp/" >/dev/null
    sshv "sudo mkdir -p /opt/fp/kit && sudo chown -R \$USER /opt/fp && tar xzf /tmp/kit.tgz -C /opt/fp/kit && \
      mv /tmp/$(basename "$CLUSTER_ENV") /opt/fp/cluster.env && chmod 600 /opt/fp/cluster.env && \
      python3 -m venv /opt/fp/venv && /opt/fp/venv/bin/pip install -q -r /opt/fp/kit/requirements.txt && echo ready" | tail -1
    ;;
  run)
    T=${2:?test}; REP=${3:-1}; OUT=/opt/fp/out-$T-r$REP
    if sshv "pgrep -f [k]it/run.sh" >/dev/null 2>&1; then echo "a test is already running on $VM; not starting $T"; exit 3; fi
    sshv "rm -f /opt/fp/done; cd /opt/fp && nohup setsid bash -c 'set -a; . /opt/fp/cluster.env; set +a; \
      env TEST=$T PYTHON=/opt/fp/venv/bin/python FOOTPRINT_OUT=$OUT FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1} \
      RATE=${RATE:-2000} RUN_SECONDS=${RUN_SECONDS:-3600} RESEND_RATE=${RESEND_RATE:-0.02} \
      METER_KILLS=${METER_KILLS:-5} EMITTER_KILLS=${EMITTER_KILLS:-1} CUTS=${CUTS:-2} CUT_SECONDS=${CUT_SECONDS:-10} \
      DELAY_RATES=${DELAY_RATES:-1000,2000,5000} DELAY_SECONDS=${DELAY_SECONDS:-300} RAMP_STEPS=${RAMP_STEPS:-} \
      AUDIT_OF=${AUDIT_OF:-} bash kit/run.sh > $OUT.log 2>&1; touch /opt/fp/done' \
      > /dev/null 2>&1 < /dev/null &" >/dev/null 2>&1 &
    STARTER=$!; sleep 20; kill $STARTER 2>/dev/null || true
    echo "started $T rep $REP at $(date -u +%T)"
    until sshv "test -f /opt/fp/done" >/dev/null 2>&1; do sleep 30; done
    D="$HERE/results/$LABEL/rep-$REP-$T"; mkdir -p "$D"
    [ "$T" = audit ] && OUT=${AUDIT_OF:?set AUDIT_OF}
    sshv "cp /opt/fp/out-$T-r$REP.log $OUT/run-$T.log; tar czf /tmp/out.tgz --exclude 'meter.db*' --exclude 'rate-*/meter.db*' -C $OUT ." >/dev/null
    g compute scp --zone "$ZONE" "$VM:/tmp/out.tgz" "$D/" >/dev/null
    tar xzf "$D/out.tgz" -C "$D" && rm "$D/out.tgz"
    tail -4 "$D/run-$T.log" || true; echo "finished $T rep $REP at $(date -u +%T) -> $D"
    ;;
  down)
    g compute instances delete "$VM" --zone "$ZONE" >/dev/null 2>&1 || true
    echo "test VMs left: $(g compute instances list --filter='labels.purpose=laserdata-p2-usage-metering-audit' --format='value(name)' | wc -l | tr -d ' ')"
    ;;
  *) echo "usage: $0 up | run <test> [rep] | down"; exit 2 ;;
esac
