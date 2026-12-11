"""The billing meter: reads usage, drops repeats by event id, keeps per-tenant totals.

  python meter.py

One Laser SDK consumer in the consumer group `billing-meter` reads the usage topic with
auto-commit off. Every 100 ms (or 2,000 records) it writes what it read to its own store in one
SQLite transaction:
  events  one row per event id (the first copy wins; a later copy is counted as a repeat)
  totals  units per (tenant, minute), added only when an event id is new
and only after that transaction commits does it store the consumer offsets on the server.
A meter killed at any point therefore resumes from its last stored offset, re-reads at most the
records after it, and finds them already in `events`: the totals never count an event twice.

Stops when the emitter is done and every event is recorded (or nothing new arrives for 60 s).
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import time

import laser_sdk as ls
import usage as u
from usage import c

TEST = os.environ.get("METER_TEST", "billing")
FLUSH_S = 0.1
FLUSH_RECORDS = 2000
SILENCE_S = 20.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, tenant INTEGER, units INTEGER,
  minute INTEGER, event_us INTEGER, recv_us INTEGER, rec_us INTEGER, part INTEGER, off INTEGER);
CREATE TABLE IF NOT EXISTS totals (tenant INTEGER, minute INTEGER, units INTEGER,
  PRIMARY KEY (tenant, minute)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS repeats (seq INTEGER, part INTEGER, off INTEGER, recv_us INTEGER,
  reread INTEGER);
"""


def open_store() -> sqlite3.Connection:
    db = sqlite3.connect(c.OUT / "meter.db", isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")  # the store survives the process being killed
    db.executescript(SCHEMA)
    return db


def write(db: sqlite3.Connection, batch: list[tuple]) -> tuple[int, int]:
    """One transaction: new events and their units, repeats logged. Returns (new, repeats)."""
    rec_us = time.time_ns() // 1000
    new = rep = 0
    db.execute("BEGIN")
    for seq, tenant, units, event_us, recv_us, part, off in batch:
        cur = db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?)",
                         (seq, tenant, units, u.minute_of(event_us), event_us, recv_us, rec_us, part, off))
        if cur.rowcount == 1:
            new += 1
            db.execute("INSERT INTO totals VALUES (?,?,?) ON CONFLICT(tenant, minute) "
                       "DO UPDATE SET units = units + excluded.units",
                       (tenant, u.minute_of(event_us), units))
        else:
            rep += 1
            first = db.execute("SELECT part, off FROM events WHERE seq=?", (seq,)).fetchone()
            db.execute("INSERT INTO repeats VALUES (?,?,?,?,?)",
                       (seq, part, off, recv_us, int(first == (part, off))))
    db.execute("COMMIT")
    return new, rep


async def run() -> int:
    c.register_client("meter")
    db = open_store()
    recorded = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    life = {"pid": os.getpid(), "started": time.time(), "recorded_at_start": recorded, "read": 0,
            "new": 0, "repeats": 0, "errors": {}, "rebuilt": 0}
    c.event(TEST, "meter_start", recorded=recorded)
    laser = await c.connect()

    async def build():
        consumer = laser.stream(u.STREAM).topic(u.TOPIC).consumer_group(u.GROUP).consumer(
            polling="first", auto_commit="disabled", batch_length=1000, max_wait_ms=100)
        await consumer.init()
        return consumer

    try:
        # The emitter creates the topic with its retention (expire_after_ms). The meter must not
        # create it first: a topic created here would take the server's expiry instead.
        while True:
            try:
                consumer = await build()
                break
            except Exception as error:
                c.event(TEST, "meter_waiting_for_topic", error=f"{type(error).__name__}"[:60])
                await asyncio.sleep(1)
        batch, last_msg = [], {}
        last_flush = last_record = time.monotonic()
        idle_since = None
        while True:
            msg = None
            try:
                msg = await consumer.next_within(100)
            except ls.TimeoutError:
                pass
            except Exception as error:
                key = f"{type(error).__name__}: {str(error)[:140]}"
                if key not in life["errors"]:
                    c.event(TEST, "meter_error", error=key)
                life["errors"][key] = life["errors"].get(key, 0) + 1
                await asyncio.sleep(0.2)
            now = time.monotonic()
            if msg is not None:
                recv_us = time.time_ns() // 1000
                seq, tenant, units, _kind, event_us = u.decode(msg.payload)
                pos = msg.position
                batch.append((seq, tenant, units, event_us, recv_us, pos.partition_id, pos.offset))
                last_msg[msg.partition_id] = msg
                last_record = now
                idle_since = None
            if batch and (len(batch) >= FLUSH_RECORDS or now - last_flush >= FLUSH_S):
                new, rep = write(db, batch)
                for m in last_msg.values():  # offsets only after the totals are stored
                    await consumer.commit(m)
                life["read"] += len(batch)
                life["new"] += new
                life["repeats"] += rep
                recorded += new
                batch, last_msg = [], {}
                last_flush = now
            if msg is not None:
                continue
            total_path = c.OUT / "emit_total"
            if total_path.exists() and (c.OUT / "emit_done").exists():
                if recorded >= int(total_path.read_text()):
                    break
                idle_since = idle_since or now
                if now - idle_since > 60:
                    break
            if now - last_record > SILENCE_S and now - life.get("last_rebuild", 0) > SILENCE_S:
                life["last_rebuild"] = now
                life["rebuilt"] += 1
                c.event(TEST, "meter_rebuilt", silent_seconds=round(now - last_record, 1))
                try:
                    await consumer.shutdown()
                except Exception:
                    pass
                consumer = await build()
        await consumer.shutdown()
    finally:
        await laser.close()
        db.close()
        c.unregister_client("meter")
    life.pop("last_rebuild", None)
    life["ended"] = time.time()
    with open(c.OUT / "meter.jsonl", "a") as f:
        f.write(json.dumps(life) + "\n")
    (c.OUT / "meter_finished").write_text(str(recorded))
    c.event(TEST, "meter_done", recorded=recorded)
    print(life, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
