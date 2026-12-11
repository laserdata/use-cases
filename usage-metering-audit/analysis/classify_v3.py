"""Hand classification of the 378 noise-filtered GitHub title matches (github_issue_urls_v2.json
after filter_v2.py's NOISE pattern). Every title was read by hand on 2026-12-03 and given one class:

  P  a producer re-send or retry stores a record twice, or the producer-side dedup that should stop it fails
  C  a consumer receives or processes records again after a restart, rebalance, resume, ack or redelivery
  D  duplicate records reported with no cause named in the title (delivery or storage)
  R  reading past records back: seek, offset-by-timestamp lookup, rewind, replay of data (bugs and missing support)
  X  not about the problem: internal duplication (configs, classes, routes, metrics, logs), idempotent APIs,
     idempotent-producer bugs that are not about duplicates (hangs, epochs, latency), redelivery counters and
     backoff, internal log replay, seek-to-end, message loss, backport copies of an issue already counted

Issues are deduplicated by URL (a URL matched by several queries counts once); backports of the same
issue (e.g. "[v23.1.x] ...") are classed X so the original is counted once.
Output: github_classified_v3.json (counts + the classified list, ids/URLs/titles only).
"""
import json, re
from pathlib import Path

HERE = Path(__file__).parent
CLASSES = {  # index in the filtered list (order of github_issue_urls_v2.json) -> class; every other index is X
    "P": [0, 8, 24, 39, 42, 49, 86, 112, 114, 126, 129, 131, 133, 142, 157, 164, 212, 217, 218],
    "C": [2, 4, 9, 10, 11, 29, 41, 51, 55, 56, 117, 118, 119, 122, 124, 132, 149, 154, 156, 158, 159, 172, 173,
          174, 176, 177, 183, 186, 190, 232, 244, 247, 248, 251, 253, 292, 293, 294, 313, 322],
    "D": [3, 6, 7, 30, 52, 83, 116, 127, 153, 160, 166, 210, 214, 220, 222, 225, 226, 227, 228, 229, 230, 231,
          237, 241, 246],
    "R": [258, 260, 261, 262, 263, 266, 267, 268, 269, 270, 271, 272, 273, 275, 276, 277, 278, 279, 280, 281, 282,
          283, 285, 286, 287, 288, 289, 290, 291, 295, 296, 297, 298, 299, 300, 301, 302, 303, 304, 305, 306, 307,
          308, 309, 310, 311, 312, 314, 315, 316, 317, 318, 319, 320, 321, 330, 331, 332, 333, 340, 341, 342, 343,
          344, 345, 346, 347, 348, 349, 350, 351, 352, 353, 354, 356, 357, 358, 359, 360, 361, 362, 363, 364, 365,
          366, 367, 368, 369, 370, 371, 372, 375, 376],
}

u = json.loads((HERE / "github_issue_urls_v2.json").read_text())
noise = re.compile(json.loads((HERE / "github_counts_v2_filtered.json").read_text())["noise_pattern"], re.I)
kept = [(url, v["title"].strip()) for url, v in u.items() if not noise.search(v["title"])]
cls = {i: k for k, ids in CLASSES.items() for i in ids}
assert len(cls) == sum(len(v) for v in CLASSES.values()), "an index is in two classes"
rows = [{"i": i, "url": url, "title": t, "class": cls.get(i, "X")} for i, (url, t) in enumerate(kept)]
counts = {k: sum(1 for r in rows if r["class"] == k) for k in "PCDRX"}
dup = counts["P"] + counts["C"] + counts["D"]
out = {"method": __doc__.strip(), "title_matches_deduped": len(u), "after_noise_filter": len(kept),
       "counts": counts, "on_topic": dup + counts["R"], "duplicates_on_topic": dup, "replay_on_topic": counts["R"],
       "issues": rows}
(HERE / "github_classified_v3.json").write_text(json.dumps(out, indent=1))
print({k: v for k, v in out.items() if k not in ("issues", "method")})
