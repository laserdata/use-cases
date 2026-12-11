"""Checks the run against an offline ground truth and writes its numbers: <test>.json,
latency-seconds.csv and latency-partition-seconds.csv.

Ground truth: every acknowledged event, from the producers' local logs, run through the same rules
(rules.py) in each user's order, offline. The actions the push/offer service received must match it
exactly: none missing, none spurious (an action the rules would not fire, or the wrong rule), none
repeated.

Latency is kept per partition and per second. A killed trigger process holds back its own partition's
actions until it is back, so for each kill the report measures that partition's catch-up (from the
kill until every action is back inside the budget for 30 s in a row) and keeps the seconds until it
is back to normal (every action under TRIG_NORMAL_MS) out of the per-phase numbers, which then describe every other partition and the restarted one outside its
catch-up. The catch-up itself is reported on its own.

  python report.py --test full
"""
from __future__ import annotations

import argparse
import csv
import json
import sys

import common as c
import rules
import schema as s
from hist import Hist

STEADY_S = 30  # a catch-up ends when every action is inside the limit for this many seconds in a row
# The catch-up cut out of the per-phase numbers lasts until the restarted partition's slowest action per
# second is back under NORMAL_MS (above the ~200 ms read stall, issue #16), not just under the budget.
NORMAL_MS = float(__import__("os").environ.get("TRIG_NORMAL_MS", "300"))


def ground_truth(k: int, cap: int) -> tuple[bytearray, int, dict]:
    truth = bytearray(cap)
    users = rules.Users()
    data = (c.OUT / f"events-log-{k}.bin").read_bytes()
    n, by_rule = 0, {}
    for seq, created, user, kind, product, cents in s.LOG.iter_unpack(data):
        rule, _ = users.apply(user, created, kind, product, cents)
        n += 1
        if rule:
            truth[seq] = rule
            by_rule[rule] = by_rule.get(rule, 0) + 1
    return truth, n, by_rule


def events_of(name: str) -> list[dict]:
    out = []
    p = c.OUT / "events.jsonl"
    if p.exists():
        for line in p.read_text().splitlines():
            e = json.loads(line)
            if e.get("event") == name:
                out.append(e)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", required=True)
    a = ap.parse_args()
    out = c.OUT
    t0 = s.start_ns() / 1e9
    cap = s.expected_per_producer()
    producers = [c.load_result(f"producer-{k}") for k in range(s.PRODUCERS)]
    apps = [json.loads((out / f"app-{r}.json").read_text()) for r in range(s.READERS)]
    triggers = [json.loads(p.read_text()) for p in sorted(out.glob("trigger-*-*.json"))]

    # 1. Actions against the ground truth.
    missing = spurious = wrong_rule = cross_dups = 0
    truth_total, truth_by_rule, logged = 0, {}, 0
    for k in range(s.PRODUCERS):
        truth, n, by_rule = ground_truth(k, cap)
        logged += n
        for r, v in by_rule.items():
            truth_by_rule[s.RULES[r]] = truth_by_rule.get(s.RULES[r], 0) + v
        recv = bytearray(cap)
        for r in range(s.READERS):
            got = (out / f"rules-app-{r}-p{k}.bin").read_bytes()
            for i, v in enumerate(got):
                if v:
                    if recv[i]:
                        cross_dups += 1
                    recv[i] = v
        for i in range(cap):
            t, g = truth[i], recv[i]
            if t:
                truth_total += 1
                if not g:
                    missing += 1
                elif g != t:
                    wrong_rule += 1
            elif g:
                spurious += 1
    duplicates = sum(x["duplicates"] for x in apps) + cross_dups
    received = sum(x["actions"] for x in apps)

    # 2. Restarts: when each partition was killed, and how long its actions took to be back in budget.
    kills = events_of("trigger_killed")
    starts = [e for e in events_of("trigger_start") if e.get("restart")]
    rebuilt = events_of("trigger_rebuilt")
    sec_hist: dict[tuple[int, int], dict[str, Hist]] = {}
    for x in apps:
        for key, d in x["seconds"].items():
            p, sec = (int(v) for v in key.split(":"))
            tgt = sec_hist.setdefault((p, sec), {})
            for name, h in d.items():
                tgt.setdefault(name, Hist()).merge(Hist.from_json(h))
    last_sec = max((sec for _, sec in sec_hist), default=0)
    windows, restarts = {}, []
    for kill in kills:
        p, ks = kill["partition"], int(kill["at_s"])
        def first_ok(limit: float):
            for sec in range(ks, last_sec + 1):
                if all((sec_hist.get((p, j), {}).get("end_to_end") is None
                        or sec_hist[(p, j)]["end_to_end"].max <= limit)
                       for j in range(sec, min(sec + STEADY_S, last_sec + 1))):
                    return sec
            return None
        back = first_ok(s.BUDGET_MS)
        normal = first_ok(NORMAL_MS)
        end = normal if normal is not None else last_sec + 1
        windows.setdefault(p, []).append((ks, end))
        win = Hist()
        for sec in range(ks - 5, end):  # events created just before the kill whose actions were still queued
            h = sec_hist.get((p, sec), {}).get("end_to_end")
            if h:
                win.merge(h)
        start = next((e for e in starts if e["partition"] == p and e["t"] > kill["t"]), None)
        rb = next((e for e in rebuilt if e["partition"] == p and start and e["t"] >= start["t"]), None)
        restarts.append({
            "partition": p, "killed_at_s": round(kill["at_s"], 1),
            "restarted_after_s": round(start["t"] - kill["t"], 2) if start else None,
            "rebuild_seconds": rb["seconds"] if rb else None, "replayed_events": rb["replayed"] if rb else None,
            "users_rebuilt": rb["users"] if rb else None,
            "back_in_budget_after_s": (back - ks) if back is not None else None,
            "back_to_normal_after_s": (normal - ks) if normal is not None else None,
            "catch_up_end_to_end": win.summary(),
            "stored_offset": start["stored_offset"] if start else None,
            "last_action_source_offset": start["last_action_source_offset"] if start else None,
        })

    def in_window(p: int, sec: int) -> bool:
        return any(a0 - 5 <= sec < a1 for a0, a1 in windows.get(p, []))

    # 3. Latency per phase, restarted partitions' catch-up cut out; and with it, for the findings.
    ph = s.phases()
    phases: dict[str, dict[str, Hist]] = {}
    phases_all: dict[str, Hist] = {}
    seconds: dict[int, Hist] = {}
    for (p, sec), d in sec_hist.items():
        name = s.phase_at(ph, sec)
        phases_all.setdefault(name, Hist()).merge(d["end_to_end"])
        if in_window(p, sec):
            continue
        for k, h in d.items():
            phases.setdefault(name, {}).setdefault(k, Hist()).merge(h)
        seconds.setdefault(sec, Hist()).merge(d["end_to_end"])
    overall = Hist()
    for d in phases.values():
        overall.merge(d["end_to_end"])
    with open(out / "latency-seconds.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["second", "phase", "actions", "p50_ms", "p99_ms", "p999_ms", "max_ms"])
        for sec in sorted(seconds):
            sm = seconds[sec].summary()
            w.writerow([sec, s.phase_at(ph, sec), sm["n"], sm["p50"], sm["p99"], sm["p999"], sm["max"]])
    with open(out / "latency-partition-seconds.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["partition", "second", "actions", "p50_ms", "p99_ms", "max_ms", "catch_up"])
        for (p, sec) in sorted(sec_hist):
            sm = sec_hist[(p, sec)]["end_to_end"].summary()
            w.writerow([p, sec, sm["n"], sm["p50"], sm["p99"], sm["max"], int(in_window(p, sec))])

    # 4. Write batches per second (server memory grows with them; see the engineering doc).
    seconds_run = max((pr.get("seconds", 0) for pr in producers), default=0) or 1
    event_batches = sum(pr.get("batches", 0) for pr in producers)
    action_batches = sum(t.get("action_batches", 0) for t in triggers)
    batches = {"event_batches_per_s": round(event_batches / seconds_run, 1),
               "action_batches_per_s_lower_bound": round(action_batches / seconds_run, 1),
               "mean_event_batch": round(sum(pr.get("acked", 0) for pr in producers) / event_batches, 1) if event_batches else 0}
    try:
        env = json.loads((out / "env.json").read_text())
        env["measured"] = batches
        (out / "env.json").write_text(json.dumps(env, indent=2))
    except Exception:
        pass

    sent = sum(pr.get("sent", 0) for pr in producers)
    failed = sum(pr.get("failed", 0) for pr in producers)
    phase_sum = {n: {k: h.summary() for k, h in d.items()} for n, d in phases.items()}
    checks = {
        "every_event_acknowledged": failed == 0 and logged == sent,
        "actions_match_ground_truth": missing == 0 and spurious == 0 and wrong_rule == 0,
        "no_action_repeated": duplicates == 0,
        "p99_within_budget_every_phase": all(d["end_to_end"]["p99"] is not None and d["end_to_end"]["p99"] <= s.BUDGET_MS
                                             for d in phase_sum.values()),
        "every_restart_back_in_budget": all(r["back_in_budget_after_s"] is not None for r in restarts),
    }
    result = {
        "test": a.test, "partitions": s.PARTITIONS, "producers": s.PRODUCERS, "readers": s.READERS,
        "retention_ms": s.RETENTION_MS, "window_s": rules.WINDOW_NS / 1e9, "budget_ms": s.BUDGET_MS,
        "linger_ms": s.LINGER_MS, "max_batch": s.MAX_BATCH, "commit_ms": s.COMMIT_MS,
        "schedule": s.schedule()[0], "duration_s": s.schedule()[1],
        "events_sent": sent, "events_logged": logged, "send_failed": failed,
        "event_kinds": {k: sum(pr.get("kinds", {}).get(k, 0) for pr in producers)
                        for k in ("session_start", "view", "cart", "purchase")},
        "expected_actions": truth_total, "expected_by_rule": truth_by_rule, "actions_received": received,
        "missing_actions": missing, "spurious_actions": spurious, "wrong_rule": wrong_rule,
        "duplicate_actions": duplicates,
        "duplicate_examples": [x for app in apps for x in app.get("duplicate_examples", [])][:20],
        "read_errors": {**{k: v for x in apps for k, v in x["errors"].items()},
                        **{k: v for t in triggers for k, v in t.get("errors", {}).items()}},
        "restarts": restarts,
        "phases": {n: phase_sum[n] for _, n in ph if n in phase_sum},
        "phases_with_catch_up": {n: phases_all[n].summary() for _, n in ph if n in phases_all},
        "overall_end_to_end": overall.summary(),
        "producer_send_ack_ms": [pr.get("send_ack_ms") for pr in producers],
        "producer_max_schedule_lag_ms": [pr.get("max_schedule_lag_ms") for pr in producers],
        "batches": batches, "triggers": triggers,
        "aborted": (out / "abort").read_text() if (out / "abort").exists() else None,
        "checks": checks, "pass": all(checks.values()) and not (out / "abort").exists(),
    }
    c.write_result(a.test, result)
    print(json.dumps({k: result[k] for k in ("events_sent", "expected_actions", "actions_received", "missing_actions",
                                              "spurious_actions", "wrong_rule", "duplicate_actions", "aborted",
                                              "checks", "pass")}))
    for n, d in result["phases"].items():
        print(f"  {n:<12} end-to-end {d['end_to_end']}")
    for r in restarts:
        print(f"  restart p{r['partition']} at {r['killed_at_s']} s: back in budget after {r['back_in_budget_after_s']} s, "
              f"rebuild {r['rebuild_seconds']} s ({r['replayed_events']} events), catch-up {r['catch_up_end_to_end']}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
