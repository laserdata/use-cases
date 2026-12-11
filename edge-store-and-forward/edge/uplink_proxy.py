"""Local stand-in for the uplink, used only by the local smoke run (LOCAL=1).

A TCP proxy between the forwarder and the local server that stands in for LaserData Cloud. While
the file <out>/uplink_down exists it behaves like a cut link with iptables DROP: open connections
stop passing bytes in both directions and new connections are accepted but never answered. When
the file is removed, open connections stay dead (as after a real outage) and new ones work again.

Usage: python uplink_proxy.py --listen 8094 --target 8090 --out results/local
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path


async def main(a) -> None:
    flag = Path(a.out) / "uplink_down"
    generation = 0  # bumps on every cut; connections from an earlier generation stay dead

    async def pipe(reader, writer, gen):
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                while flag.exists() or gen != generation:  # dropped on the floor, like DROP
                    if gen != generation:
                        return
                    await asyncio.sleep(0.05)
                writer.write(data)
                await writer.drain()
        except (ConnectionError, OSError):
            pass

    async def handle(cr, cw):
        gen = generation
        while flag.exists():  # accepted, never answered
            await asyncio.sleep(0.05)
            if gen != generation:
                gen = generation
        try:
            sr, sw = await asyncio.open_connection("127.0.0.1", a.target)
        except OSError:
            cw.close()
            return
        await asyncio.gather(pipe(cr, sw, gen), pipe(sr, cw, gen))
        for w in (sw, cw):
            try:
                w.close()
            except Exception:
                pass

    async def watch():
        nonlocal generation
        down = False
        while True:
            now = flag.exists()
            if now and not down:
                generation += 1
            down = now
            await asyncio.sleep(0.05)

    server = await asyncio.start_server(handle, "127.0.0.1", a.listen)
    async with server:
        await asyncio.gather(server.serve_forever(), watch())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--listen", type=int, required=True)
    p.add_argument("--target", type=int, required=True)
    p.add_argument("--out", required=True)
    asyncio.run(main(p.parse_args()))
