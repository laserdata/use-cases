"""Step 1 of the rebuilt issue analysis (2026-12-03, after the engineering review).

mine_issues.py (the first pass) summed keyword-hit counts per theme and source. Those are upper bounds:
one issue can match several themes, and many hits only mention a phrase in passing. This script
collects the hits themselves so they can be de-duplicated and relevance-checked (classify_sample.py).

  GitHub        the same queries as mine_issues.py, every result page; one row per unique issue URL,
                with the themes whose query matched it
  Hacker News   the same Algolia comment queries; one row per unique comment id
  Stack Overflow is left out: the Stack Exchange API throttled this IP for the whole session, so its
                hits could not be collected or checked (the first pass also left one theme pending)

Stores only ids, URLs, repo names, issue titles and the HN story title: no user names, no comment text.
Writes analysis/hits.json.  Run: python3 analysis/collect_hits.py  (needs `gh` signed in)
"""
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mine_issues import HN, REPOS, THEMES  # noqa: E402

OUT = Path(__file__).with_name("hits.json")


def gh_search(q: str, page: int) -> dict:
    while True:
        r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100",
                            "-f", f"page={page}"], capture_output=True, text=True)
        if r.returncode == 0:
            time.sleep(2.2)
            return json.loads(r.stdout)
        if "rate limit" in (r.stderr + r.stdout).lower() or "403" in r.stderr or "429" in r.stderr:
            time.sleep(20)
            continue
        raise RuntimeError(r.stderr[:300])


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "issue-count-script"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def main() -> None:
    res = json.loads(OUT.read_text()) if OUT.exists() else {"github": {}, "hackernews": {}, "done": []}
    for theme, terms in THEMES.items():
        q0 = " OR ".join(terms)
        for repo in REPOS:
            key = f"gh|{theme}|{repo}"
            if key in res["done"]:
                continue
            page, total = 1, None
            while True:
                d = gh_search(f"repo:{repo} is:issue {q0}", page)
                total = d["total_count"]
                for it in d["items"]:
                    row = res["github"].setdefault(it["html_url"], {"repo": repo, "title": it["title"], "themes": []})
                    if theme not in row["themes"]:
                        row["themes"].append(theme)
                if page * 100 >= min(total, 1000) or not d["items"]:
                    break
                page += 1
            res["done"].append(key)
            OUT.write_text(json.dumps(res, indent=1))
            print(key, total, len(res["github"]), flush=True)
    for theme, qs in HN.items():
        for q in qs:
            key = f"hn|{theme}|{q}"
            if key in res["done"]:
                continue
            for page in range(10):
                d = get_json("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                    {"query": q, "tags": "comment", "hitsPerPage": 100, "page": page}))
                for h in d.get("hits", []):
                    row = res["hackernews"].setdefault(h["objectID"], {
                        "url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                        "story": h.get("story_title") or "", "themes": []})
                    if theme not in row["themes"]:
                        row["themes"].append(theme)
                if page + 1 >= d.get("nbPages", 0):
                    break
                time.sleep(0.2)
            res["done"].append(key)
            OUT.write_text(json.dumps(res, indent=1))
            print(key, len(res["hackernews"]), flush=True)
    res["pulled"] = time.strftime("%Y-%m-%d")
    OUT.write_text(json.dumps(res, indent=1))
    print("github unique", len(res["github"]), "hn unique", len(res["hackernews"]))


if __name__ == "__main__":
    main()
