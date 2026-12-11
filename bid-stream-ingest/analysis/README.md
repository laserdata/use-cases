# Issue analysis

How the blog's issue counts were made. The blog quotes `issue_counts.json` through `cloud/render_readme.py`.

1. `fetch_matches.py` ran keyword searches for the three problems (tail latency, producers at traffic peaks, lost or
   duplicated records) on GitHub issues of other open-source streaming projects and on Hacker News comments, and
   removed items matched by more than one search (`matched_items.json`). The deduplicated totals per source are the
   "analysed" numbers in the blog.
2. `classify.py sample` drew a random sample of 100 items per source (`classified_sample.csv`), which was labelled by
   hand; `classify.py count` scales each sample's on-topic share to its source's deduplicated total, rounded to the
   nearest 10 (`issue_counts.json`). The sum is the "about N describe these problems" number in the blog, so it is an
   estimate from the sample. The GitHub sample was labelled from issue titles.

Only ids, URLs, public titles and labels are stored here; no author names, emails or comment text.
