from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class SecFilingAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        result = super().analyze(event, context)
        event_type = str(event.get("event_type") or "")
        dilution_risk = event_type == "shelf_offering" or "shelf" in str(event.get("title") or "").lower()
        result.update(
            {
                "money_type": "corp",
                "time_horizon": "1-2w" if dilution_risk else "1-3m",
                "trade_quality": "risk_watch" if dilution_risk else "read_before_trade",
                "market_interpretation": (
                    "Shelf or offering language raises dilution/financing risk."
                    if dilution_risk
                    else "SEC filing requires document-level review before assigning trade impact."
                ),
                "invalidators": [
                    "Filing proves administrative with no economic change.",
                    "Company clarifies no near-term issuance or material risk.",
                ],
            }
        )
        return result
