#!/usr/bin/env bash
# Runs one test from the application VM against a LaserData Cloud cluster.
#
#   TEST=stopped ./run.sh      a consumer group reads live, is stopped for STOPPED_S while the producer keeps
#                              writing, then resumes; topic has message expiry and a size limit
#   TEST=retention ./run.sh    the same producer and topic with no consumer group: retention alone
#   TEST=smoke ./run.sh        connection check
#   FOOTPRINT_SCALE=0.1 ...    a 10% trial (all durations x0.1, same rate)
#
# Env: SCALE_RATE (records/s, 2000), PARTITIONS (2), BEFORE_S (600), STOPPED_S (7200), AFTER_S (3600),
#      EXPIRY_MS (600000), MAX_TOPIC_BYTES (2147483648), PROBE_S (30).
# Needs LASER_CONNECTION_STRING for the cluster (never written to the results).
# Writes to $FOOTPRINT_OUT: env.json, samples.csv (client memory and CPU, once a second), events.jsonl,
# log-start.csv (first available offset per partition over time), one JSON per step.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to stopped, retention or smoke}
PY=${PYTHON:-python3}
OUT=$FOOTPRINT_OUT
rm -rf "$OUT" && mkdir -p "$OUT"
export SCALE_RATE=${SCALE_RATE:-2000} PARTITIONS=${PARTITIONS:-2} BEFORE_S=${BEFORE_S:-600} STOPPED_S=${STOPPED_S:-7200}
export AFTER_S=${AFTER_S:-3600} EXPIRY_MS=${EXPIRY_MS:-600000} MAX_TOPIC_BYTES=${MAX_TOPIC_BYTES:-2147483648} PROBE_S=${PROBE_S:-30}
CLUSTER_HOST=${LASER_CONNECTION_STRING##*@}
meta() { curl -fs -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/$1" 2>/dev/null | sed 's#.*/##'; }
{
  echo "{"
  echo "  \"cluster_region\": \"$(echo "$CLUSTER_HOST" | cut -d. -f2-3)\","
  echo "  \"laser_sdk\": \"$($PY -c 'import importlib.metadata as m; print(m.version("laser-sdk"))')\","
  echo "  \"python\": \"$($PY -c 'import platform; print(platform.python_version())')\","
  echo "  \"client_cores\": $(getconf _NPROCESSORS_ONLN), \"client_zone\": \"$(meta zone)\", \"client_machine\": \"$(meta machine-type)\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $SCALE_RATE, \"partitions\": $PARTITIONS,"
  echo "  \"before_s\": $BEFORE_S, \"stopped_s\": $STOPPED_S, \"after_s\": $AFTER_S,"
  echo "  \"expiry_ms\": $EXPIRY_MS, \"max_topic_bytes\": $MAX_TOPIC_BYTES,"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
$PY "$HERE/footprint/sampler.py" --out "$OUT" &
SAMPLER=$!
run() { "$PY" "$HERE/footprint/$@"; }
secs() { $PY -c "print(int(float('$1') * float('$FOOTPRINT_SCALE')))"; }
STATUS=0
case "$TEST" in
  stopped)
    run stopped.py cleanup >/dev/null 2>&1 || true
    run stopped.py setup || STATUS=1
    run stopped.py probe & PROBE=$!
    run stopped.py produce & PROD=$!
    run stopped.py consume & CONS=$!
    sleep "$(secs "$BEFORE_S")"
    printf 'stopped\tconsumer-stopped' > "$OUT/phase"
    touch "$OUT/stop_consumer"; wait "$CONS" || STATUS=1
    sleep "$(secs "$STOPPED_S")"
    run stopped.py resume || STATUS=1
    wait "$PROD" || STATUS=1
    printf 'stopped\ttail' > "$OUT/phase"
    sleep "$(secs 600)"                      # let the cleaner trim what the group has now read
    touch "$OUT/stop"; wait "$PROBE"
    run stopped.py cleanup || true
    ;;
  retention)
    run stopped.py cleanup >/dev/null 2>&1 || true
    run stopped.py setup || STATUS=1
    printf 'retention\tproduce' > "$OUT/phase"
    run stopped.py probe & PROBE=$!
    run stopped.py produce || STATUS=1
    touch "$OUT/stop"; wait "$PROBE"
    run stopped.py cleanup || true
    ;;
  smoke)
    run smoke.py || STATUS=1
    ;;
esac
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
# run-state markers (phase, stop signals, pid files, the resume bitmap) are not results
rm -rf "$OUT/phase" "$OUT/phase.tmp" "$OUT/stop" "$OUT/stop_consumer" "$OUT/pids" "$OUT/seen-before.bin"
echo "status $STATUS"
exit $STATUS
