# How the issue counts were made

The post's counts come from `issue_counts.json`, written by `classify.py count`.

1. **Search.** `fetch_matches.py` ran keyword searches for the three problems the post tests (per-key ordering, rebuilding views and state from a stream, readers falling behind under load) over GitHub issues in 12 open-source streaming projects, Stack Overflow questions on 7 streaming tags and Hacker News comments. Items matched by more than one search count once: 815 GitHub issues, 1,195 Stack Overflow questions and 1,077 Hacker News comments, 3,087 in all (`matched_items.json`). These are the "analysed" totals in the post.
2. **Hand classification of a sample.** `classify.py sample` drew a random sample of 100 items per source (seed in `issue_counts.json`), and each was labelled by hand as one of the three problems or unrelated (`classified_sample.csv`; the labels are defined in `issue_counts.json` `method`).
3. **Count.** Each source's on-topic count is its deduplicated matches times the share of its sample that is on topic, rounded to the nearest 10: 815 × 19% ≈ 150 GitHub issues, 1,195 × 37% ≈ 440 Stack Overflow questions, 1,077 × 10% ≈ 110 Hacker News comments, about 700 in all. A source below 100 on-topic items would be left out of the post; none was.

Only ids, URLs, public titles (GitHub, Stack Overflow) and labels are stored; no author names, emails or comment text.
