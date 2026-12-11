# Issue counts: method

1. `issue_counts.py` runs the keyword searches (outage, reconnect and edge phrases) on GitHub and merges the hits by issue URL: 1,292 unique GitHub issues (`issue_counts.json`, `totals`). The Hacker News hits (91 unique comments) were not classified and are not used in the post.
2. `classify_sample.py` draws a seeded random sample from those 1,292 issues and reads each one's title and the start of its body; 126 were classified by hand (`classified_sample.csv`). 20 of the 126 (15.9%) are about records written while the network or the cluster is unreachable being lost or blocking the producer, or duplicated, reordered or lost after a reconnect.
3. That share applied to the 1,292 gives about 210 (95% interval of the share: 9.5% to 22.3%), in `classify_summary.json`.

The post states the counts as one pair, from these files through `cloud/render_readme.py`: "analysed 1,292 GitHub issues … about 210 of them describe these problems".
