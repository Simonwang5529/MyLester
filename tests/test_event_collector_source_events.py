from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_collector import EventCollector


class RecordingEventCollector(EventCollector):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.ticker_news_calls: list[tuple[str, str]] = []

    def _collect_ticker_news_tracked(
        self, ticker: str, tier: str
    ) -> tuple[list[dict[str, Any]], str]:
        self.ticker_news_calls.append((ticker, tier))
        return [], "empty"

    def _collect_theme_news(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        return [], {}

    def _collect_earnings_events(self) -> tuple[list[dict[str, Any]], str]:
        return [], "empty"

    def _collect_edgar_signals(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        return [], {}

    def _collect_specialized_rss(
        self,
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        return [], {}


def test_fetch_all_collects_source_event_ticker_news_even_when_not_held() -> None:
    collector = RecordingEventCollector(
        core_tickers=["QQQ"],
        watchlist_tickers=[],
        source_event_tickers=["AVGO"],
    )

    collector._fetch_all()

    assert ("QQQ", "core") in collector.ticker_news_calls
    assert ("AVGO", "source_event") in collector.ticker_news_calls
    assert collector.coverage_report["per_source"]["source_event:AVGO"]["tier"] == "source_event"


def test_source_event_news_skips_tickers_already_collected_as_core_or_watchlist() -> None:
    collector = RecordingEventCollector(
        core_tickers=["NVDA"],
        watchlist_tickers=["ALAB"],
        source_event_tickers=["NVDA", "ALAB", "AVGO"],
    )

    collector._fetch_all()

    assert collector.ticker_news_calls.count(("NVDA", "core")) == 1
    assert collector.ticker_news_calls.count(("ALAB", "watchlist")) == 1
    assert ("AVGO", "source_event") in collector.ticker_news_calls
    assert ("NVDA", "source_event") not in collector.ticker_news_calls
    assert ("ALAB", "source_event") not in collector.ticker_news_calls


def test_earnings_tickers_include_source_event_universe() -> None:
    collector = EventCollector(
        core_tickers=["QQQ"],
        watchlist_tickers=[],
        source_event_tickers=["AVGO", "NVDA"],
    )

    assert collector._earnings_tickers() == ["QQQ", "AVGO", "NVDA"]


def test_edgar_watched_tickers_include_source_event_universe() -> None:
    collector = EventCollector(
        core_tickers=["QQQ"],
        watchlist_tickers=["ALAB"],
        source_event_tickers=["AVGO", "NVDA"],
    )

    assert collector._edgar_watched_tickers() == ["QQQ", "ALAB", "AVGO", "NVDA"]
