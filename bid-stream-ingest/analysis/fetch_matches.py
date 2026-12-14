"""Step 1 of the issue analysis: fetch every item the keyword searches match, deduplicated.

Searches the same sources and terms as before (GitHub issues in 12 open-source streaming repos, Stack
Overflow questions on 7 streaming tags, Hacker News comments via Algolia) for the three problems the
blog tests, then removes items that more than one search matched. Request-reply is not searched: its
hits were mostly protocol internals.

Writes analysis/matched_items.json: one row per unique item with its source, id, URL, which theme
searches matched it and (GitHub, Stack Overflow) its public title. No author names, emails or comment
text are stored. With --text <file>, HN comment text is written to that file (outside the repo) for
classification only.

Run: python3 analysis/fetch_matches.py [--text /tmp/hn_text.json] [--cache /tmp/cache.json]   (needs `gh` signed in)
"""
from __future__ import annotations

import gzip
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server", "confluentinc/confluent-kafka-javascript",
         "apache/flink"]
GH = {
    "tail_latency": ['"latency spike"', '"high latency"', '"p99"', '"tail latency"', '"end-to-end latency"', '"latency increase"'],
    "peak_backpressure": ['"queue full"', '"buffer full"', '"backpressure"', '"BufferExhausted"', '"throughput drop"', '"producer blocked"'],
    "lost_or_duplicate": ['"duplicate messages"', '"duplicated messages"', '"message loss"', '"lost messages"', '"messages lost"'],
}
SO = {
    "tail_latency": ["latency spike", "high latency", "p99 latency", "end-to-end latency", "latency increase"],
    "peak_backpressure": ["queue full", "buffer full", "backpressure", "BufferExhaustedException", "producer blocked"],
    "lost_or_duplicate": ["duplicate messages", "message loss", "lost messages", "messages lost", "duplicated messages"],
}
SO_TAGS = ["apache-kafka", "kafka-consumer-api", "apache-pulsar", "redpanda", "nats.io", "apache-flink", "confluent-kafka-python"]
HN = {
    "peak_backpressure": ["kafka backpressure", "kafka producer queue full", "kafka traffic spike", "pulsar backpressure"],
    "tail_latency": ["kafka latency spike", "kafka p99 latency", "kafka tail latency", "pulsar latency", "redpanda latency", "streaming tail latency"],
    "lost_or_duplicate": ["kafka duplicate messages", "kafka message loss", "kafka lost messages", "kafka exactly once"],
}
OUT = Path(__file__).with_name("matched_items.json")


CACHE: dict = {}
CACHE_FILE: list = [None]


def get_json(url: str) -> dict:
    if url in CACHE:
        return CACHE[url]
    for attempt in range(8):
        req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script", "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503) or (e.code == 400 and "throttle" in e.read().decode(errors="ignore")):
                time.sleep(60 * (attempt + 1))
                continue
            raise
    d = json.loads(data)
    if "backoff" in d:
        time.sleep(d["backoff"] + 1)
    CACHE[url] = d
    if CACHE_FILE[0]:
        CACHE_FILE[0].write_text(json.dumps(CACHE))
    return d


def gh_search(q: str) -> list[dict]:
    key = "gh:" + q
    if key in CACHE:
        return CACHE[key]
    items = _gh_search(q)
    CACHE[key] = [{"html_url": i["html_url"], "title": i["title"]} for i in items]
    if CACHE_FILE[0]:
        CACHE_FILE[0].write_text(json.dumps(CACHE))
    return CACHE[key]


def _gh_search(q: str) -> list[dict]:
    items, page = [], 1
    while True:
        for attempt in range(12):
            r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100",
                                "-f", f"page={page}"], capture_output=True, text=True)
            time.sleep(2.3)
            if r.returncode == 0:
                break
            if "rate limit" in r.stderr.lower():
                time.sleep(30)
                continue
            raise RuntimeError(r.stderr[:300])
        d = json.loads(r.stdout)
        items += d["items"]
        if len(items) >= d["total_count"] or not d["items"] or page >= 10:
            return items
        page += 1


def main() -> None:
    text_out = Path(sys.argv[sys.argv.index("--text") + 1]) if "--text" in sys.argv else None
    if "--cache" in sys.argv:  # resume an interrupted pull (the cache holds raw API replies: keep it outside the repo)
        CACHE_FILE[0] = Path(sys.argv[sys.argv.index("--cache") + 1])
        if CACHE_FILE[0].exists():
            CACHE.update(json.loads(CACHE_FILE[0].read_text()))
    only = sys.argv[sys.argv.index("--sources") + 1].split(",") if "--sources" in sys.argv else ["github", "stackoverflow", "hackernews"]
    rows: dict[str, dict] = {}
    raw_hits = {k: {} for k in only}

    def add(key, row, theme):
        r = rows.setdefault(key, row | {"themes": []})
        if theme not in r["themes"]:
            r["themes"].append(theme)

    for theme, terms in (GH if "github" in only else {}).items():
        n = 0
        for repo in REPOS:
            for it in gh_search(f"repo:{repo} is:issue {' OR '.join(terms)}"):
                n += 1
                add(it["html_url"], {"source": "github", "id": it["html_url"], "url": it["html_url"],
                                     "repo": repo, "title": it["title"]}, theme)
        raw_hits["github"][theme] = n
        print("github", theme, n, flush=True)

    for theme, phrases in (SO if "stackoverflow" in only else {}).items():
        n = 0
        for tag in SO_TAGS:
            for ph in phrases:
                url = "https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(
                    {"site": "stackoverflow", "tagged": tag, "q": ph, "pagesize": 100})
                for it in get_json(url).get("items", []):
                    n += 1
                    add(f"so:{it['question_id']}", {"source": "stackoverflow", "id": it["question_id"],
                                                     "url": f"https://stackoverflow.com/q/{it['question_id']}",
                                                     "title": it["title"]}, theme)
                time.sleep(0.4)
        raw_hits["stackoverflow"][theme] = n
        print("so", theme, n, flush=True)

    texts = {}
    for theme, qs in (HN if "hackernews" in only else {}).items():
        n = 0
        for q in qs:
            for page in range(10):
                d = get_json("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                    {"query": q, "tags": "comment", "hitsPerPage": 100, "page": page}))
                for h in d.get("hits", []):
                    n += 1
                    oid = h["objectID"]
                    add(f"hn:{oid}", {"source": "hackernews", "id": oid,
                                      "url": f"https://news.ycombinator.com/item?id={oid}"}, theme)
                    texts[oid] = {"story": h.get("story_title"), "text": (h.get("comment_text") or "")[:1500]}
                if page + 1 >= d.get("nbPages", 0):
                    break
                time.sleep(0.2)
        raw_hits["hackernews"][theme] = n
        print("hn", theme, n, flush=True)

    items = sorted(rows.values(), key=lambda r: (r["source"], str(r["id"])))
    uniq = {s: sum(1 for r in items if r["source"] == s) for s in raw_hits}
    OUT.write_text(json.dumps({"method": __doc__, "pulled": time.strftime("%Y-%m-%d"),
                               "hits_before_dedup": raw_hits, "unique_items": uniq,
                               "queries": {"github": {"repos": REPOS, "terms": GH},
                                           "stackoverflow": {"tags": SO_TAGS, "phrases": SO},
                                           "hackernews": HN},
                               "items": items}, indent=1))
    if text_out:
        text_out.write_text(json.dumps(texts))
    print(json.dumps({"hits_before_dedup": raw_hits, "unique_items": uniq}))


if __name__ == "__main__":
    main()
