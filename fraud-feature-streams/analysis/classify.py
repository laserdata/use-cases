"""Step 2 of the issue analysis: scale the hand-classified sample to an estimate per source.

Input:  analysis/hits_dedup.json      (fetch_hits.py: deduplicated hits and a random sample per source)
        analysis/sample_labels.json   (hand labels for the sample, one per id, see below)
Output: analysis/issue_analysis.json  (what the blog quotes)

Each sampled hit was read (title and the start of the body, or the comment) and labelled:
  latency  - tail latency / latency spikes of a streaming system hurting delivery time
  loss_dup - records lost, or delivered or processed twice, in a streaming system
  replay   - reading stored history back by time or offset (seek, rewind, reprocess)
  no       - none of the three (keyword matched in passing, another topic, or not a streaming system)
A hit is relevant if its label is not "no". estimated_relevant = round(deduped * relevant / sample size).
A source is left out of the post when its estimate is low volume (below MIN_IN_POST).

Run: python3 analysis/classify.py
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
MIN_IN_POST = 100
LABELS = ("latency", "loss_dup", "replay", "no")


def main() -> None:
    hits = json.loads((HERE / "hits_dedup.json").read_text())
    labels = json.loads((HERE / "sample_labels.json").read_text())
    labels.pop("_how", None)
    out = {"method": __doc__, "pulled": hits["pulled"], "keyword_hits_summed_before_dedup": hits["keyword_hits_summed_before_dedup"],
           "sources": {}}
    for src in ("github", "stackoverflow", "hackernews"):
        sample = hits["sample"][src]
        if hits["deduped"][src] is None or not sample:
            out["sources"][src] = {"deduped_hits": None, "estimated_relevant": None, "in_post": False,
                                   "note": hits.get(f"{src}_note") or "no hits fetched"}
            continue
        lab = labels[src]
        assert set(sample) == set(lab), f"{src}: every sampled id needs a label"
        assert all(v in LABELS for v in lab.values())
        by = {k: sum(1 for v in lab.values() if v == k) for k in LABELS}
        rel = len(sample) - by["no"]
        n = hits["deduped"][src]
        est = round(n * rel / len(sample))
        out["sources"][src] = {"deduped_hits": n, "sample_size": len(sample), "relevant_in_sample": rel,
                               "relevant_share": round(rel / len(sample), 3), "by_label": by,
                               "estimated_relevant": est, "in_post": est >= MIN_IN_POST}
    (HERE / "issue_analysis.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out["sources"], indent=2))


if __name__ == "__main__":
    main()
