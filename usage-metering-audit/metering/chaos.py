"""Faults on the application VM, on a schedule relative to the run's start.

  python chaos.py --seconds 3600 --meter-kills 5 --emitter-kills 1 --cuts 2 --cut-seconds 10

  meter kill    SIGKILL to the meter process (no shutdown, no final commit); run.sh restarts it
  emitter kill  SIGKILL to the emitter; run.sh restarts it from its checkpoint
  network cut   every connection from this VM to the cluster dropped (iptables) for --cut-seconds,
                so sends in flight fail without a confirmation and are retried

Kills are spread evenly over the run; cuts sit between them. Each fault is logged to
events.jsonl so delays around it can be told apart from steady running.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import time

from usage import c

TEST = "billing"


def cluster_ips() -> list[str]:
    """Every remote address this VM holds a TCP connection to, except SSH and metadata (as in
    the footprint producer test)."""
    out = subprocess.run(["ss", "-tnH", "state", "established"], capture_output=True, text=True).stdout
    ips = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        local, remote = parts[-2], parts[-1]
        rip, _, rport = remote.rpartition(":")
        lport = local.rpartition(":")[2]
        rip = rip.strip("[]")
        if "22" in (rport, lport) or rip.startswith("169.254.") or rip.startswith("127."):
            continue
        ips.add(rip)
    return sorted(ips)


def iptables(action: str, ip: str) -> None:
    for chain, flag in (("OUTPUT", "-d"), ("INPUT", "-s")):
        subprocess.run(["sudo", "iptables", action, chain, flag, ip, "-j", "DROP"], check=False)


def kill(role: str) -> None:
    path = c.OUT / "pids" / role
    try:
        pid = int(path.read_text())
        os.kill(pid, signal.SIGKILL)
        c.event(TEST, f"{role}_killed", pid=pid)
    except (FileNotFoundError, ValueError, ProcessLookupError):
        c.event(TEST, f"{role}_kill_skipped")


def cut(seconds: float) -> None:
    ips = cluster_ips()
    for ip in ips:
        iptables("-I", ip)
    c.event(TEST, "network_cut", addresses=len(ips), seconds=seconds)
    time.sleep(seconds)
    for ip in ips:
        iptables("-D", ip)
    c.event(TEST, "network_restored")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=int, required=True)
    p.add_argument("--meter-kills", type=int, default=5)
    p.add_argument("--emitter-kills", type=int, default=1)
    p.add_argument("--cuts", type=int, default=2)
    p.add_argument("--cut-seconds", type=float, default=10)
    a = p.parse_args()
    seconds = c.scaled(a.seconds)
    plan = []
    for i in range(a.meter_kills):
        plan.append(((i + 1) * seconds / (a.meter_kills + 1), "meter"))
    for i in range(a.emitter_kills):
        plan.append(((i + 0.5) * seconds / a.emitter_kills + seconds / (4 * (a.meter_kills + 1)), "emitter"))
    for i in range(a.cuts):
        plan.append(((i + 0.25) * seconds / a.cuts + seconds / (3 * (a.meter_kills + 1)), "cut"))
    plan.sort()
    c.event(TEST, "chaos_plan", plan=[[round(t), k] for t, k in plan])
    start = time.time()
    for at, what in plan:
        time.sleep(max(0, start + at - time.time()))
        if (c.OUT / "emit_done").exists():
            break
        if what == "cut":
            cut(a.cut_seconds)
        else:
            kill(what)


if __name__ == "__main__":
    main()
