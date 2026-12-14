# How the issue counts were made

The post's counts come from `issue_counts_classified.json`, written by `classify_sample.py --summarise`.

1. **Search.** `collect_hits.py` ran keyword searches for the three problems the post tests (per-key ordering, consumer lag under bursts, consumer restarts that lose position or state) over GitHub issues in open-source streaming projects and Hacker News comments. Items matched by more than one search count once: 1,842 GitHub issues and 1,106 Hacker News comments, 2,948 in all (`hits.json`). These are the "analysed" totals in the post. Stack Overflow is not included: its API throttled this client, so its matches could not be collected and checked.
2. **Hand classification of a sample.** `classify_sample.py` drew a seeded random sample (150 GitHub issues, 120 Hacker News comments), and each was labelled by hand as on topic or not (`classified_sample.csv`; the labels are defined in `issue_counts_classified.json` `method`).
3. **Count.** Each source's on-topic count is its de-duplicated matches times the share of its sample that is on topic, rounded down to the nearest 10: 1,842 × 26% ≈ 470 GitHub issues and 1,106 × 4.2% ≈ 40 Hacker News comments, about 510 in all. The post quotes only the totals.

Only ids, URLs, repo names, public titles and labels are stored; no user names or comment text. `mine_issues.py` is the superseded first pass, kept for its query definitions.
