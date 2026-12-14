"""Step 2 of the rebuilt issue analysis: relevance check of the de-duplicated hits (collect_hits.py).

A keyword hit is not an incident: many hits mention a phrase in passing. This script draws a seeded
random sample from the unique hits of each source and writes the text a person needs to classify them
to the scratch file given with --excerpts (never committed: it holds issue bodies and comment text).
Each sampled hit is then classified by hand in classified_sample.csv:

  relevant = 1 when the issue or comment reports, asks about or explains one of the three problems:
    key_order      records for one key delivered or processed out of order (retries, rebalances,
                   several partitions, parallel consumers)
    burst_lag      consumers falling behind, lag or end-to-end latency rising under load or a burst
    restart_state  a restarted or rebalanced consumer losing, resetting or rewinding its position
                   (records re-read or skipped), or slow / lost rebuild of the state it held
  relevant = 0 otherwise (the phrase appears in passing, a different bug, a feature request about
                   something else, a release note, a general opinion with no problem in it)

The relevant share of each sample, applied to that source's unique hits, gives the estimate the post
quotes (issue_counts_classified.json, written by --summarise), rounded down to the nearest 10.

Usage: python3 analysis/classify_sample.py --excerpts <scratch file>   -> sample + excerpts
       python3 analysis/classify_sample.py --summarise                 -> issue_counts_classified.json
"""
import csv
import json
import math
import random
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
SEED = 20261203
SAMPLE = {"github": 150, "hackernews": 120}
MIN_POST = 100
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def clean(t: str, n: int) -> str:
    t = re.sub(r"<[^>]+>", " ", t or "")
    t = re.sub(r"\s+", " ", t).replace("&#x27;", "'").replace("&quot;", '"').replace("&gt;", ">").replace("&lt;", "<")
    return EMAIL.sub("<email>", t)[:n]


def sample() -> dict:
    hits = json.loads((HERE / "hits.json").read_text())
    out = {}
    for src, n in SAMPLE.items():
        keys = sorted(hits[src])
        out[src] = random.Random(SEED).sample(keys, min(n, len(keys)))
    return out


def gh_issue(url: str) -> dict:
    m = re.match(r"https://github.com/([^/]+/[^/]+)/issues/(\d+)", url)
    r = subprocess.run(["gh", "api", f"repos/{m[1]}/issues/{m[2]}", "--jq", "{title: .title, body: .body}"],
                       capture_output=True, text=True)
    d = json.loads(r.stdout or "{}")
    return {"title": d.get("title", ""), "text": clean(d.get("body") or "", 600)}


def hn_item(i: str) -> dict:
    req = urllib.request.Request(f"https://hn.algolia.com/api/v1/items/{i}", headers={"User-Agent": "issue-count-script"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        d = json.loads(resp.read())
    return {"title": "", "text": clean(d.get("text") or "", 700)}


def excerpts(path: Path) -> None:
    hits = json.loads((HERE / "hits.json").read_text())
    s = sample()
    rows = []
    for k in s["github"]:
        rows.append({"source": "github", "key": k, "themes": hits["github"][k]["themes"], **gh_issue(k)})
    for k in s["hackernews"]:
        rows.append({"source": "hackernews", "key": k, "themes": hits["hackernews"][k]["themes"],
                     "story": hits["hackernews"][k]["story"], **hn_item(k)})
    path.write_text(json.dumps(rows, indent=1))
    print(len(rows), "excerpts ->", path)


def summarise() -> None:
    hits = json.loads((HERE / "hits.json").read_text())
    rows = list(csv.DictReader(open(HERE / "classified_sample.csv")))
    s = sample()
    res = {"method": __doc__.strip(), "seed": SEED, "pulled": hits.get("pulled"), "sources": {}}
    for src in SAMPLE:
        rs = [r for r in rows if r["source"] == src]
        assert sorted(r["key"] for r in rs) == sorted(s[src]), f"{src}: classified rows differ from the sample"
        rel = [r for r in rs if r["relevant"] == "1"]
        share = len(rel) / len(rs)
        se = math.sqrt(share * (1 - share) / len(rs))
        unique = len(hits[src])
        by = {}
        for r in rel:
            by[r["problem"]] = by.get(r["problem"], 0) + 1
        res["sources"][src] = {
            "unique_hits": unique, "sample": len(rs), "relevant_in_sample": len(rel), "relevant_share": round(share, 3),
            "share_95ci": [round(share - 1.96 * se, 3), round(share + 1.96 * se, 3)],
            "estimated_relevant": int(unique * share // 10 * 10),
            "estimated_relevant_low_95": int(unique * max(share - 1.96 * se, 0)),
            "relevant_by_problem_in_sample": by,
        }
    # A source whose on-topic estimate is under MIN_POST reads as low volume and is left out of the post.
    est = {src: res["sources"][src]["estimated_relevant"] for src in SAMPLE}
    res["post"] = {"github": est["github"] if est["github"] >= MIN_POST else None,
                   "hackernews": est["hackernews"] if est["hackernews"] >= MIN_POST else None,
                   "stackoverflow": None,
                   "note": f"Sources under {MIN_POST} on-topic items are left out as low volume. Stack Overflow left out: "
                           "the Stack Exchange API throttled this IP, so its hits could not be collected and checked."}
    (HERE / "issue_counts_classified.json").write_text(json.dumps(res, indent=2))
    print(json.dumps({k: v for k, v in res.items() if k != "method"}, indent=2))


if __name__ == "__main__":
    if "--summarise" in sys.argv:
        summarise()
    else:
        excerpts(Path(sys.argv[sys.argv.index("--excerpts") + 1]))
