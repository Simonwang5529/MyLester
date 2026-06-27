from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.analyst_rating import AnalystRatingAnalyzer
from mypeice.agents.investment.event_analyzers.base import EventAnalyzer, GenericEventAnalyzer
from mypeice.agents.investment.event_analyzers.earnings import EarningsAnalyzer
from mypeice.agents.investment.event_analyzers.insider import InsiderAnalyzer
from mypeice.agents.investment.event_analyzers.macro import MacroAnalyzer
from mypeice.agents.investment.event_analyzers.product_launch import ProductLaunchAnalyzer
from mypeice.agents.investment.event_analyzers.regulatory import RegulatoryAnalyzer
from mypeice.agents.investment.event_analyzers.sec_filing import SecFilingAnalyzer
from mypeice.agents.investment.event_analyzers.social_sentiment import SocialSentimentAnalyzer


_GENERIC = GenericEventAnalyzer()
_ANALYZERS: dict[str, EventAnalyzer] = {
    "earnings_report": EarningsAnalyzer(),
    "earnings_guidance": EarningsAnalyzer(),
    "earnings": EarningsAnalyzer(),
    "analyst_rating": AnalystRatingAnalyzer(),
    "price_target_change": AnalystRatingAnalyzer(),
    "analyst_price_target": AnalystRatingAnalyzer(),
    "sec_filing": SecFilingAnalyzer(),
    "shelf_offering": SecFilingAnalyzer(),
    "insider_buy": InsiderAnalyzer(),
    "insider_sell": InsiderAnalyzer(),
    "macro_release": MacroAnalyzer(),
    "fed_speech": MacroAnalyzer(),
    "macro_rates": MacroAnalyzer(),
    "macro_inflation": MacroAnalyzer(),
    "macro_jobs": MacroAnalyzer(),
    "regulatory_action": RegulatoryAnalyzer(),
    "regulation": RegulatoryAnalyzer(),
    "product_launch": ProductLaunchAnalyzer(),
    "customer_win": ProductLaunchAnalyzer(),
    "social_sentiment_spike": SocialSentimentAnalyzer(),
    "price_reaction_anomaly": SocialSentimentAnalyzer(),
}


def analyzer_for(event_type: str) -> EventAnalyzer:
    return _ANALYZERS.get(event_type, _GENERIC)


def analyze_event(event: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    event_type = str(event.get("event_type") or event.get("canonical_event_type") or "general_news")
    return analyzer_for(event_type).analyze(event, context or {})
