"""The application: writes each order and its event in one PostgreSQL transaction.

WRITERS processes share ORDERS orders, numbered 0..ORDERS-1 (writer w takes the ids with
id % WRITERS == w), at RATE orders/s in total. Each transaction inserts the order and its 1 KiB
outbox event, then commits. A fixed ROLLBACK_PCT of orders roll back instead (the application
failing after both inserts); which ids roll back is a pure function of the id, so a writer that is
killed and restarted rolls back the same ids. A restarted writer resumes after its last
committed order, so an order whose transaction was killed is written again.

Usage: python writer.py --worker 0
Env: PG_URL, ORDERS (7,000,000 x FOOTPRINT_SCALE), RATE (5000), WRITERS (16), PARTITIONS (12),
ROLLBACK_PCT (1.0).
"""
from __future__ import annotations

import argparse
import os
import struct
import time

import psycopg

import common as c

PG_URL = os.environ.get("PG_URL", "host=127.0.0.1 port=5432 user=outbox dbname=outbox")
ORDERS = c.scaled(float(os.environ.get("ORDERS", 7_000_000)))
RATE = float(os.environ.get("RATE", 5000))
WRITERS = int(os.environ.get("WRITERS", 16))
PARTITIONS = int(os.environ.get("PARTITIONS", 12))
ROLLBACK_PCT = float(os.environ.get("ROLLBACK_PCT", 1.0))
HEAD = struct.Struct("<QQ")  # order id, created time (microseconds)
PAD = os.urandom(c.MESSAGE_BYTES - HEAD.size)


def rolls_back(order_id: int) -> bool:
    return (order_id * 2654435761 % 2**32) % 10_000 < ROLLBACK_PCT * 100


def event_payload(order_id: int, created_us: int) -> bytes:
    return HEAD.pack(order_id, created_us) + PAD


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--worker", type=int, required=True)
    w = p.parse_args().worker
    c.register_client(f"writer-{w}")
    with psycopg.connect(PG_URL) as db:
        last = db.execute("SELECT max(id) FROM orders WHERE id %% %s = %s", (WRITERS, w)).fetchone()[0]
        start = w if last is None else last + WRITERS
        resumed = last is not None
        if resumed:
            c.event("writer", "writer_resumed", worker=w, from_id=start)
        interval = WRITERS / RATE
        next_t = time.monotonic()
        committed = rolled_back = 0
        for order_id in range(start, ORDERS, WRITERS):
            created_us = time.time_ns() // 1000
            with db.cursor() as cur:
                cur.execute("INSERT INTO orders (id, customer, amount_cents, created_us) VALUES (%s, %s, %s, %s)",
                            (order_id, order_id % 100_000, 100 + order_id % 50_000, created_us))
                cur.execute("INSERT INTO outbox (order_id, partition, payload, created_us) VALUES (%s, %s, %s, %s)",
                            (order_id, order_id % PARTITIONS, event_payload(order_id, created_us), created_us))
            if rolls_back(order_id):
                db.rollback()
                rolled_back += 1
            else:
                db.commit()
                committed += 1
            next_t += interval
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        c.event("writer", "writer_done", worker=w, committed=committed, rolled_back=rolled_back)
    c.unregister_client(f"writer-{w}")
    (c.OUT / f"writer-{w}.done").touch()


if __name__ == "__main__":
    main()
