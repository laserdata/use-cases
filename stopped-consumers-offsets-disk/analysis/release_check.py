"""Local check: a stopped group holds unread records; deleting the group (CLI) releases them.
Run after local_retention_check.py on the same topic. Prints partition-0 segment bytes before and after."""
import asyncio, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint"))
import common as c
DATA = Path(os.environ["DATA_DIR"]); CLI = os.environ["IGGY_CLI"].split()
def segs():
    fs = [f for f in DATA.glob("streams/*/topics/*/partitions/*/*.log")]
    return round(sum(f.stat().st_size for f in fs) / 2**20, 2)
async def main():
    laser = await c.connect()
    p = laser.stream("local").topic("events").producer(partitions=2, batch_length=100, create_topic=False)
    await p.init()
    for s in range(0, 20000, 100):
        await p.send_batch([c.payload(q) for q in range(s, s + 100)])
    await p.shutdown(); await laser.close()
    await asyncio.sleep(45); print("group g stopped, 20 MiB unread, after 45 s:", segs(), "MiB")
    print(subprocess.run(CLI + ["consumer-group", "delete", "local", "events", "g"], capture_output=True, text=True).stdout.strip().splitlines()[-1:])
    await asyncio.sleep(45); print("45 s after deleting group g:", segs(), "MiB")
asyncio.run(main())
