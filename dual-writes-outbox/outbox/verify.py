"""Checks every order against every event, and measures the publish delay.

Sources:
  PostgreSQL   orders (what the application committed), outbox, relay_batch (offsets acknowledged)
  seen.bin     the consumer's bitmap of order ids received; consumer.json (duplicates)
  offsets.json the topic's stored message count per partition (outbox-relay offsets)
  events.jsonl and relay-events.jsonl  what chaos.py and the relay did

Two separate things are checked, and kept apart in verify.json:

  stored (what the cluster holds), pass = every one of:
    outbox     every committed order has exactly one outbox row, no row without an order
    stored     = committed  messages stored in the topic, so no second copy was written
    contiguous in each partition the acknowledged batches tile the offsets with no gap or overlap
    pending    = 0  outbox rows never published
    refusals   = 0  sends the cluster refused (producer fenced or out of sequence)
  received (what the consumer got), pass = every one of:
    missing    = 0  committed orders the consumer never received
    phantom    = 0  events for orders that were rolled back (never committed)
  reported, never folded into a pass:
    repeats    events the consumer received more than once. Delivery to a consumer is at-least-once:
               after a consumer restart, reading resumes from the last stored consumer offset, so
               records handled after that store arrive again. The handler skips an order id it has
               already processed. A repeat is not a second stored copy (see stored).
Fault counts come from outbox/faults.py (events actually logged), not from what chaos.py attempted.
Writes verify.json.
"""
from __future__ import annotations

import json
import os

import psycopg

import common as c
import faults

PG_URL = os.environ.get("PG_URL", "host=127.0.0.1 port=5432 user=outbox dbname=outbox")
ORDERS = c.scaled(float(os.environ.get("ORDERS", 7_000_000)))


def events(name: str) -> list[dict]:
    path = c.OUT / name
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def main() -> int:
    consumer = c.load_result("consumer")
    seen = bytearray((c.OUT / "seen.bin").read_bytes()) if (c.OUT / "seen.bin").exists() else bytearray((ORDERS + 7) // 8)
    committed = bytearray((ORDERS + 7) // 8)
    with psycopg.connect(PG_URL) as db:
        n_committed = 0
        with db.cursor(name="ids") as cur:
            cur.itersize = 100_000
            cur.execute("SELECT id FROM orders")
            for (oid,) in cur:
                committed[oid >> 3] |= 1 << (oid & 7)
                n_committed += 1
        outbox = db.execute("SELECT count(*), count(DISTINCT order_id), count(*) FILTER (WHERE published_us IS NULL) FROM outbox").fetchone()
        orphan_outbox = db.execute("SELECT count(*) FROM outbox o LEFT JOIN orders r ON r.id = o.order_id WHERE r.id IS NULL").fetchone()[0]
        delay = db.execute(
            "SELECT percentile_cont(ARRAY[0.5, 0.9, 0.99]) WITHIN GROUP (ORDER BY (published_us - created_us) / 1000.0), "
            "max(published_us - created_us) / 1000.0 FROM outbox WHERE published_us IS NOT NULL").fetchone()
        delay = ([float(x) for x in delay[0]] if delay[0] else None, float(delay[1]) if delay[1] is not None else None)
        batches = db.execute("SELECT partition, base_offset, count FROM relay_batch WHERE done ORDER BY partition, base_offset").fetchall()
        n_batches = db.execute("SELECT count(*) FROM relay_batch").fetchone()[0]
        # Per-second timeline for the charts: orders committed and events acknowledged each second.
        timeline = db.execute(
            "WITH c AS (SELECT created_us / 1000000 AS s, count(*) n FROM outbox GROUP BY 1), "
            "p AS (SELECT published_us / 1000000 AS s, count(*) n FROM outbox WHERE published_us IS NOT NULL GROUP BY 1) "
            "SELECT coalesce(c.s, p.s), coalesce(c.n, 0), coalesce(p.n, 0) FROM c FULL JOIN p ON c.s = p.s ORDER BY 1").fetchall()
        with open(c.OUT / "timeline.csv", "w") as f:
            f.write("second,committed,published\n")
            f.writelines(f"{a},{b},{d}\n" for a, b, d in timeline)
    # Offsets tile: each partition's acknowledged batches start at 0 and follow each other exactly.
    gaps = overlaps = 0
    expect: dict[int, int] = {}
    for partition, base, count in batches:
        e = expect.get(partition, 0)
        if base > e:
            gaps += 1
        elif base < e:
            overlaps += 1
        expect[partition] = base + count
    missing = phantom = 0
    for i in range(len(committed)):
        cm, sn = committed[i], seen[i] if i < len(seen) else 0
        missing += bin(cm & ~sn & 0xFF).count("1")
        phantom += bin(sn & ~cm & 0xFF).count("1")
    offsets = json.loads((c.OUT / "offsets.json").read_text()) if (c.OUT / "offsets.json").exists() else {}
    stored = offsets.get("messages_count")
    relay_ev = events("relay-events.jsonl")
    run_ev = events("events.jsonl")
    chaos = c.load_result("chaos")
    result = {
        "orders_attempted": ORDERS,
        "orders_committed": n_committed,
        "orders_rolled_back": ORDERS - n_committed,
        "outbox_rows": outbox[0], "outbox_distinct_orders": outbox[1], "outbox_without_order": orphan_outbox,
        "outbox_pending": outbox[2],
        "events_distinct": consumer.get("distinct_orders"), "events_received": consumer.get("events_received"),
        "missing": missing, "phantom": phantom, "duplicates": consumer.get("duplicates"),
        "out_of_range": consumer.get("out_of_range"),
        "stored_in_topic": stored, "batches": n_batches, "offset_gaps": gaps, "offset_overlaps": overlaps,
        "publish_delay_ms": {"p50": delay[0][0] if delay[0] else None, "p90": delay[0][1] if delay[0] else None,
                             "p99": delay[0][2] if delay[0] else None, "max": delay[1]},
        "end_to_end_delay_ms": consumer.get("end_to_end_delay_ms"),
        "relay_starts": chaos.get("relay_starts"),
        "network_drop_seconds": chaos.get("network_drop_seconds"),
        "faults": {k: v for k, v in faults.count(c.OUT).items() if not k.startswith("_")},
        "producer_refusals": sum(e["event"] == "producer_refused" for e in relay_ev),
        "relay_send_retries": sum(e["event"] == "send_retry" for e in relay_ev),
        "consumer_errors": consumer.get("errors"),
        "writer_resumes": sum(e["event"] == "writer_resumed" for e in run_ev),
    }
    # Repeats the consumer received (and skipped by order id): how many arrived within 120 s after a
    # consumer rebuild, when reading resumes from the last stored consumer offset.
    rebuilds = consumer.get("recreated_at") or []
    rep = {int(k): v for k, v in (consumer.get("repeat_seconds") or {}).items()}
    result["repeats_after_consumer_rebuild"] = sum(v for s_, v in rep.items() if any(0 <= s_ - r <= 120 for r in rebuilds))
    result["repeats_other"] = sum(rep.values()) - result["repeats_after_consumer_rebuild"]
    stored_checks = {
        "every committed order has exactly one outbox row": outbox[0] == n_committed == outbox[1] and orphan_outbox == 0,
        "topic stores exactly one message per committed order": stored == n_committed,
        "acknowledged batches tile each partition's offsets": gaps == 0 and overlaps == 0,
        "outbox fully published": outbox[2] == 0,
        "no producer refusal": result["producer_refusals"] == 0,
    }
    received_checks = {
        "consumer received every committed order": missing == 0,
        "consumer received no event for a rolled-back order": phantom == 0 and consumer.get("out_of_range") == 0,
    }
    result["stored_checks"], result["received_checks"] = stored_checks, received_checks
    # Reported, not a check: at-least-once delivery to the consumer (see the module docstring).
    result["received_repeats"] = consumer.get("duplicates")
    result["pass"] = all(stored_checks.values()) and all(received_checks.values())
    c.write_result("verify", result)
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
