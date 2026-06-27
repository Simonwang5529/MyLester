from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from mypeice.agents.investment.event_classifier import EventClassifier


_DETECTION_RULES: list[tuple[str, list[str]]] = [
    ("earnings_guidance", [r"\bguidance\b", r"\braises? forecast\b", r"\blowers? forecast\b"]),
    ("earnings_report", [r"\bearnings\b", r"\beps\b", r"\bquarterly results?\b", r"\bq[1-4] results?\b"]),
    ("price_target_change", [r"\bprice target\b", r"\btarget price\b", r"\braises? target\b", r"\bcuts? target\b"]),
    ("analyst_rating", [r"\bupgrad\w+\b", r"\bdowngrad\w+\b", r"\binitiates? coverage\b", r"\boutperform\b", r"\bunderperform\b"]),
    ("shelf_offering", [r"\bs-3\b", r"\bshelf offering\b", r"\bsecondary offering\b", r"\bat-the-market\b", r"\batm offering\b"]),
    ("insider_buy", [r"\binsider buy\b", r"\binsider purchase\b", r"\bform 4\b.*\bbuy\b"]),
    ("insider_sell", [r"\binsider sell\b", r"\bform 4\b.*\bsell\b"]),
    ("sec_filing", [r"\b8-k\b", r"\b10-q\b", r"\b10-k\b", r"\bsec filing\b", r"\bform 4\b"]),
    ("macro_release", [r"\bcpi\b", r"\bppi\b", r"\bpce\b", r"\bnonfarm payroll\b", r"\bjobs report\b", r"\bunemployment\b"]),
    ("fed_speech", [r"\bfed chair\b", r"\bpowell\b", r"\bfed speech\b", r"\bfomc\b"]),
    ("regulatory_action", [r"\bregulat\w+\b", r"\bexport controls?\b", r"\bexport restrictions?\b", r"\bban\b", r"\bftc\b", r"\bdoj\b"]),
    ("product_launch", [r"\blaunch\w*\b", r"\bunveil\w*\b", r"\bnew product\b", r"\bnew chip\b"]),
    ("customer_win", [r"\bcustomer win\b", r"\bcontract win\b", r"\bnew contract\b", r"\bmajor customer\b"]),
    ("competitor_move", [r"\bcompetitor\b", r"\brival\b", r"\bmarket share\b"]),
    ("social_sentiment_spike", [r"\bviral\b", r"\breddit\b", r"\bwallstreetbets\b", r"\bsocial sentiment\b"]),
    ("price_reaction_anomaly", [r"\bgaps? (up|down)\b", r"\bsells? off\b", r"\bspikes?\b", r"\bplunges?\b"]),
]


_DEEP_ANALYSIS_TYPES = {
    "earnings_report",
    "earnings_guidance",
    "analyst_rating",
    "price_target_change",
    "sec_filing",
    "insider_buy",
    "insider_sell",
    "shelf_offering",
    "macro_release",
    "fed_speech",
    "regulatory_action",
    "product_launch",
    "customer_win",
    "competitor_move",
    "social_sentiment_spike",
    "price_reaction_anomaly",
}


class EventDetector:
    """Split raw observations into typed world events before deeper analysis."""

    def __init__(self, classifier: EventClassifier | None = None) -> None:
        self._classifier = classifier or EventClassifier()

    def detect(self, observation: dict[str, Any]) -> dict[str, Any]:
        text = _combined_text(observation)
        event_type = _detect_event_type(text)
        classified = self._classifier.classify(observation)
        affected = list(classified.get("affected_tickers") or [])
        direct_ticker = _direct_ticker(observation, affected)
        theme = str(observation.get("sector_theme") or observation.get("theme") or "")
        return {
            "event_type": event_type,
            "canonical_event_type": classified.get("event_type") or "general_news",
            "direct_ticker": direct_ticker,
            "affected_tickers": affected,
            "theme": _theme_label(theme, text),
            "requires_deep_analysis": event_type in _DEEP_ANALYSIS_TYPES,
            "time_sensitivity": _time_sensitivity(event_type),
            "market_session": _market_session(observation),
            "direction": classified.get("direction") or "neutral",
            "confidence": classified.get("confidence") or "low",
        }


def _detect_event_type(text: str) -> str:
    lower = text.lower()
    for event_type, patterns in _DETECTION_RULES:
        if any(re.search(pattern, lower) for pattern in patterns):
            return event_type
    return "general_news"


def _combined_text(observation: dict[str, Any]) -> str:
    return " ".join(
        str(observation.get(key) or "")
        for key in ("title", "summary", "raw_text", "description")
    )


def _direct_ticker(observation: dict[str, Any], affected: list[str]) -> str:
    for key in ("direct_ticker", "primary_ticker", "ticker"):
        ticker = str(observation.get(key) or "").upper()
        if ticker:
            return ticker
    return affected[0] if affected else ""


def _theme_label(theme: str, text: str) -> str:
    if theme:
        return theme
    lower = text.lower()
    if any(term in lower for term in ("ai", "gpu", "data center", "semiconductor", "chip")):
        return "AI Infrastructure"
    if any(term in lower for term in ("fed", "cpi", "ppi", "inflation", "rates")):
        return "Macro"
    return ""


def _time_sensitivity(event_type: str) -> str:
    if event_type in {"earnings_report", "earnings_guidance", "price_reaction_anomaly", "macro_release", "fed_speech"}:
        return "high"
    if event_type in {"analyst_rating", "price_target_change", "shelf_offering", "regulatory_action",
                      "insider_buy", "insider_sell"}:
        return "medium"
    return "low"


def _market_session(observation: dict[str, Any]) -> str:
    explicit = str(observation.get("market_session") or "").lower()
    if explicit in {"pre_market", "premarket", "regular", "after_hours"}:
        return "pre_market" if explicit == "premarket" else explicit
    published = str(observation.get("published_at") or observation.get("published") or "")
    try:
        hour = datetime.fromisoformat(published.replace("Z", "+00:00")).hour
    except ValueError:
        return "unknown"
    if hour < 13:
        return "pre_market"
    if hour >= 20:
        return "after_hours"
    return "regular"
