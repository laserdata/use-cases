"""Prints the server version and basics (one get_stats call, Apache Iggy Python SDK), without the credentials.

The Laser SDK has no stats call, so this one check uses the apache-iggy client of the same release line."""
import asyncio, json, os, sys
from apache_iggy import IggyClient

async def main() -> int:
    conn = os.environ["LASER_CONNECTION_STRING"]
    client = IggyClient.from_connection_string(conn if "://" in conn else "iggy://" + conn)
    await client.connect()
    st = await client.get_stats()
    info = {"iggy_server_version": st.iggy_server_version, "os": f"{st.os_name} {st.os_version}",
            "kernel": st.kernel_version, "threads": st.threads_count, "total_memory_mib": st.total_memory // 2**20,
            "free_disk_gib": round(st.free_disk_space / 2**30, 1), "streams": st.streams_count,
            "partitions": st.partitions_count, "clients": st.clients_count}
    print(json.dumps(info))
    out = os.environ.get("FOOTPRINT_OUT")
    if out:
        open(os.path.join(out, "server-info.json"), "w").write(json.dumps(info, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
