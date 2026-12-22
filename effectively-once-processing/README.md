# Effectively-once processing with Apache Iggy

A small, runnable example. A ledger consumer applies payments from
[Apache Iggy](https://iggy.apache.org) so that each payment changes the balance exactly once, even
when the consumer crashes mid-stream and the producer sends some payments twice.

Apache Iggy delivers **at least once** when you store the offset after processing. It has no
transactions spanning partitions, topics or your database. This example shows the two patterns that
close the gap.

## The two patterns

1. **Idempotent consumer** (`ledger.py`, `consumer.py`). The producer sets each message's id from
   the business key (`uuid5(payment_id)`, a 128-bit id). The consumer records the id and applies the
   payment in **one database transaction**, then stores the offset. Redelivered or resent messages
   find their id already recorded and change nothing.
2. **Transactional outbox** (`outbox.py`). Write the business change and the outgoing event in one
   database transaction, then relay the outbox to Apache Iggy. A relay that crashes after sending
   sends again with the same id, and the idempotent consumer drops the copy.

```
producer ──(id = uuid5(payment_id))──▶ Apache Iggy ──▶ consumer
                                                       BEGIN
                                                         INSERT processed(id)   ← duplicate? stop
                                                         UPDATE balances
                                                       COMMIT
                                                       store_offset()           ← crash here = redelivery, harmless
```

## Run it

```bash
# Needs Python 3.11 or later
pip install -e ".[test]"
docker run -d -p 8090:8090 --cap-add SYS_NICE --security-opt seccomp=unconfined \
  --ulimit memlock=-1:-1 -e IGGY_ROOT_USERNAME=iggy -e IGGY_ROOT_PASSWORD=iggy \
  -e IGGY_TCP_ADDRESS=0.0.0.0:8090 -e IGGY_HTTP_ADDRESS=0.0.0.0:3000 \
  -e IGGY_NODE_ADVERTISED_ADDRESS=localhost apache/iggy:0.10.0
python producer.py 100
python consumer.py ledger.db
```

## Tests

| Test | What it shows | Needs |
|---|---|---|
| `tests/test_ledger.py` | 500 payments delivered 800 times in random order give exact totals; a failed transaction records nothing | nothing |
| `tests/test_crash.py` | consumer killed after a commit but before storing its offset, plus 50 producer resends: totals still exact | `IGGY_URL` |

```bash
pytest -m "not integration"   # unit tests
# crash test: needs a fresh server, because it counts every payment in the stream
IGGY_URL=iggy+tcp://iggy:iggy@127.0.0.1:8090 pytest -m integration
```

- [x] Unit tests pass (`pytest -m "not integration"`, Python 3.12, apache-iggy 0.10.0)
- [x] Crash test passes against Apache Iggy 0.10.0 (3 of 3 runs on a GCP VM)

## What Apache Iggy guarantees, briefly

- A send is acknowledged after a quorum commit (`replicated` topics) or after stable storage on a
  quorum (`persisted` topics). Order is kept within a partition.
- SDK retries over TCP are protected by the server within a client session. An application resend
  is a new request and creates a new copy, which is why the message id matters.
- With the default manual commit policy and `store_offset()` after processing, every message is delivered at
  least once. Storing before processing gives at most once.

## License

Apache License 2.0.
