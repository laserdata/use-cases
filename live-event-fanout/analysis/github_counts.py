"""GitHub issue counts for the live-event fan-out blog (method: github_pain_mining.md; modelled on
usage-metering-audit/analysis/github_counts_v2.py).

Title matches only (in:title), issues only, same 10 repos. Each query is run once across all 10 repos
(multiple repo: qualifiers) and the hits are split per repo from repository_url. Union by issue URL
within a theme and overall. Titles starting with "CI Failure" (maintainers' own test tickets) and
producer sequence-number errors ("out of order sequence") are dropped as noise.
Queries were tuned by reading ~12-20 sampled titles each; dropped as noisy: "consumer groups" (admin API
questions), "many clients" (Redpanda test names), "consumer lag" (lag-monitoring how-tos),
plain "out of order" (producer idempotence errors), plain "reconnect" (broker connection bugs).
Output: github_counts.json, github_issue_urls.json. Log: github_counts.log
"""
import json, random, subprocess, time
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server"]
THEMES = {
    "fanout": ['"many consumers" in:title', '"many consumer" in:title', 'fanout in:title', '"fan out" in:title',
               'fan-out in:title', 'broadcast in:title', '"multiple consumer groups" in:title',
               '"number of consumers" in:title', '"large number of" consumers in:title',
               '"consumer group" slow in:title', 'consumers cpu in:title', 'subscribers slow in:title',
               '"many subscriptions" in:title', '"many subscribers" in:title'],
    "tail_latency_spike": ['"latency spike" in:title', '"latency spikes" in:title', '"slow consumer" in:title',
                           '"slow consumers" in:title', 'p99 in:title', 'consumer latency in:title',
                           '"latency increase" in:title', '"high latency" in:title', 'lag increasing in:title',
                           '"lag spike" in:title'],
    "reconnect": ['"reconnect storm" in:title', '"thundering herd" in:title', 'reconnect consumer in:title',
                  'reconnect subscription in:title', '"after reconnect" in:title', '"after reconnecting" in:title',
                  'reconnect messages in:title', 'reconnect lost in:title', '"frequent rebalance" in:title',
                  '"out of order" consumer in:title', '"out of order" messages in:title',
                  '"message order" in:title', '"message ordering" in:title'],
}
NOISE = ("ci failure",)
NOISE_SUB = ("out of order sequence", "out_of_order_sequence")
HERE = Path(__file__).parent
RQ = " ".join("repo:" + r for r in REPOS)


def search(q):
    items, page = [], 1
    while True:
        for attempt in range(40):
            r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={RQ} is:issue {q}",
                                "-f", "per_page=100", "-f", f"page={page}"], capture_output=True, text=True)
            if r.returncode == 0:
                break
            print("  retry:", r.stderr.strip()[:120], flush=True)
            time.sleep(15)
        else:
            raise SystemExit(f"failed {q}")
        d = json.loads(r.stdout)
        items += d["items"]
        time.sleep(2.5)
        if len(items) >= d["total_count"] or len(d["items"]) < 100 or page >= 10:
            return d["total_count"], items
        page += 1


def keep(title):
    t = title.lower()
    return not t.startswith(NOISE) and not any(s in t for s in NOISE_SUB)


random.seed(1)
result = {"run": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "method": __doc__, "repos": REPOS, "themes": {}}
ALL = {}
for theme, queries in THEMES.items():
    found, per_query = {}, {}
    for q in queries:
        raw, items = search(q)
        kept = 0
        for it in items:
            if not keep(it["title"]):
                continue
            kept += 1
            found[it["html_url"]] = {"repo": it["repository_url"].split("repos/")[1], "title": it["title"],
                                     "comments": it["comments"],
                                     "reactions": it.get("reactions", {}).get("total_count", 0),
                                     "created": it["created_at"][:10]}  # no issue bodies kept
        per_query[q] = {"raw_hits": raw, "kept": kept}
        print(theme, "|", q, "| raw", raw, "kept", kept, flush=True)
    per_repo = {r: sum(1 for v in found.values() if v["repo"] == r) for r in REPOS}
    best = sorted(found.items(), key=lambda kv: -(kv[1]["comments"] + kv[1]["reactions"]))[:10]
    sample = random.sample(sorted(found.values(), key=lambda v: v["title"]), min(20, len(found)))
    print(f"== {theme}: unique {len(found)}; per repo {per_repo}\n   sampled titles (on-topic check):")
    for v in sample:
        print("   -", v["repo"].split("/")[1], "|", v["title"][:120])
    ALL.update(found)
    result["themes"][theme] = {"queries": per_query, "per_repo": per_repo, "unique_issues": len(found),
                               "top_by_engagement": [{"url": u, "title": v["title"], "created": v["created"],
                                                      "comments": v["comments"], "reactions": v["reactions"]}
                                                     for u, v in best]}
result["total_unique_issues"] = len(ALL)
result["per_repo_overall"] = {r: sum(1 for v in ALL.values() if v["repo"] == r) for r in REPOS}
(HERE / "github_issue_urls.json").write_text(json.dumps(ALL, indent=1))
(HERE / "github_counts.json").write_text(json.dumps(result, indent=2))
print({t: v["unique_issues"] for t, v in result["themes"].items()}, "total", len(ALL))
