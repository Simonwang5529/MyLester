from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class ProductLaunchAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        result = super().analyze(event, context)
        result.update(
            {
                "money_type": "corp",
                "time_horizon": "1-2w",
                "trade_quality": "watch_for_adoption_evidence",
                "market_interpretation": "Product news matters only if it changes demand, pricing, or competitive positioning.",
                "invalidators": [
                    "Launch has no customer, revenue, or adoption evidence.",
                    "Competitors match the announcement quickly.",
                ],
            }
        )
        return result
