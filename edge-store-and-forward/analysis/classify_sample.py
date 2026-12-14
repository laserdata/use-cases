"""Step 2 of the issue analysis: relevance check of the GitHub keyword hits.

issue_counts.py collects keyword hits (de-duplicated issue URLs across all queries and themes). Many hits
only mention a phrase in passing ("connection lost" in a log line of an unrelated bug), so the hits are
not incidents. This script draws a seeded random sample of SAMPLE_N unique issues from those hits and
fetches each issue's title and the start of its body (no user names are stored). The sample is then
hand-classified in classified_sample.csv (column `relevant`: 1 if the issue is about records produced
while the network / cluster is unreachable being lost or blocking the producer, duplicates / gaps /
reordering after a reconnect, or buffering through an intermittent link; 0 otherwise).
The relevant share of the sample, applied to the de-duplicated hit total, gives the estimate the post
quotes (see classify_summary.json, written by `python3 classify_sample.py --summarise`).

Classification rule used (2026-12-03, one reader, title + start of body): relevant only when the issue
is about a producer/client whose records are lost, time out or block while the brokers or the network are
unreachable (queue full, all brokers down, message timed out), or about records duplicated, reordered or
lost when sending resumes after a reconnect, failover or broker restart. Consumer-only, operator,
auth, build, feature and cluster-internal issues are 0, even when the matched phrase appears in them.

Usage: python3 classify_sample.py             -> writes sample_issues.json (url, title, body excerpt)
       python3 classify_sample.py --summarise -> reads classified_sample.csv, writes classify_summary.json
"""
import csv, json, math, random, re, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
SAMPLE_N, SEED = 150, 20261203


def cached_hits():
    """Every GitHub URL in cache.json, including queries tried earlier and dropped from issue_counts.py.
    The 2026-12-03 sample was drawn from this wider set by mistake; see population_hits()."""
    c = json.loads((HERE / "cache.json").read_text())
    return sorted({u for k, v in c.items() if k.startswith("gh|") for u in v[0]})


def population_hits():
    """The de-duplicated hits of the queries issue_counts.py actually uses (the 1,292 in issue_counts.json)."""
    ns = {}
    exec((HERE / "issue_counts.py").read_text().split("\nCACHE")[0], ns)
    c = json.loads((HERE / "cache.json").read_text())
    keys = [f"gh|{r}|{q}" for qs in ns["GH"].values() for r in ns["REPOS"] for q in qs]
    return sorted({u for k in keys for u in c[k][0]})


def fetch(url):
    m = re.match(r"https://github.com/([^/]+/[^/]+)/issues/(\d+)", url)
    out = subprocess.run(["gh", "api", f"repos/{m[1]}/issues/{m[2]}", "--jq", "{title: .title, body: .body}"],
                         capture_output=True, text=True)
    d = json.loads(out.stdout or "{}")
    body = re.sub(r"\s+", " ", d.get("body") or "")
    body = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<email>", body)  # never keep personal data
    return {"url": url, "title": d.get("title", ""), "body": body[:700]}


def summarise():
    hits = population_hits()
    pop = set(hits)
    drawn = list(csv.DictReader(open(HERE / "classified_sample.csv")))
    # A random sample of the wider cached set, restricted to the population, is a random sample of the
    # population: keep only those rows (126 of the 150 drawn).
    rows = [r for r in drawn if r["url"] in pop]
    rel = sum(int(r["relevant"]) for r in rows)
    share = rel / len(rows)
    se = math.sqrt(share * (1 - share) / len(rows))
    by = {}
    for r in rows:
        if int(r["relevant"]):
            by[r["problem"]] = by.get(r["problem"], 0) + 1
    res = {"keyword_hits_unique": len(hits), "drawn": len(drawn), "sample": len(rows), "seed": SEED, "relevant_in_sample": rel,
           "relevant_share": round(share, 3), "share_95ci": [round(share - 1.96 * se, 3), round(share + 1.96 * se, 3)],
           "estimated_relevant": int(round(len(hits) * share, -1)),
           "estimated_relevant_low": int(len(hits) * (share - 1.96 * se)),
           "relevant_by_problem": by}
    (HERE / "classify_summary.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    if "--summarise" in sys.argv:
        summarise()
    else:
        hits = cached_hits()  # as run on 2026-12-03; population_hits() is the correct frame for a new draw
        sample = random.Random(SEED).sample(hits, SAMPLE_N)
        # sample_issues.json is a working file for the hand classification only: delete it once
        # classified_sample.csv is written (issue bodies can carry user names; never commit them)
        (HERE / "sample_issues.json").write_text(json.dumps([fetch(u) for u in sample], indent=1))
        print(len(hits), "unique hits,", SAMPLE_N, "sampled")
