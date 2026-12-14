"""FIRST PASS, SUPERSEDED (2026-12-03): its summed keyword-hit counts are not used by the post. It is kept
for the query definitions, which collect_hits.py imports; the post's counts come from collect_hits.py ->
hits.json -> classify_sample.py -> issue_counts_classified.json.

Counts public issues, questions and comments about the three problems this blog tests, in other
open-source streaming projects. Same method as research_notes/github_pain_mining.md and the
fraud-feature-streams analysis: GitHub issue search (title+body+comments keyword hits, issues only),
the Stack Exchange API, and Hacker News comments via the Algolia API. Counts are keyword hits, so
treat them as upper bounds, not incident counts. Project names stay in this file and never go in
the blog.

Three problems a location / dispatch stream hits:
  key_order      records for one key (a driver, a device) arrive or are processed out of order
  burst_lag      consumers fall behind and latency jumps when traffic bursts (rush hour)
  restart_state  a restarted consumer loses its place or its state, re-reads or misses records,
                 or takes long to rebuild what it held in memory

Writes analysis/issue_counts.json. Run: python3 analysis/mine_issues.py  (needs `gh` signed in)
"""
import gzip
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server", "confluentinc/confluent-kafka-javascript"]
THEMES = {
    "key_order": ['"out of order"', '"message ordering"', '"ordering guarantee"', '"order of messages"',
                  '"messages order"', '"preserve order"'],
    "burst_lag": ['"consumer lag"', '"lag spike"', '"latency spike"', '"falling behind"', '"traffic spike"',
                  '"high latency"'],
    # GitHub search allows at most 5 ORs. Dropped: "after restart" (matches every restart bug) and "offset reset" (matches the auto.offset.reset setting in issue templates).
    "restart_state": ['"consumer restart"', '"state restore"', '"restoring state"', '"lost offset"',
                      '"reprocess"', '"committed offset"'],
}
SO = {
    "key_order": ["out of order", "message ordering", "ordering guarantee", "order of messages", "preserve order"],
    "burst_lag": ["consumer lag", "lag spike", "latency spike", "falling behind", "high latency"],
    "restart_state": ["after restart", "consumer restart", "state restore", "offset reset", "reprocess messages"],
}
SO_TAGS = ["apache-kafka", "kafka-consumer-api", "apache-pulsar", "redpanda", "nats.io", "confluent-kafka-python",
           "kafka-producer-api"]
HN = {
    "key_order": ["kafka ordering", "kafka message order", "kafka out of order", "partition key ordering"],
    "burst_lag": ["kafka consumer lag", "kafka latency spike", "kafka burst traffic", "pulsar latency"],
    "restart_state": ["kafka consumer restart", "kafka state store restore", "kafka offset reset", "kafka reprocess"],
}
OUT = Path(__file__).with_name("issue_counts.json")


def gh_count(q: str) -> int:
    for _ in range(12):
        r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=1",
                            "-q", ".total_count"], capture_output=True, text=True)
        time.sleep(2.3)  # search API: 30 requests a minute, shared with other jobs on this account
        if r.returncode == 0:
            return int(r.stdout.strip())
        if "rate limit" in r.stderr.lower():
            time.sleep(30)
            continue
        print("gh error", q, r.stderr[:200])
        return -1
    return -1


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data)


def main() -> None:
    # --only <theme>: redo one theme and merge it into the existing file (e.g. after a rate limit).
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    res = (json.loads(OUT.read_text()) if only and OUT.exists()
           else {"method": __doc__, "github": {}, "stackoverflow": {}, "hackernews": {}, "queries": {}})
    pick = lambda d: {k: v for k, v in d.items() if only in (None, k)}
    for theme, terms in pick(THEMES).items():
        q = " OR ".join(terms)
        res["queries"].setdefault(theme, {}).update({"github": f"repo:<repo> is:issue {q}", "github_repos": REPOS})
        per = {repo: gh_count(f"repo:{repo} is:issue {q}") for repo in REPOS}
        res["github"][theme] = {"per_repo": per, "total": sum(v for v in per.values() if v > 0)}
        print(theme, res["github"][theme]["total"], per, flush=True)
    for theme, phrases in pick(SO).items():
        res["queries"][theme]["stackoverflow"] = {"phrases": phrases, "tags": SO_TAGS}
        ids, errors = set(), 0
        for tag in SO_TAGS:
            for ph in phrases:
                for page in range(1, 6):
                    url = "https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(
                        {"site": "stackoverflow", "tagged": tag, "q": ph, "pagesize": 100, "page": page})
                    try:
                        d = get_json(url)
                    except Exception as e:
                        print("so error", tag, ph, e)
                        errors += 1
                        break
                    ids.update(it["question_id"] for it in d.get("items", []))
                    time.sleep(0.4)
                    if not d.get("has_more"):
                        break
        # Rate-limited (HTTP 429) for most queries: leave the count pending rather than a low number.
        res["stackoverflow"][theme] = None if errors > len(SO_TAGS) * len(phrases) // 2 else len(ids)
        print("so", theme, len(ids), flush=True)
    for theme, qs in pick(HN).items():
        res["queries"][theme]["hackernews"] = qs
        ids = set()
        for q in qs:
            for page in range(10):
                url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                    {"query": q, "tags": "comment", "hitsPerPage": 100, "page": page})
                try:
                    d = get_json(url)
                except Exception as e:
                    print("hn error", q, e)
                    break
                ids.update(h["objectID"] for h in d.get("hits", []))
                if page + 1 >= d.get("nbPages", 0):
                    break
                time.sleep(0.2)
        res["hackernews"][theme] = len(ids)
        print("hn", theme, len(ids), flush=True)
    res["totals"] = {"github_issues": sum(v["total"] for v in res["github"].values()),
                     "stackoverflow_questions": sum(v for v in res["stackoverflow"].values() if v),
                     "stackoverflow_pending": [k for k, v in res["stackoverflow"].items() if v is None],
                     "hackernews_comments": sum(res["hackernews"].values())}
    res["pulled"] = time.strftime("%Y-%m-%d")
    OUT.write_text(json.dumps(res, indent=2))
    print(json.dumps(res["totals"]))


if __name__ == "__main__":
    sys.exit(main())
