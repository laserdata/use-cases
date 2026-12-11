"""Turns the GitHub keyword hits from issue_counts.py into a deduplicated, relevance-checked count.

issue_counts.py counts keyword hits per (theme, repo). Those are upper bounds: one issue can match two
themes, and a hit such as "disk space" can be a CI runner or a build ticket. This script:

  fetch   pulls every hit of the same GitHub queries (issue number, URL, title only; no user names,
          no bodies) and dedupes them by URL across themes -> github_hits.csv
          With --excerpts DIR it also writes title + first 600 body characters to DIR/excerpts.jsonl
          for hand-classification. DIR must be outside this repo (bodies can carry personal data).
  sample  draws a seeded random sample of N deduplicated issues -> github_sample.csv (label column empty)
  score   reads github_sample_classified.csv (label = relevant / not_relevant, problem, a short reason),
          computes the relevant share and scales it to the deduplicated total -> issue_counts_classified.json

Relevant means the issue reports one of the three problems in the post, as a user hit it:
  position_lost   a consumer's stored offset expired, was reset, or was out of range, so it lost its place
  unread_deleted  retention removed records a consumer had not read yet (consumer behind retention)
  disk_full       the broker/server disk filled (or nearly) because of retained log data
Not relevant: CI/build/test-runner disk, client-side files, feature requests unrelated to the three,
offset-out-of-range from a bug unrelated to retention or expiry, and duplicates of another hit.

Usage:
  python3 classify_issues.py fetch [--excerpts DIR]
  python3 classify_issues.py sample 150
  python3 classify_issues.py score
"""
import csv, json, random, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from issue_counts import GH, REPOS  # noqa: E402  same queries as the keyword counts

HERE = Path(__file__).parent
HITS, SAMPLE, CLASSIFIED = HERE / "github_hits.csv", HERE / "github_sample.csv", HERE / "github_sample_classified.csv"
OUT = HERE / "issue_counts_classified.json"
SEED = 20261203


def search(full):
    items, page = [], 1
    while True:
        for attempt in range(20):
            r = subprocess.run(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={full}", "-f", "per_page=100",
                                "-f", f"page={page}"], capture_output=True, text=True)
            time.sleep(2.5)
            if r.returncode == 0:
                break
            if "rate limit" not in (r.stdout + r.stderr).lower():
                raise RuntimeError(r.stdout or r.stderr)
            time.sleep(20)
        j = json.loads(r.stdout)
        items += j["items"]
        if len(items) >= j["total_count"] or not j["items"] or page >= 10:
            return items, j["total_count"]
        page += 1


def fetch(excerpts_dir=None):
    rows, ex = {}, {}
    totals = {}
    for theme, q in GH.items():
        for repo in REPOS:
            full = f"repo:{repo} is:issue {q}"
            items, total = search(full)
            totals[f"{theme} {repo}"] = total
            for it in items:
                u = it["html_url"]
                row = rows.setdefault(u, {"repo": repo, "number": it["number"], "url": u, "title": it["title"],
                                          "created": it["created_at"][:10], "themes": []})
                row["themes"].append(theme)
                ex[u] = {"url": u, "repo": repo, "themes": row["themes"], "title": it["title"],
                         "body": (it.get("body") or "")[:600]}
    with open(HITS, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["repo", "number", "url", "title", "created", "themes"])
        w.writeheader()
        for r in sorted(rows.values(), key=lambda r: (r["repo"], r["number"])):
            w.writerow({**r, "themes": "|".join(r["themes"])})
    hits = sum(totals.values())
    print(json.dumps({"keyword_hits": hits, "deduplicated": len(rows)}, indent=1))
    if excerpts_dir:
        d = Path(excerpts_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / "excerpts.jsonl").write_text("\n".join(json.dumps(v) for v in ex.values()))


def sample(n):
    rows = list(csv.DictReader(open(HITS)))
    pick = random.Random(SEED).sample(rows, min(n, len(rows)))
    with open(SAMPLE, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["repo", "number", "url", "title", "themes", "label", "reason"])
        w.writeheader()
        for r in pick:
            w.writerow({k: r.get(k, "") for k in ("repo", "number", "url", "title", "themes")} | {"label": "", "reason": ""})


def score():
    hits = list(csv.DictReader(open(HITS)))
    cl = list(csv.DictReader(open(CLASSIFIED)))
    assert all(r["label"] in ("relevant", "not_relevant") for r in cl), "unlabelled rows"
    rel = [r for r in cl if r["label"] == "relevant"]
    share = len(rel) / len(cl)
    by_theme = {}
    for t in GH:
        in_t = [r for r in cl if t in r["themes"].split("|")]
        by_theme[t] = {"sampled": len(in_t), "relevant": sum(r["label"] == "relevant" for r in in_t)}
    res = {
        "method": "GitHub keyword hits from issue_counts.py, deduplicated by URL across themes, then a seeded "
                  f"random sample (seed {SEED}) hand-classified against the three problems in the post; the "
                  "relevant share is scaled to the deduplicated total and rounded down to the nearest 10.",
        "keyword_hits": json.loads((HERE / "issue_counts.json").read_text())["totals"]["github_issues"],
        "deduplicated": len(hits),
        "sampled": len(cl),
        "relevant_in_sample": len(rel),
        "relevant_share": round(share, 3),
        "estimated_relevant": int(len(hits) * share // 10 * 10),
        "by_theme_in_sample": by_theme,
        "relevant_by_problem_in_sample": {t: sum(r.get("problem") == t for r in rel) for t in GH},
        "stackoverflow": "not used: the Stack Exchange API throttled this IP during the pull",
        "hackernews": "not used: 55 unique comments across overlapping searches is low volume",
    }
    OUT.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "fetch":
        fetch(sys.argv[3] if len(sys.argv) > 3 and sys.argv[2] == "--excerpts" else None)
    elif cmd == "sample":
        sample(int(sys.argv[2]))
    elif cmd == "score":
        score()
