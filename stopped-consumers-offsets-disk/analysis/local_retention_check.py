"""Local check of how Laser Streams retention treats a stopped consumer group (single local server).

Needs a topic created beforehand with small segments so retention acts within seconds, e.g.
  iggy topic create local events 2 none 20s --max-topic-size 4MiB --set segment_size=1MiB
and a server started with IGGY_DATA_MAINTENANCE_MESSAGES_INTERVAL="10 s".

Steps: write 2,000 records; group reads them and stops; write 20,000 more (about 20 MiB, 5x the size
limit, older than expiry by the time we look); check the log start never passed the group's stored offset
and how much is on disk; resume the group and check exact resume + every record; check disk after.
Then try Consumer.delete_offset. Prints a JSON report.

Usage: LASER_CONNECTION_STRING=iggy:iggy@127.0.0.1:8691 DATA_DIR=<server data dir> python local_retention_check.py
"""
import asyncio, json, os, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint"))
import common as c  # noqa: E402

STREAM, TOPIC, GROUP, PARTS = "local", "events", "g", 2
DATA = Path(os.environ["DATA_DIR"])
WAIT = float(os.environ.get("WAIT_S", "45"))


def seg_mib():
    files = [f for f in DATA.rglob("*") if f.is_file() and f.suffix == ".log" and "logs" not in f.parts]
    return round(sum(f.stat().st_size for f in files) / 2**20, 2), len(files)


async def produce(laser, first, last):
    p = laser.stream(STREAM).topic(TOPIC).producer(partitions=PARTS, batch_length=c.BATCH, create_topic=False)
    await p.init()
    for s in range(first, last, c.BATCH):
        await p.send_batch([c.payload(q) for q in range(s, min(s + c.BATCH, last))])
    await p.shutdown()


async def log_start(laser):
    out = {}
    for part in range(PARTS):
        r = laser.stream(STREAM).topic(TOPIC).consumer("probe", partition=part, polling="first",
                                                        auto_commit="disabled", batch_length=1, max_wait_ms=0)
        await r.init()
        try:
            m = await r.next_within(3000)
            out[part] = m.position.offset
        except c.ls.TimeoutError:
            out[part] = None  # nothing readable: every record of the partition was trimmed
        await r.shutdown()
    return out


async def main():
    rep = {}
    laser = await c.connect()
    tr = c.BitTracker(22_000)
    await produce(laser, 0, 2_000)
    cons = laser.stream(STREAM).topic(TOPIC).consumer_group(GROUP).consumer(polling="first")
    await cons.init()
    while tr.unique < 2_000:
        tr.add(c.seq_of((await cons.next_within(5000)).payload))
    await cons.shutdown()
    rep["read_before_stop"] = tr.unique
    await produce(laser, 2_000, 22_000)
    rep["segments_right_after_write"] = seg_mib()
    await asyncio.sleep(WAIT)
    rep["segments_while_stopped_after_wait"] = seg_mib()
    rep["log_start_while_stopped"] = await log_start(laser)

    cons = laser.stream(STREAM).topic(TOPIC).consumer_group(GROUP).consumer(polling="first")
    await cons.init()
    stored = {}
    for part in range(PARTS):
        so = await cons.stored_offset(part)
        stored[part] = None if so is None else [so.stored_offset, so.current_offset]
    rep["stored_offset_and_head_at_resume"] = stored
    first = {}
    while tr.unique < 22_000:
        m = await cons.next_within(10_000)
        first.setdefault(m.partition_id, m.position.offset)
        tr.add(c.seq_of(m.payload))
    rep["first_offset_after_resume"] = first
    rep["exact_resume"] = all(first[p] == stored[p][0] + 1 for p in first)
    rep["missing"], rep["duplicates"] = 22_000 - tr.unique, tr.duplicates
    await cons.shutdown()
    await asyncio.sleep(WAIT)
    rep["segments_after_catch_up_and_wait"] = seg_mib()
    rep["log_start_after_catch_up"] = await log_start(laser)

    # does the SDK let a group consumer delete its stored offset?
    cons = laser.stream(STREAM).topic(TOPIC).consumer_group(GROUP).consumer(polling="first")
    await cons.init()
    try:
        await cons.delete_offset(partition=0)
        rep["delete_offset"] = "ok"
    except Exception as e:
        rep["delete_offset"] = f"{type(e).__name__}: {e}"[:200]
    await cons.shutdown()
    await laser.close()
    print(json.dumps(rep, indent=1))


asyncio.run(main())
