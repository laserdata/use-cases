#!/usr/bin/env bash
# Runs one fraud-feature test from the application VM against a LaserData Cloud cluster.
#
#   TEST=info ./run.sh      server version and basics (get_stats)
#   TEST=smoke ./run.sh     connection check: 1,000 records written and read back
#   TEST=ramp ./run.sh      end-to-end decision latency at 2,000 -> 30,000 payments/s, 2 min per step,
#                           stopping once p99 passes 100 ms for 2 s or on any error
#   TEST=burst ./run.sh     20 min at RATE payments/s with a BURST_X burst for 60 s at minute 10,
#                           and a replay of every stored payment from minute 14 while live traffic continues
#   FOOTPRINT_SCALE=0.1 ... a 10% run (every duration x0.1, same rates)
#
# Needs LASER_CONNECTION_STRING (never written to the results). Writes to $FOOTPRINT_OUT:
# env.json, samples.csv (client memory and CPU, once a second), events.jsonl, one JSON per process,
# <test>.json (checks and latency per phase) and latency-seconds.csv.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to smoke, ramp or burst}
RATE=${RATE:-5000}; BURST_X=${BURST_X:-5}
export FRAUD_PARTITIONS=${FRAUD_PARTITIONS:-12} FRAUD_PRODUCERS=${FRAUD_PRODUCERS:-4} \
  FRAUD_WORKERS=${FRAUD_WORKERS:-4} FRAUD_READERS=${FRAUD_READERS:-2} FRAUD_MAX_WAIT_MS=${FRAUD_MAX_WAIT_MS:-1000} FRAUD_MIN_COUNT=${FRAUD_MIN_COUNT:-1} \
  FRAUD_LINGER_MS=${FRAUD_LINGER_MS:-1} FRAUD_MAX_BATCH=${FRAUD_MAX_BATCH:-100} FRAUD_COMMIT_MS=${FRAUD_COMMIT_MS:-1000}
REPLAY_ENV=${REPLAY_AT:-}; REPLAY_AT=""
case "$TEST" in
  ramp)
    # Stops generating payments once p99 over a 10 s window passes 100 ms, or on any error.
    export FRAUD_SCHEDULE=${FRAUD_SCHEDULE:-0:2000,120:5000,240:10000,360:15000,480:20000,600:25000,720:30000}; FRAUD_DURATION=${FRAUD_DURATION:-840}; export FRAUD_DURATION
    export FRAUD_PHASES=${FRAUD_PHASES:-0:rate-2000,120:rate-5000,240:rate-10000,360:rate-15000,480:rate-20000,600:rate-25000,720:rate-30000}
    export FRAUD_ABORT_P99_MS=${FRAUD_ABORT_P99_MS:-100}
    ;;
  burst)
    # Times in seconds (scaled by FOOTPRINT_SCALE): burst at BURST_AT for BURST_FOR, backfill from REPLAY_AT.
    BURST_AT=${BURST_AT:-600}; BURST_FOR=${BURST_FOR:-60}; REPLAY_AT=${REPLAY_ENV:-840}
    FRAUD_DURATION=${FRAUD_DURATION:-1200}; export FRAUD_DURATION
    export FRAUD_SCHEDULE="0:$RATE,$BURST_AT:$((RATE * BURST_X)),$((BURST_AT + BURST_FOR)):$RATE"
    export FRAUD_PHASES="0:warmup,60:steady,$BURST_AT:burst,$((BURST_AT + BURST_FOR)):after-burst,$REPLAY_AT:replay"
    ;;
esac
PY=${PYTHON:-python3}
OUT=$FOOTPRINT_OUT
rm -rf "$OUT" && mkdir -p "$OUT"
CLUSTER_HOST=${LASER_CONNECTION_STRING##*@}
{
  echo "{"
  echo "  \"cluster\": \"LaserData Cloud, cluster mode, 3 nodes\", \"cluster_region\": \"$(echo "$CLUSTER_HOST" | cut -d. -f2-3)\","
  echo "  \"laser_sdk\": \"$($PY -c 'import importlib.metadata as m; print(m.version("laser-sdk"))')\","
  echo "  \"python\": \"$($PY -c 'import platform; print(platform.python_version())')\","
  echo "  \"client_host_cpu\": \"$( (lscpu 2>/dev/null || sysctl -n machdep.cpu.brand_string) | sed -n 's/^Model name:\s*//p;/^[A-Z]/p' | head -1)\", \"client_cores\": $(nproc 2>/dev/null || sysctl -n hw.ncpu),"
  echo "  \"client_zone\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/zone 2>/dev/null | sed 's#.*/##')\","
  echo "  \"client_machine\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/machine-type 2>/dev/null | sed 's#.*/##')\","
  echo "  \"dirty_background_bytes\": \"$(cat /proc/sys/vm/dirty_background_bytes 2>/dev/null)\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $RATE, \"burst_x\": $BURST_X,"
  echo "  \"schedule\": \"${FRAUD_SCHEDULE:-}\", \"partitions\": $FRAUD_PARTITIONS, \"producers\": $FRAUD_PRODUCERS,"
  echo "  \"workers\": $FRAUD_WORKERS, \"readers\": $FRAUD_READERS, \"max_wait_ms\": $FRAUD_MAX_WAIT_MS, \"min_count\": $FRAUD_MIN_COUNT, \"replay_rate\": ${FRAUD_REPLAY_RATE:-0}, \"linger_ms\": $FRAUD_LINGER_MS, \"max_batch\": $FRAUD_MAX_BATCH, \"commit_ms\": $FRAUD_COMMIT_MS,"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
$PY "$HERE/fraud/sampler.py" --out "$OUT" &
SAMPLER=$!
run() { "$PY" "$HERE/fraud/$@"; }
STATUS=0
if [ "$TEST" = cleanup ]; then
  run payments.py cleanup || STATUS=1
elif [ "$TEST" = info ]; then
  $PY -m pip install -q apache-iggy==0.10.0 >/dev/null 2>&1
  run server_info.py || STATUS=1
elif [ "$TEST" = smoke ]; then
  run smoke.py || STATUS=1
else
  run payments.py cleanup >/dev/null 2>&1 || true
  run payments.py setup || STATUS=1
  # Time zero: 15 s from now, so every reader and worker is connected before the first payment.
  START=$(( $(date +%s) + 15 ))
  echo "$((START * 1000000000))" > "$OUT/start_ns"
  printf 'fraud\tlive' > "$OUT/phase"
  RPIDS=(); WPIDS=(); PPIDS=()
  for i in $(seq 0 $((FRAUD_READERS - 1))); do run decisions.py --index "$i" & RPIDS+=($!); done
  for i in $(seq 0 $((FRAUD_WORKERS - 1))); do run features.py --index "$i" & WPIDS+=($!); done
  for i in $(seq 0 $((FRAUD_PRODUCERS - 1))); do run payments.py produce --index "$i" & PPIDS+=($!); done
  REPLAY_PID=""
  if [ -n "$REPLAY_AT" ]; then
    AT=$($PY -c "print(int($START + $REPLAY_AT * $FOOTPRINT_SCALE))")
    sleep $(( AT - $(date +%s) > 0 ? AT - $(date +%s) : 0 ))
    run replay.py & REPLAY_PID=$!
  fi
  for p in "${PPIDS[@]}"; do wait "$p" || STATUS=1; done
  touch "$OUT/stop_features"
  for p in "${WPIDS[@]}"; do wait "$p" || STATUS=1; done
  touch "$OUT/stop_decisions" "$OUT/stop_replay"
  for p in "${RPIDS[@]}"; do wait "$p" || STATUS=1; done
  [ -n "$REPLAY_PID" ] && { wait "$REPLAY_PID" || STATUS=1; }
  run report.py --test "$TEST" ${REPLAY_AT:+--replay} || STATUS=1
  run payments.py cleanup || true
fi
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
echo "status $STATUS"
exit $STATUS
