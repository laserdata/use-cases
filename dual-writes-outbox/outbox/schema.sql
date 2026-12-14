-- Orders and their events, written in one transaction by the application (writer.py).
DROP TABLE IF EXISTS outbox, orders, relay_batch, relay_producer;

CREATE TABLE orders (
    id           bigint PRIMARY KEY,         -- numbered 0..N-1, so every order can be checked
    customer     int    NOT NULL,
    amount_cents int    NOT NULL,
    created_us   bigint NOT NULL
);

-- The outbox: one event per order, in the same transaction as the order.
CREATE TABLE outbox (
    id           bigserial PRIMARY KEY,
    order_id     bigint NOT NULL,
    partition    int    NOT NULL,           -- topic partition, order_id % PARTITIONS
    payload      bytea  NOT NULL,           -- 1 KiB event: order id, created time, padding
    created_us   bigint NOT NULL,
    batch_id     bigint,                    -- set when the relay claims the row
    seq          bigint,                    -- producer sequence of the row
    published_us bigint                     -- when LaserData acknowledged the row's batch
);
CREATE INDEX outbox_unclaimed ON outbox (partition, id) WHERE batch_id IS NULL;
CREATE INDEX outbox_batch ON outbox (batch_id);

-- The relay's idempotent producer, one per topic partition, kept next to the outbox.
CREATE TABLE relay_producer (
    partition   int PRIMARY KEY,
    producer_id bigint NOT NULL,
    epoch       int    NOT NULL,
    next_seq    bigint NOT NULL
);

-- Every batch the relay claims, recorded before it is sent.
CREATE TABLE relay_batch (
    id          bigserial PRIMARY KEY,
    partition   int     NOT NULL,
    epoch       int     NOT NULL,
    base_seq    bigint  NOT NULL,
    count       int     NOT NULL,
    done        boolean NOT NULL DEFAULT false,
    base_offset bigint,
    acked_us    bigint
);
CREATE INDEX relay_batch_open ON relay_batch (partition) WHERE NOT done;
