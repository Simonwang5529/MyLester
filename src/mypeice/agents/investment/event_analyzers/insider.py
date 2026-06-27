from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class InsiderAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        result = super().analyze(event, context)
        is_buy = str(event.get("event_type") or "") == "insider_buy"
        result.update(
            {
                "money_type": "smart_money",
                "time_horizon": "1-3m",
                "trade_quality": "constructive_watch" if is_buy else "supply_risk_watch",
                "market_interpretation": (
                    "Insider buying can signal confidence, but size and history matter."
                    if is_buy
                    else "Insider selling is supply/context risk, not automatically thesis-breaking."
                ),
                "invalidators": [
                    "Transaction size is immaterial relative to ownership.",
                    "Follow-on filing contradicts the signal.",
                ],
            }
        )
        return result
