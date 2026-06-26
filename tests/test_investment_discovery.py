from __future__ import annotations

from mypeice.agents.investment.discovery import (
    EMOTION_DYNAMIC_UNIVERSE,
    MarketDiscoveryService,
    _deduplicate,
    _interleaved_emotion_dynamic_universe,
    _valid_ticker,
)


def test_valid_ticker_filters_noise_words_and_short_strings() -> None:
    assert _valid_ticker("IONQ") is True
    assert _valid_ticker("AI") is False
    assert _valid_ticker("A") is False
    assert _valid_ticker("NVDA1") is False
    assert _valid_ticker("NASDAQ") is False


def test_deduplicate_handles_duplicates_and_max_cap() -> None:
    result = _deduplicate([" nvda ", "NVDA", "IONQ", "RKLB"], max_tickers=2)

    assert result == ["NVDA", "IONQ"]


def test_build_universe_falls_back_to_seed_when_network_sources_fail(monkeypatch) -> None:
    service = MarketDiscoveryService()
    monkeypatch.setattr(service, "_fetch_yfinance_screener", lambda: [])
    monkeypatch.setattr(service, "_fetch_yahoo_trending_rss", lambda: [])
    monkeypatch.setattr(service, "_extract_tickers_from_news_rss", lambda *args, **kwargs: [])

    universe = service.build_universe(max_tickers=6)

    assert universe == _interleaved_emotion_dynamic_universe()[:6]


def test_emotion_dynamic_universe_spans_non_ai_momentum_domains() -> None:
    universe = set(EMOTION_DYNAMIC_UNIVERSE)

    assert {"MRVL", "CRDO", "ANET"} <= universe
    assert {"VKTX", "RXRX", "BEAM"} <= universe
    assert {"COIN", "MSTR", "IREN"} <= universe
    assert {"RKLB", "IONQ", "OKLO"} <= universe
