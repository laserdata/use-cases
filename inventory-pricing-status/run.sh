#!/usr/bin/env bash
# Runs one inventory, pricing and order-status test from the application VM against a LaserData
# Cloud cluster.
#
#   TEST=smoke ./run.sh   connection check: 1,000 records written and read back
#   TEST=ramp ./run.sh    change-to-view time at rising rates (VIEWS_SCHEDULE), 2 min per step,
#                         stopping once a view's p99 over 10 s passes 100 ms, or on any error
#   TEST=sale ./run.sh    20 min at RATE changes/s (2,400; the 5x spike is 12,000/s, the highest ramp step
#                         that held the budget) with a SPIKE_X sale-day spike for SPIKE_FOR s at
#                         SPIKE_AT, the storefront view killed and rebuilt from the first stored offset
#                         at RESTART1_AT, and the pricing view killed and rebuilt from a point in time
#                         at RESTART2_AT
#   FOOTPRINT_SCALE=0.1 ... a 10% run (every time x0.1, same rates)
#
# Needs LASER_CONNECTION_STRING (never written to the results). Writes to $FOOTPRINT_OUT:
# env.json, samples.csv (client memory and CPU, once a second), events.jsonl, one JSON per process,
# <test>.json (checks, latency per phase and view, rebuilds) and latency-seconds.csv.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to smoke, ramp or sale}
RATE=${RATE:-2400}; SPIKE_X=${SPIKE_X:-5}; SPIKE_AT=${SPIKE_AT:-300}; SPIKE_FOR=${SPIKE_FOR:-120}
RESTART1_AT=${RESTART1_AT:-600}; RESTART2_AT=${RESTART2_AT:-840}
export VIEWS_CATALOG_PARTITIONS=${VIEWS_CATALOG_PARTITIONS:-2} VIEWS_ORDER_PARTITIONS=${VIEWS_ORDER_PARTITIONS:-1} \
  VIEWS_LINGER_MS=${VIEWS_LINGER_MS:-20} VIEWS_MAX_BATCH=${VIEWS_MAX_BATCH:-100} VIEWS_MAX_WAIT_MS=${VIEWS_MAX_WAIT_MS:-1000} \
  VIEWS_MIN_COUNT=${VIEWS_MIN_COUNT:-1} VIEWS_RESTART_DELAY_S=${VIEWS_RESTART_DELAY_S:-5} \
  VIEWS_REBUILD_RATE=${VIEWS_REBUILD_RATE:-50000}
case "$TEST" in
  ramp)
    export VIEWS_SCHEDULE=${VIEWS_SCHEDULE:-0:3000,120:6000,240:9000,360:12000,480:15000,600:20000,720:30000}
    export VIEWS_DURATION=${VIEWS_DURATION:-840}
    export VIEWS_PHASES=${VIEWS_PHASES:-0:rate-3000,120:rate-6000,240:rate-9000,360:rate-12000,480:rate-15000,600:rate-20000,720:rate-30000}
    export VIEWS_ABORT_P99_MS=${VIEWS_ABORT_P99_MS:-100} VIEWS_RESTARTS=""
    ;;
  sale)
    export VIEWS_DURATION=${VIEWS_DURATION:-1200}
    export VIEWS_SCHEDULE="0:$RATE,$SPIKE_AT:$((RATE * SPIKE_X)),$((SPIKE_AT + SPIKE_FOR)):$RATE"
    export VIEWS_PHASES="0:warmup,60:steady,$SPIKE_AT:spike,$((SPIKE_AT + SPIKE_FOR)):after-spike,$RESTART1_AT:storefront-rebuild,$RESTART2_AT:pricing-rebuild"
    export VIEWS_RESTARTS=${VIEWS_RESTARTS-storefront:offset:$RESTART1_AT,pricing:timestamp:$RESTART2_AT}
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
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $RATE, \"spike_x\": $SPIKE_X, \"spike_at\": $SPIKE_AT, \"spike_for\": $SPIKE_FOR,"
  echo "  \"schedule\": \"${VIEWS_SCHEDULE:-}\", \"restarts\": \"${VIEWS_RESTARTS:-}\", \"restart_delay_s\": $VIEWS_RESTART_DELAY_S,"
  echo "  \"catalog_partitions\": $VIEWS_CATALOG_PARTITIONS, \"order_partitions\": $VIEWS_ORDER_PARTITIONS,"
  echo "  \"linger_ms\": $VIEWS_LINGER_MS, \"max_batch\": $VIEWS_MAX_BATCH, \"max_wait_ms\": $VIEWS_MAX_WAIT_MS, \"min_count\": $VIEWS_MIN_COUNT, \"rebuild_rate\": $VIEWS_REBUILD_RATE,"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
$PY "$HERE/views/sampler.py" --out "$OUT" &
SAMPLER=$!
run() { "$PY" "$HERE/views/$@"; }
LANES=$($PY -c "import sys; sys.path.insert(0, '$HERE/views'); import schema as s; print(len(s.lanes()))")
STATUS=0

# One view process for one partition. A killed process is started again after the restart delay,
# with an empty state, and rebuilds itself from the stream.
view_loop() {
  local view=$1 part=$2 inc=0
  until [ -f "$OUT/stop_views" ]; do
    run view.py --view "$view" --partition "$part" --incarnation "$inc" >> "$OUT/view-$view-p$part.log" 2>&1
    [ -f "$OUT/stop_views" ] && break
    inc=$((inc + 1))
    sleep "$(awk -v d="$VIEWS_RESTART_DELAY_S" -v f="$FOOTPRINT_SCALE" 'BEGIN{print (d*f < 1) ? 1 : d*f}')"
  done
}

if [ "$TEST" = cleanup ]; then
  run changes.py cleanup || STATUS=1
elif [ "$TEST" = smoke ]; then
  run smoke.py || STATUS=1
else
  run changes.py cleanup >/dev/null 2>&1 || true
  run changes.py setup || STATUS=1
  # Time zero: 15 s from now, so every view is connected before the first change.
  START=$(( $(date +%s) + 15 ))
  echo "$((START * 1000000000))" > "$OUT/start_ns"
  printf 'views\tlive' > "$OUT/phase"
  VPIDS=(); WPIDS=()
  for v in storefront pricing; do
    for p in $(seq 0 $((VIEWS_CATALOG_PARTITIONS - 1))); do view_loop "$v" "$p" & VPIDS+=($!); done
  done
  for p in $(seq 0 $((VIEWS_ORDER_PARTITIONS - 1))); do view_loop tracker "$p" & VPIDS+=($!); done
  for i in $(seq 0 $((LANES - 1))); do run changes.py produce --index "$i" & WPIDS+=($!); done
  CHAOS=""
  if [ -n "${VIEWS_RESTARTS:-}" ]; then run chaos.py >> "$OUT/chaos.log" 2>&1 & CHAOS=$!; fi
  for p in "${WPIDS[@]}"; do wait "$p" || STATUS=1; done
  [ -n "$CHAOS" ] && { kill "$CHAOS" 2>/dev/null; wait "$CHAOS" 2>/dev/null; }
  # Let a view still rebuilding catch up before stopping (at most 5 minutes).
  for _ in $(seq 1 300); do
    $PY - "$OUT" <<'EOF' && break
import json, sys, glob
out = sys.argv[1]
done = all(json.load(open(f)).get("caught_up_s") is not None or json.load(open(f))["incarnation"] == 0
           for f in glob.glob(out + "/view-*-p*-i*.json"))
sys.exit(0 if done else 1)
EOF
    sleep 1
  done
  touch "$OUT/stop_views"
  for p in "${VPIDS[@]}"; do wait "$p" || STATUS=1; done
  run report.py --test "$TEST" || STATUS=1
  run changes.py cleanup || true
fi
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
# Run-state markers are not results: time zero is in env.json (t0_ns) and a ramp guard's reason in
# <test>.json and events.jsonl.
rm -rf "$OUT/phase" "$OUT/stop" "$OUT/stop_views" "$OUT/abort" "$OUT/start_ns" "$OUT"/restart-* "$OUT/pids" "$OUT/ready"
echo "status $STATUS"
exit $STATUS
