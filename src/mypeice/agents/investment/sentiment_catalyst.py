from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.event_collector import EventCollector
from mypeice.agents.investment.sentiment_models import CatalystSignal
from mypeice.agents.investment.sentiment_universe import FULL_TRADABLE_UNIVERSE

_NEWS_TYPES = frozenset({"general_news", "product_launch", "competition",
                         "supply_chain", "litigation", "regulation"})
_ANALYST_TYPES = frozenset({"analyst_price_target", "analyst_rating"})
_EARNINGS_TYPES = frozenset({"earnings"})
_INSIDER_TYPES = frozenset({"insider_trade", "sec_filing"})


class CatalystScanner:
    """Layer 2 — detects stocks with abnormal information flow.

    Run at 08:15 ET. Uses EventCollector + EventClassifier for news,
    SEC filings, analyst events, and earnings. No social API: social
    activity spike is proxied from (news + insider + analyst) event volume.
    """

    def __init__(
        self,
        collector: Any | None = None,
        classifier: Any | None = None,
        universe: list[str] | None = None,
    ) -> None:
        self._collector = collector or EventCollector(
            core_tickers=FULL_TRADABLE_UNIVERSE,
            watchlist_tickers=[],
        )
        self._classifier = classifier or EventClassifier()
        self._universe = universe or FULL_TRADABLE_UNIVERSE

    def scan(
        self,
        universe: list[str] | None = None,
        as_of: str | None = None,
    ) -> list[CatalystSignal]:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        tickers = universe or self._universe
        raw = self._collector.collect_all()
        classified = self._classifier.classify_many(raw)
        return [_score_ticker_events(t, classified, as_of=today) for t in tickers]


def _score_ticker_events(
    ticker: str,
    events: list[dict[str, Any]],
    as_of: str = "",
) -> CatalystSignal:
    ticker_events = [e for e in events if ticker in e.get("affected_tickers", [])]

    news_count = sum(1 for e in ticker_events if e.get("event_type") in _NEWS_TYPES)
    analyst_count = sum(1 for e in ticker_events if e.get("event_type") in _ANALYST_TYPES)
    earnings_count = sum(1 for e in ticker_events if e.get("event_type") in _EARNINGS_TYPES)
    insider_count = sum(1 for e in ticker_events if e.get("event_type") in _INSIDER_TYPES)

    news_intensity = min(3, news_count)
    analyst_intensity = min(3, analyst_count)
    earnings_surprise_prob = min(3, earnings_count)
    social_activity_spike = min(3, (news_count + insider_count + analyst_count) // 2)

    score = _compute_catalyst_score(
        news_intensity, analyst_intensity, earnings_surprise_prob, social_activity_spike,
    )
    reason = _build_reason(ticker_events[:3])
    return CatalystSignal(
        ticker=ticker,
        as_of=as_of,
        catalyst_score=score,
        reason=reason,
        news_intensity=news_intensity,
        analyst_intensity=analyst_intensity,
        earnings_surprise_prob=earnings_surprise_prob,
        social_activity_spike=social_activity_spike,
    )


def _compute_catalyst_score(n: int, a: int, e: int, s: int) -> int:
    total = n + a + e + s
    return min(100, round(total / 12 * 100))


def _build_reason(events: list[dict[str, Any]]) -> str:
    headlines = [e.get("headline", "") for e in events if e.get("headline")]
    return "; ".join(headlines[:3]) if headlines else "no catalyst detected"
