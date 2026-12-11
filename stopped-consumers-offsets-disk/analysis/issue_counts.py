"""Issue analysis: how often other open-source streaming projects' users report that a slow or
stopped consumer loses its place (offsets expire or reset, unread data deleted by retention) or
that the log fills the disk.

Method follows research_notes/.../github_pain_mining.md: GitHub search API full-text keyword hits
(issues only, title+body+comments) per repo, Stack Overflow search/advanced totals per tag, and
Hacker News comment hits from the Algolia HN API. Counts are keyword hits (upper bounds, relative
signal), not de-duplicated incidents. The project names stay in this file only, never in the blog.
The post does not quote these hits: classify_issues.py dedupes the GitHub hits and hand-classifies a random
sample; the post uses issue_counts_classified.json.

Usage: python3 issue_counts.py  -> writes issue_counts.json next to this file
"""
import json, subprocess, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server"]

# One query per problem theme. Quoted phrases, OR-ed, so each issue counts once per theme.
GH = {
    "position_lost": '"offset out of range" OR "OffsetOutOfRange" OR "offsets.retention" OR "offset expired" OR "offsets expired"',
    "unread_deleted": '"retention" "consumer lag"',
    "disk_full": '"disk full" OR "no space left on device" OR "out of disk" OR "disk space"',
}
SO_TAGS = ["apache-kafka", "apache-pulsar", "nats.io", "redpanda"]  # spring-kafka / kafka-consumer-api questions also carry apache-kafka
SO = {
    "position_lost": ["offset out of range", "offsets retention", "consumer offset reset", "offset expired", "lost offset"],
    "unread_deleted": ["retention consumer lag", "retention deleted messages", "messages deleted before consumed"],
    "disk_full": ["disk full", "disk space", "no space left on device"],
}
HN = {  # all words must appear in the comment (Algolia default); no quotes, typo tolerance off
    "position_lost": ["kafka consumer offsets expired", "kafka offset out of range", "kafka offsets retention minutes",
                      "kafka consumer lost offset", "kafka consumer group offset reset"],
    "unread_deleted": ["kafka retention consumer lag", "kafka retention deleted before consumed",
                       "kafka consumer behind retention", "pulsar retention backlog"],
    "disk_full": ["kafka disk full", "kafka broker disk space", "kafka ran out of disk", "pulsar disk full",
                  "redpanda disk full", "nats jetstream disk full"],
}


CACHE = Path(__file__).with_name("query_cache.json")
_cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}


def cached(key, fn):
    """Each query runs once; reruns reuse the saved count (APIs are rate-limited and shared)."""
    if key not in _cache:
        _cache[key] = fn()
        CACHE.write_text(json.dumps(_cache, indent=1))
    return _cache[key]


def gh_count(repo, q):
    full = f"repo:{repo} is:issue {q}"
    return cached("gh " + full, lambda: _gh(full)), full


def _gh(full):
    for attempt in range(20):
        out = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={full}", "-f", "per_page=1",
                              "--jq", ".total_count"], capture_output=True, text=True)
        time.sleep(2.5)  # search API: 30 requests/minute, shared with other scripts on the account
        text = out.stdout.strip()
        if text.isdigit():
            return int(text)
        if "rate limit" not in (text + out.stderr).lower():
            raise RuntimeError(text or out.stderr)
        time.sleep(20)
    raise RuntimeError("rate limited")


def get_json(url):
    for attempt in range(8):
        try:
            return _get_json(url)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 429, 502, 503):
                raise
            time.sleep(60 * (attempt + 1))  # Stack Exchange throttles per IP
    raise RuntimeError("throttled: " + url)


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    try:
        import gzip
        data = gzip.decompress(data)
    except OSError:
        pass
    return json.loads(data)


def so_count(q, tag):
    url = ("https://api.stackexchange.com/2.3/search/advanced?site=stackoverflow&filter=total&"
           + urllib.parse.urlencode({"q": q, "tagged": tag}))
    def run():
        time.sleep(3)
        return get_json(url).get("total", 0)
    return cached("so " + url, run), url


def hn_ids(q):
    ids, page = set(), 0
    while True:
        url = ("https://hn.algolia.com/api/v1/search?tags=comment&hitsPerPage=1000&typoTolerance=false&"
               + urllib.parse.urlencode({"query": q, "page": page}))
        def run():
            j = get_json(url)
            return {"hits": [{"objectID": h["objectID"]} for h in j["hits"]], "nbPages": j.get("nbPages", 0),
                    "nbHits": j.get("nbHits", 0)}
        d = cached("hn " + url, run)
        ids |= {h["objectID"] for h in d["hits"]}
        page += 1
        if page >= d.get("nbPages", 0):
            return ids, d.get("nbHits", 0), url


def main():
    res = {"pulled": time.strftime("%Y-%m-%d"), "github": {}, "stackoverflow": {}, "hackernews": {}, "queries": []}
    for theme, q in GH.items():
        res["github"][theme] = {}
        for repo in REPOS:
            n, full = gh_count(repo, q)
            res["github"][theme][repo] = n
            res["queries"].append({"source": "github", "theme": theme, "query": full, "count": n})
    all_hn = set()
    for theme, qs in HN.items():
        theme_ids = set()
        for q in qs:
            ids, nb, url = hn_ids(q)
            theme_ids |= ids
            res["queries"].append({"source": "hackernews", "theme": theme, "query": q, "count": len(ids), "url": url})
        res["hackernews"][theme] = len(theme_ids)
        all_hn |= theme_ids
    for theme, qs in SO.items():
        res["stackoverflow"][theme] = 0
        for q in qs:
            for tag in SO_TAGS:
                n, url = so_count(q, tag)
                res["stackoverflow"][theme] += n
                res["queries"].append({"source": "stackoverflow", "theme": theme, "query": q, "tag": tag, "count": n, "url": url})
    res["totals"] = {
        "github_issues": sum(sum(v.values()) for v in res["github"].values()),
        "stackoverflow_questions": sum(res["stackoverflow"].values()),
        "hackernews_comments_unique": len(all_hn),
    }
    Path(__file__).with_name("issue_counts.json").write_text(json.dumps(res, indent=2))
    print(json.dumps({k: res[k] for k in ("github", "stackoverflow", "hackernews", "totals")}, indent=2))


if __name__ == "__main__":
    main()
