"""Runs the application writers and the outbox relay, and breaks them while orders are written.

  relay kills     every RELAY_KILL_EVERY seconds (random within the range), the relay process is
                  killed with SIGKILL and started again 1-3 s later.
  writer kills    every WRITER_KILL_EVERY seconds, one writer is killed with SIGKILL in the middle
                  of its transactions and started again 1-3 s later (it resumes after its last
                  committed order).
  network drops   every NET_DROP_EVERY seconds, every connection from this VM to the cluster is
                  dropped for NET_DROP_SECONDS (iptables), as in the 7M-record producer test.
  CRASH_AFTER_SEND_PROB is passed to the relay: it aborts right after LaserData stored a batch
                  and before the relay recorded it, the worst moment for a crash.

CHAOS=0 runs the same workload with nothing broken (the steady baseline).
Chaos stops when the writers finish; the relay then runs until the outbox is drained.

Env: RELAY_BIN, CHAOS (1), RELAY_KILL_EVERY ("20,60"), WRITER_KILL_EVERY ("60,120"),
NET_DROP_EVERY ("120,240"), NET_DROP_SECONDS ("10,30"), WRITERS (16), PG_URL.
"""
from __future__ import annotations

import os
import random
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg

import common as c

HERE = Path(__file__).parent
PY = sys.executable
RELAY_BIN = os.environ.get("RELAY_BIN", str(HERE.parent / "relay/target/release/outbox-relay"))
CHAOS = os.environ.get("CHAOS", "1") == "1"
WRITERS = int(os.environ.get("WRITERS", 16))
PG_URL = os.environ.get("PG_URL", "host=127.0.0.1 port=5432 user=outbox dbname=outbox")
TEST = os.environ.get("TEST", "outbox")


def span(name: str, default: str) -> tuple[float, float]:
    lo, hi = (float(x) for x in os.environ.get(name, default).split(","))
    return lo, hi


class Supervised:
    """A process that is restarted whenever it exits or is killed, until stop()."""

    def __init__(self, role: str, argv: list[str]):
        self.role, self.argv = role, argv
        self.proc: subprocess.Popen | None = None
        self.stopping = False
        self.starts = 0
        self.lock = threading.Lock()

    def start(self) -> None:
        with self.lock:
            log = open(c.OUT / f"{self.role}.log", "a")
            self.proc = subprocess.Popen(self.argv, stdout=log, stderr=subprocess.STDOUT)
            self.starts += 1
            (c.OUT / "pids").mkdir(parents=True, exist_ok=True)
            (c.OUT / "pids" / self.role).write_text(str(self.proc.pid))

    def kill(self) -> bool:
        """SIGKILL the process if it is running. Returns False when it was already down (a no-op)."""
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.send_signal(signal.SIGKILL)
                self.proc.wait()
                return True
            return False

    def watch(self, done: callable) -> None:
        """Restart after an unplanned exit too (e.g. the relay's injected abort)."""
        while not self.stopping:
            if self.proc and self.proc.poll() is not None and not done():
                c.event(TEST, "process_exited", role=self.role, code=self.proc.returncode)
                time.sleep(random.uniform(1, 3))
                if not self.stopping:
                    self.start()
            time.sleep(0.2)


def cluster_ips() -> list[str]:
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
        if "22" in (rport, lport) or "5432" in (rport, lport) or rip.startswith(("169.254.", "127.")):
            continue
        ips.add(rip)
    return sorted(ips)


def iptables(action: str, ip: str) -> None:
    for chain, flag in (("OUTPUT", "-d"), ("INPUT", "-s")):
        subprocess.run(["sudo", "iptables", action, chain, flag, ip, "-j", "DROP"], check=False)


def writers_done() -> bool:
    return all((c.OUT / f"writer-{w}.done").exists() for w in range(WRITERS))


def outbox_pending() -> int:
    with psycopg.connect(PG_URL) as db:
        return db.execute("SELECT count(*) FROM outbox WHERE published_us IS NULL").fetchone()[0]


def main() -> int:
    relay = Supervised("relay", [RELAY_BIN, "run"])
    writers = [Supervised(f"writer-{w}", [PY, str(HERE / "writer.py"), "--worker", str(w)]) for w in range(WRITERS)]
    c.set_phase(TEST, "writing")
    def shutdown(*_):
        # Never leave a relay or writer behind: a second relay would race the first.
        for proc in [relay, *writers]:
            proc.stopping = True
            proc.kill()
        os._exit(1)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    relay.start()
    for w in writers:
        w.start()
    threading.Thread(target=relay.watch, args=(lambda: False,), daemon=True).start()
    for i, w in enumerate(writers):
        threading.Thread(target=w.watch, args=(lambda i=i: (c.OUT / f"writer-{i}.done").exists(),), daemon=True).start()

    stop = threading.Event()
    counts = {"relay_kills": 0, "writer_kills": 0, "network_drops": 0, "network_drop_seconds": 0.0}

    def every(name: str, default: str, action) -> None:
        lo, hi = span(name, default)
        while not stop.wait(random.uniform(lo, hi)):
            action()

    def kill_relay() -> None:
        # Count only kills that hit a running relay. A kill that lands while the relay is already
        # down (e.g. waiting 1-3 s to restart after an injected abort) is logged as a no-op.
        # Report relay exits from the process_exited events, not from this counter.
        if relay.kill():
            counts["relay_kills"] += 1
            c.event(TEST, "relay_killed")
        else:
            counts["relay_kill_noops"] = counts.get("relay_kill_noops", 0) + 1
            c.event(TEST, "relay_kill_noop")
        # watch() starts it again 1-3 s later

    def kill_writer() -> None:
        live = [w for i, w in enumerate(writers) if not (c.OUT / f"writer-{i}.done").exists()]
        if live:
            victim = random.choice(live)
            if victim.kill():
                counts["writer_kills"] += 1
                c.event(TEST, "writer_killed", role=victim.role)

    def drop_network() -> None:
        ips = cluster_ips()
        seconds = random.uniform(*span("NET_DROP_SECONDS", "10,30"))
        c.set_phase(TEST, "network-drop")
        for ip in ips:
            iptables("-I", ip)
        c.event(TEST, "network_drop", addresses=len(ips), seconds=round(seconds, 1))
        time.sleep(seconds)
        for ip in ips:
            iptables("-D", ip)
        c.set_phase(TEST, "writing")
        c.event(TEST, "network_restored")
        counts["network_drops"] += 1
        counts["network_drop_seconds"] += seconds

    if CHAOS:
        threading.Thread(target=every, args=("RELAY_KILL_EVERY", "20,60", kill_relay), daemon=True).start()
        threading.Thread(target=every, args=("WRITER_KILL_EVERY", "60,120", kill_writer), daemon=True).start()
        if os.environ.get("NET_DROPS", "1") == "1":
            threading.Thread(target=every, args=("NET_DROP_EVERY", "120,240", drop_network), daemon=True).start()

    while not writers_done():
        time.sleep(1)
    stop.set()
    c.set_phase(TEST, "draining")
    c.event(TEST, "writers_done", **counts)
    time.sleep(2)  # let a network drop in progress finish its restore
    deadline = time.time() + 1800
    while (pending := outbox_pending()) and time.time() < deadline:
        time.sleep(1)
    c.event(TEST, "outbox_drained", pending=pending)
    relay.stopping = True
    for w in writers:
        w.stopping = True
    if relay.proc and relay.proc.poll() is None:
        relay.proc.send_signal(signal.SIGTERM)
        try:
            relay.proc.wait(10)
        except subprocess.TimeoutExpired:
            relay.kill()
    counts["relay_starts"] = relay.starts
    counts["writer_starts"] = sum(w.starts for w in writers)
    c.write_result("chaos", counts)
    return 0 if pending == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
