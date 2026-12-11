"""Kills trigger-service processes on a schedule relative to the run's start.

  TRIG_KILLS="720:0,960:3"   at second 720 kill the process for partition 0, at 960 the one for 3
                             (times scaled by FOOTPRINT_SCALE)

SIGKILL: no shutdown, no final offset store, queued actions lost. run.sh starts a new process for
that partition TRIG_RESTART_DELAY_S seconds later, as a supervisor would. Each kill is logged to
events.jsonl with its time and partition.
"""
from __future__ import annotations

import os
import signal
import sys
import time

import common as c
import schema as s

TEST = "triggers"


def main() -> int:
    spec = os.environ.get("TRIG_KILLS", "")
    kills = sorted((float(a) * c.SCALE, int(b)) for a, b in (x.split(":") for x in spec.split(",") if x))
    t0 = s.start_ns() / 1e9
    for at, p in kills:
        time.sleep(max(0.0, t0 + at - time.time()))
        if s.aborted():
            break
        pid_file = c.OUT / "pids" / f"trigger-{p}"
        try:
            pid = int(pid_file.read_text())
            os.kill(pid, signal.SIGKILL)
            c.event(TEST, "trigger_killed", partition=p, pid=pid, at_s=round(time.time() - t0, 3))
            print(f"killed trigger-{p} (pid {pid}) at +{time.time() - t0:.1f} s", flush=True)
        except Exception as error:
            c.event(TEST, "kill_failed", partition=p, error=f"{type(error).__name__}: {error}")
            print(f"kill trigger-{p} failed: {error}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
