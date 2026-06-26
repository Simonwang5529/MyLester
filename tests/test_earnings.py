from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from mypeice.agents.investment.earnings import EarningsService, _next_earnings_date
from mypeice.agents.investment.event_collector import EventCollector


class StubEarningsService:
    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self.rows = rows
        self.calls: list[str] = []

    def get_earnings_date(self, ticker: str) -> dict[str, Any]:
        symbol = ticker.upper()
        self.calls.append(symbol)
        return self.rows.get(
            symbol,
            {"ticker": symbol, "next_earnings": None, "days_until": None},
        )


def test_next_earnings_date_handles_yfinance_calendar_list() -> None:
    today = date(2026, 6, 1)

    result = _next_earnings_date(
        [date(2026, 8, 26), date(2026, 7, 29)],
        today,
    )

    assert result == date(2026, 7, 29)


def test_next_earnings_date_falls_back_to_recent_past_date() -> None:
    today = date(2026, 6, 1)

    result = _next_earnings_date(
        [date(2026, 5, 20), date(2026, 4, 15)],
        today,
    )

    assert result == date(2026, 5, 20)


def test_format_earnings_accepts_injected_today() -> None:
    result = EarningsService._format_earnings(
        "NVDA",
        "2026-06-04",
        today=date(2026, 6, 1),
    )

    assert result == {
        "ticker": "NVDA",
        "asset_type": "stock",
        "next_earnings": "2026-06-04",
        "days_until": 3,
        "urgency": "imminent",
        "days_since_last_earnings": None,
    }


def test_format_earnings_includes_days_since_last_earnings() -> None:
    result = EarningsService._format_earnings(
        "NVDA",
        "2026-08-26",
        today=date(2026, 6, 1),
        days_since_last_earnings=5,
    )

    assert result["days_since_last_earnings"] == 5


def test_get_earnings_date_skips_etf_lookup(monkeypatch) -> None:
    service = EarningsService()
    monkeypatch.setattr(service, "get_asset_type", lambda ticker: "etf")

    result = service.get_earnings_date("QQQ")

    assert result["ticker"] == "QQQ"
    assert result["asset_type"] == "etf"
    assert result["skip_earnings"] is True
    assert result["next_earnings"] is None


def test_event_collector_reuses_earnings_service_and_window() -> None:
    stub = StubEarningsService(
        {
            "NVDA": {
                "ticker": "NVDA",
                "next_earnings": "2026-06-04",
                "days_until": 3,
                "urgency": "imminent",
            },
            "MSFT": {
                "ticker": "MSFT",
                "next_earnings": "2026-07-29",
                "days_until": 58,
                "urgency": "upcoming",
            },
        }
    )
    collector = EventCollector(
        core_tickers=["NVDA", "MSFT"],
        watchlist_tickers=[],
        source_event_tickers=[],
        earnings_window_days=7,
        earnings_service=stub,  # type: ignore[arg-type]
    )

    events, status = collector._collect_earnings_events()

    assert status == "ok"
    assert stub.calls == ["NVDA", "MSFT"]
    assert len(events) == 1
    assert events[0]["primary_ticker"] == "NVDA"
    assert events[0]["collection_source"] == "earnings_calendar"
    assert events[0]["earnings_days_delta"] == 3


def test_event_collector_earnings_window_is_configurable() -> None:
    stub = StubEarningsService(
        {
            "MSFT": {
                "ticker": "MSFT",
                "next_earnings": "2026-07-29",
                "days_until": 58,
                "urgency": "upcoming",
            },
        }
    )
    collector = EventCollector(
        core_tickers=["MSFT"],
        watchlist_tickers=[],
        source_event_tickers=[],
        earnings_window_days=60,
        earnings_service=stub,  # type: ignore[arg-type]
    )

    events, status = collector._collect_earnings_events()

    assert status == "ok"
    assert len(events) == 1
    assert "58 days away" in events[0]["summary"]


def test_event_collector_earnings_includes_source_event_tickers() -> None:
    stub = StubEarningsService(
        {
            "QQQ": {
                "ticker": "QQQ",
                "next_earnings": None,
                "days_until": None,
            },
            "AVGO": {
                "ticker": "AVGO",
                "next_earnings": "2026-06-03",
                "days_until": -1,
                "urgency": "reported",
            },
        }
    )
    collector = EventCollector(
        core_tickers=["QQQ"],
        watchlist_tickers=[],
        source_event_tickers=["AVGO"],
        earnings_window_days=7,
        earnings_service=stub,  # type: ignore[arg-type]
    )

    events, status = collector._collect_earnings_events()

    assert status == "ok"
    assert stub.calls == ["QQQ", "AVGO"]
    assert len(events) == 1
    assert events[0]["primary_ticker"] == "AVGO"
    assert events[0]["earnings_days_delta"] == -1
    assert "days ago" in events[0]["summary"]


def test_get_earnings_date_includes_days_since_last_earnings(monkeypatch) -> None:
    service = EarningsService()
    monkeypatch.setattr(service, "get_asset_type", lambda ticker: "stock")

    class StubTicker:
        calendar = {"Earnings Date": [date(2026, 8, 26)]}
        earnings_dates = pd.DataFrame(
            {"EPS Estimate": [1.0, 1.1]},
            index=pd.to_datetime(["2026-05-28", "2026-08-26"]),
        )

    class StubYF:
        @staticmethod
        def Ticker(symbol: str) -> StubTicker:
            return StubTicker()

    monkeypatch.setitem(__import__("sys").modules, "yfinance", StubYF())
    result = service.get_earnings_date("NVDA")

    assert result["next_earnings"] == "2026-08-26"
    assert result["days_since_last_earnings"] is not None
