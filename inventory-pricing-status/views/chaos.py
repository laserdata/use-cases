"""Restarts views during the run: at each VIEWS_RESTARTS time it kills every process of that view with
SIGKILL (no clean shutdown, its in-memory state is lost). run.sh starts each one again after
VIEWS_RESTART_DELAY_S with an empty state, and the view rebuilds itself from the stream
(the mode, offset or timestamp, is left in restart-<view> for the new process).

  python chaos.py
"""
from __future__ import annotations

import os
import signal
import sys
import time

import common as c
import schema as s


def main() -> int:
    t0 = s.start_ns() / 1e9
    for view, mode, at in sorted(s.restarts(), key=lambda x: x[2]):
        while time.time() < t0 + at:
            if (c.OUT / "stop_views").exists() or s.aborted():
                return 0
            time.sleep(0.2)
        (c.OUT / f"restart-{view}").write_text(mode)
        pids = []
        for f in (c.OUT / "pids").glob(f"view-{view}-p*"):
            try:
                pids.append(int(f.read_text()))
            except (ValueError, FileNotFoundError):
                pass
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        c.event("views", "view_killed", view=view, mode=mode, processes=len(pids), at_s=round(time.time() - t0, 2))
        print(f"killed {view} ({len(pids)} processes) at {time.time() - t0:.1f} s, rebuild from {mode}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
