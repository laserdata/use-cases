"""Step 1 of the issue analysis: fetch every keyword hit behind mine_issues.py's searches and dedupe them.

mine_issues.py summed per-search hit counts, so an item that matched two themes (or, on Hacker News, two
overlapping searches) was counted twice, and nothing checked that a hit was about the problem. This script
fetches the hits themselves, dedupes them by id across every search, and writes a random sample per source
for hand classification (classify.py).

Writes analysis/hits_dedup.json: ids/URLs and the searches each one matched, plus titles for GitHub and
Stack Overflow. No author names, emails or comment text are kept. Comment text for the sample is written
only to a scratch file given on the command line (not committed), for reading during classification.

Run: python3 analysis/fetch_hits.py <scratch file for sample text>   (needs `gh` signed in)
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import gzip
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
HERE = Path(__file__).parent
SPEC = json.loads((HERE / "issue_counts.json").read_text())["queries"]
OUT = HERE / "hits_dedup.json"
SAMPLE_N, SEED = 120, 20261203
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


CACHE: dict = {}


def gh_search(q: str) -> list[dict]:
    if q in CACHE:
        return CACHE[q]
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
            raise SystemExit(f"gh error {q}: {r.stderr[:200]}")
        d = json.loads(r.stdout)
        items += [{"url": it["html_url"], "title": it["title"], "body": (it.get("body") or "")[:600]} for it in d["items"]]
        if len(items) >= d["total_count"] or not d["items"] or page * 100 >= 1000:
            CACHE[q] = items
            return items
        page += 1


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data)


def main() -> None:
    scratch = Path(sys.argv[1])
    cache_file = scratch.with_suffix(".ghcache.json")  # scratch only: GitHub pages, so a rerun skips them
    if cache_file.exists():
        CACHE.update(json.loads(cache_file.read_text()))
    gh, so, hn = {}, {}, {}
    so_ok = True
    for theme, q in SPEC.items():
        for repo in q["github_repos"]:
            for it in gh_search(q["github"].replace("<repo>", repo)):
                e = gh.setdefault(it["url"], {"url": it["url"], "title": it["title"], "body": it["body"], "themes": []})
                if theme not in e["themes"]:
                    e["themes"].append(theme)
        print("github", theme, len(gh), flush=True)
        cache_file.write_text(json.dumps(CACHE))
        for tag in q["stackoverflow"]["tags"] if so_ok else []:
            for ph in q["stackoverflow"]["phrases"] if so_ok else []:
                try:
                    d = get_json("https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(
                    {"site": "stackoverflow", "tagged": tag, "q": ph, "pagesize": 100, "filter": "withbody"}))
                except Exception as e:  # Stack Exchange throttles per IP; record the source as not fetched
                    print("so error", e, flush=True)
                    so_ok = False
                    break
                for it in d.get("items", []):
                    e = so.setdefault(it["question_id"], {"url": it["link"], "title": it["title"],
                                                         "body": re.sub("<[^>]+>", " ", it.get("body", ""))[:600], "themes": []})
                    if theme not in e["themes"]:
                        e["themes"].append(theme)
                time.sleep(0.4)
        print("so", theme, len(so), flush=True)
        for hq in q["hackernews"]:
            for page in range(10):
                d = get_json("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                    {"query": hq, "tags": "comment", "hitsPerPage": 100, "page": page}))
                for h in d.get("hits", []):
                    e = hn.setdefault(h["objectID"], {"url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                                                      "body": re.sub("<[^>]+>", " ", h.get("comment_text") or "")[:800],
                                                      "searches": []})
                    if hq not in e["searches"]:
                        e["searches"].append(hq)
                if page + 1 >= d.get("nbPages", 0):
                    break
                time.sleep(0.2)
        print("hn", theme, len(hn), flush=True)
    rnd = random.Random(SEED)
    if not so_ok:
        so = {}
    sample = {name: rnd.sample(sorted(src), min(SAMPLE_N, len(src))) for name, src in (("github", gh), ("stackoverflow", so), ("hackernews", hn))}
    # Committed file: ids/URLs, titles (GitHub, Stack Overflow) and which searches matched. No comment text.
    OUT.write_text(json.dumps({
        "method": __doc__, "pulled": time.strftime("%Y-%m-%d"), "seed": SEED,
        "keyword_hits_summed_before_dedup": SPEC and json.loads((HERE / "issue_counts.json").read_text())["totals"],
        "deduped": {"github": len(gh), "stackoverflow": len(so) if so_ok else None, "hackernews": len(hn)},
        "stackoverflow_note": None if so_ok else "not fetched: the Stack Exchange API throttled this IP on the pull date",
        "github": [{k: v[k] for k in ("url", "title", "themes")} for v in gh.values()],
        "stackoverflow": [{"id": k, **{x: v[x] for x in ("url", "title", "themes")}} for k, v in so.items()],
        "hackernews": [{"id": k, "url": v["url"], "searches": v["searches"]} for k, v in hn.items()],
        "sample": {k: [str(x) for x in v] for k, v in sample.items()},
    }, indent=1))
    srcs = {"github": gh, "stackoverflow": so, "hackernews": hn}
    with scratch.open("w") as f:
        for name, ids in sample.items():
            for i, k in enumerate(ids):
                v = srcs[name][k]
                f.write(f"### {name} {i} {k}\n{v.get('title', '')}\n{EMAIL.sub('<email>', v['body'])[:500]}\n\n")
    print(json.dumps({"github": len(gh), "stackoverflow": len(so), "hackernews": len(hn)}))


if __name__ == "__main__":
    main()
