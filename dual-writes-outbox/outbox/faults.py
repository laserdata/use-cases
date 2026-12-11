"""Fault and resend counts for one run, from what actually happened (events.jsonl, relay-events.jsonl).

Pure Python (no SDK, no database), so verify.py, cloud/blog_figures.py and cloud/server_figures.py
all count the same way.

  relay exits      every relay process that ended while the run was going (process_exited, role relay).
                   Each one is either
                     aborted after a send  the relay process logged abort_after_send: LaserData had stored
                                           its batch and the relay died before recording it. abort() takes
                                           about a second (core dump), and a scheduled SIGKILL sometimes
                                           landed in that second, so a few of these exit with -9.
                     killed               SIGKILL on a relay that was running normally.
  kill no-ops      scheduled relay kills that found the relay already down (waiting to restart). Older runs
                   logged them as relay_killed; they are not exits and are not counted as crashes.
  writer exits     application writer processes killed mid-transaction (process_exited, role writer-*).
  network drops    network_drop events.
  resends          unfinished batches a restarted relay sent again (resent_open_batch), per partition,
                   and how many of them LaserData already held (it returned the first write's offset).
                   One relay restart resends up to one batch per partition, so resends are not crashes.
"""
from __future__ import annotations

import bisect
import json
from pathlib import Path


def jl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def count(run_dir: Path) -> dict:
    ev, rev = jl(run_dir / "events.jsonl"), jl(run_dir / "relay-events.jsonl")
    exits = sorted((e["t"], e.get("code")) for e in ev if e.get("event") == "process_exited" and e.get("role") == "relay")
    aborts = sorted(e["t"] for e in rev if e.get("event") == "abort_after_send")
    abort_pids = {e["pid"] for e in rev if e.get("event") == "abort_after_send"}
    ts = [t for t, _ in exits]
    # Pair each abort with the first relay exit after it (the dying process). abort() takes ~1.2-1.4 s.
    aborted_exits = set()
    for a in aborts:
        i = bisect.bisect_left(ts, a)
        while i < len(ts) and i in aborted_exits:
            i += 1
        if i < len(ts) and ts[i] - a < 5:
            aborted_exits.add(i)
    killed_while_aborting = sum(1 for i in aborted_exits if exits[i][1] == -9)
    exit_times = {"aborted after a send": [ts[i] for i in sorted(aborted_exits)],
                  "killed": [t for i, (t, _) in enumerate(exits) if i not in aborted_exits]}
    kill_events = [e["t"] for e in ev if e.get("event") == "relay_killed"]
    # A logged kill is a real kill if a relay exit follows within 1 s; otherwise the relay was already down.
    kill_noops = sum(1 for k in kill_events if not any(0 <= t - k < 1 for t in ts)) \
        + sum(1 for e in ev if e.get("event") == "relay_kill_noop")
    writer_exits = [e["t"] for e in ev if e.get("event") == "process_exited" and str(e.get("role", "")).startswith("writer-")]
    resent = [e for e in rev if e.get("event") == "resent_open_batch"]
    restarts_with_resend = len({e["pid"] for e in resent})
    return {
        "relay_exits": len(exits),
        "relay_exits_aborted_after_send": len(aborted_exits),
        "relay_exits_killed": len(exits) - len(aborted_exits),
        "relay_exits_killed_while_aborting": killed_while_aborting,
        "relay_abort_events": len(aborts), "relay_abort_processes": len(abort_pids),
        "relay_kills_logged": len(kill_events), "relay_kill_noops": kill_noops,
        "writer_exits": len(writer_exits),
        "network_drops": sum(1 for e in ev if e.get("event") == "network_drop"),
        "batches_resent": len(resent),
        "batches_resent_already_stored": sum(1 for e in resent if e.get("already_stored")),
        "relay_restarts_that_resent": restarts_with_resend,
        "relay_restarts_that_resent_a_stored_batch": len({e["pid"] for e in resent if e.get("already_stored")}),
        "_times": {**exit_times, "writer killed": writer_exits},
    }


if __name__ == "__main__":
    import sys
    r = count(Path(sys.argv[1]))
    r.pop("_times")
    print(json.dumps(r, indent=1))
