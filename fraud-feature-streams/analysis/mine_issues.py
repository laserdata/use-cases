"""Counts public issues, questions and comments about the three problems this blog tests,
in other open-source streaming projects. Same method as research_notes/github_pain_mining.md:
GitHub issue search (title+body+comments keyword hits, issues only), the Stack Exchange API, and
Hacker News comments via the Algolia API. Counts are keyword hits, so treat them as upper bounds.

Writes analysis/issue_counts.json. Run: python3 analysis/mine_issues.py  (needs `gh` signed in)
"""
import json, subprocess, time, urllib.parse, urllib.request, gzip
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server", "confluentinc/confluent-kafka-javascript",
         "apache/flink"]
# Three problems: (1) end-to-end / tail latency that breaks a per-event deadline, (2) records lost or
# processed twice so an event gets no decision or two, (3) replaying stored history from a point in time.
THEMES = {
    "tail_latency": ['"latency spike"', '"high latency"', '"p99"', '"tail latency"', '"end-to-end latency"', '"latency increase"'],
    "lost_or_duplicate": ['"duplicate messages"', '"duplicated messages"', '"message loss"', '"lost messages"', '"messages lost"'],
    "replay_history": ['"offsetsForTimes"', '"seek to timestamp"', '"offsets for times"', '"replay messages"', '"reprocess"', '"rewind"'],
}
OUT = Path(__file__).with_name("issue_counts.json")


def gh_count(q: str) -> int:
    for attempt in range(12):
        r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=1", "-q", ".total_count"],
                           capture_output=True, text=True)
        time.sleep(2.3)  # search API: 30 requests a minute (shared with other jobs on this account)
        if r.returncode == 0:
            return int(r.stdout.strip())
        if "rate limit" in r.stderr.lower():
            time.sleep(30)
            continue
        print("gh error", q, r.stderr[:200]); return -1
    return -1


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data)


def main():
    import sys
    github_only = "--github-only" in sys.argv and OUT.exists()
    res = json.loads(OUT.read_text()) if github_only else {"method": __doc__, "github": {}, "stackoverflow": {}, "hackernews": {}, "queries": {}}
    res["method"] = __doc__
    for theme, terms in THEMES.items():
        terms_q = " OR ".join(terms)
        res["queries"].setdefault(theme, {})["github"] = f"repo:<repo> is:issue {terms_q}"
        res["queries"][theme]["github_repos"] = REPOS
        per = {}
        for repo in REPOS:
            per[repo] = gh_count(f"repo:{repo} is:issue {terms_q}")
        res["github"][theme] = {"per_repo": per, "total": sum(v for v in per.values() if v > 0)}
        print(theme, res["github"][theme]["total"], per, flush=True)
    if github_only:
        return finish(res)
    # Stack Overflow: questions on the streaming tags with the theme words in title or body.
    SO = {
        "tail_latency": ["latency spike", "high latency", "p99 latency", "end-to-end latency", "latency increase"],
        "lost_or_duplicate": ["duplicate messages", "message loss", "lost messages", "messages lost", "duplicated messages"],
        "replay_history": ["offsetsForTimes", "seek timestamp", "replay messages", "reprocess messages", "rewind offset"],
    }
    tags = ["apache-kafka", "kafka-consumer-api", "apache-pulsar", "redpanda", "nats.io", "apache-flink", "confluent-kafka-python"]
    for theme, phrases in SO.items():
        res["queries"][theme]["stackoverflow"] = {"phrases": phrases, "tags": tags}
        total, seen_ids = 0, set()
        for tag in tags:
            for ph in phrases:
                url = ("https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(
                    {"site": "stackoverflow", "tagged": tag, "q": ph, "pagesize": 100, "filter": "!-*jbN-o8P3E5"}))
                try:
                    d = get_json(url)
                except Exception as e:
                    print("so error", tag, ph, e); continue
                for it in d.get("items", []):
                    seen_ids.add(it["question_id"])
                time.sleep(0.4)
        res["stackoverflow"][theme] = len(seen_ids)
        print("so", theme, len(seen_ids), flush=True)
    HN = {
        "tail_latency": ["kafka latency spike", "kafka p99 latency", "kafka tail latency", "pulsar latency", "redpanda latency", "streaming tail latency"],
        "lost_or_duplicate": ["kafka duplicate messages", "kafka message loss", "kafka lost messages", "kafka exactly once"],
        "replay_history": ["kafka replay", "kafka reprocess", "kafka retention replay", "replay events kafka"],
    }
    for theme, qs in HN.items():
        res["queries"][theme]["hackernews"] = qs
        ids = set()
        for q in qs:
            for page in range(0, 10):
                url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                    {"query": q, "tags": "comment", "hitsPerPage": 100, "page": page})
                try:
                    d = get_json(url)
                except Exception as e:
                    print("hn error", q, e); break
                for h in d.get("hits", []):
                    ids.add(h["objectID"])
                if page + 1 >= d.get("nbPages", 0):
                    break
                time.sleep(0.2)
        res["hackernews"][theme] = len(ids)
        print("hn", theme, len(ids), flush=True)
    finish(res)


def finish(res):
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
