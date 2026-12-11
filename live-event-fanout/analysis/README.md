# Issue analysis: method

The blog states two numbers: the GitHub issues analysed, and how many of them describe the three problems.
The method behind them is here.

1. **Search** (`github_counts.py`): title-match searches for bursts, reconnects and many readers on one feed
   over the GitHub issues of 10 other open-source streaming projects, deduplicated by issue URL
   (`github_issue_urls.json`, 185 unique issues).
2. **Read and classify every issue by hand** (`github_classified.csv`): each of the 185 titles, and the
   opening text where the title was unclear, is classed as `tail_latency_spike`, `reconnect`, `fanout` or
   `off_topic`. The definitions are in `issue_counts.py`.
3. **Count** (`issue_counts.py`): writes `issue_counts.json`, read by `cloud/render_readme.py`. "Analysed" in
   the post is every issue read (185); "found" is the on-topic ones (the three problems' counts add up to it).
   Each supporting number in the problem list is quoted from a classified issue (`issue_examples.txt`).

Hacker News comments (`hn_counts.py`) were counted by keyword only and not read item by item, and Stack Overflow
(`so_counts.py`) was rate-limited on the run date, so neither is counted in the post.

```bash
python3 analysis/github_counts.py     # needs gh signed in
python3 analysis/issue_counts.py
```
