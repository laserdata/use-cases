"""Prints what the cluster reports about itself: Laser capabilities and, when the Apache Iggy
Python SDK is installed, the server's own stats (version, node count). Never prints credentials."""
import asyncio, json, os, sys
import laser_sdk as ls

async def main():
    laser = await ls.Laser.connect(os.environ["LASER_CONNECTION_STRING"])
    try:
        caps = await laser.capabilities()
        print("capabilities:", repr(caps)[:3000])
        try:
            print("whoami:", repr(await laser.whoami())[:300])
        except Exception as e:
            print("whoami failed:", type(e).__name__)
    finally:
        await laser.close()

asyncio.run(main())
