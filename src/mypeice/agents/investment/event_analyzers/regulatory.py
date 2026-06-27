from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class RegulatoryAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        result = super().analyze(event, context)
        result.update(
            {
                "money_type": "institutional",
                "time_horizon": "1-3m",
                "trade_quality": "risk_watch",
                "market_interpretation": "Regulatory action can change permissible revenue, supply, or valuation multiples; avoid treating it as ordinary news.",
                "invalidators": [
                    "Rule is delayed, narrowed, or reversed.",
                    "Affected companies quantify immaterial exposure.",
                ],
            }
        )
        return result
