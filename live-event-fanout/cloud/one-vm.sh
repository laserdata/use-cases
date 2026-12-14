#!/usr/bin/env bash
# One application VM next to a LaserData Cloud cluster, used for every test in turn.
# (Copied from bounded-memory-larger-volume/cloud/one-vm.sh via fraud-feature-streams; VM name, label and test settings differ.)
#
#   cloud/one-vm.sh up                  create the VM, copy the kit and the cluster file, install
#   cloud/one-vm.sh run <test> [rep]    run one test (smoke, ramp, live), fetch results
#   cloud/one-vm.sh down                delete the VM
#
# Env: PROJECT, CLUSTER_ENV (file with LASER_CONNECTION_STRING), ZONE (us-central1-a; use a zone in
# your cluster's region), MACHINE (n2-standard-64), LABEL (results/<label>), RATE, GATEWAYS, READERS_PER_GATEWAY,
# GOAL_X, FINAL_X, WAVE_AT, FANOUT_* settings, FOOTPRINT_SCALE.
set -euo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
PROJECT=${PROJECT:?set PROJECT}; ZONE=${ZONE:-us-central1-a}; MACHINE=${MACHINE:-n2-standard-64}
VM=${VM:-p2b-live-event-fanout-client}; LABEL=${LABEL:-cloud-large-3node}
g() { gcloud --project "$PROJECT" --quiet "$@"; }
sshv() { g compute ssh "$VM" --zone "$ZONE" --command "$*"; }
case "${1:-}" in
  up)
    CLUSTER_ENV=${CLUSTER_ENV:?set CLUSTER_ENV}
    # vm.dirty_*: flush dirty pages early and in small amounts, so a 30 s writeback burst never
    # stalls the readers (the setting the LaserData kits use on their runners).
    g compute instances create "$VM" --zone "$ZONE" --machine-type "$MACHINE" \
      --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud --boot-disk-size 30GB \
      --labels purpose=laserdata-p2b-live-event-fanout --metadata startup-script='#!/bin/bash
sysctl -q -w vm.dirty_background_bytes=33554432 vm.dirty_expire_centisecs=200 vm.dirty_writeback_centisecs=100
apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv && touch /opt/apt-ready' >/dev/null
    until sshv "test -f /opt/apt-ready" >/dev/null 2>&1; do sleep 10; done
    KIT=$(mktemp -d)/kit.tgz
    tar czf "$KIT" -C "$HERE" --exclude results --exclude __pycache__ --exclude _src --exclude analysis .
    g compute scp --zone "$ZONE" "$KIT" "$CLUSTER_ENV" "$VM:/tmp/" >/dev/null
    sshv "sudo mkdir -p /opt/fp/kit && sudo chown -R \$USER /opt/fp && tar xzf /tmp/kit.tgz -C /opt/fp/kit && \
      mv /tmp/$(basename "$CLUSTER_ENV") /opt/fp/cluster.env && chmod 600 /opt/fp/cluster.env && \
      python3 -m venv /opt/fp/venv && /opt/fp/venv/bin/pip install -q -r /opt/fp/kit/requirements.txt && echo ready" | tail -1
    ;;
  sync)
    # copy the current kit to an existing VM (no VM is created)
    KIT=$(mktemp -d)/kit.tgz
    tar czf "$KIT" -C "$HERE" --exclude results --exclude __pycache__ --exclude _src --exclude analysis .
    g compute scp --zone "$ZONE" "$KIT" "$VM:/tmp/kit.tgz" >/dev/null
    sshv "tar xzf /tmp/kit.tgz -C /opt/fp/kit && echo synced"
    ;;
  run)
    T=${2:?test}; REP=${3:-1}; OUT=/opt/fp/out-$T-r$REP
    sshv "rm -f /opt/fp/done; cd /opt/fp && nohup setsid bash -c 'set -a; . /opt/fp/cluster.env; set +a; \
      env TEST=$T PYTHON=/opt/fp/venv/bin/python FOOTPRINT_OUT=$OUT FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1} \
      RATE=${RATE:-150} GATEWAYS=${GATEWAYS:-50} READERS_PER_GATEWAY=${READERS_PER_GATEWAY:-4} \
      GOAL_X=${GOAL_X:-5} GOAL_AT=${GOAL_AT:-600} GOAL_FOR=${GOAL_FOR:-10} FINAL_X=${FINAL_X:-5} FINAL_AT=${FINAL_AT:-1200} FINAL_FOR=${FINAL_FOR:-60} \
      WAVE_AT=${WAVE_AT:-900} WAVE_DOWN=${WAVE_DOWN:-2} WAVE_EVERY=${WAVE_EVERY:-3} RAMP_READERS=${RAMP_READERS:-0:24,120:48,240:100,360:200} RAMP_RATES=${RAMP_RATES:-480:300,600:750,720:1500} \
      FANOUT_PARTITIONS=${FANOUT_PARTITIONS:-2} FANOUT_MATCHES=${FANOUT_MATCHES:-200} FANOUT_LINGER_MS=${FANOUT_LINGER_MS:-20} FANOUT_READ_MODE=${FANOUT_READ_MODE:-direct} TOKIO_WORKER_THREADS=${TOKIO_WORKER_THREADS:-2} \
      FANOUT_COMMIT_MS=${FANOUT_COMMIT_MS:-2000} FANOUT_MAX_WAIT_MS=${FANOUT_MAX_WAIT_MS:-1000} FANOUT_ABORT_P99_MS=${FANOUT_ABORT_P99_MS:-} FANOUT_DURATION=${FANOUT_DURATION:-} \
      bash kit/run.sh > $OUT.log 2>&1; touch /opt/fp/done' \
      > /dev/null 2>&1 < /dev/null &" >/dev/null 2>&1 &
    STARTER=$!; sleep 20; kill $STARTER 2>/dev/null || true
    echo "started $T rep $REP at $(date -u +%T)"
    until sshv "test -f /opt/fp/done" >/dev/null 2>&1; do sleep 30; done
    D="$HERE/results/$LABEL/rep-$REP-$T"; mkdir -p "$D"
    sshv "cp $OUT.log $OUT/run.log; tar czf /tmp/out.tgz -C $OUT ." >/dev/null
    g compute scp --zone "$ZONE" "$VM:/tmp/out.tgz" "$D/" >/dev/null
    tar xzf "$D/out.tgz" -C "$D" && rm "$D/out.tgz"
    tail -8 "$D/run.log"; echo "finished $T rep $REP at $(date -u +%T) -> $D"
    ;;
  down)
    g compute instances delete "$VM" --zone "$ZONE" >/dev/null 2>&1 || true
    echo "test VMs left: $(g compute instances list --filter='labels.purpose=laserdata-p2b-live-event-fanout' --format='value(name)' | wc -l | tr -d ' ')"
    ;;
  *) echo "usage: $0 up | sync | run <test> [rep] | down"; exit 2 ;;
esac
