"""Step 2 of the issue analysis: sample, classify by hand, and count.

  python3 analysis/classify.py sample   draws a random sample of SAMPLE_N items per source from
                                        matched_items.json (seed SEED) and writes classified_sample.csv
                                        with an empty `label` column to fill in by hand
  python3 analysis/classify.py count    reads the hand labels and writes issue_counts.json

Labels (one per item, read from the GitHub or Stack Overflow title, or the Hacker News comment
text; GitHub and Stack Overflow items were labelled from their titles only):
  key_order     a key's or partition's records stored, delivered or applied out of order (retries
                that reorder, ordering lost across partitions or after a rebalance), or how to keep
                per-key order so state is not left on an older value
  view_rebuild  rebuilding a view, cache, table or state store from the stream: replay from the start,
                from an offset or from a point in time (seek, offsetsForTimes), compacted topics used as
                state, state restore that is slow, skips records or ends on the wrong state
  spike_lag     readers falling behind, consumer lag growing or latency spiking under load or during a
                traffic spike or burst
  unrelated     a keyword hit that is about something else (a feature request, docs, CI, a different
                product, a general opinion with no problem in it)

The count for each source is its unique matches times the share of its sample that is about one of
the three problems (rounded to the nearest 10). A source whose count falls below LOW_VOLUME is left
out of the blog. Only ids, URLs, public titles (GitHub, Stack Overflow) and labels are stored.
"""
from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).parent
SAMPLE_N = 100
SEED = 20261205
LOW_VOLUME = 100
PROBLEMS = ("key_order", "view_rebuild", "spike_lag")
SAMPLE = HERE / "classified_sample.csv"


def sample() -> None:
    items = json.loads((HERE / "matched_items.json").read_text())["items"]
    rows = []
    for src in [x for x in ("github", "stackoverflow", "hackernews") if any(i["source"] == x for i in items)]:
        pool = [x for x in items if x["source"] == src]
        rng = random.Random(f"{SEED}-{src}")  # one draw per source, so adding a source leaves the others' samples as they are
        for x in rng.sample(pool, min(SAMPLE_N, len(pool))):
            rows.append({"source": src, "id": x["id"], "url": x["url"], "title": x.get("title", ""),
                         "matched_by": "+".join(x["themes"]), "label": ""})
    with open(SAMPLE, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("wrote", SAMPLE, len(rows))


def count() -> None:
    m = json.loads((HERE / "matched_items.json").read_text())
    rows = list(csv.DictReader(open(SAMPLE)))
    assert all(r["label"] in PROBLEMS + ("unrelated",) for r in rows), "every sampled item needs a label"
    out = {"method": __doc__, "pulled": m["pulled"], "low_volume_below": LOW_VOLUME, "sample_seed": SEED,
           "hits_before_dedup": m["hits_before_dedup"], "sources": {}}
    by_problem_total = {p: 0.0 for p in PROBLEMS}
    for src in [x for x in ("github", "stackoverflow", "hackernews") if x in m["unique_items"]]:
        rs = [r for r in rows if r["source"] == src]
        rel = [r for r in rs if r["label"] in PROBLEMS]
        share = len(rel) / len(rs)
        uniq = m["unique_items"][src]
        by = {p: sum(1 for r in rs if r["label"] == p) for p in PROBLEMS}
        for p in PROBLEMS:
            by_problem_total[p] += uniq * by[p] / len(rs)
        out["sources"][src] = {"hits_before_dedup": sum(m["hits_before_dedup"][src].values()), "unique": uniq,
                               "sample_n": len(rs), "sample_relevant": len(rel), "share": round(share, 3),
                               "sample_by_problem": by, "relevant_est": int(round(uniq * share, -1))}
    out["problems_by_share"] = sorted(PROBLEMS, key=lambda p: -by_problem_total[p])
    out["relevant_by_problem_est"] = {p: int(round(v, -1)) for p, v in by_problem_total.items()}
    (HERE / "issue_counts.json").write_text(json.dumps(out, indent=2))
    print(json.dumps({k: v for k, v in out.items() if k != "method"}, indent=1))


if __name__ == "__main__":
    {"sample": sample, "count": count}[sys.argv[1]]()
