"""Checks the run and writes its numbers: <test>.json and latency-seconds.csv.

The run fails when any change was not acknowledged; when a view's final state differs from the
writers' true latest value for any key; when a view (its final process) missed or repeated any change;
or when any process of any view, including the ones killed, met a key's change out of order or with
one skipped; or when a restarted view never caught up.

  python report.py --test sale
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from array import array

import common as c
import schema as s
from hist import Hist


def views_files() -> dict[tuple[str, int], list[dict]]:
    out: dict[tuple[str, int], list[dict]] = {}
    for f in glob.glob(str(c.OUT / "view-*-p*-i*.json")):
        d = json.loads(open(f).read())
        out.setdefault((d["view"], d["partition"]), []).append(d)
    for v in out.values():
        v.sort(key=lambda d: d["incarnation"])
    return out


def compare(view: str, partition: int, writer: int, topic: str) -> dict:
    """Keys where the view's final state differs from the truth, and changes missing from it."""
    truth = (c.OUT / f"truth-{writer}.bin").read_bytes()
    state = (c.OUT / f"state-{view}-p{partition}.bin").read_bytes()
    n = s.keys_of(topic)
    parts = 3 if topic == s.CATALOG else 1
    ta, sa = array("i"), array("i")
    ta.frombytes(truth)
    sa.frombytes(state)
    if len(ta) != parts * n or len(sa) != parts * n:
        return {"mismatched_keys": -1, "keys_checked": 0, "error": "size"}
    bad = set()
    keys = 0
    for j in range(parts):
        off = j * n
        if ta[off:off + n] == sa[off:off + n]:
            continue
        for k in range(n):
            if ta[off + k] != sa[off + k]:
                bad.add(k)
    keys = sum(1 for k in range(n) if ta[k])  # keys that changed at least once in this partition
    return {"mismatched_keys": len(bad), "keys_checked": keys, "first_mismatches": sorted(bad)[:10]}


def missing(view: str, partition: int, sent: int) -> int:
    bits = (c.OUT / f"bits-{view}-p{partition}.bin").read_bytes()
    miss, _ = c.missing_from_bits(bytearray(bits), sent)
    return miss


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", required=True)
    a = p.parse_args()
    out = c.OUT
    writers = [c.load_result(f"writer-{k}") for k in range(len(s.lanes()))]
    sent = sum(w.get("sent", 0) for w in writers)
    failed = sum(len(w.get("failed", [])) for w in writers)
    files = views_files()
    views: dict[str, dict] = {}
    rebuilds = []
    all_phase: dict[str, Hist] = {}
    seconds: dict[int, Hist] = {}
    for (view, part), incs in sorted(files.items()):
        topic = s.VIEWS[view]
        writer = s.lanes().index((topic, part))
        w = writers[writer]
        final = incs[-1]
        vd = views.setdefault(view, {"topic": topic, "partitions": 0, "changes_sent": 0, "missing": 0, "duplicates": 0,
                                     "older": 0, "gaps": 0, "mismatched_keys": 0, "keys_checked": 0,
                                     "incarnations": 0, "errors": {}, "final_present": True, "phases": {}})
        vd["partitions"] += 1
        vd["incarnations"] += len(incs)
        vd["changes_sent"] += w.get("sent", 0)
        vd["final_present"] &= bool(final.get("final"))
        if final.get("final"):
            vd["missing"] += missing(view, part, w.get("sent", 0))
            vd["duplicates"] += final["duplicates"] + final["out_of_range"]
            cmp = compare(view, part, writer, topic)
            vd["mismatched_keys"] += cmp["mismatched_keys"]
            vd["keys_checked"] += cmp["keys_checked"]
        for d in incs:
            vd["older"] += d["older"]
            vd["gaps"] += d["gaps"]
            for k, n in d["errors"].items():
                vd["errors"][k] = vd["errors"].get(k, 0) + n
            for ph, h in d["phases"].items():
                hh = Hist.from_json(h)
                vd["phases"].setdefault(ph, Hist()).merge(hh)
                all_phase.setdefault(ph, Hist()).merge(hh)
            for sec, h in d["seconds"].items():
                seconds.setdefault(int(sec), Hist()).merge(Hist.from_json(h))
            if d["incarnation"]:
                rebuilds.append({"view": view, "partition": part, "incarnation": d["incarnation"], "mode": d["rebuild"],
                                 "restart_s": d["restart_s"], "caught_up_s": d["caught_up_s"],
                                 "history_changes": d["history"], "rebuild_read_s": d["rebuild_read_s"],
                                 "history_per_s": round(d["history"] / d["caught_up_s"]) if d["caught_up_s"] else None,
                                 "catching_up": Hist.from_json(d["catching_up"]).summary()})
    order = [name for _, name in s.phases()]
    for vd in views.values():
        vd["phases"] = {ph: vd["phases"][ph].summary() for ph in order if ph in vd["phases"]}
    phases = {ph: all_phase[ph].summary() for ph in order if ph in all_phase}
    with open(out / "latency-seconds.csv", "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["second", "phase", "changes", "p50_ms", "p99_ms", "p999_ms", "max_ms"])
        for sec in sorted(seconds):
            sm = seconds[sec].summary()
            wr.writerow([sec, s.phase_at(s.phases(), sec), sm["n"], sm["p50"], sm["p99"], sm["p999"], sm["max"]])
    expected_rebuilds = sum(s.PARTITIONS[s.VIEWS[v]] for v, _, _ in s.restarts())
    steady = [ph for ph in phases if ph != "warmup"]
    checks = {
        "every_change_acknowledged": failed == 0,
        "every_view_matches_truth": all(v["mismatched_keys"] == 0 and v["final_present"] for v in views.values())
                                     and len(views) == len(s.VIEWS),
        "none_missing_none_repeated": all(v["missing"] == 0 and v["duplicates"] == 0 for v in views.values()),
        "per_key_order_kept": all(v["older"] == 0 and v["gaps"] == 0 for v in views.values()),
        "every_restart_caught_up": len(rebuilds) == expected_rebuilds and all(r["caught_up_s"] for r in rebuilds),
    }
    per_batch = [w.get("batches_per_s") or 0 for w in writers]
    result = {
        "test": a.test, "stream": s.STREAM, "partitions": s.PARTITIONS, "retention_ms": s.RETENTION_MS,
        "stores": s.STORES, "skus": s.SKUS, "catalog_keys": s.CATALOG_KEYS, "hot_keys": s.HOT_KEYS,
        "schedule": s.schedule()[0], "duration_s": s.schedule()[1], "restarts": s.restarts(),
        "linger_ms": s.LINGER_MS, "max_batch": s.MAX_BATCH, "max_wait_ms": s.MAX_WAIT_MS, "min_count": s.MIN_COUNT,
        "budget_ms": s.BUDGET_MS,
        "changes_sent": sent, "send_failed": failed,
        "orders_opened": sum(w.get("orders_opened") or 0 for w in writers),
        "writer_send_ack_ms": [w.get("send_ack_ms") for w in writers],
        "writer_mean_batch": [w.get("mean_batch") for w in writers],
        "batches_per_s": round(sum(per_batch), 1),
        "batches_per_s_peak": sum(w.get("batches_per_s_peak") or 0 for w in writers),
        "writer_max_schedule_lag_ms": [w.get("max_schedule_lag_ms") for w in writers],
        "writer_backpressure_s": [w.get("backpressure_s") for w in writers],
        "views": views, "phases": phases, "rebuilds": rebuilds,
        "p99_within_budget": {ph: (v["p99"] or 0) <= s.BUDGET_MS for ph, v in phases.items() if ph in steady},
        "aborted": (out / "abort").read_text() if (out / "abort").exists() else None,
        "checks": checks, "pass": all(checks.values()),
    }
    c.write_result(a.test, result)
    env = out / "env.json"  # record the measured write batches/s next to the settings
    if env.exists():
        e = json.loads(env.read_text())
        e.update({"t0_ns": s.start_ns(), "batches_per_s": result["batches_per_s"], "batches_per_s_peak": result["batches_per_s_peak"],
                  "mean_batch": result["writer_mean_batch"]})
        env.write_text(json.dumps(e, indent=2))
    print(json.dumps({k: result[k] for k in ("changes_sent", "send_failed", "batches_per_s", "aborted", "checks", "pass")}))
    for name, vd in views.items():
        print(f"  {name:<11} missing {vd['missing']} dup {vd['duplicates']} older {vd['older']} gaps {vd['gaps']} "
              f"mismatched {vd['mismatched_keys']}/{vd['keys_checked']} incarnations {vd['incarnations']}")
    for ph, d in phases.items():
        print(f"  {ph:<16} change->view {d}")
    for r in rebuilds:
        print(f"  rebuild {r['view']} p{r['partition']} from {r['mode']}: caught up in {r['caught_up_s']} s, "
              f"{r['history_changes']} changes re-read")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
