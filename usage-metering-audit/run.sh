#!/usr/bin/env bash
# Runs one usage-metering test from the application VM against a LaserData Cloud cluster.
#
#   TEST=ramp ./run.sh       find a send rate the cluster sustains (footprint ramp, run this first)
#   TEST=billing ./run.sh    7.2M usage events from 1,000 tenants at RATE/s (2,000) for 60 min, with
#                            re-sends, retried sends through network cuts, an emitter kill and five
#                            meter kills; then verify the bill and audit it by timestamp, offset and in full
#   TEST=delay ./run.sh      no faults: send-to-meter delay at each rate in DELAY_RATES (5 min each)
#   TEST=audit ./run.sh      re-run the audits on a billing run's data later (AUDIT_OF=<that run's out dir>);
#                            only the latest billing run's stream is on the cluster, since each billing run
#                            starts by deleting the previous one
#   FOOTPRINT_SCALE=0.1 ...  a 10% trial (6 min instead of 60, same rate)
#
# Needs LASER_CONNECTION_STRING for the cluster (never written to the results).
# Writes to $FOOTPRINT_OUT: env.json, samples.csv (client memory and CPU once a second),
# events.jsonl, emitter.jsonl, meter.jsonl, verify.json, audit-*.json, totals.csv, ledger.bin.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
: "${LASER_CONNECTION_STRING:?set LASER_CONNECTION_STRING}"
export FOOTPRINT_OUT=${FOOTPRINT_OUT:-$HERE/results/local} FOOTPRINT_SCALE=${FOOTPRINT_SCALE:-1}
TEST=${TEST:?set TEST to ramp, billing, delay or audit}
RATE=${RATE:-2000}; SECONDS_=${RUN_SECONDS:-3600}; RESEND=${RESEND_RATE:-0.02}
METER_KILLS=${METER_KILLS:-5}; EMITTER_KILLS=${EMITTER_KILLS:-1}; CUTS=${CUTS:-2}; CUT_SECONDS=${CUT_SECONDS:-10}
DELAY_RATES=${DELAY_RATES:-1000,2000,5000}
PY=${PYTHON:-python3}
OUT=$FOOTPRINT_OUT
if [ "$TEST" = audit ]; then
  OUT=${AUDIT_OF:?set AUDIT_OF to the billing run output dir}; export FOOTPRINT_OUT=$OUT
else
  rm -rf "$OUT" && mkdir -p "$OUT"
fi
CLUSTER_HOST=${LASER_CONNECTION_STRING##*@}
ENVF="$OUT/env.json"; [ "$TEST" = audit ] && ENVF="$OUT/env-audit-$(date -u +%s).json"
{
  echo "{"
  echo "  \"cluster\": \"LaserData Cloud, cluster mode, 3 nodes\", \"cluster_region\": \"$(echo "$CLUSTER_HOST" | cut -d. -f2-3)\","
  echo "  \"laser_sdk\": \"$($PY -c 'import importlib.metadata as m; print(m.version("laser-sdk"))')\","
  echo "  \"python\": \"$($PY -c 'import platform; print(platform.python_version())')\","
  echo "  \"client_host_cpu\": \"$(lscpu 2>/dev/null | sed -n 's/^Model name:\s*//p' | head -1)\", \"client_cores\": $(nproc 2>/dev/null || sysctl -n hw.ncpu), \"client_memory_mib\": $(free -m 2>/dev/null | awk '/Mem:/{print $2}' || echo 0),"
  echo "  \"client_zone\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/zone 2>/dev/null | sed 's#.*/##')\","
  echo "  \"client_machine\": \"$(curl -fs -m 2 -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/machine-type 2>/dev/null | sed 's#.*/##')\","
  echo "  \"test\": \"$TEST\", \"scale\": $FOOTPRINT_SCALE, \"rate\": $RATE, \"run_seconds\": $SECONDS_, \"resend_rate\": $RESEND,"
  echo "  \"meter_kills\": $METER_KILLS, \"emitter_kills\": $EMITTER_KILLS, \"cuts\": $CUTS, \"cut_seconds\": $CUT_SECONDS,"
  echo "  \"partitions\": ${METER_PARTITIONS:-12}, \"tenants\": ${METER_TENANTS:-1000}, \"delay_rates\": \"$DELAY_RATES\","
  echo "  \"started\": \"$(date -u +%FT%TZ)\""
  echo "}"
} > "$ENVF"
cat "$ENVF"
M="$HERE/metering"
fp() { "$PY" "$HERE/footprint/$@"; }
mt() { "$PY" "$M/$@"; }
STATUS=0

# Runs the meter until it reports it is finished; a killed meter is started again after 5 s.
meter_loop() {
  until [ -f "$OUT/meter_finished" ]; do mt meter.py >> "$OUT/meter.log" 2>&1; [ -f "$OUT/meter_finished" ] || sleep 5; done
}
# Runs the emitter until it exits cleanly; a killed emitter restarts from its checkpoint after 2 s.
emitter_loop() {
  until mt emitter.py --rate "$1" --seconds "$2" --resend-rate "$3" --test "$4" >> "$OUT/emitter.log" 2>&1; do sleep 2; done
  touch "$OUT/emit_done"
}
# Deletes the test's stream (METER_STREAM) if it exists.
delete_stream() {
  "$PY" -c "import asyncio,sys; sys.path.insert(0,'$M'); import usage as u
async def go():
    l = await u.c.connect()
    try: await l.stream(u.STREAM).delete()
    finally: await l.close()
asyncio.run(go())" > /dev/null 2>&1 || true
}
# After a run: keeps the stream for later audits (TEST=audit) unless KEEP_STREAM=0.
cleanup_stream() {
  [ "${KEEP_STREAM:-1}" = 1 ] && return 0
  delete_stream
}

SAMPLER=""
if [ "$TEST" = ramp ] || [ "$TEST" = billing ]; then fp sampler.py --out "$OUT" & SAMPLER=$!; fi
case "$TEST" in
  ramp)
    fp ramp.py ${RAMP_STEPS:+--steps $RAMP_STEPS} || STATUS=1
    ;;
  billing)
    export METER_STREAM=${METER_STREAM:-usage-metering}
    # Every billing run starts on a fresh stream. The previous run's stream is kept for a later
    # TEST=audit (see cleanup_stream), and appending to it would mix two runs' records: the full
    # audit and the meter's consumer group would both see the earlier run.
    delete_stream
    printf 'billing\trun' > "$OUT/phase"
    meter_loop & MLOOP=$!
    sleep 3
    emitter_loop "$RATE" "$SECONDS_" "$RESEND" billing & ELOOP=$!
    mt chaos.py --seconds "$SECONDS_" --meter-kills "$METER_KILLS" --emitter-kills "$EMITTER_KILLS" \
       --cuts "$CUTS" --cut-seconds "$CUT_SECONDS" >> "$OUT/chaos.log" 2>&1 & CHAOS=$!
    wait "$ELOOP"; wait "$MLOOP"; wait "$CHAOS"  # chaos stops once the emitter is done, after any cut in progress
    printf 'billing\tverify' > "$OUT/phase"
    mt verify.py || STATUS=1
    W=$(( $(awk -v s="$SECONDS_" -v f="$FOOTPRINT_SCALE" 'BEGIN{print int(s*f/60)}') ))
    printf 'billing\taudit' > "$OUT/phase"
    mt audit.py window --from-minute $(( W / 3 )) --to-minute $(( W / 2 )) || STATUS=1
    mt audit.py dispute || STATUS=1
    mt audit.py full || STATUS=1
    cleanup_stream
    ;;
  delay)
    for R in ${DELAY_RATES//,/ }; do
      export METER_STREAM="usage-delay-$R" METER_TEST="delay-$R"
      delete_stream  # fresh stream for each rate
      SUB="$OUT/rate-$R"; mkdir -p "$SUB"
      ( export FOOTPRINT_OUT="$SUB"; OUT="$SUB"; printf 'delay\trate-%s' "$R" > "$OUT/phase"
        fp sampler.py --out "$OUT" & SP=$!
        meter_loop & ML=$!
        sleep 3
        emitter_loop "$R" "${DELAY_SECONDS:-300}" 0 "delay-$R"
        wait $ML
        mt verify.py; RC=$?
        touch "$OUT/stop"; wait $SP; exit $RC ) || STATUS=1
      KEEP_STREAM=${KEEP_STREAM:-0} cleanup_stream
    done
    ;;
  audit)
    mt audit.py window --from-minute "${AUDIT_FROM_MIN:-20}" --to-minute "${AUDIT_TO_MIN:-30}" || STATUS=1
    mt audit.py dispute || STATUS=1
    mt audit.py full || STATUS=1
    exit $STATUS
    ;;
esac
printf 'done\tdone' > "$OUT/phase"
touch "$OUT/stop"; [ -n "$SAMPLER" ] && wait $SAMPLER
echo "status $STATUS"
exit $STATUS
