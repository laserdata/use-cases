"""A small mergeable latency histogram: buckets 1% wide, so p99 and p99.9 read from it are within
1% of the exact value, and histograms from several reader processes add up exactly."""
from __future__ import annotations

import math

_STEP = math.log(1.01)
_FLOOR = 0.01  # ms; anything faster lands in bucket 0


def bucket(ms: float) -> int:
    return 0 if ms <= _FLOOR else int(math.log(ms / _FLOOR) / _STEP) + 1


def upper(b: int) -> float:
    return _FLOOR * math.exp(b * _STEP)


class Hist:
    def __init__(self, counts: dict | None = None, mx: float = 0.0):
        self.counts: dict[int, int] = {int(k): v for k, v in (counts or {}).items()}
        self.max = mx

    def add(self, ms: float) -> None:
        b = bucket(ms)
        self.counts[b] = self.counts.get(b, 0) + 1
        if ms > self.max:
            self.max = ms

    def merge(self, other: "Hist") -> None:
        for b, n in other.counts.items():
            self.counts[b] = self.counts.get(b, 0) + n
        self.max = max(self.max, other.max)

    @property
    def n(self) -> int:
        return sum(self.counts.values())

    def pct(self, q: float) -> float | None:
        total = self.n
        if not total:
            return None
        rank, seen = math.ceil(q * total), 0
        for b in sorted(self.counts):
            seen += self.counts[b]
            if seen >= rank:
                return min(upper(b), self.max)
        return self.max

    def summary(self) -> dict:
        r = lambda v: None if v is None else round(v, 2)
        return {"n": self.n, "p50": r(self.pct(0.5)), "p99": r(self.pct(0.99)),
                "p999": r(self.pct(0.999)), "max": r(self.max)}

    def to_json(self) -> dict:
        return {"counts": self.counts, "max": self.max}

    @classmethod
    def from_json(cls, d: dict) -> "Hist":
        return cls(d["counts"], d["max"])
