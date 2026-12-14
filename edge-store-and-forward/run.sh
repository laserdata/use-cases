#!/usr/bin/env bash
# Runs one edge store-and-forward test on the edge VM (or locally with LOCAL=1).
#
#   TEST=outage-10 ./run.sh          uplink to LaserData Cloud cut for 10 minutes mid-run
#   TEST=outage-30 ./run.sh          uplink cut for 30 minutes (a 7.2M-record backlog at 4,000 records/s)
#   FOOTPRINT_SCALE=0.1 ...          a 10% trial (every duration scaled, same rate)
#   LOCAL=1 IGGY_SERVER_BIN=... ...  no VM: two local Laser Streams servers, one as the edge and one
#                                    standing in for LaserData Cloud, behind a local proxy that drops
#                                    all traffic while the uplink is cut (IGGY_CLI_BIN for the edge topic)
#
# On the VM: the edge server is the published apache/iggy image (arm64), started fresh for every
# test on a clean data directory; LASER_CONNECTION_STRING points at LaserData Cloud (never written
# to the results). Writes to $FOOTPRINT_OUT: samples.csv (edge server, devices and forwarder memory
# and CPU, edge disk, once a second), device_acks.csv, forwarder.csv, events.jsonl, one JSON per
# step, env.json.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to outage-<minutes>, e.g. outage-10}
export OUTAGE=${OUTAGE:-$(( ${TEST#outage-} * 60 ))}
export EDGE_RATE=${EDGE_RATE:-4000} EDGE_PARTITIONS=${EDGE_PARTITIONS:-4}
export ONLINE_BEFORE=${ONLINE_BEFORE:-300} ONLINE_AFTER=${ONLINE_AFTER:-$(( OUTAGE > 600 ? 1200 : 900 ))}
IGGY_IMAGE=${IGGY_IMAGE:-apache/iggy:0.10.0}
EDGE_POOL=${EDGE_POOL:-}                  # optional edge memory pool size, e.g. "512 MiB"
EDGE_MAX_TOPIC=${EDGE_MAX_TOPIC:-40GB}    # retention cap on the edge topic: the backlog can never fill the disk
PY=${PYTHON:-python3}
OUT=$FOOTPRINT_OUT
rm -rf "$OUT" && mkdir -p "$OUT"
run() { "$PY" "$HERE/edge/$@"; }
wait_port() { for _ in $(seq 1 60); do (echo > /dev/tcp/127.0.0.1/$1) 2>/dev/null && return 0; sleep 1; done; return 1; }
EDGE_PW=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)   # local, per test, never saved
PIDS_TO_KILL=()

if [ "${LOCAL:-0}" = 1 ]; then
  : "${IGGY_SERVER_BIN:?set IGGY_SERVER_BIN to a built iggy-server}"
  LD=$OUT/servers; mkdir -p "$LD"
  start_local() {  # name port
    env IGGY_ROOT_USERNAME=iggy IGGY_ROOT_PASSWORD="$EDGE_PW" IGGY_PATH="$LD/$1" IGGY_TCP_ADDRESS=127.0.0.1:$2 \
      IGGY_HTTP_ENABLED=false IGGY_QUIC_ENABLED=false IGGY_WEBSOCKET_ENABLED=false IGGY_HEARTBEAT_ENABLED=false \
      ${EDGE_POOL:+IGGY_MEMORY_POOL_SIZE="$EDGE_POOL"} "$IGGY_SERVER_BIN" > "$LD/$1.log" 2>&1 &
    echo $!
  }
  EP=${LOCAL_EDGE_PORT:-28491}; CP=${LOCAL_CLOUD_PORT:-28490}; XP=${LOCAL_PROXY_PORT:-28494}   # ports no other kit uses
  EDGE_SRV=$(start_local edge $EP); CLOUD_SRV=$(start_local cloud $CP)
  PIDS_TO_KILL+=("$EDGE_SRV" "$CLOUD_SRV")
  wait_port $EP && wait_port $CP || { echo "local servers did not start"; tail "$LD"/*.log; exit 1; }
  "$PY" "$HERE/edge/uplink_proxy.py" --listen $XP --target $CP --out "$OUT" & PIDS_TO_KILL+=($!)
  export EDGE_CONNECTION="iggy:$EDGE_PW@127.0.0.1:$EP" LASER_CONNECTION_STRING="iggy:$EDGE_PW@127.0.0.1:$XP"
  export CUT_MODE=${CUT_MODE:-proxy} CLOUD_PID=$CLOUD_SRV
  mkdir -p "$OUT/pids"; echo "$EDGE_SRV" > "$OUT/pids/edge-server"
  SAMPLER_ARGS=(--disk "$LD/edge")
else
  : "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
  DATA=/opt/edge/data
  docker rm -f laser-edge >/dev/null 2>&1; sudo rm -rf "$DATA"; sudo mkdir -p "$DATA"
  docker run -d --name laser-edge --network host --cap-add SYS_NICE --security-opt seccomp=unconfined \
    --ulimit memlock=-1:-1 -v "$DATA:/data" -e IGGY_PATH=/data -e IGGY_ROOT_USERNAME=iggy -e IGGY_ROOT_PASSWORD="$EDGE_PW" \
    -e IGGY_TCP_ADDRESS=127.0.0.1:8090 -e IGGY_HTTP_ENABLED=false -e IGGY_QUIC_ENABLED=false -e IGGY_WEBSOCKET_ENABLED=false \
    ${EDGE_POOL:+-e IGGY_MEMORY_POOL_SIZE="$EDGE_POOL"} "$IGGY_IMAGE" >/dev/null
  wait_port 8090 || { echo "edge server did not start"; docker logs laser-edge | tail; exit 1; }
  export EDGE_CONNECTION="iggy:$EDGE_PW@127.0.0.1:8090" CUT_MODE=iptables
  SAMPLER_ARGS=(--server laser-edge --disk "$DATA")
fi

# The edge topic: persisted (on disk before each acknowledgement) and capped at EDGE_MAX_TOPIC.
EDGE_STREAM=${EDGE_STREAM:-edge-fleet}
if [ "${LOCAL:-0}" = 1 ]; then CLI=(${IGGY_CLI_BIN:+env IGGY_USERNAME=iggy IGGY_PASSWORD=$EDGE_PW $IGGY_CLI_BIN})
else CLI=(docker exec -e IGGY_USERNAME=iggy -e IGGY_PASSWORD="$EDGE_PW" laser-edge iggy); fi
if [ ${#CLI[@]} -gt 0 ]; then
  P=$([ "${LOCAL:-0}" = 1 ] && echo $EP || echo 8090)
  "${CLI[@]}" --tcp-server-address 127.0.0.1:$P stream create "$EDGE_STREAM" >/dev/null
  "${CLI[@]}" --tcp-server-address 127.0.0.1:$P topic create "$EDGE_STREAM" readings \
    "$EDGE_PARTITIONS" none --max-topic-size "$EDGE_MAX_TOPIC" --durability persisted >/dev/null \
    && EDGE_TOPIC="persisted, max $EDGE_MAX_TOPIC" || { echo "could not create the persisted edge topic"; exit 1; }
else
  EDGE_TOPIC="created by the SDK"
fi

meta() { curl -fs -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/$1" 2>/dev/null | sed 's#.*/##'; }
{
  echo "{"
  echo "  \"edge_server\": \"$([ "${LOCAL:-0}" = 1 ] && echo "local $(basename "$IGGY_SERVER_BIN")" || echo "$IGGY_IMAGE")\", \"edge_topic\": \"$EDGE_TOPIC\","
  echo "  \"edge_memory_pool\": \"${EDGE_POOL:-as shipped}\", \"cloud\": \"$([ "${LOCAL:-0}" = 1 ] && echo local stand-in || echo LaserData Cloud)\","
  echo "  \"laser_sdk\": \"$($PY -c 'import importlib.metadata as m; print(m.version("laser-sdk"))')\","
  echo "  \"python\": \"$($PY -c 'import platform; print(platform.python_version())')\", \"arch\": \"$(uname -m)\","
  echo "  \"edge_cores\": $(getconf _NPROCESSORS_ONLN), \"edge_zone\": \"$(meta zone)\", \"edge_machine\": \"$(meta machine-type)\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $EDGE_RATE, \"partitions\": $EDGE_PARTITIONS,"
  echo "  \"plan\": $(run store_forward.py plan | tr "'" '"'),"
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$OUT/env.json"
cat "$OUT/env.json"

$PY "$HERE/edge/sampler.py" --out "$OUT" "${SAMPLER_ARGS[@]}" &
SAMPLER=$!
STATUS=0
run store_forward.py cleanup --side cloud >/dev/null 2>&1 || true   # a leftover cloud stream from an earlier run
run store_forward.py forward & FWD=$!
sleep 3
run store_forward.py devices & DEV=$!
run store_forward.py cut || STATUS=1
wait "$DEV" || STATUS=1
wait "$FWD" || STATUS=1
printf 'edge\tverify' > "$OUT/phase"
run store_forward.py verify || STATUS=1
run store_forward.py cleanup --side both || true
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; wait $SAMPLER
for p in "${PIDS_TO_KILL[@]}"; do kill -CONT "$p" 2>/dev/null; kill "$p" 2>/dev/null; done
[ "${LOCAL:-0}" = 1 ] || docker rm -f laser-edge >/dev/null 2>&1
echo "status $STATUS"
exit $STATUS
