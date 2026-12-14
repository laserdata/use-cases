"""Hacker News comments, tightened (v2): phrase queries that name a streaming system together with
duplicates/redelivery or with replaying/seeking past records. Union by comment id. Output: hn_v2.json"""
import json, time, urllib.parse, urllib.request
from pathlib import Path
SYSTEMS = ["kafka", "pulsar", "nats", "redpanda", "kinesis"]
THEMES = {
    "duplicates": ['"duplicate messages"', '"duplicate events"', '"duplicate records"', '"processed twice"',
                   '"consumed twice"', '"double counting"', '"double billing"', '"idempotent consumer"',
                   '"at least once" duplicates'],
    "replay": ['"replay from"', '"seek to"', '"reset offsets"', '"rewind"', '"reprocess"', '"replay the"'],
}
def hits(q):
    ids, page = {}, 0
    while True:
        p = urllib.parse.urlencode({"query": q, "tags": "comment", "hitsPerPage": 1000, "page": page, "advancedSyntax": "true"})
        with urllib.request.urlopen(urllib.request.Request(f"https://hn.algolia.com/api/v1/search?{p}", headers={"User-Agent": "research-script"}), timeout=30) as r:
            d = json.loads(r.read())
        for h in d["hits"]:
            ids[h["objectID"]] = (h.get("comment_text") or "")[:200]
        page += 1
        time.sleep(0.3)
        if page >= d.get("nbPages", 0):
            return ids
out, allids = {"run": time.strftime("%FT%TZ", time.gmtime()), "themes": {}}, {}
for t, qs in THEMES.items():
    found, per = {}, {}
    for s in SYSTEMS:
        for q in qs:
            ids = hits(f"{s} {q}")
            per[f"{s} {q}"] = len(ids)
            found.update(ids)
    allids.update(found)
    out["themes"][t] = {"unique_comments": len(found), "per_query": per}
    print(t, len(found), flush=True)
out["total_unique"] = len(allids)
Path(__file__).with_name("hn_v2.json").write_text(json.dumps(out, indent=2))
print(out["total_unique"])
