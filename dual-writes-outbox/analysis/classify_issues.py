"""Builds the post's issue counts from deduplicated, hand-classified lists (see METHOD.md).

Inputs (written by hand classification, one row per unique item, ids/URLs/titles only, no authors):
  github_classified.csv   every unique GitHub issue returned by count_issues.py's searches
  hn_classified.csv       every unique Hacker News comment returned by the four HN searches
Output: issue_counts.json with the counts and the sentences the README uses.

Stack Overflow is left out: the tag-filtered searches (55 raw hits) could not be deduplicated by
question id because the Stack Exchange API was throttled, and 55 or fewer reads as low volume.

Usage: python3 analysis/classify_issues.py
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent


def load(name: str) -> list[dict]:
    with open(HERE / name, newline="") as f:
        return list(csv.DictReader(f))


def main() -> None:
    gh, hn = load("github_classified.csv"), load("hn_classified.csv")
    raw_gh = sum(int(r["count"]) for r in csv.DictReader(open(HERE / "github_counts.csv")))
    raw_hn = sum(int(r["count"]) for r in csv.DictReader(open(HERE / "hn_counts.csv")))
    gh_rel = [r for r in gh if r["relevant"] == "True"]
    hn_rel = [r for r in hn if r["relevant"] == "True"]
    out = {
        "github": {"raw_hits": raw_gh, "unique": len(gh), "relevant": len(gh_rel),
                   "by_label": Counter(r["label"] for r in gh), "relevant_by_problem": Counter(r["problem"] for r in gh_rel)},
        "hackernews": {"raw_hits": raw_hn, "unique": len(hn), "relevant": len(hn_rel),
                       "by_label": Counter(r["label"] for r in hn)},
        "stackoverflow": {"raw_hits": 55, "used": False,
                          "why": "not deduplicated (API throttled); 55 or fewer reads as low volume"},
    }
    g, h = len(gh_rel), len(hn_rel)
    gu, hu = len(gh), len(hn)
    # One pair everywhere (subtitle and problem section): everything read and classified, and the
    # on-topic part of it. The per-source numbers add up to these totals.
    out["analysed"], out["on_topic"] = gu + hu, g + h
    out["sentence_short"] = (f"{gu + hu:,} public GitHub issues and Hacker News comments from other open-source "
                             f"streaming projects and found about {g + h:,}")
    out["sentence_long"] = (f"{gu:,} GitHub issues and {hu:,} Hacker News comments about events lost or stored twice on their "
                            f"way into the stream, in other open-source streaming projects; about {g + h:,} "
                            "of them describe these problems")
    (HERE / "issue_counts.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k.startswith("sentence") or k in ("github", "hackernews")}, indent=1))


if __name__ == "__main__":
    main()
