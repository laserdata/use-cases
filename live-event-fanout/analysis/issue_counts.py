"""Collects the counts the blog uses into issue_counts.json (read by cloud/render_readme.py).

Method (2026-12-03, after the engineering review):
  1. github_counts.py ran title-match searches over 10 open-source streaming projects' GitHub issues and
     de-duplicated the hits by issue URL (185 unique issues in github_issue_urls.json). Those are keyword
     matches, not incidents.
  2. Every one of the 185 titles was then classified by hand (reading the issue's opening text where the
     title was unclear) into github_classified.csv:
       tail_latency_spike  records reach consumers late: end-to-end or consumer latency spikes, delivery
                           delayed by seconds, lag that keeps rising, a slow node delaying delivery.
       reconnect           consumers that reconnect or restart lose records, stall, or receive a key's
                           records out of order; consumer-side ordering failures.
       fanout              many consumers or subscribers on the same data degrade or break delivery
                           (CPU, memory, timeouts, crashes), or one slow consumer slows the others.
       off_topic           everything else: admin and config questions, producer-only latency or ordering,
                           broker-to-broker links, test tickets, feature requests, docs.
  The blog cites only the classified issues ("analysed N issues where ..."), never the 185 keyword hits.

Hacker News (keyword hits only, not classified) and Stack Overflow (rate-limited on the run date,
so_counts.log) are not cited. Problem wording is ours; each supporting number is quoted from a classified
issue in issue_examples.txt. Order: most issues first."""
import collections
import csv
import json
from pathlib import Path

H = Path(__file__).parent
g = json.loads((H / "github_counts.json").read_text())
rows = list(csv.DictReader(open(H / "github_classified.csv")))
assert len(rows) == g["total_unique_issues"], "classify every unique issue"
th = dict(collections.Counter(r["class"] for r in rows if r["class"] != "off_topic"))
problems = {
    "tail_latency_spike": {"lead": "Delivery latency spikes under steady load.",
        "body": "Most records reach readers within milliseconds, but some are held back for a second or more, past a live feed's deadline. One report describes records received within about 10 ms, with some delayed by more than one second."},
    "reconnect": {"lead": "Readers that reconnect at once lose or reorder records.",
        "body": "When many readers reconnect together, records go missing, subscriptions stall, or a key's records arrive after newer ones. One report describes 6,000 consumers whose old connections stayed registered for 30 to 60 seconds after they reconnected."},
    "fanout": {"lead": "Each added reader slows the others.",
        "body": "Readers share the server's delivery path, so adding readers, or one that falls behind, lowers what every reader receives. One report measured about 30% less incoming throughput with one slow reader connected and about 50% with two."},
}
order = sorted(th, key=lambda k: -th[k])
out = {"source": "github_classified.csv", "run": g["run"], "github_keyword_matches": g["total_unique_issues"],
       "github_classified": sum(th.values()), "themes": th, "repos": len(g["repos"]),
       "problems": [dict(problems[k], theme=k, issues=th[k]) for k in order]}
(H / "issue_counts.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out["themes"]), out["github_classified"], "of", out["github_keyword_matches"])
