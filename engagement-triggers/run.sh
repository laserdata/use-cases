#!/usr/bin/env bash
# Runs one engagement-trigger test from the application VM against a LaserData Cloud cluster.
#
#   TEST=smoke ./run.sh     connection check: 1,000 records written and read back
#   TEST=ramp ./run.sh      event-to-action time at rising event rates (TRIG_SCHEDULE, 2 min a step),
#                           stopping once p99 over 10 s passes TRIG_ABORT_P99_MS or on any error
#   TEST=full ./run.sh      20 min at RATE events/s with a BURST_X burst for BURST_FOR s at BURST_AT,
#                           and the trigger service killed (SIGKILL) and restarted at each TRIG_KILLS time
#   FOOTPRINT_SCALE=0.1 ... a 10% run (every scheduled time x0.1, same rates)
#
# Needs LASER_CONNECTION_STRING (never written to the results). Writes to $FOOTPRINT_OUT:
# env.json, samples.csv (client memory and CPU once a second), events.jsonl, one JSON per process,
# <test>.json (checks, latency per phase, restarts), latency-seconds.csv, latency-partition-seconds.csv.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to smoke, ramp or full}
RATE=${RATE:-4000}; BURST_X=${BURST_X:-3}; BURST_AT=${BURST_AT:-360}; BURST_FOR=${BURST_FOR:-120}
export TRIG_PARTITIONS=${TRIG_PARTITIONS:-6} TRIG_PRODUCERS=${TRIG_PRODUCERS:-3} TRIG_READERS=${TRIG_READERS:-2} \
  TRIG_LINGER_MS=${TRIG_LINGER_MS:-50} TRIG_MAX_BATCH=${TRIG_MAX_BATCH:-100} TRIG_COMMIT_MS=${TRIG_COMMIT_MS:-1000} \
  TRIG_MAX_WAIT_MS=${TRIG_MAX_WAIT_MS:-1000} TRIG_BUDGET_MS=${TRIG_BUDGET_MS:-1000} TRIG_WINDOW_S=${TRIG_WINDOW_S:-300}
RESTART_DELAY=${TRIG_RESTART_DELAY_S:-5}
case "$TEST" in
  ramp)
    export TRIG_SCHEDULE=${TRIG_SCHEDULE:-0:2000,120:4000,240:8000,360:12000,480:16000}
    export TRIG_PHASES=${TRIG_PHASES:-0:rate-2000,120:rate-4000,240:rate-8000,360:rate-12000,480:rate-16000}
    export TRIG_DURATION=${TRIG_DURATION:-600} TRIG_ABORT_P99_MS=${TRIG_ABORT_P99_MS:-1000} TRIG_KILLS=""
    ;;
  full)
    export TRIG_DURATION=${TRIG_DURATION:-1200}
    export TRIG_SCHEDULE="0:$RATE,$BURST_AT:$((RATE * BURST_X)),$((BURST_AT + BURST_FOR)):$RATE"
    export TRIG_PHASES="0:warmup,60:steady,$BURST_AT:burst,$((BURST_AT + BURST_FOR)):after-burst"
    export TRIG_KILLS=${TRIG_KILLS:-720:0,960:3}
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
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $RATE, \"burst_x\": $BURST_X, \"burst_at\": $BURST_AT, \"burst_for\": $BURST_FOR,"
  echo "  \"schedule\": \"${TRIG_SCHEDULE:-}\", \"kills\": \"${TRIG_KILLS:-}\", \"restart_delay_s\": $RESTART_DELAY,"
  echo "  \"partitions\": $TRIG_PARTITIONS, \"producers\": $TRIG_PRODUCERS, \"readers\": $TRIG_READERS, \"users\": ${TRIG_USERS:-1000000}, \"sessions\": ${TRIG_SESSIONS:-6000},"
  echo "  \"linger_ms\": $TRIG_LINGER_MS, \"max_batch\": $TRIG_MAX_BATCH, \"commit_ms\": $TRIG_COMMIT_MS, \"max_wait_ms\": $TRIG_MAX_WAIT_MS,"
  echo "  \"budget_ms\": $TRIG_BUDGET_MS, \"window_s\": $TRIG_WINDOW_S, \"retention_h\": 24,"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
$PY "$HERE/triggers/sampler.py" --out "$OUT" &
SAMPLER=$!
run() { "$PY" "$HERE/triggers/$@"; }
# A supervisor for one partition's trigger process: start it again RESTART_DELAY s after it is killed.
supervise() {
  local p=$1
  while :; do
    run trigger.py --index "$p"; local rc=$?
    [ $rc -eq 0 ] && break
    [ -f "$OUT/stop_triggers" ] && break
    echo "trigger-$p exited $rc; starting it again in ${RESTART_DELAY}s"
    sleep "$RESTART_DELAY"
  done
}
STATUS=0
if [ "$TEST" = cleanup ]; then
  run events.py cleanup || STATUS=1
elif [ "$TEST" = smoke ]; then
  run smoke.py || STATUS=1
else
  run events.py cleanup >/dev/null 2>&1 || true
  run events.py setup || STATUS=1
  # Time zero: 15 s from now, so every reader and trigger process is connected before the first event.
  START=$(( $(date +%s) + 15 ))
  echo "$((START * 1000000000))" > "$OUT/start_ns"
  printf 'triggers\tlive' > "$OUT/phase"
  APIDS=(); TPIDS=(); PPIDS=()
  for i in $(seq 0 $((TRIG_READERS - 1))); do run app.py --index "$i" & APIDS+=($!); done
  for p in $(seq 0 $((TRIG_PARTITIONS - 1))); do supervise "$p" & TPIDS+=($!); done
  for i in $(seq 0 $((TRIG_PRODUCERS - 1))); do run events.py produce --index "$i" & PPIDS+=($!); done
  CHAOS=""
  [ -n "${TRIG_KILLS:-}" ] && { run chaos.py & CHAOS=$!; }
  for p in "${PPIDS[@]}"; do wait "$p" || STATUS=1; done
  [ -n "$CHAOS" ] && { kill "$CHAOS" 2>/dev/null; wait "$CHAOS" 2>/dev/null; }
  touch "$OUT/stop_triggers"
  for p in "${TPIDS[@]}"; do wait "$p" || STATUS=1; done
  touch "$OUT/stop_app"
  for p in "${APIDS[@]}"; do wait "$p" || STATUS=1; done
  run report.py --test "$TEST" || STATUS=1
  run events.py cleanup || true
fi
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
echo "status $STATUS"
exit $STATUS
