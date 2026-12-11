# How the issue counts were made

The post's counts come from `issue_counts_classified.json`, written by `classify_issues.py score`.

1. **Search.** `issue_counts.py` ran keyword queries for three themes (a consumer's stored position lost or out of range, retention deleting unread records, the broker disk filling) against the public GitHub trackers of 10 open-source streaming projects and clients: 463 keyword hits (`issue_counts.json`).
2. **Deduplicate.** `classify_issues.py fetch` pulled every hit (number, URL and title only) and removed issues matched by more than one theme: 457 issues (`github_hits.csv`).
3. **Classify a sample.** `classify_issues.py sample 150` drew a seeded random sample (seed 20261203) of 150 of the 457. Each was read by hand and marked relevant or not, with the problem it describes (`github_sample_classified.csv`): 33 of 150 are relevant (22%). CI, build and test-runner disk, client-side files and unrelated offset bugs are not relevant.
4. **Scale.** The relevant share is applied to the 457 and rounded down to the nearest 10: about 100.

The post says "LaserData analysed 457 GitHub issues … about 100 of them describe these problems". Hacker News (55 unique comments, low volume) and Stack Overflow (API throttled during the pull) are not used. No user names or issue bodies are stored here.
