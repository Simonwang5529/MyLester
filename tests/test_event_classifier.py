from __future__ import annotations

from mypeice.agents.investment.event_classifier import EventClassifier


def test_source_event_earnings_read_through_reaches_ai_infrastructure_candidates() -> None:
    event = EventClassifier().classify(
        {
            "title": "Broadcom Q2 earnings beat estimates and guidance improves",
            "summary": "AVGO reports strong AI custom silicon and networking demand.",
            "primary_ticker": "AVGO",
            "collection_source": "ticker_rss",
            "sentiment": "bullish",
        }
    )

    assert event["event_type"] == "earnings"
    assert "AVGO" in event["affected_tickers"]
    assert "ALAB" in event["affected_tickers"]
    assert "CRDO" in event["affected_tickers"]
    assert "QQQ" in event["affected_tickers"]


def test_general_source_event_news_does_not_expand_read_through_without_signal_type() -> None:
    event = EventClassifier().classify(
        {
            "title": "Broadcom appoints a new regional executive",
            "summary": "Routine company update.",
            "primary_ticker": "AVGO",
            "collection_source": "ticker_rss",
            "sentiment": "neutral",
        }
    )

    assert event["event_type"] == "general_news"
    assert event["affected_tickers"] == ["AVGO"]
