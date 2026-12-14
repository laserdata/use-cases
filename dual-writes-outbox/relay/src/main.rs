//! Outbox relay: moves committed outbox rows from PostgreSQL to a LaserData topic.
//!
//! The application writes each order and its event (an outbox row) in one database transaction,
//! so an order is never stored without its event. This relay publishes the outbox to LaserData
//! with an idempotent producer whose state lives in PostgreSQL next to the outbox:
//!
//!   relay_producer(partition, producer_id, epoch, next_seq)   one row per topic partition
//!   relay_batch(id, partition, epoch, base_seq, count, done)  every batch, before it is sent
//!
//! Per partition, one batch at a time:
//!   1. claim  (one transaction): take up to BATCH unclaimed outbox rows of the partition in id
//!      order, record them as a batch with the producer's epoch and next sequence, and move
//!      next_seq past them. Rows are selected by `batch_id IS NULL`, not by a cursor, so a
//!      transaction that commits late is picked up by a later batch, never skipped.
//!   2. send   the batch with its producer section (producer id, epoch, base sequence). The
//!      partition writes a batch of a producer once: a resend gets the offset of the first write.
//!   3. mark   (one transaction): mark the batch done and its rows published.
//!
//! If the relay dies anywhere, the next start finds the open batch and sends exactly the same
//! batch again (same rows, same epoch and sequence). Then it moves to the next epoch, as the
//! Apache Iggy SDK guide describes, so an older copy of the relay is fenced.
//!
//! Usage:
//!   outbox-relay setup   create the stream and topic (persisted durability)
//!   outbox-relay run     relay until SIGTERM
//!   outbox-relay offsets print each partition's message count as JSON
//!   outbox-relay cleanup delete the stream
//!
//! Env: LASER_CONNECTION_STRING, PG_URL, STREAM (outbox-test), TOPIC (orders), PARTITIONS (12),
//! BATCH (100), FOOTPRINT_OUT (event log dir), CRASH_AFTER_SEND_PROB (0: abort right after a
//! batch is stored and before it is marked, the worst moment for a crash), RELAY_IDEMPOTENT (1; 0 sends
//! without the producer section, as a negative control that shows the checks catch duplicates).

use bytes::Bytes;
use laser_sdk::iggy::prelude::*;
use laser_sdk::prelude::Laser;
use rand::Rng;
use std::io::Write;
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio_postgres::{Client as Pg, NoTls};

fn env(name: &str, default: &str) -> String {
    std::env::var(name)
        .ok()
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| default.to_string())
}

fn now_us() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_micros() as i64
}

/// One JSON line per relay event, for the run's events log.
fn log(event: &str, fields: serde_json::Value) {
    let dir = env("FOOTPRINT_OUT", "results/local");
    let mut line = serde_json::json!({"t": now_us() as f64 / 1e6, "test": "relay", "event": event, "pid": std::process::id()});
    if let (Some(obj), Some(extra)) = (line.as_object_mut(), fields.as_object()) {
        for (k, v) in extra {
            obj.insert(k.clone(), v.clone());
        }
    }
    let _ = std::fs::create_dir_all(&dir);
    // One write per line on an append-only file, so concurrent partition tasks never interleave.
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(format!("{dir}/relay-events.jsonl")) {
        let _ = f.write_all(format!("{line}\n").as_bytes());
    }
}

struct Cfg {
    conn: String,
    pg_url: String,
    stream: Identifier,
    topic: Identifier,
    stream_name: String,
    topic_name: String,
    partitions: u32,
    batch: i64,
    crash_prob: f64,
    idempotent: bool,
}

impl Cfg {
    fn load() -> Self {
        let stream_name = env("STREAM", "outbox-test");
        let topic_name = env("TOPIC", "orders");
        Self {
            conn: env("LASER_CONNECTION_STRING", "iggy:iggy@127.0.0.1:8090"),
            pg_url: env("PG_URL", "host=127.0.0.1 port=5432 user=outbox dbname=outbox"),
            stream: Identifier::named(&stream_name).unwrap(),
            topic: Identifier::named(&topic_name).unwrap(),
            stream_name,
            topic_name,
            partitions: env("PARTITIONS", "12").parse().unwrap(),
            batch: env("BATCH", "100").parse().unwrap(),
            crash_prob: env("CRASH_AFTER_SEND_PROB", "0").parse().unwrap(),
            idempotent: env("RELAY_IDEMPOTENT", "1") == "1",
        }
    }
}

async fn connect_laser(cfg: &Cfg) -> Arc<IggyClient> {
    let mut delay = Duration::from_millis(200);
    loop {
        match Laser::connect(&cfg.conn).await {
            Ok(laser) => return laser.client(),
            Err(e) => {
                log("connect_error", serde_json::json!({"error": e.to_string()}));
                tokio::time::sleep(delay).await;
                delay = (delay * 2).min(Duration::from_secs(2));
            }
        }
    }
}

async fn connect_pg(url: &str) -> Pg {
    let (client, conn) = tokio_postgres::connect(url, NoTls).await.expect("connect to PostgreSQL");
    tokio::spawn(async move {
        if let Err(e) = conn.await {
            eprintln!("postgres connection: {e}");
        }
    });
    client
}

async fn setup(cfg: &Cfg) {
    let client = connect_laser(cfg).await;
    let _ = client.delete_stream(&cfg.stream).await;
    client
        .create_stream(&cfg.stream_name, &StreamCreateOptions::default())
        .await
        .expect("create stream");
    let options = TopicCreateOptions {
        partitions_count: Some(cfg.partitions),
        message_expiry: Some(IggyExpiry::NeverExpire),
        max_topic_size: Some(MaxTopicSize::Unlimited),
        // Idempotent producers need a topic with persisted durability.
        durability: Durability::Persisted,
        ..TopicCreateOptions::default()
    };
    client
        .create_topic(&cfg.stream, &cfg.topic_name, &options)
        .await
        .expect("create topic");
    println!("created {}/{} with {} partitions, persisted durability", cfg.stream_name, cfg.topic_name, cfg.partitions);
}

async fn offsets(cfg: &Cfg) {
    let client = connect_laser(cfg).await;
    let topic = client.get_topic(&cfg.stream, &cfg.topic).await.expect("get topic").expect("topic exists");
    let parts: Vec<_> = topic
        .partitions
        .iter()
        .map(|p| serde_json::json!({"id": p.id, "messages_count": p.messages_count, "current_offset": p.current_offset}))
        .collect();
    println!("{}", serde_json::json!({"messages_count": topic.messages_count, "partitions": parts}));
}

struct Batch {
    id: i64,
    epoch: i32,
    base_seq: i64,
    count: i32,
}

/// Errors after which the batch must not be sent again under the same section: they mean the
/// relay's stored producer state no longer matches the partition. Never expected in the test.
fn is_producer_refusal(e: &IggyError) -> bool {
    matches!(
        e,
        IggyError::ProducerSequenceOutOfOrder | IggyError::ProducerEpochFenced | IggyError::ProducerUnknown
    )
}

async fn open_batch(pg: &Pg, partition: i32) -> Option<Batch> {
    pg.query_opt(
        "SELECT id, epoch, base_seq, count FROM relay_batch WHERE partition = $1 AND NOT done ORDER BY id LIMIT 1",
        &[&partition],
    )
    .await
    .unwrap()
    .map(|r| Batch { id: r.get(0), epoch: r.get(1), base_seq: r.get(2), count: r.get(3) })
}

/// Step 1: claim the next batch of the partition in one transaction.
async fn claim(pg: &mut Pg, partition: i32, limit: i64) -> Option<Batch> {
    let tx = pg.transaction().await.unwrap();
    let ids: Vec<i64> = tx
        .query(
            "SELECT id FROM outbox WHERE partition = $1 AND batch_id IS NULL ORDER BY id LIMIT $2 FOR UPDATE SKIP LOCKED",
            &[&partition, &limit],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    if ids.is_empty() {
        tx.rollback().await.unwrap();
        return None;
    }
    let p = tx
        .query_one("SELECT epoch, next_seq FROM relay_producer WHERE partition = $1 FOR UPDATE", &[&partition])
        .await
        .unwrap();
    let (epoch, base_seq): (i32, i64) = (p.get(0), p.get(1));
    let count = ids.len() as i32;
    let id: i64 = tx
        .query_one(
            "INSERT INTO relay_batch (partition, epoch, base_seq, count) VALUES ($1, $2, $3, $4) RETURNING id",
            &[&partition, &epoch, &base_seq, &count],
        )
        .await
        .unwrap()
        .get(0);
    tx.execute(
        "UPDATE outbox o SET batch_id = $1, seq = $2 + k.n - 1 \
         FROM unnest($3::bigint[]) WITH ORDINALITY AS k(id, n) WHERE o.id = k.id",
        &[&id, &base_seq, &ids],
    )
    .await
    .unwrap();
    tx.execute("UPDATE relay_producer SET next_seq = next_seq + $2 WHERE partition = $1", &[&partition, &(count as i64)])
        .await
        .unwrap();
    tx.commit().await.unwrap();
    Some(Batch { id, epoch, base_seq, count })
}

/// Step 2: send the batch with its producer section until the partition answers with an offset.
/// Returns the offset of the batch's first record and how many attempts it took.
async fn send(cfg: &Cfg, client: &mut Arc<IggyClient>, pg: &Pg, producer_id: i64, partition: i32, b: &Batch) -> (u64, u32) {
    let rows = pg
        .query("SELECT id, payload FROM outbox WHERE batch_id = $1 ORDER BY seq", &[&b.id])
        .await
        .unwrap();
    assert_eq!(rows.len() as i32, b.count, "batch {} lost rows", b.id);
    let seq = (b.base_seq % (BatchProducer::SEQUENCE_MAX as i64 + 1)) as u32;
    let producer = BatchProducer::new(producer_id as u64, b.epoch as u16, seq).expect("producer within limits");
    let mut attempts = 0u32;
    let mut failures = 0u32;
    loop {
        attempts += 1;
        // A fresh message list per attempt: the SDK may encrypt or rewrite messages in place.
        let mut messages: Vec<IggyMessage> = rows
            .iter()
            .map(|r| {
                let id: i64 = r.get(0);
                let payload: Vec<u8> = r.get(1);
                IggyMessage::builder().id(id as u128).payload(Bytes::from(payload)).build().unwrap()
            })
            .collect();
        let sent = if cfg.idempotent {
            tokio::time::timeout(
                Duration::from_secs(10),
                client.send_producer_messages(&cfg.stream, &cfg.topic, partition as u32, producer, &mut messages),
            )
            .await
        } else {
            // Negative control only (RELAY_IDEMPOTENT=0): the same batch without a producer section.
            tokio::time::timeout(
                Duration::from_secs(10),
                client.send_messages(&cfg.stream, &cfg.topic, &Partitioning::partition_id(partition as u32), &mut messages),
            )
            .await
        };
        let error = match sent {
            Ok(Ok(reply)) => match reply.confirmations.first() {
                Some(c) => return (c.base_offset, attempts),
                None => "empty confirmation".to_string(),
            },
            Ok(Err(e)) if is_producer_refusal(&e) => {
                log("producer_refused", serde_json::json!({"partition": partition, "batch": b.id, "error": e.to_string()}));
                eprintln!("partition {partition}: producer refused batch {}: {e}", b.id);
                std::process::exit(3);
            }
            Ok(Err(e)) => e.to_string(),
            Err(_) => "send timed out after 10 s".to_string(),
        };
        failures += 1;
        if failures == 1 || failures % 20 == 0 {
            log("send_retry", serde_json::json!({"partition": partition, "batch": b.id, "attempt": attempts, "error": error}));
        }
        tokio::time::sleep(Duration::from_millis(200.min(25 * failures as u64))).await;
        // Repeated failures: drop the connection and sign in again (a new session). The producer
        // section is stored in PostgreSQL, so the resend is still deduplicated.
        if failures % 5 == 0 {
            *client = connect_laser(cfg).await;
        }
    }
}

/// Step 3: mark the batch done and its rows published.
async fn mark(pg: &mut Pg, b: &Batch, base_offset: u64) {
    let tx = pg.transaction().await.unwrap();
    let now = now_us();
    tx.execute("UPDATE relay_batch SET done = true, base_offset = $2, acked_us = $3 WHERE id = $1", &[&b.id, &(base_offset as i64), &now])
        .await
        .unwrap();
    tx.execute("UPDATE outbox SET published_us = $2 WHERE batch_id = $1", &[&b.id, &now]).await.unwrap();
    tx.commit().await.unwrap();
}

async fn partition_offset(cfg: &Cfg, client: &IggyClient, partition: i32) -> Option<u64> {
    let topic = client.get_topic(&cfg.stream, &cfg.topic).await.ok()??;
    let p = topic.partitions.iter().find(|p| p.id == partition as u32)?;
    Some(p.messages_count)
}

async fn relay_partition(cfg: Arc<Cfg>, partition: i32) {
    let mut pg = connect_pg(&cfg.pg_url).await;
    // One relay per partition at a time: a session-level advisory lock, released by PostgreSQL
    // as soon as the holder's connection closes (also when it is killed).
    pg.execute("SELECT pg_advisory_lock(7_000_000 + $1::bigint)", &[&(partition as i64)]).await.unwrap();
    let mut client = connect_laser(&cfg).await;
    // The producer of this partition: created once, then reused by every relay start.
    let row = pg
        .query_opt("SELECT producer_id, epoch FROM relay_producer WHERE partition = $1", &[&partition])
        .await
        .unwrap();
    let (producer_id, epoch): (i64, i32) = match row {
        Some(r) => (r.get(0), r.get(1)),
        None => {
            let id = client.next_producer_id().await.expect("producer id") as i64;
            pg.execute(
                "INSERT INTO relay_producer (partition, producer_id, epoch, next_seq) VALUES ($1, $2, 0, 0)",
                &[&partition, &id],
            )
            .await
            .unwrap();
            (id, 0)
        }
    };
    // Resend the batch an earlier relay left open, with its original section.
    if let Some(b) = open_batch(&pg, partition).await {
        let stored_before = partition_offset(&cfg, &client, partition).await;
        let (base_offset, attempts) = send(&cfg, &mut client, &pg, producer_id, partition, &b).await;
        // Single writer per partition: if the batch ends below the count stored before the
        // resend, the partition already held it and answered with the first write's offset.
        let already_stored = stored_before.map(|n| base_offset + b.count as u64 <= n);
        mark(&mut pg, &b, base_offset).await;
        log(
            "resent_open_batch",
            serde_json::json!({"partition": partition, "batch": b.id, "count": b.count, "epoch": b.epoch,
                               "base_seq": b.base_seq, "base_offset": base_offset, "attempts": attempts,
                               "already_stored": already_stored}),
        );
    }
    // Then move to the next epoch, which fences an older copy of this relay.
    let next_epoch = epoch + 1;
    pg.execute("UPDATE relay_producer SET epoch = $2, next_seq = 0 WHERE partition = $1", &[&partition, &next_epoch])
        .await
        .unwrap();
    log("partition_ready", serde_json::json!({"partition": partition, "producer_id": producer_id, "epoch": next_epoch}));
    let mut idle = Duration::from_millis(5);
    loop {
        let Some(b) = claim(&mut pg, partition, cfg.batch).await else {
            tokio::time::sleep(idle).await;
            idle = (idle * 2).min(Duration::from_millis(50));
            continue;
        };
        idle = Duration::from_millis(5);
        let (base_offset, _) = send(&cfg, &mut client, &pg, producer_id, partition, &b).await;
        if cfg.crash_prob > 0.0 && rand::thread_rng().gen_bool(cfg.crash_prob) {
            log("abort_after_send", serde_json::json!({"partition": partition, "batch": b.id, "base_offset": base_offset}));
            std::process::abort();
        }
        mark(&mut pg, &b, base_offset).await;
    }
}

#[tokio::main]
async fn main() {
    let cfg = Arc::new(Cfg::load());
    match std::env::args().nth(1).as_deref() {
        Some("setup") => setup(&cfg).await,
        Some("offsets") => offsets(&cfg).await,
        Some("cleanup") => {
            let client = connect_laser(&cfg).await;
            client.delete_stream(&cfg.stream).await.expect("delete stream");
        }
        Some("run") => {
            log("start", serde_json::json!({"partitions": cfg.partitions, "batch": cfg.batch}));
            let tasks: Vec<_> = (0..cfg.partitions as i32)
                .map(|p| tokio::spawn(relay_partition(cfg.clone(), p)))
                .collect();
            tokio::select! {
                _ = tokio::signal::ctrl_c() => {}
                _ = futures_join(tasks) => {}
            }
        }
        _ => {
            eprintln!("usage: outbox-relay setup | run | offsets | cleanup");
            std::process::exit(2);
        }
    }
}

async fn futures_join(tasks: Vec<tokio::task::JoinHandle<()>>) {
    for t in tasks {
        if let Err(e) = t.await {
            eprintln!("relay task failed: {e}");
            std::process::exit(1);
        }
    }
}
