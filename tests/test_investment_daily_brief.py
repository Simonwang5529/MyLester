from __future__ import annotations

from pathlib import Path
from typing import Any

from mypeice.agents.investment.daily_brief import DailyBriefService
from mypeice.agents.investment.email_digest import EmailDigestService
from mypeice.agents.investment.storage import InvestmentStore


class StubEventCollector:
    def collect_all(self) -> list[dict[str, Any]]:
        return [
            {
                "title": "Nvidia analyst raises price target after Blackwell demand",
                "source": "Reuters",
                "url": "https://example.com/nvda-target",
                "published_at": "2026-05-31T13:00:00+00:00",
                "summary": "Analyst cites strong AI chip demand.",
                "sentiment": "bullish",
                "primary_ticker": "NVDA",
                "collection_source": "ticker_rss",
            },
            {
                "title": "Fed rate decision approaches as Treasury yields rise",
                "source": "Google News",
                "url": "https://example.com/fed-rates",
                "published_at": "2026-05-31T12:00:00+00:00",
                "summary": "Macro rate event may affect growth stocks.",
                "sentiment": "neutral",
                "primary_ticker": None,
                "collection_source": "sector_rss",
                "sector_theme": "macro_rates",
            },
            {
                "title": "Alphabet antitrust lawsuit update",
                "source": "MarketWatch",
                "url": "https://example.com/googl-antitrust",
                "published_at": "2026-05-31T11:00:00+00:00",
                "summary": "Regulatory pressure remains active.",
                "sentiment": "bearish",
                "primary_ticker": "GOOGL",
                "collection_source": "ticker_rss",
            },
        ]


class StubPriceProvider:
    def get_current_price(self, ticker: str) -> dict[str, Any]:
        return {"ticker": ticker.upper(), "price": 100.0}

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        return [
            {"ticker": ticker.upper(), "date": "2026-01-01", "close": 100.0},
            {"ticker": ticker.upper(), "date": "2026-01-02", "close": 101.0},
            {"ticker": ticker.upper(), "date": "2026-01-03", "close": 100.5},
            {"ticker": ticker.upper(), "date": "2026-01-04", "close": 102.0},
            {"ticker": ticker.upper(), "date": "2026-01-05", "close": 101.5},
            {"ticker": ticker.upper(), "date": "2026-01-06", "close": 103.0},
            {"ticker": ticker.upper(), "date": "2026-01-07", "close": 102.5},
            {"ticker": ticker.upper(), "date": "2026-01-08", "close": 104.0},
            {"ticker": ticker.upper(), "date": "2026-01-09", "close": 103.5},
            {"ticker": ticker.upper(), "date": "2026-01-10", "close": 105.0},
            {"ticker": ticker.upper(), "date": "2026-01-11", "close": 104.5},
            {"ticker": ticker.upper(), "date": "2026-01-12", "close": 106.0},
            {"ticker": ticker.upper(), "date": "2026-01-13", "close": 105.5},
            {"ticker": ticker.upper(), "date": "2026-01-14", "close": 107.0},
            {"ticker": ticker.upper(), "date": "2026-01-15", "close": 106.5},
            {"ticker": ticker.upper(), "date": "2026-01-16", "close": 108.0},
            {"ticker": ticker.upper(), "date": "2026-01-17", "close": 107.5},
            {"ticker": ticker.upper(), "date": "2026-01-18", "close": 109.0},
            {"ticker": ticker.upper(), "date": "2026-01-19", "close": 108.5},
            {"ticker": ticker.upper(), "date": "2026-01-20", "close": 110.0},
            {"ticker": ticker.upper(), "date": "2026-01-21", "close": 109.5},
            {"ticker": ticker.upper(), "date": "2026-01-22", "close": 111.0},
            {"ticker": ticker.upper(), "date": "2026-01-23", "close": 110.5},
            {"ticker": ticker.upper(), "date": "2026-01-24", "close": 112.0},
            {"ticker": ticker.upper(), "date": "2026-01-25", "close": 111.5},
            {"ticker": ticker.upper(), "date": "2026-01-26", "close": 113.0},
            {"ticker": ticker.upper(), "date": "2026-01-27", "close": 112.5},
            {"ticker": ticker.upper(), "date": "2026-01-28", "close": 114.0},
            {"ticker": ticker.upper(), "date": "2026-01-29", "close": 113.5},
            {"ticker": ticker.upper(), "date": "2026-01-30", "close": 115.0},
            {"ticker": ticker.upper(), "date": "2026-01-31", "close": 114.5},
        ]


def _portfolio_summary() -> dict[str, Any]:
    return {
        "total_value": 40000,
        "total_pnl": 3000,
        "total_pnl_pct": 8.1,
        "top_performer": "NVDA",
        "worst_performer": "GOOGL",
        "positions": [
            {
                "ticker": "QQQ",
                "current_value": 22000,
                "current_price": 550,
                "pnl_pct": 4.0,
            },
            {
                "ticker": "NVDA",
                "current_value": 6000,
                "current_price": 200,
                "pnl_pct": 12.0,
            },
            {
                "ticker": "MSFT",
                "current_value": 7000,
                "current_price": 460,
                "pnl_pct": 5.0,
            },
            {
                "ticker": "GOOGL",
                "current_value": 5000,
                "current_price": 180,
                "pnl_pct": -2.0,
            },
        ],
    }


def test_daily_brief_generates_saves_events_and_impacts(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "brief.sqlite3")
    service = DailyBriefService(store=store, collector=StubEventCollector())  # type: ignore[arg-type]

    brief = service.generate(
        portfolio_summary=_portfolio_summary(),
        allocation_plan={"buy_plan": [{"ticker": "NVDA", "amount": 1000}]},
        top_n=5,
    )

    assert brief["default_action"] in {"hold", "caution", "deploy_cash", "reduce_risk"}
    assert brief["total_events_scanned"] == 3
    assert len(brief["top_events"]) == 3
    assert any(event["event_type"] == "macro_rates" for event in brief["top_events"])
    assert any(
        impact["ticker"] == "NVDA"
        for event in brief["top_events"]
        for impact in event["ticker_impacts"]
    )

    latest = service.get_latest()
    assert latest is not None
    assert latest["allocation_json"]["buy_plan"][0]["ticker"] == "NVDA"

    with store.connect() as conn:
        event_count = conn.execute("SELECT COUNT(*) AS n FROM market_events").fetchone()["n"]
        impact_count = conn.execute("SELECT COUNT(*) AS n FROM event_impacts").fetchone()["n"]
    assert event_count == 3
    assert impact_count >= 3


def test_daily_email_includes_market_events_section() -> None:
    service = EmailDigestService()
    daily_brief = {
        "default_action": "caution",
        "top_events": [
            {
                "title": "GOOGL antitrust headline",
                "url": "https://example.com/googl",
                "event_type": "regulation",
                "direction": "bearish",
                "impact_score": 66,
                "affected_tickers": ["GOOGL", "QQQ"],
                "ticker_impacts": [
                    {
                        "ticker": "GOOGL",
                        "recommended_action": "set_alert",
                        "reason": "Regulatory event affecting GOOGL.",
                    }
                ],
            }
        ],
        "suggested_alerts": [
            {
                "ticker": "GOOGL",
                "condition": "below",
                "suggested_alert_price": 171,
                "reason": "Regulatory event affecting GOOGL.",
            }
        ],
    }

    _, html = service._build_email(  # noqa: SLF001
        _portfolio_summary(),
        [],
        None,
        {"buy_plan": [], "risk_flags": [], "recommendation": "Hold cash."},
        daily_brief,
        None,
    )

    assert "Market Events" in html
    assert "GOOGL antitrust headline" in html
    assert "Today's default action" in html


def test_email_digest_includes_broker_snapshot() -> None:
    service = EmailDigestService()
    _, html = service._build_email(  # noqa: SLF001
        _portfolio_summary(),
        [],
        None,
        {"buy_plan": [], "risk_flags": [], "recommendation": "Hold cash."},
        None,
        {
            "status": {
                "broker": "schwab",
                "connected": True,
                "positions_count": 4,
                "last_synced_at": "2026-05-31T20:00:00+00:00",
            },
            "balance": {"cash_available": 1250.32, "buying_power": 1250.32},
            "sync": {"status": "completed"},
        },
    )

    assert "Broker Account Snapshot" in html
    assert "$1,250.32" in html
    assert "Trading disabled" in html


def test_allocation_zero_budget_does_not_emit_buy_plan() -> None:
    from mypeice.agents.investment import AllocationService, OptimizationService

    service = AllocationService(
        price_service=StubPriceProvider(),
        optimization_service=OptimizationService(price_provider=StubPriceProvider()),
    )
    result = service.recommend_allocation(_portfolio_summary(), cash_available=0)

    assert result["cash_available"] == 0
    assert result["cash_deployed"] == 0
    assert result["buy_plan"] == []
    assert result["total_buy_needed_to_target"] > 0
