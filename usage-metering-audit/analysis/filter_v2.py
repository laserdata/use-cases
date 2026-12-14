"""Drops title matches that are not about duplicate/redelivered records or reading past records
(CI failures, build/symbol errors, duplicate configs or topics, docs, PIPs/KIPs). Output: github_counts_v2_filtered.json"""
import json, re
from pathlib import Path
u = json.loads(Path(__file__).with_name("github_issue_urls_v2.json").read_text())
NOISE = re.compile(r"CI Failure|\[DUPLICATE\]|symbol|compile|build|flag|duplicate topic|duplicate key in|"
                   r"duplicate (config|metric|label|name|header|field|entr|resource|depend|definition|log)|"
                   r"\bdoc|\bPIP-|\bKIP-|test_|Test\b|flaky|Duplicated code|redelivery delay", re.I)
kept = {k: v for k, v in u.items() if not NOISE.search(v["title"])}
dup = re.compile(r"duplicat|twice|redeliver|idempoten", re.I)
out = {"before": len(u), "after": len(kept),
       "duplicates": sum(1 for v in kept.values() if dup.search(v["title"])),
       "replay": sum(1 for v in kept.values() if not dup.search(v["title"])),
       "noise_pattern": NOISE.pattern}
Path(__file__).with_name("github_counts_v2_filtered.json").write_text(json.dumps(out, indent=2))
print(out)
