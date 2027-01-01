"""Keep candidate latency separate from the aggregate request stream."""

import math
from dataclasses import dataclass, field

from scripts.soak import percentile


@dataclass
class Stage:
    target: str
    percent: int
    candidate: list[float] = field(default_factory=list, init=False)
    original: list[float] = field(default_factory=list, init=False)

    def __post_init__(self):
        if self.target not in ("blue", "green") or self.percent not in (
            10,
            25,
            50,
            100,
        ):
            raise ValueError("Invalid canary stage")

    def add(self, slot, latency):
        if slot not in ("blue", "green"):
            raise ValueError("Unknown upstream")
        (self.candidate if slot == self.target else self.original).append(latency)

    def metrics(self):
        n = len(self.candidate)
        total = n + len(self.original)
        return {
            "target_percent": self.percent,
            "actual_percent": round(100 * n / total, 2) if total else 0,
            "candidate_count": n,
            "original_count": len(self.original),
            "candidate_p95_ms": percentile(self.candidate.copy(), 0.95),
        }

    def validate(self):
        n = len(self.candidate)
        total = n + len(self.original)
        if n < 20:
            raise ValueError("Too few candidate responses")
        # Four binomial standard deviations allow random request routing.
        p = self.percent / 100
        if abs(n - total * p) > 4 * math.sqrt(total * p * (1 - p)):
            raise ValueError("Unexpected canary traffic share")
