"""The trigger service: reads app events, keeps per-user state, and writes an action (offer, push or
segment update) to the `actions` topic when a rule fires.

  python trigger.py --index P     one process per partition P of `app-events`

How it stays correct through a restart, with no state store of its own:
  - It stores its offset on the cluster (consumer name trigger-P) only up to events whose actions
    are acknowledged, so the stored offset S means "every event up to S is fully handled".
  - On start, it reads S, then the last action it wrote to partition P of `actions` (each action
    carries the offset of the event that fired it, L), then the timestamp of event S.
  - It reads `app-events` partition P back in pages from that timestamp minus the rules' window up to
    S, rebuilding every user's state, then reads on from S + 1 and writes actions only for events after
    max(S, L). Actions written after S
    but before the stored offset caught up are therefore not written twice, and none is skipped.
A user's events live on one partition and are read in order, so the rebuilt state is the state the
killed process had.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import os
import sys
import time

import laser_sdk as ls

import common as c
import rules
import schema as s

TEST = "triggers"
MARGIN_US = 30_000_000
REBUILD_BATCH = 5000  # records per replay page during a rebuild  # read back 30 s more than the window: event times and server times differ slightly


class Out:
    """The actions writer for partition P: sends whatever is queued as one batch, and knows which
    events are fully handled (no action of theirs still queued or in flight)."""

    def __init__(self, partition: int):
        self.partition = partition
        self.queue: list[tuple[int, bytes]] = []  # (event offset, action)
        self.inflight_from: int | None = None
        self.wake = asyncio.Event()
        self.done = False
        self.failed = 0
        self.sent = 0
        self.batches = 0

    def pending_from(self) -> int | None:
        if self.inflight_from is not None:
            return self.inflight_from
        return self.queue[0][0] if self.queue else None

    async def run(self, laser) -> None:
        producer = laser.stream(s.STREAM).topic(s.ACTIONS).producer(
            partition=self.partition, batch_length=1000, create_topic=False)
        await producer.init()
        try:
            while True:
                n = await s.linger_batch(self.queue, self.wake, lambda: self.done)
                if n == 0:
                    break
                batch, self.queue = self.queue[:n], self.queue[n:]
                self.inflight_from = batch[0][0]
                try:
                    await producer.send_batch([a for _, a in batch])
                    self.sent += len(batch)
                    self.batches += 1
                except Exception as error:
                    self.failed += len(batch)
                    s.abort(f"action send error on partition {self.partition}")
                    c.event(TEST, "action_send_error", partition=self.partition, records=len(batch),
                            error=f"{type(error).__name__}: {str(error)[:160]}")
                finally:
                    self.inflight_from = None
        finally:
            await producer.shutdown()


async def first_message(laser, topic: str, name: str, partition: int, **polling):
    """One message from `partition`, or None when there is none."""
    con = laser.stream(s.STREAM).topic(topic).consumer(
        name, partition=partition, batch_length=1, max_wait_ms=0, auto_commit="disabled", **polling)
    await con.init()
    try:
        return await con.next_within(3000)
    except ls.TimeoutError:
        return None
    finally:
        await con.shutdown()


async def run(p: int) -> int:
    role = f"trigger-{p}"
    c.register_client(role)
    started_ns = time.time_ns()
    laser = await c.connect()
    name = f"trigger-{p}"
    events = laser.stream(s.STREAM).topic(s.EVENTS)
    # Where this service stands: its stored offset, and the last action it wrote.
    probe = events.consumer(name, partition=p, polling="next", auto_commit="disabled", max_wait_ms=0)
    await probe.init()
    stored = await probe.stored_offset(p)
    S = stored.stored_offset if stored is not None else -1
    L, from_us = -1, None
    if S >= 0:
        last_action = await first_message(laser, s.ACTIONS, f"tail-{p}", p, polling="last")
        if last_action is not None:
            L = s.decode_action(last_action.payload)[5]
        at_s = await first_message(laser, s.EVENTS, f"probe-{p}", p, polling="offset", offset=S)
        from_us = at_s.timestamp_micros - rules.WINDOW_NS // 1000 - MARGIN_US
    emit_after = max(S, L)
    c.event(TEST, "trigger_start", partition=p, stored_offset=S, last_action_source_offset=L,
            rebuild_from_us=from_us, restart=S >= 0)
    users = rules.Users()
    st = {"events": 0, "replayed": 0, "fired": 0, "suppressed": 0, "errors": {}, "stored": S, "processed": S,
          "rebuilt_ns": None if S >= 0 else started_ns, "first_action_ns": None}
    if S >= 0:
        # Rebuild: read partition P back from the window's start up to S in pages (a replay cursor; the
        # one-record-at-a-time reader is slow in the Python SDK). Other partitions start at their heads.
        first = await first_message(laser, s.EVENTS, f"probe-ts-{p}", p, polling="timestamp", timestamp_micros=from_us)
        offs = []
        for q in range(s.PARTITIONS):
            if q == p:
                offs.append(first.position.offset if first is not None else S)
                continue
            last = await first_message(laser, s.EVENTS, f"head-{q}-{p}", q, polling="last")
            offs.append(last.position.offset + 1 if last is not None else 0)
        cursor = events.replay(batch=REBUILD_BATCH, from_offsets=offs)
        done, empty_polls = offs[p] > S, 0
        while not done:
            msgs = await cursor.poll()
            if not msgs:
                empty_polls += 1
                if empty_polls > 200:
                    raise RuntimeError(f"rebuild stalled before offset {S} on partition {p}")
                await asyncio.sleep(0.01)
                continue
            for m in msgs:
                if m.id.partition_id != p:
                    continue
                off = m.id.offset
                if off > S:
                    done = True
                    break
                _, _, created, user, kind, product, cents = s.decode_event(m.payload)
                users.apply(user, created, kind, product, cents)
                st["replayed"] += 1
                if off == S:
                    done = True
                    break
        st["rebuilt_ns"] = time.time_ns()
        c.event(TEST, "trigger_rebuilt", partition=p, replayed=st["replayed"],
                seconds=round((st["rebuilt_ns"] - started_ns) / 1e9, 2), users=len(users.recent))
        consumer = events.consumer(name, partition=p, polling="offset", offset=S + 1, batch_length=1000,
                                   max_wait_ms=s.MAX_WAIT_MS, min_count=s.MIN_COUNT, auto_commit="disabled")
    else:
        consumer = events.consumer(name, partition=p, polling="first", batch_length=1000, max_wait_ms=s.MAX_WAIT_MS,
                                   min_count=s.MIN_COUNT, auto_commit="disabled")
    await consumer.init()
    out = Out(p)
    out_task = asyncio.create_task(out.run(laser))
    stop = lambda: (c.OUT / "stop_triggers").exists()

    async def store_offsets() -> None:
        """Stores the offset of the last fully handled event, never past an unacknowledged action."""
        while True:
            await asyncio.sleep(s.COMMIT_MS / 1000)
            pending = out.pending_from()
            safe = st["processed"] if pending is None else pending - 1
            if safe > st["stored"]:
                try:
                    await probe.store_offset(safe, partition=p)
                    st["stored"] = safe
                except Exception as error:
                    key = f"store {type(error).__name__}: {str(error)[:120]}"
                    st["errors"][key] = st["errors"].get(key, 0) + 1

    committer = asyncio.create_task(store_offsets())
    gc.freeze()
    idle_since, last_sweep = None, time.monotonic()
    try:
        while True:
            try:
                m = await consumer.next_within(1000)
            except ls.TimeoutError:
                if stop():
                    idle_since = idle_since or time.monotonic()
                    if time.monotonic() - idle_since > 3 and out.pending_from() is None:
                        break
                continue
            except Exception as error:
                key = f"{type(error).__name__}: {str(error)[:140]}"
                if key not in st["errors"]:
                    c.event(TEST, "trigger_read_error", partition=p, error=key)
                st["errors"][key] = st["errors"].get(key, 0) + 1
                s.abort(f"trigger read error: {key}")
                await asyncio.sleep(0.05)
                continue
            idle_since = None
            read_ns = time.time_ns()
            offset = m.position.offset
            producer, seq, created, user, kind, product, cents = s.decode_event(m.payload)
            rule, prod = users.apply(user, created, kind, product, cents)
            st["events"] += 1
            if rule:
                if offset > emit_after:
                    out.queue.append((offset, s.encode_action(producer, seq, created, read_ns, time.time_ns(),
                                                             offset, user, rule, prod, p)))
                    out.wake.set()
                    st["fired"] += 1
                    if st["first_action_ns"] is None:
                        st["first_action_ns"] = time.time_ns()
                else:
                    st["suppressed"] += 1
            if offset > st["processed"]:
                st["processed"] = offset
            if time.monotonic() - last_sweep > 30:
                users.sweep(created)
                last_sweep = time.monotonic()
    finally:
        out.done = True
        out.wake.set()
        await out_task
        committer.cancel()
        pending = out.pending_from()
        safe = st["processed"] if pending is None else pending - 1
        if safe > st["stored"]:
            try:
                await probe.store_offset(safe, partition=p)
                st["stored"] = safe
            except Exception:
                pass
        await consumer.shutdown()
        await probe.shutdown()
        await laser.close()
    result = {
        "partition": p, "started_ns": started_ns, "restart": S >= 0, "stored_offset_at_start": S,
        "last_action_source_offset_at_start": L, "events": st["events"], "replayed": st["replayed"],
        "fired": st["fired"], "suppressed": st["suppressed"], "actions_sent": out.sent,
        "action_send_failed": out.failed, "action_batches": out.batches, "errors": st["errors"],
        "rebuild_seconds": round((st["rebuilt_ns"] - started_ns) / 1e9, 2) if st["rebuilt_ns"] else None,
        "stored_offset_at_end": st["stored"], "users_in_state": len(users.recent),
    }
    c.write_result(f"{role}-{started_ns // 1_000_000}", result)
    c.unregister_client(role)
    print(result, flush=True)
    return 0


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--index", type=int, default=0)
    return asyncio.run(run(a.parse_args().index))


if __name__ == "__main__":
    sys.exit(main())
