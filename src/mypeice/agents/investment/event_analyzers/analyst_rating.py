from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class AnalystRatingAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        result = super().analyze(event, context)
        direction = str(event.get("direction") or "neutral")
        result.update(
            {
                "money_type": "institutional",
                "time_horizon": "1-2w",
                "trade_quality": "watch_for_confirmation" if direction == "bullish" else "risk_watch",
                "market_interpretation": "Analyst action can move fast money first; durability depends on second-day confirmation.",
                "invalidators": [
                    "Price gives back the analyst move within two sessions.",
                    "A second analyst publishes a contradictory view.",
                ],
            }
        )
        return result
