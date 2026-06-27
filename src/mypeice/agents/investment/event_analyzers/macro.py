from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class MacroAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        result = super().analyze(event, context)
        result.update(
            {
                "money_type": "institutional",
                "time_horizon": "1-3m",
                "trade_quality": "index_regime_watch",
                "market_interpretation": "Macro release affects discount-rate and risk-appetite assumptions across the book.",
                "invalidators": [
                    "Bond yields and index reaction contradict the headline read.",
                    "Fed speakers reframe the release within the same session.",
                ],
            }
        )
        return result
