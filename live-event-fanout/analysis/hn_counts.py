"""Hacker News comments for the live-event fan-out blog (modelled on usage-metering-audit/analysis/hn_v2.py).
Phrase queries naming a streaming system together with the theme, Algolia comment search, union by
comment id. Output: hn_counts.json. Log: hn_counts.log"""
import json, time, urllib.parse, urllib.request
from pathlib import Path
SYSTEMS = ["kafka", "pulsar", "nats", "redpanda", "kinesis"]
THEMES = {
    "fanout": ['"fan out"', '"fan-out"', '"fanout"', '"many consumer groups"', '"many consumers"',
               '"many subscribers"', '"consumer groups" slow', '"broadcast to"'],
    "tail_latency_spike": ['"latency spike"', '"latency spikes"', '"lag spike"', '"slow consumer"',
                           '"slow consumers"', '"tail latency"', '"p99 latency"', '"consumer lag" spike'],
    "reconnect": ['"reconnect storm"', '"thundering herd"', '"rebalance storm"', '"rebalancing storm"',
                  'reconnect "lost messages"', 'reconnect duplicate messages', '"out of order" reconnect',
                  '"stop the world" rebalance'],
}
def hits(q):
    ids, page = {}, 0
    while True:
        p = urllib.parse.urlencode({"query": q, "tags": "comment", "hitsPerPage": 1000, "page": page, "advancedSyntax": "true"})
        with urllib.request.urlopen(urllib.request.Request(f"https://hn.algolia.com/api/v1/search?{p}", headers={"User-Agent": "research-script"}), timeout=30) as r:
            d = json.loads(r.read())
        for h in d["hits"]:
            ids[h["objectID"]] = ""  # ids only: no comment text or authors kept
        page += 1
        time.sleep(0.3)
        if page >= d.get("nbPages", 0):
            return ids
out, allids = {"run": time.strftime("%FT%TZ", time.gmtime()), "systems": SYSTEMS, "themes": {}}, {}
for t, qs in THEMES.items():
    found, per = {}, {}
    for s in SYSTEMS:
        for q in qs:
            ids = hits(f"{s} {q}")
            per[f"{s} {q}"] = len(ids)
            found.update(ids)
    allids.update(found)
    out["themes"][t] = {"unique_comments": len(found), "per_query": per,
                        "sample": [{"id": k, "url": f"https://news.ycombinator.com/item?id={k}"}
                                   for k, v in list(found.items())[:8]]}
    print(t, len(found), flush=True)
out["total_unique"] = len(allids)
Path(__file__).with_name("hn_counts.json").write_text(json.dumps(out, indent=2))
print("total", out["total_unique"])
