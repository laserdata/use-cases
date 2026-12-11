"""Counts public issues, questions and comments about the three problems this blog tests, in other
open-source streaming and stream-processing projects. Same method as research_notes/github_pain_mining.md
(and fraud-feature-streams/analysis/mine_issues.py): GitHub issue search (title+body+comments keyword
hits, issues only; GitHub search allows at most five terms joined by OR, so each theme has five), the Stack Exchange API, and Hacker News comments via the Algolia API. Counts are
keyword hits, so treat them as upper bounds and as relative signal.

Problems (an event-triggered action service: app events in, per-user state, push/offer/segment out):
  1 trigger_latency        events reach the service late: consumer lag, latency spikes, end-to-end delay
  2 duplicate_or_missing   actions fired twice or never: records re-read after a restart or rebalance,
                           duplicated or lost records
  3 state_after_restart    per-key state lost or slow to rebuild when the service restarts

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
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "confluentinc/confluent-kafka-javascript",
         "strimzi/strimzi-kafka-operator", "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server",
         "faust-streaming/faust", "quixio/quix-streams", "bytewax/bytewax"]
THEMES = {
    "trigger_latency": ['"consumer lag"', '"latency spike"', '"high latency"', '"end-to-end latency"',
                        '"tail latency"'],
    "duplicate_or_missing": ['"duplicate messages"', '"processed twice"', '"consumed twice"',
                             '"message loss"', '"lost messages"'],
    "state_after_restart": ['"state store"', '"restore state"', '"state restoration"', '"rebuild state"',
                            '"state recovery"'],
}
SO = {
    "trigger_latency": ["consumer lag", "latency spike", "high latency", "end-to-end latency", "p99 latency"],
    "duplicate_or_missing": ["duplicate messages", "processed twice", "consumed twice", "message loss",
                             "lost messages", "messages lost"],
    "state_after_restart": ["state store restore", "restore state", "rebuild state", "state recovery",
                            "state lost restart"],
}
SO_TAGS = ["apache-kafka", "kafka-consumer-api", "apache-kafka-streams", "apache-pulsar", "redpanda",
           "nats.io", "apache-flink", "confluent-kafka-python", "faust"]
HN = {
    "trigger_latency": ["kafka consumer lag", "kafka latency spike", "kafka p99 latency", "streaming tail latency",
                        "pulsar latency", "real-time triggers latency"],
    "duplicate_or_missing": ["kafka duplicate messages", "kafka message loss", "kafka processed twice",
                             "kafka exactly once", "duplicate push notifications"],
    "state_after_restart": ["kafka streams state store", "flink state restore", "streaming state rebuild",
                            "kafka streams restore", "stream processing state recovery"],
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


def github(res: dict) -> None:
    for theme, terms in THEMES.items():
        terms_q = " OR ".join(terms)
        res["queries"].setdefault(theme, {})["github"] = f"repo:<repo> is:issue {terms_q}"
        res["queries"][theme]["github_repos"] = REPOS
        per = {repo: gh_count(f"repo:{repo} is:issue {terms_q}") for repo in REPOS}
        res["github"][theme] = {"per_repo": per, "total": sum(v for v in per.values() if v > 0)}
        print(theme, res["github"][theme]["total"], per, flush=True)


def stackoverflow(res: dict) -> None:
    for theme, phrases in SO.items():
        res["queries"].setdefault(theme, {})["stackoverflow"] = {"phrases": phrases, "tags": SO_TAGS}
        ids, errors = set(), 0
        for tag in SO_TAGS:
            for ph in phrases:
                url = "https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(
                    {"site": "stackoverflow", "tagged": tag, "q": ph, "pagesize": 100, "filter": "!-*jbN-o8P3E5"})
                try:
                    d = get_json(url)
                except Exception as e:  # rate limits are recorded, not hidden
                    errors += 1
                    print("so error", tag, ph, e)
                    continue
                ids.update(it["question_id"] for it in d.get("items", []))
                if d.get("backoff"):
                    time.sleep(d["backoff"])
                time.sleep(0.4)
        res.setdefault("stackoverflow_errors", {})[theme] = errors
        if errors:  # throttled: a partial count would understate, so keep it out and rerun later
            res["stackoverflow"].pop(theme, None)
        else:
            res["stackoverflow"][theme] = len(ids)
        print("so", theme, len(ids), "errors", errors, flush=True)


def hackernews(res: dict) -> None:
    for theme, qs in HN.items():
        res["queries"].setdefault(theme, {})["hackernews"] = qs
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


def main() -> None:
    only = sys.argv[1] if len(sys.argv) > 1 else "all"  # all | github | stackoverflow | hackernews
    res = json.loads(OUT.read_text()) if OUT.exists() else {}
    for k in ("github", "stackoverflow", "hackernews", "queries"):
        res.setdefault(k, {})
    res["method"] = __doc__
    if only in ("all", "github"):
        github(res)
    if only in ("all", "stackoverflow"):
        stackoverflow(res)
    if only in ("all", "hackernews"):
        hackernews(res)
    res["totals"] = {
        "github_issues": sum(v["total"] for v in res["github"].values()),
        "stackoverflow_questions": sum(res["stackoverflow"].values()),
        "hackernews_comments": sum(res["hackernews"].values()),
    }
    res["pulled"] = time.strftime("%Y-%m-%d")
    OUT.write_text(json.dumps(res, indent=2))
    print(json.dumps(res["totals"]))


if __name__ == "__main__":
    main()
