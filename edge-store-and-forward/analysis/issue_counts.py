"""Issue analysis for the edge store-and-forward use case: how often users of other open-source
streaming projects report that data produced while the network or cluster is unreachable is lost
or blocks the application, that catch-up after a reconnect duplicates, drops or reorders records,
or that the streaming runtime is too heavy for small edge / ARM hardware.

Method follows research_notes/.../github_pain_mining.md: GitHub search API full-text keyword hits
(issues only, title+body+comments) per repo, Stack Overflow search/advanced per tag, and Hacker
News comments from the Algolia HN API. Counts are keyword hits (upper bounds, relative signal),
not hand-classified incidents (the relevance check is classify_sample.py; the post quotes its estimate). GitHub allows at most five OR operators per query, so each theme
is split into sub-queries of up to six phrases and the issue URLs are de-duplicated per theme
and across themes. Stack Overflow question ids and HN comment ids are de-duplicated the same way.
Project names stay in this folder only, never in the blog.

Usage: python3 issue_counts.py  -> writes issue_counts.json next to this file
"""
import json, math, os, subprocess, time, urllib.error, urllib.parse, urllib.request, gzip
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server"]

GH = {
    # Records written while the link / cluster is down: lost, or the producer blocks / its buffer fills.
    "offline_loss_or_block": [
        '"all brokers down" OR "all brokers are down" OR "broker unavailable" OR "brokers unavailable" OR "cluster unreachable" OR "server unreachable"',
        '"network outage" OR "network down" OR "lost connection" OR "connection lost" OR "network partition" OR "broker is down"',
        '"queue full" OR "buffer full" OR "Local: Queue full" OR "QUEUE_FULL" OR "buffer exhausted" OR "BufferExhaustedException"',
    ],
    # Catch-up after the link returns: duplicates, gaps, reordering, slow drain.
    "catch_up_after_reconnect": [
        '"after reconnect" OR "after reconnecting" OR "after reconnection" OR "after network outage" OR "after network recovery" OR "network is restored"',
        '"duplicate messages" OR "duplicated messages" OR "messages duplicated" OR "missing messages" OR "messages out of order" OR "out of order messages"',
    ],
    # Edge / intermittent links and small or ARM hardware.
    "edge_intermittent_small_hw": [
        '"store and forward" OR "store-and-forward" OR "offline mode" OR "intermittent connectivity" OR "intermittent network" OR "unreliable network"',
        '"edge device" OR "edge devices" OR "raspberry pi" OR "poor connectivity" OR "flaky network" OR "unstable network"',
    ],
}
SO_TAGS = ["apache-kafka", "kafka-producer-api", "apache-pulsar", "nats.io"]
SO = {
    "offline_loss_or_block": ["broker down messages lost", "broker unavailable producer", "queue full",
                              "buffer exhausted", "network outage", "producer buffer broker down"],
    "catch_up_after_reconnect": ["after reconnect duplicate", "duplicate messages reconnect", "missing messages reconnect",
                                 "out of order after reconnect"],
    "edge_intermittent_small_hw": ["store and forward", "offline", "intermittent connectivity", "edge device",
                                   "raspberry pi", "leaf node"],
}
HN = {  # a word outside quotes must also appear in the comment
    "offline_loss_or_block": ['kafka "broker down"', 'kafka "queue full"', 'kafka "buffer full"', 'kafka "network outage"',
                              'kafka "messages lost"', 'kafka "lost messages"', 'kafka "data loss" outage'],
    "catch_up_after_reconnect": ['kafka "duplicate messages"', 'kafka "out of order"', 'kafka reconnect duplicates',
                                 'nats reconnect duplicates'],
    "edge_intermittent_small_hw": ['"store and forward" kafka', '"store and forward" mqtt', '"intermittent connectivity" edge',
                                   'kafka "raspberry pi"', '"edge gateway" buffer', '"leaf node" nats'],
}


CACHE = Path(__file__).with_name("cache.json")
_cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}


def cached(key, fn):
    """Each query's result is kept in cache.json, so a rerun after a rate limit resumes."""
    if key not in _cache:
        _cache[key] = fn()
        CACHE.write_text(json.dumps(_cache))
    return _cache[key]


def gh_ids(repo, q):
    ids, total, full = cached(f"gh|{repo}|{q}", lambda: _gh_ids(repo, q))
    return set(ids), total, full


def _gh_ids(repo, q):
    full = f"repo:{repo} is:issue {q}"
    ids, total, page = set(), 0, 1
    while True:
        for attempt in range(8):
            out = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={full}", "-f", "per_page=100",
                                  "-f", f"page={page}"], capture_output=True, text=True)
            time.sleep(2.5)  # search API: 30 requests/minute
            try:
                d = json.loads(out.stdout)
            except json.JSONDecodeError:
                d = {}
            if "total_count" in d:
                break
            time.sleep(30 * (attempt + 1))  # rate limited: back off and retry
        else:
            raise RuntimeError(f"GitHub search failed: {full}")
        total = d["total_count"]
        urls = [i["html_url"] for i in d.get("items", [])]
        ids |= set(urls)
        if page >= min(10, math.ceil(total / 100)) or not urls:
            return sorted(ids), total, full
        page += 1


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    try:
        data = gzip.decompress(data)
    except OSError:
        pass
    return json.loads(data)


SO_FILTER = None


def so_filter():
    global SO_FILTER
    if SO_FILTER is None:
        SO_FILTER = cached("so-filter", lambda: get_json(
            "https://api.stackexchange.com/2.3/filters/create?base=none&unsafe=false&include="
            + urllib.parse.quote(".total;.items;.has_more;.backoff;question.question_id"))["items"][0]["filter"])
    return SO_FILTER


def so_ids(q, tag):
    """Question ids for one query and tag (first 100), plus the total the API reports."""
    def fetch():
        url = ("https://api.stackexchange.com/2.3/search/advanced?site=stackoverflow&pagesize=100&"
               + urllib.parse.urlencode({"q": q, "tagged": tag, "filter": so_filter()}))
        for attempt in range(5):
            try:
                d = get_json(url)
                break
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    raise
                time.sleep(60 * (attempt + 1))
        time.sleep(max(1.0, d.get("backoff", 0)))
        return [i["question_id"] for i in d.get("items", [])], d.get("total", 0), url
    ids, total, url = cached(f"so|{q}|{tag}", fetch)
    return set(ids), total, url


def hn_ids(q):
    ids, page = set(), 0
    while True:
        url = ("https://hn.algolia.com/api/v1/search?tags=comment&hitsPerPage=1000&typoTolerance=false&"
               + urllib.parse.urlencode({"query": q if '"' in q else f'"{q}"', "page": page}))
        d = get_json(url)
        ids |= {h["objectID"] for h in d["hits"]}
        page += 1
        if page >= d.get("nbPages", 0):
            return ids, url


def main():
    res = {"pulled": time.strftime("%Y-%m-%d"), "github": {}, "stackoverflow": {}, "hackernews": {}, "queries": []}
    all_gh, all_so, all_hn = set(), set(), set()
    for theme, qs in GH.items():
        theme_ids, per_repo = set(), {}
        for repo in REPOS:
            repo_ids = set()
            for q in qs:
                ids, total, full = gh_ids(repo, q)
                repo_ids |= ids
                res["queries"].append({"source": "github", "theme": theme, "query": full, "total_count": total,
                                       "fetched": len(ids)})
            per_repo[repo] = len(repo_ids)
            theme_ids |= repo_ids
        res["github"][theme] = {"unique": len(theme_ids), "per_repo": per_repo}
        all_gh |= theme_ids
    so_extra = 0
    so_file = Path(__file__).with_name("so_counts.json")  # filled separately when this IP is throttled
    if os.environ.get("SKIP_SO") and so_file.exists():
        so = json.loads(so_file.read_text())
        res["stackoverflow"] = so["per_theme"]
        res["queries"] += so["queries"]
        so_extra = so["total"]
    for theme, qs in ({} if os.environ.get("SKIP_SO") else SO).items():
        theme_ids, extra = set(), 0
        for q in qs:
            for tag in SO_TAGS:
                ids, total, url = so_ids(q, tag)
                theme_ids |= ids
                extra += max(0, total - len(ids))  # questions past the first 100 of a query, not de-duplicated
                res["queries"].append({"source": "stackoverflow", "theme": theme, "query": q, "tag": tag,
                                       "total": total, "url": url})
        res["stackoverflow"][theme] = len(theme_ids) + extra
        all_so |= theme_ids
        so_extra += extra
    for theme, qs in HN.items():
        theme_ids = set()
        for q in qs:
            ids, url = cached(f"hn|{q}", lambda: (lambda r: (sorted(r[0]), r[1]))(hn_ids(q)))
            ids = set(ids)
            theme_ids |= ids
            res["queries"].append({"source": "hackernews", "theme": theme, "query": q, "count": len(ids), "url": url})
        res["hackernews"][theme] = len(theme_ids)
        all_hn |= theme_ids
    res["totals"] = {"github_issues_unique": len(all_gh), "stackoverflow_questions_unique": len(all_so) + so_extra,
                     "hackernews_comments_unique": len(all_hn)}
    Path(__file__).with_name("issue_counts.json").write_text(json.dumps(res, indent=2))
    print(json.dumps({k: res[k] for k in ("github", "stackoverflow", "hackernews", "totals")}, indent=2))


if __name__ == "__main__":
    main()
