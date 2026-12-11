# Issue analysis

How the blog's issue counts were made. The blog quotes `issue_analysis.json` through `cloud/fraud_readme.py`.

1. `mine_issues.py` ran keyword searches for the three problems (lost or duplicated records, replaying history,
   tail latency) on GitHub issues of other open-source streaming projects, Stack Overflow and Hacker News comments,
   and wrote the per-search hit counts to `issue_counts.json`.
2. `fetch_hits.py` fetched every hit, removed the ones matched by more than one search, and drew a random sample per
   source (`hits_dedup.json`). The deduplicated totals are the "analysed" numbers in the blog. Stack Overflow could not
   be fetched on the pull date (the API throttled the IP), so it is left out.
3. `classify.py` scales the hand labels of each sample (`sample_labels.json`) to the source's deduplicated total. The
   rounded sum is the "about N describe these problems" number in the blog, so it is an estimate from a sample of 120
   per source.

`issue_examples.txt` holds example threads. No author names, emails or comment text are kept in this folder.
