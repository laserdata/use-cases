"""Step 2 of the issue analysis: relevance check of the deduplicated keyword hits from collect_hits.py.

  python3 analysis/classify.py sample     draws a seeded random sample from each source and writes
                                          classified_<source>.csv with an empty `relevant` column
  (the sample is then read by hand: relevant = 1 when the issue or comment describes one of the three
   problems in a streaming or messaging system, 0 otherwise; `problem` = 1, 2 or 3 as in mine_issues.py)
  python3 analysis/classify.py count      scales each source's relevant share in the sample to its
                                          deduplicated hit count and writes issue_classified.json

A source whose estimate is low volume (under MIN_KEEP) is not named in the post.
"""
import csv
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).parent
SAMPLE = {"github": 150, "hackernews": 150}
SEED = 20261203
MIN_KEEP = 100
SRC = {"github": ("hits_github.csv", "url"), "hackernews": ("hits_hn.csv", "url")}


def rows(name):
    with open(HERE / name) as f:
        return list(csv.DictReader(f))


def sample() -> None:
    for src, (fn, _) in SRC.items():
        hits = rows(fn)
        pick = random.Random(SEED).sample(hits, min(SAMPLE[src], len(hits)))
        out = HERE / f"classified_{src}.csv"
        keys = list(pick[0].keys()) + ["relevant", "problem"]
        with open(out, "w", newline="") as f:
            w = csv.DictWriter(f, keys)
            w.writeheader()
            for r in pick:
                w.writerow({**r, "relevant": "", "problem": ""})
        print(src, len(hits), "hits,", len(pick), "sampled ->", out.name)


def count() -> None:
    res = {"method": __doc__, "seed": SEED, "min_keep": MIN_KEEP, "kept_sources": []}
    for src, (fn, _) in SRC.items():
        hits = rows(fn)
        lab = rows(f"classified_{src}.csv")
        if any(r["relevant"] not in ("0", "1") for r in lab):
            sys.exit(f"classified_{src}.csv has unlabelled rows")
        rel = sum(r["relevant"] == "1" for r in lab)
        by_problem = {p: sum(r["relevant"] == "1" and r["problem"] == p for r in lab) for p in ("1", "2", "3")}
        share = rel / len(lab)
        est = round(share * len(hits))
        res[src] = {"unique_hits": len(hits), "classified": len(lab), "relevant_in_sample": rel,
                    "relevant_share": round(share, 3), "relevant_by_problem_in_sample": by_problem,
                    "relevant_estimate": est}
        if est >= MIN_KEEP:
            res["kept_sources"].append(src)
    res["stackoverflow"] = "not counted: the Stack Exchange API throttled this IP (HTTP 400/429) on 2026-12-03"
    (HERE / "issue_classified.json").write_text(json.dumps(res, indent=2))
    print(json.dumps({k: v for k, v in res.items() if k != "method"}, indent=2))


if __name__ == "__main__":
    {"sample": sample, "count": count}[sys.argv[1]]()
