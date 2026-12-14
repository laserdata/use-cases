"""Restarts the whole dispatch service mid-run: SIGKILL to every dispatch process (no shutdown, no
final checkpoint), at RESTART_AT seconds after the run's start. run.sh starts each one again after
RESTART_DELAY_S, as a supervisor would.

  python chaos.py --at 1080
"""
from __future__ import annotations

import argparse
import os
import signal
import time

import common as c
import schema as s

TEST = "dispatch"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--at", type=float, required=True, help="seconds after the start (scaled by FOOTPRINT_SCALE)")
    a = p.parse_args()
    at = s.start_ns() / 1e9 + a.at * c.SCALE
    time.sleep(max(0.0, at - time.time()))
    killed = []
    for k in range(s.DISPATCHERS):
        path = c.OUT / "pids" / f"dispatch-{k}"
        try:
            pid = int(path.read_text())
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
        except (FileNotFoundError, ValueError, ProcessLookupError):
            pass
    c.event(TEST, "dispatch_killed", pids=killed, processes=len(killed))
    print(f"killed {len(killed)} dispatch processes", flush=True)


if __name__ == "__main__":
    main()
