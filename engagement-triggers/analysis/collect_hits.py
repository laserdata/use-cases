"""Step 1 of the issue analysis: lists every keyword hit behind the counts in mine_issues.py, so the
hits can be deduplicated across the three themes and checked for relevance (classify.py).

Same queries as mine_issues.py. Writes only public ids, URLs and GitHub issue titles:
  analysis/hits_github.csv   url, repo, number, title, themes (the themes whose search matched it)
  analysis/hits_hn.csv       object_id, url, themes
Hacker News comment text is needed to classify a sample; it is written outside this folder
(HITS_TEXT_DIR, default /tmp) and never committed: comments can carry names and emails.

Run: python3 analysis/collect_hits.py   (needs `gh` signed in)
"""
import csv
import json
import os
import subprocess
import time
import urllib.parse
from pathlib import Path

import mine_issues as m

HERE = Path(__file__).parent
TEXT_DIR = Path(os.environ.get("HITS_TEXT_DIR", "/tmp"))


def gh_items(q: str) -> list[dict]:
    items, page = [], 1
    while True:
        for _ in range(12):
            r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100",
                                "-f", f"page={page}"], capture_output=True, text=True)
            time.sleep(2.3)
            if r.returncode == 0:
                break
            if "rate limit" in r.stderr.lower():
                time.sleep(30)
                continue
            raise RuntimeError(r.stderr[:200])
        d = json.loads(r.stdout)
        items += d["items"]
        if len(items) >= d["total_count"] or not d["items"] or page >= 10:
            return items
        page += 1


def main() -> None:
    gh: dict[str, dict] = {}
    for theme, terms in m.THEMES.items():
        for repo in m.REPOS:
            for it in gh_items(f"repo:{repo} is:issue {' OR '.join(terms)}"):
                row = gh.setdefault(it["html_url"], {"url": it["html_url"], "repo": repo, "number": it["number"],
                                                      "title": it["title"].replace("\n", " "), "themes": set()})
                row["themes"].add(theme)
        print("github", theme, len(gh), flush=True)
    with open(HERE / "hits_github.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["url", "repo", "number", "title", "themes"])
        w.writeheader()
        for row in sorted(gh.values(), key=lambda r: r["url"]):
            w.writerow({**row, "themes": ";".join(sorted(row["themes"]))})

    hn: dict[str, dict] = {}
    text: dict[str, str] = {}
    for theme, qs in m.HN.items():
        for q in qs:
            for page in range(10):
                url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
                    {"query": q, "tags": "comment", "hitsPerPage": 100, "page": page})
                d = m.get_json(url)
                for h in d.get("hits", []):
                    oid = h["objectID"]
                    hn.setdefault(oid, {"object_id": oid, "url": f"https://news.ycombinator.com/item?id={oid}",
                                        "themes": set()})["themes"].add(theme)
                    text[oid] = (h.get("comment_text") or "")[:1500]
                if page + 1 >= d.get("nbPages", 0):
                    break
                time.sleep(0.2)
        print("hn", theme, len(hn), flush=True)
    with open(HERE / "hits_hn.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["object_id", "url", "themes"])
        w.writeheader()
        for row in sorted(hn.values(), key=lambda r: int(r["object_id"])):
            w.writerow({**row, "themes": ";".join(sorted(row["themes"]))})
    (TEXT_DIR / "engagement_hn_text.json").write_text(json.dumps(text))
    print(json.dumps({"github_unique": len(gh), "hn_unique": len(hn)}))


if __name__ == "__main__":
    main()
