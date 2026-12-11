#!/usr/bin/env bash
# Runs one live-event fan-out test from the application VM against a LaserData Cloud cluster.
#
#   TEST=smoke ./run.sh   connection check: 1,000 records written and read back
#   TEST=ramp ./run.sh    readers join in steps (RAMP_READERS) at RATE (150) updates/s, then the rate steps up
#                         (RAMP_RATES) with every reader on; stops once a gateway's p99 passes 100 ms for 10 s
#   TEST=live ./run.sh    30 min: READERS readers (GATEWAYS processes) read every update from one producer at
#                         RATE/s, with a goal spike (GOAL_X for GOAL_FOR s at GOAL_AT), a reconnect wave (every
#                         third gateway process killed at WAVE_AT, back WAVE_DOWN s later) and a final-whistle
#                         spike (FINAL_X for FINAL_FOR s at FINAL_AT)
#   FOOTPRINT_SCALE=0.1   a 10% run (every time x0.1; rates and readers as set)
#
# Needs LASER_CONNECTION_STRING (never written to the results). Writes to $FOOTPRINT_OUT: env.json,
# samples.csv (client memory and CPU once a second), events.jsonl, producer.json, state/ (per reader),
# lat-g*.jsonl (latency histograms per second), <test>.json (checks and latency per phase),
# latency-seconds.csv.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to smoke, ramp or live}
RATE=${RATE:-150}; GATEWAYS=${GATEWAYS:-50}; PER=${READERS_PER_GATEWAY:-4}
GOAL_X=${GOAL_X:-5}; GOAL_AT=${GOAL_AT:-600}; GOAL_FOR=${GOAL_FOR:-10}
FINAL_X=${FINAL_X:-5}; FINAL_AT=${FINAL_AT:-1200}; FINAL_FOR=${FINAL_FOR:-60}
WAVE_AT=${WAVE_AT:-900}; WAVE_DOWN=${WAVE_DOWN:-2}; WAVE_EVERY=${WAVE_EVERY:-3}
export FANOUT_PARTITIONS=${FANOUT_PARTITIONS:-2} FANOUT_MATCHES=${FANOUT_MATCHES:-200} FANOUT_LINGER_MS=${FANOUT_LINGER_MS:-20} \
  TOKIO_WORKER_THREADS=${TOKIO_WORKER_THREADS:-2} FANOUT_READ_MODE=${FANOUT_READ_MODE:-direct} FANOUT_COMMIT_MS=${FANOUT_COMMIT_MS:-2000} FANOUT_MAX_WAIT_MS=${FANOUT_MAX_WAIT_MS:-1000} FANOUT_RETENTION_MS=${FANOUT_RETENTION_MS:-21600000}
S() { awk -v x="$1" -v f="$FOOTPRINT_SCALE" 'BEGIN{printf "%d", x*f}'; }   # scaled seconds
case "$TEST" in
  ramp)
    RAMP_READERS=${RAMP_READERS:-0:24,120:48,240:100,360:200}; RAMP_RATES=${RAMP_RATES:-480:300,600:750,720:1500}
    export FANOUT_DURATION=${FANOUT_DURATION:-840} FANOUT_ABORT_P99_MS=${FANOUT_ABORT_P99_MS:-100}
    export FANOUT_SCHEDULE="0:$RATE,$RAMP_RATES"
    PH=""
    for x in ${RAMP_READERS//,/ }; do PH+="${PH:+,}${x%%:*}:readers-${x##*:}"; done
    for x in ${RAMP_RATES//,/ }; do PH+=",${x%%:*}:rate-${x##*:}"; done
    export FANOUT_PHASES=$PH
    ;;
  live)
    export FANOUT_DURATION=${FANOUT_DURATION:-1800}
    export FANOUT_SCHEDULE="0:$RATE,$GOAL_AT:$((RATE * GOAL_X)),$((GOAL_AT + GOAL_FOR)):$RATE,$FINAL_AT:$((RATE * FINAL_X)),$((FINAL_AT + FINAL_FOR)):$RATE"
    export FANOUT_PHASES="0:warmup,60:steady,$GOAL_AT:goal,$((GOAL_AT + GOAL_FOR)):after-goal,$WAVE_AT:reconnect,$((WAVE_AT + 60)):steady-2,$FINAL_AT:final,$((FINAL_AT + FINAL_FOR)):after-final"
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
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $RATE, \"gateways\": $GATEWAYS, \"readers_per_gateway\": $PER,"
  echo "  \"readers\": $((GATEWAYS * PER)), \"ramp_readers\": \"${RAMP_READERS:-}\", \"ramp_rates\": \"${RAMP_RATES:-}\","
  echo "  \"goal_x\": $GOAL_X, \"goal_at\": $GOAL_AT, \"goal_for\": $GOAL_FOR, \"final_x\": $FINAL_X, \"final_at\": $FINAL_AT, \"final_for\": $FINAL_FOR,"
  echo "  \"wave_at\": $WAVE_AT, \"wave_down_s\": $WAVE_DOWN, \"wave_every\": $WAVE_EVERY,"
  echo "  \"schedule\": \"${FANOUT_SCHEDULE:-}\", \"phases\": \"${FANOUT_PHASES:-}\", \"duration_s\": ${FANOUT_DURATION:-0},"
  echo "  \"partitions\": $FANOUT_PARTITIONS, \"matches\": $FANOUT_MATCHES, \"linger_ms\": $FANOUT_LINGER_MS, \"record_bytes\": 256,"
  echo "  \"batches_per_s_planned\": $(awk -v p="$FANOUT_PARTITIONS" -v l="$FANOUT_LINGER_MS" 'BEGIN{print p*1000/l}'),"
  echo "  \"sdk_runtime_threads_per_process\": $TOKIO_WORKER_THREADS, \"read_mode\": \"$FANOUT_READ_MODE\", \"commit_ms\": $FANOUT_COMMIT_MS, \"max_wait_ms\": $FANOUT_MAX_WAIT_MS, \"retention_ms\": $FANOUT_RETENTION_MS,"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
"$PY" "$HERE/footprint/sampler.py" --out "$OUT" &
SAMPLER=$!
F="$HERE/fanout"
ev() { printf '{"t": %s, "test": "fanout", "event": "%s"%s}\n' "$("$PY" -c 'import time; print(round(time.time(), 3))')" "$1" "${2:-}" >> "$OUT/events.jsonl"; }
gw() { "$PY" "$F/gateway.py" --index "$1" --readers "$PER" --start "$2" >> "$OUT/gateway-$1.log" 2>&1 & GPID[$1]=$!; }
STATUS=0
declare -a GPID=()
if [ "$TEST" = smoke ]; then
  "$PY" "$F/smoke.py" || STATUS=1
else
  "$PY" "$F/feed.py" cleanup >/dev/null 2>&1 || true
  "$PY" "$F/feed.py" setup || STATUS=1
  FIRST=$GATEWAYS
  if [ "$TEST" = ramp ]; then x=${RAMP_READERS%%,*}; FIRST=$(( ${x##*:} / PER )); fi
  if [ "$TEST" = live ] || [ "$TEST" = ramp ]; then   # the first readers connect before the feed starts
    GATEWAYS_READY=$FIRST
    for g in $(seq 0 $((FIRST - 1))); do gw "$g" first; done
    NEED=$((GATEWAYS_READY * PER * $([ "${FANOUT_READ_MODE:-direct}" = group ] && echo 1 || echo "$FANOUT_PARTITIONS")))
    for _ in $(seq 1 180); do [ "$(ls "$OUT/ready" 2>/dev/null | wc -l)" -ge "$NEED" ] && break; sleep 1; done
    ev readers_ready ", \"readers\": $(ls "$OUT/ready" | sed 's/-[^-]*$//' | sort -u | wc -l | tr -d ' '), \"connections_ready\": $(ls "$OUT/ready" | wc -l | tr -d ' ')"
  fi
  START=$(( $(date +%s) + 10 ))   # time zero, shared by every process
  echo "$((START * 1000000000))" > "$OUT/start_ns"
  printf 'fanout\tlive' > "$OUT/phase"
  "$PY" "$F/feed.py" produce > "$OUT/producer.log" 2>&1 & PPID_=$!
  if [ "$TEST" = ramp ]; then
    G=$FIRST
    for x in ${RAMP_READERS//,/ }; do
      AT=$(( START + $(S "${x%%:*}") )); WANT=$(( ${x##*:} / PER ))
      while [ "$(date +%s)" -lt "$AT" ] && [ ! -f "$OUT/abort" ]; do sleep 1; done
      [ -f "$OUT/abort" ] && break
      while [ "$G" -lt "$WANT" ]; do gw "$G" now; G=$((G + 1)); done
      ev readers_step ", \"readers\": $((G * PER))"
    done
  else
    AT=$(( START + $(S "$WAVE_AT") ))
    while [ "$(date +%s)" -lt "$AT" ] && kill -0 $PPID_ 2>/dev/null; do sleep 1; done
    KILLED=()
    for g in $(seq 0 $WAVE_EVERY $((GATEWAYS - 1))); do kill -9 "${GPID[$g]}" 2>/dev/null && KILLED+=("$g"); done
    ev wave_kill ", \"gateways\": ${#KILLED[@]}, \"readers\": $((${#KILLED[@]} * PER))"
    for g in "${KILLED[@]}"; do wait "${GPID[$g]}" 2>/dev/null; done
    sleep "$WAVE_DOWN"
    for g in "${KILLED[@]}"; do gw "$g" first; done
    ev wave_restart ", \"gateways\": ${#KILLED[@]}, \"readers\": $((${#KILLED[@]} * PER))"
  fi
  wait $PPID_ || STATUS=1
  touch "$OUT/stop_readers"
  for p in "${GPID[@]}"; do wait "$p" || STATUS=1; done
  "$PY" "$F/report.py" --test "$TEST" || STATUS=1
  [ "${KEEP_STREAM:-0}" = 1 ] || "$PY" "$F/feed.py" cleanup || true
fi
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
echo "status $STATUS"
exit $STATUS
