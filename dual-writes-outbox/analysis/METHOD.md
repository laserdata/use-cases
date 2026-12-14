# Issue counts: method (rebuilt 2026-12-03 after the engineering review)

1. **Collect.** `count_issues.py` runs the keyword searches (GitHub search API on 10 streaming projects and clients; Hacker News Algolia comments; Stack Exchange). Raw hit counts are in `github_counts.csv` (348), `hn_counts.csv` (237) and `stackoverflow_counts.csv`. These are keyword hits, not issues.
2. **Deduplicate.** Every GitHub search was re-fetched in full and merged by issue URL: 348 hits → 337 unique issues. The four HN searches overlap: 237 hits → 197 unique comments.
3. **Classify by hand** (every item, no sampling), from the title and the opening of the body:
   - GitHub, relevant = a published event lost on the producer path (crash, restart, disconnect, timeout, unflushed buffer), a retried publish stored twice (or the producer/server dedup meant to stop it failing), or an outbox relay not publishing. Not relevant = consumer-side loss or offsets, broker replication or storage bugs, ZooKeeper/KRaft migration, configuration and performance questions. Result: **46** (28 lost on publish, 17 duplicate on retry, 1 outbox). The generic "lost messages" search returned mostly consumer and broker issues.
   - Hacker News, relevant = the comment discusses keeping a database write and an event publish consistent (outbox, dual write to a database and a broker). Not relevant = job posts, "dual write" for database migrations or storage, off-topic. Result: **118**.
4. **Stack Overflow is left out.** The tag-filtered searches (55 raw hits) could not be re-fetched to deduplicate by question id (HTTP 429 on 2026-12-03), and 55 or fewer reads as low volume.
5. `classify_issues.py` reads `github_classified.csv` and `hn_classified.csv` and writes `issue_counts.json`, which `cloud/render_readme.py` uses. The lists hold URLs, ids, titles and labels only; no author names or emails.

`jira_counts.csv` (Debezium Jira keyword counts) is raw and not used in the post.

**How the post states the counts (2026-12-06).** The subtitle and the problem section use one pair: every deduplicated item read and classified (337 GitHub issues + 197 Hacker News comments = 534) and the on-topic part of it (46 + 118 = 164). Both sentences are written by `classify_issues.py` into `issue_counts.json`.
