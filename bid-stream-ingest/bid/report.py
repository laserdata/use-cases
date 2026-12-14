"""Checks the run and writes its numbers: <test>.json and latency-seconds.csv.

Fails the run when a request was not acknowledged, when any bidder missed a request, read one twice
or out of order, when the exchange is missing a reply or read one twice, when an ad event was not
read exactly once by the reporting service (and, with --replay, by the replay), or when a send failed.
The share of replies that arrived before the deadline and the latency percentiles are reported, not
checked: the blog states them as measured.

  python report.py --test peak [--replay]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys

import common as c
import schema as s
from hist import Hist
from stalls import episodes


def popcount(b: bytes, n: int) -> int:
    return sum(bin(x).count("1") for x in b[: (n + 7) // 8])


def bits(name: str) -> bytearray:
    return bytearray((c.OUT / name).read_bytes())


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", required=True)
    p.add_argument("--replay", action="store_true")
    a = p.parse_args()
    out = c.OUT
    cap = s.expected_per_shard()
    senders = [c.load_result(f"exchange-send-{k}") for k in range(s.SHARDS)]
    bidders = [c.load_result(f"bidder-{b}") for b in range(s.BIDDERS)]
    collectors = [json.loads((out / f"exchange-collect-{k}.json").read_text()) for k in range(s.REPLY_PARTITIONS)]
    live = c.load_result("events-live")
    replay = c.load_result("events-replay") if a.replay else None

    sent = sum(x.get("sent", 0) for x in senders)
    req_failed = sum(len(x.get("failed", [])) for x in senders)
    bidder_missing = reply_missing = 0
    reply_failed = sum(len(v) for b in bidders for v in b.get("reply_send_failed", {}).values())
    reply_bits = {(k, b): bits(f"bits-replies-c{k}-b{b}.bin") for k in range(s.REPLY_PARTITIONS) for b in range(s.BIDDERS)}
    for k, snd in enumerate(senders):
        n, failed = snd.get("sent", 0), set(snd.get("failed", []))
        for b in range(s.BIDDERS):
            got = bits(f"bits-bidder{b}-s{k}.bin")
            miss, _ = c.missing_from_bits(got, n)
            bidder_missing += miss - sum(1 for q in failed if not got[q >> 3] & (1 << (q & 7)))
            # a reply is owed for every request the bidder read whose reply was acknowledged; it must
            # have reached the collector that owns the auction (keyed by auction id)
            rfail = set()
            for part, v in bidders[b].get("reply_send_failed", {}).items():
                if int(part) // s.COLLECTORS == k:
                    rfail.update(v)
            owners = [reply_bits[(k * s.COLLECTORS + j, b)] for j in range(s.COLLECTORS)]
            for q in range(n):
                i, m = q >> 3, 1 << (q & 7)
                if got[i] & m and q not in rfail:
                    rb = owners[s.reply_partition(k, q) - k * s.COLLECTORS]
                    if not rb[i] & m:
                        reply_missing += 1

    events_sent = sum(x["events_sent"] for x in collectors)
    ev_failed = sum(len(x.get("event_send_failed", [])) for x in collectors)
    ev_missing = {"live": 0, "replay": 0}
    for mode in ("live", "replay") if a.replay else ("live",):
        for k, col in enumerate(collectors):
            miss, _ = c.missing_from_bits(bits(f"bits-events-{mode}-s{k}.bin"), col["events_sent"])
            ev_missing[mode] += miss - len(col.get("event_send_failed", []))

    phases: dict[str, dict[str, Hist]] = {}
    seconds: dict[int, Hist] = {}
    late_by_phase: dict[str, int] = {}
    replies_by_phase: dict[str, int] = {}
    for col in collectors:
        for ph, d in col["phases"].items():
            for k, h in d.items():
                phases.setdefault(ph, {}).setdefault(k, Hist()).merge(Hist.from_json(h))
        for sec, h in col["seconds"].items():
            seconds.setdefault(int(sec), Hist()).merge(Hist.from_json(h))
        for ph, v in col["late_by_phase"].items():
            late_by_phase[ph] = late_by_phase.get(ph, 0) + v
        for ph, v in col["replies_by_phase"].items():
            replies_by_phase[ph] = replies_by_phase.get(ph, 0) + v
    order = [name for _, name in s.phases()]
    with open(out / "latency-seconds.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["second", "phase", "replies", "p50_ms", "p99_ms", "p999_ms", "max_ms"])
        for sec in sorted(seconds):
            sm = seconds[sec].summary()
            w.writerow([sec, s.phase_at(s.phases(), sec), sm["n"], sm["p50"], sm["p99"], sm["p999"], sm["max"]])

    replies = sum(x["replies"] for x in collectors)
    late = sum(x["late"] for x in collectors)
    dup_bidder = sum(b.get("duplicates", 0) for b in bidders)
    ooo = sum(b.get("out_of_order", 0) for b in bidders)
    dup_reply = sum(x["duplicates"] for x in collectors)
    # produced batches per second, across every lane (the server keeps per-batch state)
    lanes = ([x["lane"] for x in senders] + [l for b in bidders for l in b.get("reply_lanes", [])]
             + [l for x in collectors for l in x.get("event_lanes", [])])
    # produced batches per second by phase, summed over every lane, written to <test>.json and env.json
    per_sec: dict[int, int] = {}
    for l in lanes:
        for k, v in l.get("per_second", {}).items():
            per_sec[int(k)] = per_sec.get(int(k), 0) + v
    by_phase: dict[str, list[int]] = {}
    for sec, v in per_sec.items():
        if 0 <= sec < s.schedule()[1]:
            by_phase.setdefault(s.phase_at(s.phases(), sec), []).append(v)
    batches_by_phase = {ph: {"mean": round(sum(v) / len(v), 1), "max": max(v)} for ph, v in by_phase.items()}
    env_f = out / "env.json"
    if env_f.exists():
        env = json.loads(env_f.read_text())
        env["batches_per_s_by_phase"] = batches_by_phase
        env_f.write_text(json.dumps(env, indent=2))
    checks = {
        "every_request_acknowledged": req_failed == 0,
        "every_bidder_read_every_request_once_in_order": bidder_missing == 0 and dup_bidder == 0 and ooo == 0,
        "every_reply_read_once": reply_failed == 0 and reply_missing == 0 and dup_reply == 0,
        "every_event_read_once_live": ev_failed == 0 and ev_missing["live"] == 0 and live.get("duplicates", 1) == 0,
    }
    if a.replay:
        checks["every_event_read_once_on_replay"] = ev_missing["replay"] == 0 and (replay or {}).get("duplicates", 1) == 0
    result = {
        "test": a.test, "shards": s.SHARDS, "bidders": s.BIDDERS, "event_partitions": s.EVENT_PARTITIONS,
        "deadline_ms": s.DEADLINE_MS, "think_ms": [s.THINK_MIN_MS, s.THINK_MAX_MS],
        "request_bytes": s.REQUEST_BYTES, "reply_bytes": s.REPLY_BYTES, "event_bytes": s.EVENT_BYTES,
        "linger_ms": {"request": s.LINGER_REQUEST_MS, "reply": s.LINGER_REPLY_MS, "event": s.LINGER_EVENT_MS},
        "max_batch": s.MAX_BATCH, "max_wait_ms": s.MAX_WAIT_MS, "min_count": s.MIN_COUNT, "commit_ms": s.COMMIT_MS,
        "event_retention_ms": s.EVENT_RETENTION_MS, "event_retention_h": s.EVENT_RETENTION_MS / 3_600_000, "click_share": s.CLICK_SHARE, "auction_retention_ms": s.AUCTION_RETENTION_MS,
        "schedule": s.schedule()[0], "duration_s": s.schedule()[1],
        "requests_sent": sent, "request_send_failed": req_failed,
        "bidder_requests_read": sum(b.get("requests", 0) for b in bidders), "bidder_missing": bidder_missing,
        "bidder_duplicates": dup_bidder, "bidder_out_of_order": ooo,
        "replies_read": replies, "reply_missing": reply_missing, "reply_duplicates": dup_reply,
        "reply_send_failed": reply_failed,
        "replies_late": late, "on_time_share": round(1 - late / replies, 6) if replies else None,
        "on_time_by_phase": {ph: round(1 - late_by_phase.get(ph, 0) / n, 6) for ph, n in replies_by_phase.items()},
        "late_by_phase": late_by_phase,
        "auctions": {k: sum(x[k] for x in collectors) for k in
                     ("auctions_closed", "closed_all_replied", "closed_at_deadline", "auctions_won", "events_win", "events_click")},
        "events_sent": events_sent, "event_send_failed": ev_failed, "events_missing": ev_missing,
        "events_live": {k: v for k, v in live.items() if k != "errors"}, "events_replay": replay,
        "read_errors": {k: v for x in collectors + bidders + [live] + ([replay] if replay else [])
                        for k, v in (x or {}).get("errors", {}).items()},
        "batches_per_s_total": round(sum(l.get("batches_per_s") or 0 for l in lanes), 1),
        "batches_per_s_by_phase": batches_by_phase,
        "lanes": [{k: v for k, v in l.items() if k != "per_second"} for l in lanes],
        "max_schedule_lag_ms": [x.get("max_schedule_lag_ms") for x in senders],
        "backpressure_s": [x.get("backpressure_s") for x in senders],
        "phases": {ph: {k: h.summary() for k, h in phases[ph].items()} for ph in order if ph in phases},
        "aborted": (out / "abort").read_text() if (out / "abort").exists() else None,
        "stalls": {k: v for k, v in episodes([r for x in collectors for r in x["slow"]]).items() if k != "list"},
        "checks": checks, "pass": all(checks.values()),
    }
    c.write_result(a.test, result)
    print(json.dumps({k: result[k] for k in ("requests_sent", "replies_read", "replies_late", "on_time_share",
                                              "events_sent", "batches_per_s_total", "batches_per_s_by_phase", "stalls", "aborted", "checks", "pass")}))
    for ph, d in result["phases"].items():
        print(f"  {ph:<11} transport {d['transport']}  round trip {d['round_trip']}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
