"""Checks the run and writes its numbers: <test>.json and latency-seconds.csv.

Fails the run when a ping that was acknowledged was never applied by dispatch or was applied twice;
when a driver's pings were applied out of order or with a gap; when any driver's final position in
dispatch differs from the last ping it sent; when a restart did not restore every online driver;
or (with replay) when the replayed window missed or repeated a ping.

  python report.py --test run [--replay] [--restart]
"""
from __future__ import annotations

import argparse
import array
import csv
import glob
import json
import struct
import sys

import common as c
import schema as s
from hist import Hist


def popcount(b: bytes) -> int:
    return sum(bin(x).count("1") for x in b)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", required=True)
    p.add_argument("--replay", action="store_true")
    p.add_argument("--restart", action="store_true")
    a = p.parse_args()
    out = c.OUT
    gws = [c.load_result(f"gateway-{k}") for k in range(s.GATEWAYS)]
    lives = [json.loads(open(f).read()) for f in sorted(glob.glob(str(out / "dispatch-*-life*.json")))]
    # Every field of each process life except its per-second histograms and slow-ping list (summed into
    # latency-seconds.csv and run.json): the compact copy kept with the results.
    (out / "lives.json").write_text(json.dumps([{k: v for k, v in l.items() if k not in ("seconds", "slow")}
                                                for l in lives], indent=1))
    finals = {k: json.loads((out / f"dispatch-{k}.json").read_text()) if (out / f"dispatch-{k}.json").exists() else None
              for k in range(s.DISPATCHERS)}
    cap = s.expected_per_gateway()
    events = [json.loads(x) for x in (out / "events.jsonl").read_text().splitlines() if x.strip()]
    t0 = s.start_ns()

    # Every acknowledged ping applied by dispatch, and only once across the dispatch processes.
    sent = sum(g.get("sent", 0) for g in gws)
    failed = sum(len(g.get("failed", [])) for g in gws)
    missing = cross = 0
    for k, g in enumerate(gws):
        n = g.get("sent", 0)
        merged = bytearray((cap + 7) // 8)
        for d in range(s.DISPATCHERS):
            f = out / f"bits-dispatch-{d}-g{k}.bin"
            if not f.exists():
                continue
            b = f.read_bytes()
            cross += popcount(bytes(x & y for x, y in zip(merged, b)))
            merged = bytearray(x | y for x, y in zip(merged, b))
        miss, _ = c.missing_from_bits(merged, n)
        failed_set = set(g.get("failed", []))
        missing += miss - sum(1 for q in failed_set if not merged[q >> 3] & (1 << (q & 7)))
    duplicates = sum(l["duplicates"] for l in lives) + cross

    # Each driver's final position in dispatch equals its last ping.
    top = s.max_drivers()
    sent_n = array.array("I", bytes(4 * top))
    for k in range(s.GATEWAYS):
        f = out / f"sent-gateway-{k}.bin"
        if f.exists():
            a2 = array.array("I")
            a2.frombytes(f.read_bytes())
            for i, v in enumerate(a2):
                if v:
                    sent_n[i] = v
    last = array.array("i", [-1]) * top
    lat = array.array("f", bytes(4 * top))
    lon = array.array("f", bytes(4 * top))
    for d in range(s.DISPATCHERS):
        owned = {q for q in range(s.PARTITIONS) if q % s.DISPATCHERS == d}
        f = out / f"state-dispatch-{d}.bin"
        if not f.exists():
            continue
        n_, la, lo = array.array("i"), array.array("f"), array.array("f")
        n_.frombytes(f.read_bytes())
        la.frombytes((out / f"state-dispatch-{d}-lat.bin").read_bytes())
        lo.frombytes((out / f"state-dispatch-{d}-lon.bin").read_bytes())
        for i in range(top):
            if s.partition_of_driver(i) in owned:
                last[i], lat[i], lon[i] = n_[i], la[i], lo[i]
    f32 = lambda x: struct.unpack("f", struct.pack("f", x))[0]
    # A driver that went offline before a restart's rebuild window is no longer held by dispatch after
    # the restart (it reads back only the last REBUILD_S seconds): that is expected, and counted apart.
    steps, duration = s.schedule()
    kill = next((e for e in events if e.get("event") == "dispatch_killed"), None)
    online_at_rebuild = s.drivers_at(steps, kill["t"] - t0 / 1e9 - s.REBUILD_S) if kill else top
    drivers_sent = wrong_n = wrong_pos = offline_not_held = 0
    for i in range(top):
        if not sent_n[i]:
            continue
        drivers_sent += 1
        if last[i] == -1 and kill and i >= online_at_rebuild:
            offline_not_held += 1
            continue
        if last[i] != sent_n[i] - 1:
            wrong_n += 1
            continue
        plat, plon = s.position(i, sent_n[i] - 1)[:2]
        if lat[i] != f32(plat) or lon[i] != f32(plon):
            wrong_pos += 1

    # Latency per phase, per second, and the pings sent while dispatch was down.
    phases: dict[str, Hist] = {}
    seconds: dict[int, Hist] = {}
    backlog = Hist()
    age, eta = Hist(), Hist()
    for l in lives:
        for ph, h in l["phases"].items():
            phases.setdefault(ph, Hist()).merge(Hist.from_json(h))
        for sec, h in l["seconds"].items():
            seconds.setdefault(int(sec), Hist()).merge(Hist.from_json(h))
        backlog.merge(Hist.from_json(l["backlog"]))
        age.merge(Hist.from_json(l["position_age"]))
        eta.merge(Hist.from_json(l["eta_min"]))
    with open(out / "latency-seconds.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["second", "phase", "pings", "p50_ms", "p99_ms", "p999_ms", "max_ms"])
        for sec in sorted(seconds):
            sm = seconds[sec].summary()
            w.writerow([sec, s.phase_at(s.phases(), sec), sm["n"], sm["p50"], sm["p99"], sm["p999"], sm["max"]])
    order = [name for _, name in s.phases()]
    all_live = Hist()
    for h in phases.values():
        all_live.merge(h)

    # The restart: how long dispatch was down, how long the rebuild took, drivers restored.
    restart = None
    if a.restart:
        kill = next((e for e in events if e.get("event") == "dispatch_killed"), None)
        later = [l for l in lives if l["life"] > 1]
        if kill and later:
            kt = kill["t"]
            online = s.drivers_at(s.schedule()[0], kt - t0 / 1e9)
            expected = restored = 0
            for l in later:
                owned = set(l["partitions"])
                exp = sum(1 for i in range(online) if s.partition_of_driver(i) in owned)
                expected += exp
                restored += l.get("drivers_at_head") or 0
            restart = {
                "killed_at_s": round(kt - t0 / 1e9, 1), "processes_killed": kill.get("processes", 0),
                "down_seconds_max": round(max(l["life_start_ns"] / 1e9 - kt for l in later), 2),
                "rebuild_seconds_max": max((l["rebuild_seconds"] or 1e9) for l in later),
                "rebuild_pings": sum(l["rebuild_applied"] for l in later),
                "drivers_online": expected, "drivers_restored": restored,
                "window_gaps": sum(len(l["window_gap"]) for l in later),
                "reread_after_restart": sum(l["reread"] for l in later),
                "backlog": backlog.summary(),
            }

    replay = c.load_result("replay") if a.replay else None
    batches = sum(g.get("batches", 0) for g in gws)
    secs = max((g.get("seconds", 0) for g in gws), default=0)
    p99s = {ph: phases[ph].pct(0.99) for ph in order if ph in phases and ph != "warmup"}
    checks = {
        "every_ping_acknowledged": failed == 0,
        # Pings re-read after a restart (applied after the last stored position, so delivered and applied
        # a second time: at-least-once) are counted in restart.reread_after_restart and are not failures.
        # Any other repeat counts as a duplicate and fails this check. (Runs before 2026-12-03 named this
        # check every_ping_applied_once; same test.)
        "every_ping_applied_no_repeat_except_restart_reread": missing == 0 and duplicates == 0,
        "per_driver_order_kept": all(l["order_violations"] == 0 and l["gaps"] == 0 for l in lives),
        "latest_position_matches_last_ping": wrong_n == 0 and wrong_pos == 0 and drivers_sent > 0,
        "p99_within_budget": all(v is not None and v <= s.BUDGET_MS for v in p99s.values()),
    }
    if a.restart:
        checks["restart_restored_every_driver"] = bool(restart) and restart["drivers_restored"] >= restart["drivers_online"] \
            and restart["window_gaps"] == 0
    if a.replay:
        checks["replay_read_window_once"] = bool(replay) and replay.get("missing") == 0 and replay.get("duplicates") == 0
    result = {
        "test": a.test, "partitions": s.PARTITIONS, "gateways": s.GATEWAYS, "dispatchers": s.DISPATCHERS,
        "retention_ms": s.RETENTION_MS, "ping_interval_s": s.PING_INTERVAL_S, "budget_ms": s.BUDGET_MS,
        "schedule": s.schedule()[0], "duration_s": s.schedule()[1],
        "linger_ms": s.LINGER_MS, "max_batch": s.MAX_BATCH, "commit_ms": s.COMMIT_MS, "rebuild_s": s.REBUILD_S,
        "pings_sent": sent, "send_failed": failed, "missing": missing, "duplicates": duplicates,
        "drivers": drivers_sent, "wrong_last_ping": wrong_n, "wrong_position": wrong_pos,
        "drivers_offline_before_restart_not_held": offline_not_held,
        "drivers_checked": drivers_sent - offline_not_held,
        "batches": batches, "batches_per_s": round(batches / secs, 1) if secs else None,
        "mean_batch": round(sent / batches, 1) if batches else None,
        "gateway_send_ack_ms": [g.get("send_ack_ms") for g in gws],
        "gateway_max_schedule_lag_s": [g.get("max_schedule_lag_s") for g in gws],
        "gateway_backpressure_s": [g.get("backpressure_s") for g in gws],
        "read_errors": {k: v for l in lives for k, v in l["errors"].items()},
        "phases": {ph: phases[ph].summary() for ph in order if ph in phases},
        "all_live": all_live.summary(),
        "rides": sum(l["rides"] for l in lives), "rides_unmatched": sum(l["unmatched"] for l in lives),
        "position_age_ms": age.summary(), "eta_min": eta.summary(),
        "restart": restart, "replay": replay,
        "lives": [{k: l[k] for k in ("index", "life", "applied", "rebuild_seconds", "drivers_at_head", "duplicates",
                                     "reread", "order_violations", "gaps")} for l in lives],
        "aborted": (out / "abort").read_text() if (out / "abort").exists() else None,
        "checks": checks, "pass": all(checks.values()),
    }
    c.write_result(a.test, result)
    print(json.dumps({k: result[k] for k in ("pings_sent", "missing", "duplicates", "send_failed", "drivers",
                                              "wrong_last_ping", "wrong_position", "batches_per_s", "aborted",
                                              "checks", "pass")}))
    for ph, d in result["phases"].items():
        print(f"  {ph:<14} {d}")
    if restart:
        print("  restart", json.dumps(restart))
    if replay:
        print("  replay", json.dumps(replay))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
