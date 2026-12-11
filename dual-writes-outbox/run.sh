#!/usr/bin/env bash
# Runs one outbox test from the application VM against a LaserData Cloud cluster.
#
#   TEST=outbox-steady ./run.sh     7M orders through the outbox, nothing broken (publish delay baseline)
#   TEST=outbox-chaos ./run.sh      7M orders while the relay is killed, writers are killed and the
#                                   network to the cluster is dropped, again and again
#   TEST=outbox-control ./run.sh    internal: outbox-chaos with the relay's producer section off (must fail)
#   FOOTPRINT_SCALE=0.1 ...         a 10% trial (700,000 orders)
#
# Needs LASER_CONNECTION_STRING (never written to the results), PostgreSQL reachable at PG_URL,
# and the relay binary at RELAY_BIN. Writes to $FOOTPRINT_OUT: samples.csv (client memory and
# CPU, once a second), events.jsonl, relay-events.jsonl, consumer.json, chaos.json, offsets.json,
# verify.json, env.json.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
export TEST=${TEST:?set TEST to outbox-steady, outbox-chaos or outbox-control}
export PG_URL=${PG_URL:-host=127.0.0.1 port=5432 user=outbox dbname=outbox}
export RELAY_BIN=${RELAY_BIN:-$HERE/relay/target/release/outbox-relay}
export STREAM=${STREAM:-outbox-test} TOPIC=${TOPIC:-orders} PARTITIONS=${PARTITIONS:-12}
export ORDERS=${ORDERS:-7000000} RATE=${RATE:-5000} WRITERS=${WRITERS:-16} BATCH=${BATCH:-100}
PY=${PYTHON:-python3}
OUT=$FOOTPRINT_OUT
rm -rf "$OUT" && mkdir -p "$OUT"
case "$TEST" in
  outbox-steady) export CHAOS=0 ;;
  outbox-chaos)  export CHAOS=1 CRASH_AFTER_SEND_PROB=${CRASH_AFTER_SEND_PROB:-0.0005} ;;
  # Internal negative control, not for the blog: the same chaos with the relay sending without its
  # producer section. It must FAIL with duplicates, which shows the checks catch them.
  outbox-control) export CHAOS=1 CRASH_AFTER_SEND_PROB=${CRASH_AFTER_SEND_PROB:-0.0005} RELAY_IDEMPOTENT=0 ;;
  *) echo "unknown TEST $TEST"; exit 2 ;;
esac
CLUSTER_HOST=${LASER_CONNECTION_STRING##*@}
{
  echo "{"
  echo "  \"cluster\": \"LaserData Cloud\", \"cluster_region\": \"$(echo "$CLUSTER_HOST" | cut -d. -f2-3)\","
  echo "  \"laser_sdk_python\": \"$($PY -c 'import importlib.metadata as m; print(m.version("laser-sdk"))')\","
  echo "  \"relay\": \"outbox-relay (Laser SDK 0.11.0 for Rust)\","
  echo "  \"postgres\": \"$(psql "$PG_URL" -Atc 'SHOW server_version' 2>/dev/null)\","
  echo "  \"client_cores\": $(nproc 2>/dev/null || sysctl -n hw.ncpu),"
  echo "  \"client_zone\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/zone 2>/dev/null | sed 's#.*/##')\","
  echo "  \"client_machine\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/machine-type 2>/dev/null | sed 's#.*/##')\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"orders\": $ORDERS, \"rate\": $RATE, \"writers\": $WRITERS,"
  echo "  \"partitions\": $PARTITIONS, \"batch\": $BATCH, \"rollback_pct\": ${ROLLBACK_PCT:-1.0},"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"
trap 'pkill -TERM -P $$ 2>/dev/null' EXIT
$PY "$HERE/outbox/sampler.py" --out "$OUT" &
SAMPLER=$!
STATUS=0
psql "$PG_URL" -q -v ON_ERROR_STOP=1 -f "$HERE/outbox/schema.sql" || exit 1
"$RELAY_BIN" setup || exit 1
cd "$HERE/outbox"
$PY consumer.py & CONSUMER=$!
$PY chaos.py || STATUS=1
psql "$PG_URL" -Atc "SELECT count(*) FROM orders" > "$OUT/committed_count"
wait $CONSUMER || STATUS=1
"$RELAY_BIN" offsets > "$OUT/offsets.json" || STATUS=1
$PY verify.py || STATUS=1
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
[ "${KEEP_STREAM:-0}" = 1 ] || "$RELAY_BIN" cleanup >/dev/null 2>&1 || true
echo "status $STATUS"
exit $STATUS
