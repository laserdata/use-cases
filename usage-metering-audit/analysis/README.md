# How the issue counts were made

The post's counts come from `github_classified_v3.json`, written by `classify_v3.py`.

1. **Search.** `github_counts_v2.py` searched issue titles in 10 open-source streaming projects' public GitHub trackers for duplicate, redelivery and replay phrases (`github_counts_v2.json`, `github_counts_v2.log`). Issues matched by more than one query count once: 442 deduplicated issues (`github_issue_urls_v2.json`).
2. **Noise filter.** `filter_v2.py` removed 64 titles that are about something else (internal duplication of configs, classes, routes and the like), leaving 378 (`github_counts_v2_filtered.json`).
3. **Hand classification.** Every one of the 378 titles was read and given one class (`classify_v3.py` lists the classes and every assignment): P producer re-send or retry stored twice (19), C consumer re-read after a restart, rebalance or redelivery (40), D duplicates with no cause named (25), R reading past records back by offset or timestamp (93), X off-topic (201). Backport copies of an issue are classed X so the original counts once.

On-topic: P + C + D + R = 177 of the 442 analysed. The JSON holds only repo, issue URL, title and class.

Hacker News phrase counts (`hn_v2.py`, `hn_v2.json`) were collected but not classified, so they are not used in the post. Stack Overflow was not counted.
