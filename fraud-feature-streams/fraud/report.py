"""Checks the run and writes its numbers: <test>.json and latency-seconds.csv.

Fails the run when any payment that was acknowledged has no decision, has two, or (with replay)
was not read back exactly once; when a drained card was approved past the limit; or when a send
failed.

  python report.py --test burst [--replay]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys

import common as c
import schema as s
from hist import Hist


def popcount(b: bytes, n: int) -> int:
    return sum(bin(x).count("1") for x in b[: (n + 7) // 8])


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", required=True)
    p.add_argument("--replay", action="store_true")
    a = p.parse_args()
    out = c.OUT
    producers = [c.load_result(f"producer-{k}") for k in range(s.PRODUCERS)]
    readers = [json.loads((out / f"decisions-{r}.json").read_text()) for r in range(s.READERS)]
    workers = [c.load_result(f"features-{w}") for w in range(s.WORKERS)]
    replay = c.load_result("replay") if a.replay else None
    cap = s.expected_per_producer()

    sent = sum(pr.get("sent", 0) for pr in producers)
    failed = sum(len(pr.get("failed", [])) for pr in producers)
    missing = cross_dups = 0
    replay_missing = 0
    for k, pr in enumerate(producers):
        n = pr.get("sent", 0)
        failed_set = set(pr.get("failed", []))
        merged = bytearray((cap + 7) // 8)
        for r in range(s.READERS):
            bits = (out / f"bits-decisions-{r}-p{k}.bin").read_bytes()
            cross_dups += popcount(bytes(x & y for x, y in zip(merged, bits)), cap)
            merged = bytearray(x | y for x, y in zip(merged, bits))
        miss, _ = c.missing_from_bits(merged, n)
        missing += miss - sum(1 for q in failed_set if not merged[q >> 3] & (1 << (q & 7)))
        if a.replay:
            rbits = (out / f"bits-replay-p{k}.bin").read_bytes()
            rmiss, _ = c.missing_from_bits(bytearray(rbits), n)
            replay_missing += rmiss - sum(1 for q in failed_set if not rbits[q >> 3] & (1 << (q & 7)))

    duplicates = sum(r["duplicates"] for r in readers) + cross_dups
    phases: dict[str, dict[str, Hist]] = {}
    seconds: dict[int, Hist] = {}
    for r in readers:
        for ph, d in r["phases"].items():
            for k, h in d.items():
                phases.setdefault(ph, {}).setdefault(k, Hist()).merge(Hist.from_json(h))
        for sec, h in r["seconds"].items():
            seconds.setdefault(int(sec), Hist()).merge(Hist.from_json(h))
    order = [name for _, name in s.phases()]
    with open(out / "latency-seconds.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["second", "phase", "decisions", "p50_ms", "p99_ms", "p999_ms", "max_ms"])
        for sec in sorted(seconds):
            sm = seconds[sec].summary()
            w.writerow([sec, s.phase_at(s.phases(), sec), sm["n"], sm["p50"], sm["p99"], sm["p999"], sm["max"]])
    drain = {k: sum(r[k] for r in readers) for k in
             ("drain_payments", "drain_past_limit", "drain_approved_past_limit", "drain_stale_counts")}
    checks = {
        "every_payment_acknowledged": failed == 0,
        "every_payment_one_decision": missing == 0 and duplicates == 0,
        "drained_cards_declined_past_limit": drain["drain_approved_past_limit"] == 0 and drain["drain_stale_counts"] == 0,
    }
    if a.replay:
        checks["replay_read_every_payment_once"] = replay_missing == 0 and (replay or {}).get("duplicates", 1) == 0
    result = {
        "test": a.test, "partitions": s.PARTITIONS, "producers": s.PRODUCERS, "workers": s.WORKERS,
        "readers": s.READERS, "retention_ms": s.RETENTION_MS, "max_wait_ms": s.MAX_WAIT_MS,
        "schedule": s.schedule()[0], "duration_s": s.schedule()[1],
        "payments_sent": sent, "send_failed": failed,
        "decisions": sum(r["decisions"] for r in readers), "declined": sum(r["declined"] for r in readers),
        "missing_decisions": missing, "duplicate_decisions": duplicates, **drain,
        "read_errors": {**{k: v for r in readers for k, v in r["errors"].items()},
                        **{k: v for w in workers for k, v in w.get("errors", {}).items()}},
        "producer_send_ack_ms": [pr.get("send_ack_ms") for pr in producers],
        "producer_mean_batch": [pr.get("mean_batch") for pr in producers],
        "producer_max_schedule_lag_ms": [pr.get("max_schedule_lag_ms") for pr in producers],
        "phases": {ph: {k: h.summary() for k, h in phases[ph].items()} for ph in order if ph in phases},
        "replay": replay, "replay_missing": replay_missing if a.replay else None,
        "aborted": (out / "abort").read_text() if (out / "abort").exists() else None,
        "linger_ms": s.LINGER_MS, "read_mode": s.READ_MODE, "min_count": s.MIN_COUNT, "poll_retry_ms": s.POLL_RETRY_MS, "commit_ms": s.COMMIT_MS, "max_batch": s.MAX_BATCH,
        "checks": checks, "pass": all(checks.values()),
    }
    c.write_result(a.test, result)
    print(json.dumps({k: result[k] for k in ("payments_sent", "decisions", "missing_decisions",
                                              "duplicate_decisions", "send_failed", "aborted", "checks", "pass")}))
    for ph, d in result["phases"].items():
        print(f"  {ph:<12} end-to-end {d['end_to_end']}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
