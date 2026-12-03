"""Price-aware decision: match, review or leave out, by expected value under the live prices."""

from __future__ import annotations

from . import config


class Policy:
    def __init__(self, prices: dict | None):
        p = dict(config.DEFAULT_PRICES)
        for k, v in (prices or {}).items():
            try:
                p[k] = float(v)
            except (TypeError, ValueError):
                continue
        self.prices = p

    def expected_values(self, prob: float) -> dict[str, float]:
        p = self.prices
        return {
            "match": prob * p["correct_match"] + (1 - prob) * p["wrong_match"],
            "review": p["review"] + prob * p["review_was_right_bonus"],
            "skip": 0.0,
        }

    def decide(self, prob: float) -> str:
        ev = self.expected_values(prob)
        return max(("match", "review", "skip"), key=lambda k: (ev[k], k == "skip"))
