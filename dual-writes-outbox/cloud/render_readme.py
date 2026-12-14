"""Fills README.md from cloud/README.template.md with numbers from the results only.

Every {{ expression }} in the template is evaluated against the values below, which come from
<figures dir>/numbers.json (written by cloud/blog_figures.py), the server chart's JSON files (written by
cloud/server_figures.py), relay/Cargo.toml and analysis/issue_counts.json (written by
analysis/classify_issues.py). Nothing is typed in by hand.

Usage: python3 cloud/render_readme.py results/cloud-large-3node/figures
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def main() -> None:
    figs = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "results/cloud-large-3node/figures")
    n = json.loads((figs / "numbers.json").read_text())
    rep = n["_chart_rep"]
    other = "1" if rep == "2" else "2"
    c, s = n[f"rep-{rep}-outbox-chaos"], n[f"rep-{rep}-outbox-steady"]
    c1, s1 = n[f"rep-{other}-outbox-chaos"], n[f"rep-{other}-outbox-steady"]
    for r in (c, s, c1, s1):  # never render a claim the raw files do not support
        assert r["stored_pass"] and r["received_pass"], r
    srv = json.loads((figs / "blog-outbox-server.json").read_text())
    srv1 = json.loads((figs / "blog-outbox-server-rep1.json").read_text())
    issues = json.loads((HERE / "analysis" / "issue_counts.json").read_text())
    cargo = (HERE / "relay" / "Cargo.toml").read_text()
    rust_sdk = re.search(r'laser-sdk = \{ version = "=([0-9.]+)"', cargo).group(1)
    ns = {
        "c": c, "s": s, "c1": c1, "s1": s1, "f": c["faults"], "f1": c1["faults"],
        "srv": srv, "srv1": srv1, "rust_sdk": rust_sdk,
        "disk_max": max(v["disk_growth_gib"] for x in (srv, srv1) for v in x["per_node"].values()),
        "issues_sentence_long": issues["sentence_long"],
        "issues_analysed": issues["analysed"], "issues_on_topic": issues["on_topic"],
    }
    # the subtitle and the problem section must quote the same two totals
    assert f"about {issues['on_topic']:,} of them" in issues["sentence_long"]
    assert issues["analysed"] == issues["github"]["unique"] + issues["hackernews"]["unique"]
    tpl = (HERE / "cloud" / "README.template.md").read_text()
    out = re.sub(r"\{\{(.+?)\}\}", lambda m: str(eval(m.group(1), dict(ns))), tpl)
    (HERE / "README.md").write_text(out)
    print(f"README.md written, {len(re.findall(r'{{', out))} placeholders left")


if __name__ == "__main__":
    main()
