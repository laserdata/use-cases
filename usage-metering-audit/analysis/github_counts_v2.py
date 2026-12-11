"""GitHub issue counts for the usage-metering blog (method: github_pain_mining.md).

Full-text keyword hits, issues only, per repo, via the GitHub search API (gh api).
Each theme's queries are run separately; an issue matching two queries of one theme is
counted once by collecting issue URLs. Output: github_counts.json.
"""
import json, subprocess, time, sys
from pathlib import Path

REPOS = ["confluentinc/librdkafka", "confluentinc/confluent-kafka-go", "confluentinc/confluent-kafka-python",
         "IBM/sarama", "segmentio/kafka-go", "tulios/kafkajs", "strimzi/strimzi-kafka-operator",
         "redpanda-data/redpanda", "apache/pulsar", "nats-io/nats-server"]
# v2 (tightened): title matches only, and only the two on-topic themes. v1 (github_counts.json)
# used full-text matches and drew in unrelated issues (build, auth, platform questions); it was removed
# on 2026-12-03, superseded by this file plus filter_v2.py and classify_v3.py.
THEMES = {
    "duplicates": ['duplicate in:title', 'duplicated in:title', 'twice in:title', 'redelivered in:title',
                   'redelivery in:title', 'idempotent in:title', 'idempotence in:title'],
    "replay": ['replay in:title', 'seek in:title', 'timestamp offset in:title', 'offsetsForTimes in:title',
               'reprocess in:title', 'rewind in:title'],
}
OUT = Path(__file__).with_name("github_counts_v2.json")


def search(q):
    items, page = [], 1
    while True:
        r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100",
                            "-f", f"page={page}"], capture_output=True, text=True)
        if r.returncode:
            if "rate limit" in r.stderr.lower() or "403" in r.stderr:
                time.sleep(30); continue
            raise SystemExit(r.stderr)
        d = json.loads(r.stdout)
        items += d["items"]
        time.sleep(2.2)
        if len(items) >= d["total_count"] or len(d["items"]) < 100 or page >= 10:
            return d["total_count"], items
        page += 1


result = {"run": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repos": REPOS, "themes": {}}
ALL = {}
for theme, queries in THEMES.items():
    per_repo, top = {}, {}
    for repo in REPOS:
        urls = {}
        for q in queries:
            full = f"repo:{repo} is:issue {q}"
            _, items = search(full)
            for it in items:
                urls[it["html_url"]] = {"title": it["title"], "comments": it["comments"],
                                        "reactions": it.get("reactions", {}).get("total_count", 0),
                                        "created": it["created_at"][:10]}
        per_repo[repo] = len(urls)
        top.update(urls)
        print(theme, repo, len(urls), flush=True)
    best = sorted(top.items(), key=lambda kv: -(kv[1]["comments"] + kv[1]["reactions"]))[:15]
    ALL.update(top)
    result["themes"][theme] = {"queries": queries, "per_repo": per_repo, "unique_issues": len(top),
                               "top_by_engagement": [{"url": u, **v} for u, v in best]}
result["total_unique_issues"] = len(ALL)
Path(__file__).with_name("github_issue_urls_v2.json").write_text(json.dumps(ALL, indent=1))
OUT.write_text(json.dumps(result, indent=2))
print({t: v["unique_issues"] for t, v in result["themes"].items()})
