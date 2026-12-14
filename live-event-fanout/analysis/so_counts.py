"""Stack Overflow questions for the live-event fan-out blog (modelled on usage-metering-audit/analysis/
so_hn_counts.py and fraud-feature-streams/analysis/mine_issues.py). api.stackexchange.com /search/advanced,
one call per (phrase, tag), union by question_id. If the API throttles this IP the error is logged and the
run stops. Output: so_counts.json. Log: so_counts.log"""
import gzip, json, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

TAGS = ["apache-kafka", "kafka-consumer-api", "spring-kafka", "apache-pulsar", "nats.io", "redpanda", "nats-jetstream"]
THEMES = {
    "fanout": ["many consumer groups", "multiple consumer groups", "fan out", "fanout", "broadcast",
               "many consumers", "many subscribers"],
    "tail_latency_spike": ["latency spike", "lag spike", "slow consumer", "p99 latency", "high latency consumer"],
    "reconnect": ["reconnect lost messages", "reconnect duplicate", "after reconnect", "rebalance storm",
                  "out of order", "message order reconnect"],
}


class Throttled(Exception):
    pass


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "research-script", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            return json.loads(data)
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            body = gzip.decompress(body)
        except Exception:
            pass
        raise Throttled(f"HTTP {e.code}: {body[:300]!r}")


def so(q, tag):
    out, page = {}, 1
    while True:
        p = urllib.parse.urlencode({"q": q, "tagged": tag, "site": "stackoverflow", "pagesize": 100,
                                    "page": page, "order": "desc", "sort": "votes"})
        d = get(f"https://api.stackexchange.com/2.3/search/advanced?{p}")
        for i in d.get("items", []):
            out[i["question_id"]] = {"title": i["title"], "score": i["score"], "views": i["view_count"], "link": i["link"]}
        time.sleep(max(d.get("backoff", 0), 0.5))
        if d.get("quota_remaining", 1) <= 0:
            raise Throttled("quota exhausted")
        if not d.get("has_more") or page >= 5:
            return out
        page += 1


res = {"run": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tags": TAGS, "themes": {}, "error": None}
ALL = {}
try:
    for theme, qs in THEMES.items():
        found, per = {}, {}
        for q in qs:
            n = 0
            for tag in TAGS:
                hits = so(q, tag)
                n += len(hits)
                found.update(hits)
            per[q] = n
            print("so", theme, q, n, flush=True)
        ALL.update(found)
        top = sorted(found.items(), key=lambda kv: -kv[1]["score"])[:10]
        res["themes"][theme] = {"per_query": per, "unique_questions": len(found),
                                "top_by_votes": [{"id": k, **v} for k, v in top]}
        print("so", theme, "unique", len(found), flush=True)
except Throttled as e:
    res["error"] = str(e)
    print("SO skipped:", e, flush=True)
res["total_unique_questions"] = len(ALL) if not res["error"] else None
Path(__file__).with_name("so_counts.json").write_text(json.dumps(res, indent=2))
print("total", res["total_unique_questions"])
