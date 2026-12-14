#!/usr/bin/env bash
# Runs one bid-stream test from the application VM against a LaserData Cloud cluster.
#
#   TEST=smoke ./run.sh   connection check: 1,000 records written and read back
#   TEST=ramp ./run.sh    transport and round-trip latency at rising bid-request rates, 2 min per step
#                         (BID_SCHEDULE), stopping once the round-trip p99 passes BID_ABORT_P99_MS
#   TEST=peak ./run.sh    BID_DURATION s at RATE requests/s with a PEAK_X peak for PEAK_FOR s at PEAK_AT,
#                         and a replay of every ad event by timestamp from REPLAY_AT while live traffic runs
#   FOOTPRINT_SCALE=0.1 ... a 10% run (every duration x0.1, same rates)
#
# Needs LASER_CONNECTION_STRING (never written to the results). Writes to $FOOTPRINT_OUT:
# env.json, samples.csv (client memory and CPU, once a second), events.jsonl, one JSON per process,
# <test>.json (checks and latency per phase) and latency-seconds.csv.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to smoke, ramp or peak}
RATE=${RATE:-1500}; PEAK_X=${PEAK_X:-3}
export BID_SHARDS=${BID_SHARDS:-1} BID_COLLECTORS=${BID_COLLECTORS:-1} BID_BIDDERS=${BID_BIDDERS:-3} BID_BIDDER_PROCS=${BID_BIDDER_PROCS:-1} BID_EVENT_PARTITIONS=${BID_EVENT_PARTITIONS:-1} \
  BID_DEADLINE_MS=${BID_DEADLINE_MS:-100} BID_THINK_MIN_MS=${BID_THINK_MIN_MS:-10} BID_THINK_MAX_MS=${BID_THINK_MAX_MS:-30} \
  BID_LINGER_REQUEST_MS=${BID_LINGER_REQUEST_MS:-15} BID_LINGER_REPLY_MS=${BID_LINGER_REPLY_MS:-20} \
  BID_LINGER_EVENT_MS=${BID_LINGER_EVENT_MS:-100} BID_MAX_BATCH=${BID_MAX_BATCH:-1000} \
  BID_MAX_WAIT_MS=${BID_MAX_WAIT_MS:-1000} BID_MIN_COUNT=${BID_MIN_COUNT:-1} BID_COMMIT_MS=${BID_COMMIT_MS:-5000} \
  BID_REQUEST_BYTES=${BID_REQUEST_BYTES:-1536}
REPLAY_AT=""
case "$TEST" in
  ramp)
    export BID_SCHEDULE=${BID_SCHEDULE:-0:1000,120:2000,240:3000,360:4500,480:6000}
    export BID_DURATION=${BID_DURATION:-600}
    export BID_PHASES=${BID_PHASES:-0:rate-1000,120:rate-2000,240:rate-3000,360:rate-4500,480:rate-6000}
    export BID_ABORT_P99_MS=${BID_ABORT_P99_MS:-$BID_DEADLINE_MS}
    ;;
  peak)
    # Times in seconds (scaled by FOOTPRINT_SCALE).
    PEAK_AT=${PEAK_AT:-420}; PEAK_FOR=${PEAK_FOR:-60}; REPLAY_AT=${BID_REPLAY_AT:-600}
    export BID_DURATION=${BID_DURATION:-900}
    export BID_SCHEDULE="0:$RATE,$PEAK_AT:$(python3 -c "print(int($RATE * $PEAK_X))"),$((PEAK_AT + PEAK_FOR)):$RATE"
    export BID_PHASES="0:warmup,60:steady,$PEAK_AT:peak,$((PEAK_AT + PEAK_FOR)):after-peak,$REPLAY_AT:replay"
    ;;
esac
PY=${PYTHON:-python3}
OUT=$FOOTPRINT_OUT
rm -rf "$OUT" && mkdir -p "$OUT"
CLUSTER_HOST=${LASER_CONNECTION_STRING##*@}
{
  echo "{"
  echo "  \"cluster\": \"LaserData Cloud, cluster mode, 3 nodes\", \"cluster_region\": \"$(echo "${CLUSTER_HOST%%[:/?]*}" | cut -d. -f2-3)\","
  echo "  \"laser_sdk\": \"$($PY -c 'import importlib.metadata as m; print(m.version("laser-sdk"))')\","
  echo "  \"python\": \"$($PY -c 'import platform; print(platform.python_version())')\","
  echo "  \"client_host_cpu\": \"$( (lscpu 2>/dev/null || sysctl -n machdep.cpu.brand_string) | sed -n 's/^Model name:\s*//p;/^[A-Z]/p' | head -1)\", \"client_cores\": $(nproc 2>/dev/null || sysctl -n hw.ncpu),"
  echo "  \"client_zone\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/zone 2>/dev/null | sed 's#.*/##')\","
  echo "  \"client_machine\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/machine-type 2>/dev/null | sed 's#.*/##')\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $RATE, \"peak_x\": $PEAK_X,"
  echo "  \"schedule\": \"${BID_SCHEDULE:-}\", \"shards\": $BID_SHARDS, \"collectors_per_shard\": $BID_COLLECTORS, \"bidders\": $BID_BIDDERS, \"bidder_procs\": $BID_BIDDER_PROCS, \"event_partitions\": $BID_EVENT_PARTITIONS,"
  echo "  \"deadline_ms\": $BID_DEADLINE_MS, \"think_ms\": [$BID_THINK_MIN_MS, $BID_THINK_MAX_MS], \"request_bytes\": $BID_REQUEST_BYTES,"
  echo "  \"linger_ms\": {\"request\": $BID_LINGER_REQUEST_MS, \"reply\": $BID_LINGER_REPLY_MS, \"event\": $BID_LINGER_EVENT_MS}, \"max_batch\": $BID_MAX_BATCH,"
  echo "  \"max_wait_ms\": $BID_MAX_WAIT_MS, \"min_count\": $BID_MIN_COUNT, \"commit_ms\": $BID_COMMIT_MS, \"replay_rate\": ${BID_REPLAY_RATE:-0},"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
$PY "$HERE/bid/sampler.py" --out "$OUT" &
SAMPLER=$!
run() { "$PY" "$HERE/bid/$@"; }
STATUS=0
if [ "$TEST" = cleanup ]; then
  run exchange.py cleanup || STATUS=1
elif [ "$TEST" = smoke ]; then
  run smoke.py || STATUS=1
else
  run exchange.py cleanup >/dev/null 2>&1 || true
  run exchange.py setup || STATUS=1
  # Time zero: 15 s from now, so every reader is connected before the first request.
  START=$(( $(date +%s) + 15 ))
  echo "$((START * 1000000000))" > "$OUT/start_ns"
  printf 'bid\tlive' > "$OUT/phase"
  EPIDS=(); BPIDS=(); CPIDS=(); SPIDS=()
  run events.py live & EPIDS+=($!)
  for k in $(seq 0 $((BID_SHARDS * BID_COLLECTORS - 1))); do run exchange.py collect --shard "$k" & CPIDS+=($!); done
  for b in $(seq 0 $((BID_BIDDER_PROCS - 1))); do run bidder.py --proc "$b" & BPIDS+=($!); done
  for k in $(seq 0 $((BID_SHARDS - 1))); do run exchange.py send --shard "$k" & SPIDS+=($!); done
  REPLAY_PID=""
  if [ -n "$REPLAY_AT" ]; then
    AT=$($PY -c "print(int($START + $REPLAY_AT * $FOOTPRINT_SCALE))")
    sleep $(( AT - $(date +%s) > 0 ? AT - $(date +%s) : 0 ))
    run events.py replay & REPLAY_PID=$!
  fi
  for p in "${SPIDS[@]}"; do wait "$p" || STATUS=1; done
  touch "$OUT/stop_bidders"
  for p in "${BPIDS[@]}"; do wait "$p" || STATUS=1; done
  touch "$OUT/stop_collect"
  for p in "${CPIDS[@]}"; do wait "$p" || STATUS=1; done
  touch "$OUT/stop_events"
  for p in "${EPIDS[@]}"; do wait "$p" || STATUS=1; done
  [ -n "$REPLAY_PID" ] && { wait "$REPLAY_PID" || STATUS=1; }
  run report.py --test "$TEST" ${REPLAY_AT:+--replay} || STATUS=1
  run exchange.py cleanup || true
fi
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
# run-state markers are not results
rm -f "$OUT/phase" "$OUT/stop" "$OUT/stop_bidders" "$OUT/stop_collect" "$OUT/stop_events" "$OUT/pids"
echo "status $STATUS"
exit $STATUS
