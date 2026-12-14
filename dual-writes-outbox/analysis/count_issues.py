"""Issue analysis for the dual-writes / outbox use case.

Method from research_notes/.../github_pain_mining.md: GitHub search API full-text keyword hits
(`repo:X is:issue <terms>`, title+body+comments), Stack Exchange API question counts, and
Hacker News (Algolia) comment counts. Counts are upper bounds, not hand-labelled incidents.

Writes github_counts.csv, github_samples.json, stackoverflow_counts.csv, hn_counts.csv.
Usage: python3 count_issues.py
"""
from __future__ import annotations

import csv
import json
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
REPOS = [
    "confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
    "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
    "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server",
]
EXTRA_REPOS = ["spring-projects/spring-kafka", "ThreeDotsLabs/watermill", "redpanda-data/connect",
               "eventuate-tram/eventuate-tram-core", "apache/flink-cdc"]
# The problem: a service writes to its database and publishes an event; one of the two can
# happen without the other (lost event), or a retry publishes it twice (duplicate event).
GH_QUERIES = {
    "outbox": "outbox",
    "dual_write": '"dual write" OR "dual-write" OR "dual writes"',
    "duplicate_on_retry": '"duplicate messages" retry',
    "lost_messages": '"lost messages" OR "message loss" OR "messages lost"',
}


def gh(q: str) -> dict:
    while True:
        r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=5",
                            "-f", "sort=comments"], capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)
        if "rate limit" in (r.stdout + r.stderr).lower():
            time.sleep(65)
            continue
        raise RuntimeError(r.stdout + r.stderr)


def github(repos: list[str] = REPOS, suffix: str = "") -> None:
    rows, samples = [], {}
    for repo in repos:
        for key, terms in GH_QUERIES.items():
            q = f"repo:{repo} is:issue {terms}"
            d = gh(q)
            rows.append({"repo": repo, "query_key": key, "query": q, "count": d["total_count"]})
            samples[f"{repo}|{key}"] = [{"title": i["title"], "url": i["html_url"], "comments": i["comments"],
                                         "created": i["created_at"][:10]} for i in d.get("items", [])]
            print(repo, key, d["total_count"], flush=True)
            time.sleep(4)
    with open(HERE / f"github_counts{suffix}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["repo", "query_key", "query", "count"])
        w.writeheader()
        w.writerows(rows)
    (HERE / f"github_samples{suffix}.json").write_text(json.dumps(samples, indent=1))


def get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script"})
    import gzip
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw)


# Stack Overflow: questions whose text mentions the problem, on streaming tags.
SO_QUERIES = {
    "transactional_outbox": '"transactional outbox"',
    "outbox_pattern": '"outbox pattern"',
    "dual_write": '"dual write"',
}
SO_TAGS = ["apache-kafka", "nats.io", "apache-pulsar", "redpanda", "debezium", None]


def stackoverflow() -> None:
    rows = []
    for key, q in SO_QUERIES.items():
        for tag in SO_TAGS:
            params = {"site": "stackoverflow", "q": q, "filter": "total"}
            if tag:
                params["tagged"] = tag
            url = "https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(params)
            n = get(url).get("total", 0)
            rows.append({"query_key": key, "query": q, "tag": tag or "(any)", "count": n})
            print("SO", key, tag, n, flush=True)
            time.sleep(1)
    with open(HERE / "stackoverflow_counts.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["query_key", "query", "tag", "count"])
        w.writeheader()
        w.writerows(rows)


HN_QUERIES = ['"transactional outbox"', '"outbox pattern"', '"dual write"', '"dual writes"']


def hackernews() -> None:
    rows = []
    for q in HN_QUERIES:
        url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
            {"query": q, "tags": "comment", "hitsPerPage": 0, "advancedSyntax": "true"})
        n = get(url).get("nbHits", 0)
        rows.append({"query": q, "count": n})
        print("HN", q, n, flush=True)
    with open(HERE / "hn_counts.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["query", "count"])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    import sys
    parts = sys.argv[1:] or ["so", "hn", "github"]
    if "so" in parts:
        stackoverflow()
    if "hn" in parts:
        hackernews()
    if "github" in parts:
        github()
    if "github-extra" in parts:
        # Streaming frameworks and connector projects where applications hit the problem directly.
        github(EXTRA_REPOS, "_extra")
