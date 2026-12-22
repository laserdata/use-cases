# Versioned event schemas

Typed, versioned events on [Apache Iggy](https://iggy.apache.org) with an external schema registry.

Apache Iggy doesn't include a schema registry, and it doesn't need one built in. Each Iggy message carries typed
user headers, so a producer can register its schema in any registry and put the schema id in a header. Consumers
read the header, fetch that exact schema once, and decode. This example does it with
[Apicurio Registry](https://www.apicur.io/registry/) 3.3 and Avro.

```
producer ──register schema──▶ Apicurio ──globalId──▶ producer
producer ──payload: Avro bytes, header schema-id=<globalId>──▶ Apache Iggy topic shop/orders
consumer ◀── message ── Apache Iggy;  consumer ──GET /ids/globalIds/<id> (cached)──▶ Apicurio
```

## Run it

```bash
docker compose up -d                       # Apache Iggy 0.10.0 and Apicurio Registry 3.3.3
# The venv needs Python 3.11 or later, which apache-iggy 0.10.0 requires
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m app.producer v1                  # events written with schema v1
python -m app.consumer                     # terminal 2
python -m app.producer v2                  # events written with schema v2
python -m app.evolve                       # v2 accepted, breaking v3 refused
```

The consumer is written against `order_v2.avsc`. Events written with v1 decode fine: Avro fills the missing
`currency` field with its default, `"USD"`.

## Files

| File | What it does |
| --- | --- |
| `app/registry.py` | Registers a schema (`POST /groups/shop/artifacts?ifExists=FIND_OR_CREATE_VERSION`), sets a `BACKWARD` compatibility rule, fetches schemas by `globalId` with a cache |
| `app/codec.py` | Avro encode/decode with `fastavro`; puts `schema-id` and `content-type` in the Iggy user headers |
| `app/producer.py` | Registers the chosen schema version and sends 5 keyed events |
| `app/consumer.py` | Joins the `analytics` consumer group, reads `schema-id`, decodes with writer and reader schemas |
| `app/evolve.py` | Shows the registry accepting a compatible change and refusing a breaking one |
| `schemas/` | `v1`, `v2` (adds `currency` with a default), `v3_breaking` (adds `channel` with no default) |

## Why the id goes in a header

- The payload stays plain Avro, so any tool that reads Avro can read it.
- Consumers can route, filter or skip a message by schema without decoding it.
- The same pattern works with JSON Schema or Protobuf, and with any registry that gives you a stable id.

## Status

Pinned: `apache-iggy` 0.10.0, `fastavro` 1.13.1, `httpx` 0.28.1, `apicurio/apicurio-registry:3.3.3`.
The Avro encode and decode path, including reading v1 data as v2, is tested locally.
Run end to end against Apache Iggy 0.10.0 and Apicurio Registry 3.3.3.

## Running Apache Iggy in production

LaserData runs Apache Iggy as a managed service, or in your own AWS or GCP account: https://laserdata.com

## License

Apache License 2.0.
