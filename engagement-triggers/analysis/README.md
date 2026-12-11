# Issue analysis: method

The blog's issue counts come from this folder. The post states two totals: the deduplicated items analysed
across sources, and about how many of them describe the three problems. The method behind those totals is here.

1. **Search** (`mine_issues.py`): keyword searches for the three problems (events late, actions twice or
   missing after a restart, per-user state lost after a restart) in the public GitHub issue trackers of other
   open-source streaming projects, and in Hacker News comments (Algolia API). Stack Overflow was not counted:
   its API throttled this IP on 2026-12-03. Raw keyword totals are in `issue_counts.json`.
2. **Deduplicate** (`collect_hits.py`): every hit, merged across the three problems' searches, so each issue or
   comment counts once: `hits_github.csv` (1,041 issues) and `hits_hn.csv` (1,220 comments). These are the
   "analysed" numbers in the post. Only public ids, URLs and issue titles are kept here; comment text is
   never committed.
3. **Relevance check** (`classify.py`): a seeded random sample of 150 from each source, read by hand
   (`classified_github.csv`, `classified_hackernews.csv`; relevant = describes one of the three problems in a
   streaming or messaging system). Each source's relevant share in its sample is scaled to its deduplicated
   count (`issue_classified.json`). The post's "about N" is the sum of those estimates across sources.

```bash
python3 analysis/mine_issues.py        # keyword totals (needs gh signed in)
python3 analysis/collect_hits.py       # deduplicated hits
python3 analysis/classify.py sample    # draw the sample to read by hand
python3 analysis/classify.py count     # scale to the deduplicated counts
```
