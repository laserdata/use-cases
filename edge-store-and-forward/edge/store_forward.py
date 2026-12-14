"""Edge store-and-forward on LaserData: devices write to a Laser Streams server on the edge VM, a
forwarder (application code using the Laser SDK) copies every record to LaserData Cloud, and the
uplink to the cloud is cut for OUTAGE seconds in the middle of the run.

  devices   one Laser SDK producer writes RATE records/s (1 KiB, numbered, keyed by device) to the
            local edge server for the whole run, and times every local acknowledgement
  forward   the forwarder: one task per edge partition reads the edge log and sends it, in order,
            to the same partition in LaserData Cloud, each record tagged with its edge offset.
            After any failed send it reconnects and reads the last record in the cloud partition,
            so it resumes exactly after the last record the cloud stored (no duplicates from
            retries). It stores its edge offset once a second so the edge shows its progress.
  cut       waits ONLINE_BEFORE seconds, drops all traffic between this VM and the cluster for
            OUTAGE seconds (iptables; locally, uplink_proxy.py in front of a stand-in cloud server), then restores it
  verify    reads every record back from LaserData Cloud and checks: every number present exactly
            once, numbers in order in each partition, edge offsets contiguous in each partition
  cleanup   deletes the test stream on the edge server and in LaserData Cloud

Edge server:  EDGE_CONNECTION (local Laser Streams server, e.g. iggy:<pw>@127.0.0.1:8090)
Cloud:        LASER_CONNECTION_STRING (never written to the results)
Run shape:    EDGE_RATE (4000), EDGE_PARTITIONS (4), ONLINE_BEFORE (300 s), OUTAGE (600 s),
              ONLINE_AFTER (900 s); FOOTPRINT_SCALE scales the three durations.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

import common as c
import laser_sdk as ls

TEST = "edge"
STREAM, TOPIC = os.environ.get("EDGE_STREAM", "edge-fleet"), "readings"
RATE = int(os.environ.get("EDGE_RATE", "4000"))
PARTITIONS = int(os.environ.get("EDGE_PARTITIONS", "4"))
DEVICES = int(os.environ.get("EDGE_DEVICES", "64"))
EDGE = os.environ.get("EDGE_CONNECTION", "iggy:iggy@127.0.0.1:8091")
CLOUD = os.environ.get("LASER_CONNECTION_STRING", "")
FWD_BATCH = int(os.environ.get("FWD_BATCH", "1000"))  # up to 1,000 records (about 1 MiB) per send to the cloud


def seconds(name: str, full: float) -> int:
    return c.scaled(float(os.environ.get(name, full)))


ONLINE_BEFORE, OUTAGE, ONLINE_AFTER = seconds("ONLINE_BEFORE", 300), seconds("OUTAGE", 600), seconds("ONLINE_AFTER", 900)


def planned_records() -> int:
    n = RATE * (ONLINE_BEFORE + OUTAGE + ONLINE_AFTER)
    return n - n % c.BATCH


async def connect_cloud() -> ls.Laser:
    # Explicit timeouts, so a send into a dead link fails in seconds instead of hanging.
    return await ls.Laser.connect(CLOUD, connect_timeout_ms=5000, publish_timeout_ms=10000)


# ---------------------------------------------------------------- devices
async def devices() -> int:
    c.register_client("devices")
    total = planned_records()
    laser = await ls.Laser.connect(EDGE)
    acks = open(c.OUT / "device_acks.csv", "w", newline="")
    w = csv.writer(acks)
    w.writerow(["t", "records", "ack_p50_ms", "ack_p99_ms", "ack_max_ms", "errors"])
    errors, window, sent = 0, [], 0
    try:
        topic = laser.stream(STREAM).topic(TOPIC)
        producer = topic.producer(partitions=PARTITIONS, batch_length=c.BATCH, create_stream=True, never_expire=True)
        await producer.init()
        c.event(TEST, "devices_started", rate=RATE, records=total, partitions=PARTITIONS, devices=DEVICES)
        start = time.perf_counter()
        tick = time.time() + 1
        while sent < total:
            batch = [c.payload(s) for s in range(sent, sent + c.BATCH)]
            device = f"dev-{(sent // c.BATCH) % DEVICES:03d}"
            t0 = time.perf_counter()
            try:
                await producer.send_batch(batch, key=device)
                sent += c.BATCH
            except Exception as error:  # the local server refused: counted, and the batch is retried
                errors += 1
                c.event(TEST, "device_send_error", error=repr(error)[:200])
                await asyncio.sleep(0.1)
                continue
            window.append((time.perf_counter() - t0) * 1000)
            if time.time() >= tick:
                s = sorted(window) or [0.0]
                w.writerow([round(time.time(), 3), len(window) * c.BATCH, round(s[len(s) // 2], 3),
                            round(s[min(len(s) - 1, int(len(s) * 0.99))], 3), round(s[-1], 3), errors])
                acks.flush()
                tmp = c.OUT / "devices_sent.tmp"
                tmp.write_text(str(sent))
                tmp.replace(c.OUT / "devices_sent")  # what the edge has acknowledged so far
                window, tick = [], tick + 1
            ahead = start + sent / RATE - time.perf_counter()
            if ahead > 0:
                await asyncio.sleep(ahead)
        await producer.shutdown()
        took = time.perf_counter() - start
    finally:
        acks.close()
        await laser.close()
        c.unregister_client("devices")
    (c.OUT / "devices_total").write_text(str(sent))
    result = {"records": sent, "rate_target": RATE, "seconds": round(took, 1), "achieved_rate": round(sent / took),
              "send_errors": errors, "partitions": PARTITIONS, "devices": DEVICES}
    c.write_result("devices", result)
    c.event(TEST, "devices_done", **result)
    print(result, flush=True)
    return 0 if errors == 0 else 1


# ---------------------------------------------------------------- forwarder
class Fwd:
    def __init__(self):
        self.forwarded = [0] * PARTITIONS      # next edge offset to forward = records the cloud holds, per partition
        self.failed_sends = 0                  # sends that raised with records in flight (each also logged in events.jsonl)
        self.reconnects = 0                    # every failed attempt, including connects that failed while the link was down
        self.uplink_ok = True
        self.already_in_cloud = 0              # records a failed send had in fact stored (found on resume)


async def cloud_resume_offset(cloud: ls.Laser, p: int) -> int:
    """The edge offset to forward next on partition p: one past the edge offset carried by the
    last record LaserData Cloud stored in that partition, or 0 if it is empty."""
    reader = cloud.stream(STREAM).topic(TOPIC).consumer(
        f"edge-forwarder-tail-{p}", partition=p, polling="last", batch_length=1, auto_commit="disabled", max_wait_ms=0)
    await reader.init()
    try:
        msg = await reader.next_within(3000)
    except ls.TimeoutError:
        msg = None
    finally:
        await reader.shutdown()
    if msg is None:
        return 0
    return int(msg.headers["edge_offset"]) + 1


async def forward_loop(st: Fwd, done: asyncio.Event) -> None:
    """Reads the edge topic with a replay cursor (pages of records, all partitions) and sends each
    partition's records, in order, to the same partition in LaserData Cloud. The cloud is the
    checkpoint: after any failed send the forwarder reconnects, reads the last record of every
    cloud partition and restarts the cursor right after it, so nothing is sent twice."""
    edge = await ls.Laser.connect(EDGE)
    src = edge.stream(STREAM).topic(TOPIC)
    cloud, backoff = None, 0.5
    try:
        while not done.is_set():
            in_send = False
            try:
                if cloud is None:
                    cloud = await connect_cloud()
                    await cloud.stream(STREAM).topic(TOPIC).ensure(PARTITIONS)
                    # retries=0: a send that may or may not have landed comes back here, and the
                    # forwarder reads the cloud's last record instead of sending the batch blindly again.
                    producers = []
                    for p in range(PARTITIONS):
                        pr = cloud.stream(STREAM).topic(TOPIC).producer(partition=p, batch_length=FWD_BATCH, partitions=PARTITIONS,
                                                                        never_expire=True, retries=0)
                        await pr.init()
                        producers.append(pr)
                    tails = [await cloud_resume_offset(cloud, p) for p in range(PARTITIONS)]
                    st.already_in_cloud += sum(max(0, t - f) for t, f in zip(tails, st.forwarded))
                    st.forwarded = tails
                    cursor = src.replay(batch=500, from_offsets=list(st.forwarded))
                    if not st.uplink_ok:
                        st.uplink_ok = True
                        c.event(TEST, "forwarder_reconnected", resume_offsets=st.forwarded)
                    backoff = 0.5
                page = await cursor.poll()
                if not page:
                    await asyncio.sleep(0.005)
                    continue
                parts: dict[int, list] = {}
                for m in page:
                    parts.setdefault(m.id.partition_id, []).append(m)

                in_send = True

                async def send(p, ms):
                    if ms[0].id.offset != st.forwarded[p]:
                        raise RuntimeError(f"edge offset jump on partition {p}: expected {st.forwarded[p]}, got {ms[0].id.offset}")
                    for i in range(0, len(ms), FWD_BATCH):
                        chunk = ms[i:i + FWD_BATCH]
                        await producers[p].send_batch([(m.payload, {"edge_offset": m.id.offset}) for m in chunk], partition=p)
                        st.forwarded[p] = chunk[-1].id.offset + 1

                await asyncio.gather(*(send(p, ms) for p, ms in parts.items()))
            except Exception as error:
                if in_send:  # only a send with records in flight counts; failed reconnects do not
                    st.failed_sends += 1
                    c.event(TEST, "forwarder_send_failed", error=repr(error)[:200])
                if st.uplink_ok:
                    st.uplink_ok = False
                try:
                    if cloud is not None:
                        await cloud.close()
                except Exception:
                    pass
                cloud = None
                st.reconnects += 1
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)
    finally:
        if cloud is not None:
            await cloud.close()
        await edge.close()


async def forward() -> int:
    c.register_client("forwarder")
    st, done = Fwd(), asyncio.Event()
    edge = await ls.Laser.connect(EDGE)
    await edge.stream(STREAM).topic(TOPIC).ensure(PARTITIONS)
    await edge.close()
    task = asyncio.create_task(forward_loop(st, done))
    f = open(c.OUT / "forwarder.csv", "w", newline="")
    w = csv.writer(f)
    w.writerow(["t", "forwarded_total", "forwarded_per_s", "edge_records", "backlog_records", "uplink_ok", "failed_sends"])
    restored_at, caught_up_at, peak_backlog, prev = None, None, 0, 0
    restored_flag, total_flag = c.OUT / "uplink_restored", c.OUT / "devices_total"
    try:
        while True:
            await asyncio.sleep(1)
            sent_file = c.OUT / "devices_sent"
            edge_n = int(sent_file.read_text() or 0) if sent_file.exists() else 0
            if total_flag.exists():
                edge_n = int(total_flag.read_text())
            fwd = sum(st.forwarded)
            backlog = max(0, edge_n - fwd)
            peak_backlog = max(peak_backlog, backlog)
            w.writerow([round(time.time(), 3), fwd, fwd - prev, edge_n, backlog, int(st.uplink_ok), st.failed_sends])
            f.flush()
            prev = fwd
            if restored_at is None and restored_flag.exists():
                restored_at = float(restored_flag.read_text())
            if restored_at and caught_up_at is None and backlog <= RATE:  # within one second of the edge
                caught_up_at = time.time()
                c.set_phase(TEST, "online-after")
                c.event(TEST, "caught_up", seconds_after_restore=round(caught_up_at - restored_at, 1),
                        peak_backlog_records=peak_backlog)
            if total_flag.exists() and fwd >= int(total_flag.read_text()):
                break
            if task.done():
                c.event(TEST, "forwarder_stopped", error=repr(task.exception())[:200] if task.exception() else None)
                break
    finally:
        done.set()
        await asyncio.gather(task, return_exceptions=True)
        f.close()
        c.unregister_client("forwarder")
    result = {"forwarded": sum(st.forwarded), "peak_backlog_records": peak_backlog,
              "catch_up_seconds": round(caught_up_at - restored_at, 1) if caught_up_at and restored_at else None,
              "failed_sends": st.failed_sends, "reconnect_attempts": st.reconnects,
              "already_in_cloud_after_failed_send": st.already_in_cloud, "fwd_batch": FWD_BATCH}
    c.write_result("forwarder", result)
    c.event(TEST, "forwarder_done", **result)
    print(result, flush=True)
    return 0


# ---------------------------------------------------------------- uplink cut
def cloud_endpoints() -> list[tuple[str, int]]:
    hosts = re.sub(r"^[a-z+]+://", "", CLOUD).rsplit("@", 1)[-1].split("?", 1)[0]
    out = []
    for hp in hosts.split(","):
        host, _, port = hp.strip().rpartition(":")
        out.append((host.strip("[]"), int(port or 8090)))
    return out


def iptables(action: str) -> int:
    ports = sorted({p for _, p in cloud_endpoints()})
    for port in ports:  # every non-loopback connection to the cluster's port: the uplink
        subprocess.run(["sudo", "iptables", action, "OUTPUT", "!", "-o", "lo", "-p", "tcp", "--dport", str(port), "-j", "DROP"], check=False)
        subprocess.run(["sudo", "iptables", action, "INPUT", "!", "-i", "lo", "-p", "tcp", "--sport", str(port), "-j", "DROP"], check=False)
    return len(ports)


def cut() -> int:
    mode = os.environ.get("CUT_MODE", "iptables")
    c.set_phase(TEST, "online-before")
    time.sleep(ONLINE_BEFORE)
    pid = int(os.environ.get("CLOUD_PID", "0"))
    if mode == "sigstop":
        os.kill(pid, signal.SIGSTOP)
    elif mode == "proxy":  # local smoke: uplink_proxy.py drops everything while this file exists
        (c.OUT / "uplink_down").touch()
    else:
        iptables("-I")
    t_cut = time.time()
    c.set_phase(TEST, "uplink-down")
    c.event(TEST, "uplink_cut", mode=mode, seconds=OUTAGE)
    print(f"uplink cut for {OUTAGE}s", flush=True)
    time.sleep(OUTAGE)
    if mode == "sigstop":
        os.kill(pid, signal.SIGCONT)
    elif mode == "proxy":
        (c.OUT / "uplink_down").unlink()
    else:
        iptables("-D")
    t_back = time.time()
    (c.OUT / "uplink_restored").write_text(str(t_back))
    c.set_phase(TEST, "catch-up")
    c.event(TEST, "uplink_restored", outage_seconds=round(t_back - t_cut, 1))
    print("uplink restored", flush=True)
    return 0


# ---------------------------------------------------------------- verify
async def verify() -> int:
    total = int((c.OUT / "devices_total").read_text()) if (c.OUT / "devices_total").exists() else planned_records()
    tracker = c.BitTracker(total)
    cloud = await connect_cloud()
    per_part = {p: {"records": 0, "out_of_order": 0, "edge_offset_gaps": 0, "edge_offset_repeats": 0} for p in range(PARTITIONS)}
    last_seq, expect_off = [-1] * PARTITIONS, [0] * PARTITIONS
    try:
        cursor = cloud.stream(STREAM).topic(TOPIC).replay(batch=1000, from_offsets=[0] * PARTITIONS)
        idle_since = time.time()
        while time.time() - idle_since < 15:
            page = await cursor.poll()
            if not page:
                await asyncio.sleep(0.2)
                continue
            idle_since = time.time()
            for m in page:
                p = m.id.partition_id
                seq = c.seq_of(m.payload)
                tracker.add(seq)
                pp = per_part[p]
                if seq < last_seq[p]:
                    pp["out_of_order"] += 1
                last_seq[p] = seq
                off = int(m.headers["edge_offset"])
                if off > expect_off[p]:
                    pp["edge_offset_gaps"] += 1
                elif off < expect_off[p]:
                    pp["edge_offset_repeats"] += 1
                expect_off[p] = max(expect_off[p], off + 1)
                pp["records"] += 1
            if tracker.unique >= total and tracker.duplicates == 0:
                idle_since = time.time() - 12  # all present: one short wait for anything extra, then stop
    finally:
        await cloud.close()
    for p in per_part:
        per_part[p]["last_edge_offset"] = expect_off[p] - 1
    missing, runs = c.missing_from_bits(tracker.bits, total)
    result = {"records_expected": total, "received_unique": tracker.unique, "missing": missing,
              "duplicates": tracker.duplicates, "out_of_range": tracker.out_of_range,
              "out_of_order": sum(v["out_of_order"] for v in per_part.values()),
              "edge_offset_gaps": sum(v["edge_offset_gaps"] for v in per_part.values()),
              "edge_offset_repeats": sum(v["edge_offset_repeats"] for v in per_part.values()),
              "missing_ranges": runs, "per_partition": per_part}
    c.write_result("verify", result)
    c.event(TEST, "verified", **{k: v for k, v in result.items() if k not in ("per_partition", "missing_ranges")})
    print(result, flush=True)
    ok = missing == 0 and tracker.duplicates == 0 and result["out_of_order"] == 0
    return 0 if ok else 1


# ---------------------------------------------------------------- cleanup
async def cleanup(side: str) -> None:
    urls = {"edge": [EDGE], "cloud": [CLOUD], "both": [EDGE, CLOUD]}[side]
    for url in urls:
        if not url:
            continue
        laser = await (ls.Laser.connect(url) if url == EDGE else connect_cloud())
        try:
            await laser.stream(STREAM).delete()
        except Exception as error:
            print(f"cleanup: {error!r}")
        finally:
            await laser.close()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["devices", "forward", "cut", "verify", "cleanup", "plan"])
    p.add_argument("--side", choices=["edge", "cloud", "both"], default="both", help="cleanup: which server")
    a = p.parse_args()
    if a.step == "plan":
        print({"rate": RATE, "partitions": PARTITIONS, "online_before_s": ONLINE_BEFORE, "outage_s": OUTAGE,
               "online_after_s": ONLINE_AFTER, "records": planned_records(), "backlog_records": RATE * OUTAGE})
        return 0
    if a.step == "cut":
        return cut()
    if a.step == "cleanup":
        asyncio.run(cleanup(a.side))
        return 0
    return asyncio.run({"devices": devices, "forward": forward, "verify": verify}[a.step]())


if __name__ == "__main__":
    sys.exit(main())
