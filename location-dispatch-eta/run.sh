#!/usr/bin/env bash
# Runs one location / dispatch test from the application VM against a LaserData Cloud cluster.
#
#   TEST=smoke ./run.sh     connection check (1,000 records written and read back)
#   TEST=ramp ./run.sh      drivers online rising step by step (LOC_SCHEDULE), no restart or replay
#   TEST=run ./run.sh       the blog run: DRIVERS drivers pinging every 5 s, a rush hour of RUSH_X times
#                           the drivers from RUSH_AT for RUSH_FOR s, a restart of the whole dispatch
#                           service at RESTART_AT, and a replay of the rush hour's pings from REPLAY_AT
#   TEST=cleanup ./run.sh   delete the stream
#   FOOTPRINT_SCALE=0.1 ... a 10% run (every time scaled, same rates)
#
# Needs LASER_CONNECTION_STRING for the cluster (never written to the results).
# Writes to $FOOTPRINT_OUT: env.json, samples.csv (client memory and CPU once a second), events.jsonl,
# gateway-*.json, dispatch-*-life*.json, replay.json, <test>.json, latency-seconds.csv.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to smoke, ramp, run or cleanup}
DRIVERS=${DRIVERS:-50000}; RUSH_X=${RUSH_X:-2.5}; RUSH_AT=${RUSH_AT:-600}; RUSH_FOR=${RUSH_FOR:-300}
RESTART_AT=${RESTART_AT:-1080}; RESTART_DELAY_S=${RESTART_DELAY_S:-2}
REPLAY_AT=${REPLAY_AT:-1200}
export LOC_PARTITIONS=${LOC_PARTITIONS:-8} LOC_GATEWAYS=${LOC_GATEWAYS:-4} LOC_DISPATCHERS=${LOC_DISPATCHERS:-8} \
  LOC_LINGER_MS=${LOC_LINGER_MS:-40} LOC_MAX_BATCH=${LOC_MAX_BATCH:-1000} LOC_MAX_WAIT_MS=${LOC_MAX_WAIT_MS:-1000} \
  LOC_MIN_COUNT=${LOC_MIN_COUNT:-1} LOC_COMMIT_MS=${LOC_COMMIT_MS:-1000} LOC_REBUILD_S=${LOC_REBUILD_S:-30} \
  LOC_BUDGET_MS=${LOC_BUDGET_MS:-500} LOC_DRIVERS_X=${LOC_DRIVERS_X:-1} LOC_REPLAY_RATE=${LOC_REPLAY_RATE:-0}
case "$TEST" in
  ramp)
    export LOC_SCHEDULE=${LOC_SCHEDULE:-0:50000,120:100000,240:150000,360:200000,480:250000}
    export LOC_DURATION=${LOC_DURATION:-600}
    export LOC_PHASES=${LOC_PHASES:-0:drivers-50000,120:drivers-100000,240:drivers-150000,360:drivers-200000,480:drivers-250000}
    ;;
  run)
    RUSH=$(awk -v d="$DRIVERS" -v x="$RUSH_X" 'BEGIN{printf "%d", d*x}')
    export LOC_SCHEDULE="0:$DRIVERS,$RUSH_AT:$RUSH,$((RUSH_AT + RUSH_FOR)):$DRIVERS"
    export LOC_DURATION=${LOC_DURATION:-1500}
    export LOC_PHASES="0:warmup,60:steady,$RUSH_AT:rush-hour,$((RUSH_AT + RUSH_FOR)):after-rush,$RESTART_AT:after-restart,$REPLAY_AT:during-replay"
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
  echo "  \"client_host_cpu\": \"$( (lscpu 2>/dev/null | sed -n 's/^Model name:\s*//p'; sysctl -n machdep.cpu.brand_string 2>/dev/null) | head -1)\", \"client_cores\": $(nproc 2>/dev/null || sysctl -n hw.ncpu),"
  echo "  \"client_zone\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/zone 2>/dev/null | sed 's#.*/##')\","
  echo "  \"client_machine\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/machine-type 2>/dev/null | sed 's#.*/##')\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"drivers\": $DRIVERS, \"rush_x\": $RUSH_X, \"rush_at\": $RUSH_AT, \"rush_for\": $RUSH_FOR,"
  echo "  \"restart_at\": $RESTART_AT, \"restart_delay_s\": $RESTART_DELAY_S, \"replay_at\": $REPLAY_AT,"
  echo "  \"schedule\": \"${LOC_SCHEDULE:-}\", \"duration_s\": ${LOC_DURATION:-0}, \"partitions\": $LOC_PARTITIONS, \"gateways\": $LOC_GATEWAYS,"
  echo "  \"dispatchers\": $LOC_DISPATCHERS, \"linger_ms\": $LOC_LINGER_MS, \"max_batch\": $LOC_MAX_BATCH, \"max_wait_ms\": $LOC_MAX_WAIT_MS,"
  echo "  \"min_count\": $LOC_MIN_COUNT, \"commit_ms\": $LOC_COMMIT_MS, \"rebuild_s\": $LOC_REBUILD_S, \"budget_ms\": $LOC_BUDGET_MS,"
  echo "  \"drivers_x\": $LOC_DRIVERS_X, \"replay_rate\": $LOC_REPLAY_RATE,"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
$PY "$HERE/dispatch/sampler.py" --out "$OUT" &
SAMPLER=$!
run() { "$PY" "$HERE/dispatch/$@"; }
# A dispatch process killed by the restart test is started again after RESTART_DELAY_S.
dispatch_loop() {
  until [ -f "$OUT/dispatch-$1.finished" ]; do
    run dispatch.py --index "$1" >> "$OUT/dispatch-$1.log" 2>&1
    [ -f "$OUT/dispatch-$1.finished" ] || { echo "dispatch-$1 exited, restarting in ${RESTART_DELAY_S}s" >> "$OUT/dispatch-$1.log"; sleep "$RESTART_DELAY_S"; }
  done
}
STATUS=0
case "$TEST" in
  cleanup) run gateway.py cleanup || STATUS=1 ;;
  smoke) run smoke.py || STATUS=1 ;;
  ramp|run)
    run gateway.py cleanup >/dev/null 2>&1 || true
    run gateway.py setup || STATUS=1
    # Time zero: 15 s from now, so every dispatch process and gateway is connected before the first ping.
    START=$(( $(date +%s) + 15 ))
    echo "$((START * 1000000000))" > "$OUT/start_ns"
    printf 'dispatch\tlive' > "$OUT/phase"
    DPIDS=(); GPIDS=(); EXTRA=()
    for i in $(seq 0 $((LOC_DISPATCHERS - 1))); do dispatch_loop "$i" & DPIDS+=($!); done
    for i in $(seq 0 $((LOC_GATEWAYS - 1))); do run gateway.py produce --index "$i" & GPIDS+=($!); done
    if [ "$TEST" = run ]; then
      [ "$RESTART_AT" != 0 ] && { run chaos.py --at "$RESTART_AT" >> "$OUT/chaos.log" 2>&1 & EXTRA+=($!); }
      if [ "$REPLAY_AT" != 0 ]; then
        ( AT=$($PY -c "print(int($START + $REPLAY_AT * $FOOTPRINT_SCALE))"); sleep $(( AT - $(date +%s) > 0 ? AT - $(date +%s) : 0 ))
          run replay.py --from-s "$RUSH_AT" --to-s "$((RUSH_AT + RUSH_FOR))" >> "$OUT/replay.log" 2>&1 ) & EXTRA+=($!)
      fi
    fi
    for p in "${GPIDS[@]}"; do wait "$p" || STATUS=1; done
    touch "$OUT/stop_dispatch"
    for p in "${DPIDS[@]}"; do wait "$p" || STATUS=1; done
    for p in "${EXTRA[@]}"; do wait "$p" || STATUS=1; done
    FLAGS=""; [ "$TEST" = run ] && { [ "$RESTART_AT" != 0 ] && FLAGS="$FLAGS --restart"; [ "$REPLAY_AT" != 0 ] && FLAGS="$FLAGS --replay"; }
    run report.py --test "$TEST" $FLAGS || STATUS=1
    run gateway.py cleanup || true
    ;;
esac
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
echo "status $STATUS"
exit $STATUS
