"""Delivery-stall episodes in a run: replies read more than the deadline after their request was
created, grouped into episodes (late replies less than 1 s apart, by request creation time).

  python stalls.py <run dir>    prints and writes <run dir>/stalls.json

Used by report.py; runnable on its own for runs fetched before it existed.
"""
from __future__ import annotations

import glob
import json
import sys
from pathlib import Path


def episodes(slow: list[list[float]]) -> dict:
    """slow rows: [request created (s from time zero), round trip ms, to-bidder ms, to-exchange ms, bidder]."""
    rows = sorted(slow)
    eps: list[dict] = []
    for t, rt, h1, h2, _b in rows:
        if eps and t - eps[-1]["last_s"] < 1.0:
            e = eps[-1]
            e["last_s"] = t
            e["replies"] += 1
            e["max_ms"] = max(e["max_ms"], rt)
            e["hop"][0 if h1 >= h2 else 1] += 1
        else:
            eps.append({"first_s": t, "last_s": t, "replies": 1, "max_ms": rt, "hop": [1 if h1 >= h2 else 0, 0 if h1 >= h2 else 1]})
    gaps = [b["first_s"] - a["last_s"] for a, b in zip(eps, eps[1:])]
    return {"late_replies": len(rows), "episodes": len(eps),
            "longest_episode_s": round(max((e["last_s"] - e["first_s"] for e in eps), default=0), 3),
            "max_round_trip_ms": round(max((e["max_ms"] for e in eps), default=0), 1),
            "gap_between_episodes_s": {"min": round(min(gaps), 1), "max": round(max(gaps), 1)} if gaps else None,
            "episodes_mostly_to_bidder": sum(1 for e in eps if e["hop"][0] >= e["hop"][1]),
            "episodes_mostly_to_exchange": sum(1 for e in eps if e["hop"][0] < e["hop"][1]),
            "list": [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in e.items()} for e in eps]}


def main() -> None:
    d = Path(sys.argv[1])
    slow = []
    for f in glob.glob(str(d / "exchange-collect-*.json")):
        slow += json.loads(Path(f).read_text())["slow"]
    r = episodes(slow)
    (d / "stalls.json").write_text(json.dumps(r, indent=2))
    print(json.dumps({k: v for k, v in r.items() if k != "list"}))


if __name__ == "__main__":
    main()
