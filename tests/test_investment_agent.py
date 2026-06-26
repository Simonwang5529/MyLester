from __future__ import annotations

import inspect
import pathlib
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from mypeice.agents.investment import (
    AllocationService,
    EntryTimingService,
    OptimizationService,
    PortfolioService,
    ReportService,
    calculate_capital_gains_tax,
    calculate_dividend_tax,
    calculate_hypothetical,
    calculate_trade_pnl,
    generate_nra_tax_summary,
    project_future_value,
    project_to_goal,
)
from mypeice.agents.investment.broker_integration import BrokerIntegrationAgent
from mypeice.agents.investment.brokers.mock import _ACCOUNT_HASH, MockBrokerClient
from mypeice.agents.investment.brokers.schwab import SchwabBrokerClient
from mypeice.agents.investment.chat import InvestmentChatService
from mypeice.agents.investment.discovery import MarketDiscoveryService
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.research import ResearchService as ConcreteResearchService
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.api import main


class StubPriceProvider:
    def get_current_price(self, ticker: str) -> dict[str, Any]:
        return {
            "ticker": ticker.upper(),
            "price": 120.0,
            "change_pct": 1.5,
            "volume": 1000,
            "timestamp": "2026-05-29T16:00:00-04:00",
        }

    def get_historical_price(self, ticker: str, requested_date: str) -> dict[str, Any]:
        return {
            "ticker": ticker.upper(),
            "requested_date": requested_date,
            "price": 80.0,
            "actual_trading_date": requested_date,
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        base = {"QQQ": 100, "NVDA": 100, "MSFT": 100, "GOOGL": 100}.get(ticker.upper(), 100)
        volatility_step = {"QQQ": 0.2, "NVDA": 2.4, "MSFT": 0.5, "GOOGL": 0.8}.get(
            ticker.upper(),
            0.5,
        )
        rows = []
        for idx in range(80):
            direction = -1 if idx % 2 else 1
            close = base + idx * 0.1 + direction * volatility_step
            rows.append(
                {
                    "ticker": ticker.upper(),
                    "date": f"2026-01-{(idx % 28) + 1:02d}",
                    "close": close,
                }
            )
        return rows


class StubResearchService:
    def build_research_brief(self, ticker: str) -> dict[str, Any]:
        return {
            "agent": "research",
            "ticker": ticker.upper(),
            "summary": f"{ticker.upper()} research brief: mixed test signal.",
            "sentiment": {"label": "mixed", "counts": {"bullish": 1, "bearish": 1, "neutral": 0}},
            "news": [
                {
                    "title": "NVDA test headline",
                    "source": "Example",
                    "url": "https://example.com/nvda",
                    "published_at": "2026-05-29T00:00:00+00:00",
                    "sentiment": "bullish",
                }
            ],
            "analyst_recommendations": {
                "price_targets": {"targetMeanPrice": 150.0},
                "evidence": [],
            },
        }


class StubEarningsService:
    def __init__(self, days_until: int = 30) -> None:
        self.days_until = days_until

    def full_calendar(self, portfolio_tickers: list[str], days_ahead: int = 60) -> dict[str, Any]:
        return {
            "portfolio_earnings": [
                {
                    "ticker": ticker.upper(),
                    "next_earnings": "2026-06-30",
                    "days_until": self.days_until,
                    "urgency": "upcoming",
                }
                for ticker in portfolio_tickers
            ],
            "macro_events": [],
            "warning_window_days": 3,
        }


class ExplodingPriceProvider:
    def get_current_price(self, ticker: str) -> dict[str, Any]:
        raise AssertionError(f"unexpected live price refresh for {ticker}")


def test_trade_pnl_includes_sec_fee() -> None:
    result = calculate_trade_pnl("NVDA", buy_price=100, sell_price=125, shares=10, holding_days=100)
    assert result["gross_pnl"] == 250
    assert result["sec_fee"] == 0.0348
    assert result["net_pnl"] == 249.97
    assert result["return_pct"] == 25.0


def test_hypothetical_uses_provider_prices() -> None:
    result = calculate_hypothetical("googl", "2025-05-29", 8000, StubPriceProvider())
    assert result["ticker"] == "GOOGL"
    assert result["buy_price"] == 80
    assert result["current_price"] == 120
    assert result["shares_bought"] == 100
    assert result["current_value"] == 12000
    assert result["pnl"] == 4000
    assert result["return_pct"] == 50


def test_portfolio_sqlite_crud_and_summary(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "portfolio.sqlite3")
    service = PortfolioService(store=store, price_provider=StubPriceProvider())

    saved = service.add_position("msft", shares=5, avg_cost=100, buy_date="2026-01-15")
    assert saved["ticker"] == "MSFT"

    summary = service.get_portfolio_summary()
    assert summary["total_cost"] == 500
    assert summary["total_value"] == 600
    assert summary["total_pnl"] == 100
    assert summary["total_pnl_pct"] == 20
    assert summary["top_performer"] == "MSFT"

    removed = service.remove_position("MSFT")
    assert removed["removed"] is True
    assert service.get_positions() == []


def test_tax_estimators_are_explicit_about_assumptions() -> None:
    gains = calculate_capital_gains_tax(1000, holding_days=40, nationality="China")
    assert gains["estimated_tax"] == 0
    assert "Assumes NRA status" in gains["notes"]
    assert gains["assumptions"]

    dividend = calculate_dividend_tax(100, nationality="China")
    assert dividend["tax_rate"] == 0.10
    assert dividend["tax_withheld"] == 10


def test_projection_reaches_expected_shape() -> None:
    result = project_future_value(
        initial=40000,
        monthly_contribution=500,
        annual_return=0.08,
        years=2,
    )
    assert result["years"] == 2
    assert len(result["year_by_year_values"]) == 2
    assert result["scenarios"]["base"]["year"] == 2


def test_investment_api_portfolio_offline(monkeypatch, tmp_path: Path) -> None:
    service = PortfolioService(
        store=InvestmentStore(tmp_path / "api.sqlite3"),
        price_provider=StubPriceProvider(),
    )
    monkeypatch.setattr(main, "portfolio_service", service)
    client = TestClient(main.app)

    add_resp = client.post(
        "/investment/portfolio/positions",
        json={"ticker": "QQQ", "shares": 2, "avg_cost": 400, "buy_date": "2026-05-01"},
    )
    assert add_resp.status_code == 200

    summary_resp = client.get("/investment/portfolio/summary?refresh_prices=false")
    assert summary_resp.status_code == 200
    payload = summary_resp.json()
    assert payload["total_cost"] == 800
    assert payload["total_value"] == 800


def test_investment_api_earnings_intelligence(monkeypatch) -> None:
    class StubAutoEarningsResearch:
        def build_earnings_intelligence(self, ticker: str) -> dict[str, Any]:
            return {
                "ticker": ticker.upper(),
                "earnings_take": {
                    "net_assessment": "constructive",
                    "decision_bias": "hold",
                    "llm_provider": "fallback",
                },
                "evidence": [],
            }

    monkeypatch.setattr(main, "research_service", StubAutoEarningsResearch())
    client = TestClient(main.app)

    resp = client.get("/investment/earnings/intelligence/AVGO")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["ticker"] == "AVGO"
    assert payload["earnings_take"]["decision_bias"] == "hold"


def test_pre_market_brief_includes_avgo_source_earnings_event(monkeypatch) -> None:
    class StubPortfolio:
        def get_portfolio_summary(self, refresh_prices: bool = False) -> dict[str, Any]:
            return {
                "positions": [
                    {"ticker": "NVDA", "weight": 0.30},
                    {"ticker": "QQQ", "weight": 0.20},
                ]
            }

    class StubEarnings:
        def get_earnings_date(self, ticker: str) -> dict[str, Any]:
            return {"days_until": None, "days_since_last_earnings": None}

    class StubResearch:
        def build_earnings_intelligence(self, ticker: str, market_context=None) -> dict[str, Any]:
            return {
                "ticker": ticker.upper(),
                "earnings_take": {
                    "net_assessment": "constructive",
                    "decision_bias": "watch_reaction",
                    "market_lens": "AVGO earnings are the key AI infrastructure read-through.",
                    "llm_provider": "test",
                },
            }

    seen: dict[str, list[str]] = {}

    def collect_light(tickers: list[str]) -> list[dict[str, Any]]:
        seen["tickers"] = [t.upper() for t in tickers]
        return [
            {
                "ticker": "AVGO",
                "event_type": "earnings",
                "title": "AVGO earnings show AI networking demand",
                "summary": "Guidance and AI infrastructure demand drive sector read-through.",
                "published": "2026-06-04T12:00:00+00:00",
                "affected_tickers": ["AVGO", "CRDO", "ALAB", "NVDA"],
            }
        ]

    monkeypatch.setattr(main, "portfolio_service", StubPortfolio())
    monkeypatch.setattr(main, "earnings_service", StubEarnings())
    monkeypatch.setattr(main, "research_service", StubResearch())
    monkeypatch.setattr(main, "price_service", StubPriceProvider())
    monkeypatch.setattr(main, "_collect_ticker_events_light", collect_light)

    brief = main._build_pre_market_brief_sync()

    assert "AVGO" in seen["tickers"]
    assert "MRVL" in seen["tickers"]
    assert "ORCL" in seen["tickers"]
    avgo = next((row for row in brief["earnings_focus"] if row["ticker"] == "AVGO"), None)
    assert avgo is not None
    assert avgo["phase"] == "source_earnings_event"
    assert avgo["source_role"] == "market_moving_read_through"
    assert "CRDO" in avgo["sympathy_watchlist"]


def test_earnings_take_only_reads_when_material_is_available(monkeypatch) -> None:
    class ExplodingResearch:
        def build_earnings_intelligence(self, ticker: str, market_context=None) -> dict[str, Any]:
            raise AssertionError("pre-event should not trigger earnings reading")

    monkeypatch.setattr(main, "research_service", ExplodingResearch())

    result = main._earnings_take_for_ticker(
        "AVGO",
        {"pre_event_window_active": True, "days_to_key_event": 1},
        {"active_events": [], "event_freshness": "stale"},
    )

    assert result is None


def test_investment_chat_adds_position_and_reports_summary(tmp_path: Path) -> None:
    portfolio = PortfolioService(
        store=InvestmentStore(tmp_path / "chat.sqlite3"),
        price_provider=StubPriceProvider(),
    )
    chat = InvestmentChatService(portfolio_service=portfolio, price_service=StubPriceProvider())

    add_resp = chat.handle_message("add 10 NVDA at 100 bought 2026-01-15")
    assert add_resp["intent"] == "add_position"
    assert add_resp["data"]["ticker"] == "NVDA"

    portfolio_resp = chat.handle_message("how is my portfolio doing")
    assert portfolio_resp["intent"] == "portfolio"
    assert portfolio_resp["data"]["total_value"] == 1200
    assert "Portfolio value" in portfolio_resp["assistant_message"]


def test_investment_chat_endpoint(monkeypatch, tmp_path: Path) -> None:
    portfolio = PortfolioService(
        store=InvestmentStore(tmp_path / "chat-api.sqlite3"),
        price_provider=StubPriceProvider(),
    )
    service = InvestmentChatService(portfolio_service=portfolio, price_service=StubPriceProvider())
    monkeypatch.setattr(main, "investment_chat_service", service)
    client = TestClient(main.app)

    resp = client.post(
        "/investment/chat",
        json={"message": "add 5 MSFT at 100 bought 2026-01-15"},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["intent"] == "add_position"
    assert payload["portfolio"]["total_pnl"] == 100


def test_research_service_parses_and_scores_rss() -> None:
    service = ConcreteResearchService()
    xml = """
    <rss><channel>
      <item>
        <title>NVDA shares rally after analyst upgrade</title>
        <link>https://example.com/a</link>
        <pubDate>Fri, 29 May 2026 12:00:00 GMT</pubDate>
        <source>Example News</source>
        <description>Analyst raises price target.</description>
      </item>
    </channel></rss>
    """
    items = service._parse_rss(  # noqa: SLF001
        xml,
        "test",
        cutoff=datetime(2026, 5, 1, tzinfo=timezone.utc),
    )
    assert items[0]["source"] == "Example News"
    assert items[0]["sentiment"] == "bullish"


def test_research_sentiment_handles_negated_bullish_words() -> None:
    service = ConcreteResearchService()

    sentiment = service._classify_text(  # noqa: SLF001
        "NVDA fails to rally as earnings miss expectations"
    )

    assert sentiment == "bearish"


def test_allocation_recommends_target_gaps() -> None:
    service = AllocationService(
        price_service=StubPriceProvider(),
        optimization_service=OptimizationService(price_provider=StubPriceProvider()),
    )
    summary = {
        "total_value": 1000.0,
        "positions": [
            {"ticker": "NVDA", "current_value": 1000.0, "current_price": 200.0},
        ],
    }
    result = service.recommend_allocation(summary, cash_available=1000.0)
    assert result["agent"] == "calculation"
    assert result["optimization"]["method"] == "inverse_volatility_blend"
    assert result["optimization"]["risk_weight"] == 0.3
    assert any(
        row["ticker"] == "QQQ" and row["action"] == "buy"
        for row in result["allocation_rows"]
    )
    assert sum(row["amount"] for row in result["buy_plan"]) <= 1000.01
    assert {row["plan_type"] for row in result["buy_plan"]} == {"cash_capped"}
    assert all(row["estimated_shares"] is not None for row in result["buy_plan"])
    assert any(row["ticker"] == "NVDA" for row in result["excluded_from_buy_plan"])
    assert result["risk_flags"]


def test_optimization_service_builds_risk_aware_targets() -> None:
    service = OptimizationService(price_provider=StubPriceProvider())
    result = service.build_risk_aware_targets()
    assert result["method"] == "inverse_volatility_blend"
    assert result["risk_aware_weights"]["QQQ"] > result["risk_aware_weights"]["NVDA"]
    assert (
        result["blend_description"]
        == "70% strategic target + 30% inverse-volatility risk target"
    )
    assert abs(sum(result["blended_weights"].values()) - 1.0) < 0.0001
    assert any("correlation" in warning for warning in result["warnings"])


def test_tax_summary_and_goal_projection() -> None:
    tax = generate_nra_tax_summary(
        realized_gains=5000,
        qualified_or_ordinary_dividends=100,
        nationality="China",
    )
    assert tax["capital_gains_tax"]["estimated_tax"] == 0
    assert tax["dividend_tax"]["tax_withheld"] == 10
    assert tax["estimated_total_us_federal_tax"] == 10

    goal = project_to_goal(
        current_value=40000,
        target_value=200000,
        years_remaining=10,
        monthly_contribution=500,
        assumed_annual_return=0.12,
    )
    assert goal["target_value"] == 200000
    assert goal["required_annual_return_pct"] > 0
    assert "projection" in goal


def test_chat_routes_research_and_action(tmp_path: Path) -> None:
    portfolio = PortfolioService(
        store=InvestmentStore(tmp_path / "team-chat.sqlite3"),
        price_provider=StubPriceProvider(),
    )
    portfolio.add_position("NVDA", shares=10, avg_cost=100, buy_date="2026-01-15")
    chat = InvestmentChatService(
        portfolio_service=portfolio,
        price_service=StubPriceProvider(),
        research_service=StubResearchService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(
            price_service=StubPriceProvider(),
            optimization_service=OptimizationService(price_provider=StubPriceProvider()),
        ),
    )

    research_resp = chat.handle_message("search latest NVDA news and analyst target")
    assert research_resp["intent"] == "research"
    assert research_resp["data"]["ticker"] == "NVDA"

    action_resp = chat.handle_message("what should I do with NVDA with $1000 cash")
    assert action_resp["intent"] == "action"
    assert action_resp["data"]["research"]["ticker"] == "NVDA"
    assert action_resp["data"]["calculation"]["allocation"]["agent"] == "calculation"

    cn_allocation = chat.handle_message("我有5000美元要投，给我分配方案")
    assert cn_allocation["intent"] == "allocation"
    assert cn_allocation["data"]["cash_available"] == 5000
    assert cn_allocation["data"]["cash_deployed"] <= 5000
    # Default is now 1.5%/month (was 10% — the old floor was removed in Step 23)
    assert cn_allocation["data"]["monthly_target_return_pct"] == pytest.approx(1.5)
    assert cn_allocation["data"]["monthly_target_profit"] == pytest.approx(75.0)

    # 5% monthly should now be respected as-is (no longer floored to 10%)
    low_target = chat.handle_message("budget 1000 monthly target 5% allocation")
    assert low_target["data"]["monthly_target_return_pct"] == pytest.approx(5.0)

    relative_date = chat._extract_date("what if I bought NVDA 6 months ago with $1000")  # noqa: SLF001
    assert relative_date is not None

    goal_resp = chat.handle_message("am I on track to 200k in 10 years monthly 500")
    assert goal_resp["intent"] == "goal_projection"
    assert "Required annual return" in goal_resp["assistant_message"]

    tax_resp = chat.handle_message("nra tax summary gains 5000 dividends 100")
    assert tax_resp["intent"] == "nra_tax_summary"
    assert tax_resp["data"]["estimated_total_us_federal_tax"] == 10


def test_report_service_generates_current_report_and_hidden_gems(tmp_path: Path) -> None:
    portfolio = PortfolioService(
        store=InvestmentStore(tmp_path / "report.sqlite3"),
        price_provider=StubPriceProvider(),
    )
    portfolio.add_position("QQQ", shares=5, avg_cost=100, buy_date="2026-01-15")
    service = ReportService(
        portfolio_service=portfolio,
        price_service=StubPriceProvider(),
        research_service=StubResearchService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(
            price_service=StubPriceProvider(),
            optimization_service=OptimizationService(price_provider=StubPriceProvider()),
        ),
    )

    report = service.generate_current_report(monthly_budget=2000, hidden_gem_limit=3)

    assert report["agent"] == "report"
    # Default is now 1.5%/month (was 10% — unrealistic floor removed in Step 23)
    assert report["allocation"]["monthly_target_return_pct"] == pytest.approx(1.5)
    assert report["allocation"]["monthly_target_profit"] == pytest.approx(30.0)
    assert len(report["hidden_gems"]) == 3
    assert report["hidden_gems"][0]["score"] > 0
    # risk_note now mentions QQQ as the real benchmark
    assert "QQQ" in report["risk_note"]


def test_hidden_gem_owned_filter_does_not_refresh_portfolio_prices(tmp_path: Path) -> None:
    portfolio = PortfolioService(
        store=InvestmentStore(tmp_path / "owned-filter.sqlite3"),
        price_provider=ExplodingPriceProvider(),
    )
    portfolio.add_position("IONQ", shares=1, avg_cost=10, buy_date="2026-01-15")
    service = ReportService(
        portfolio_service=portfolio,
        price_service=StubPriceProvider(),
        research_service=StubResearchService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(
            price_service=StubPriceProvider(),
            optimization_service=OptimizationService(price_provider=StubPriceProvider()),
        ),
    )

    gems = service.discover_hidden_gems(universe=["IONQ", "RKLB"], limit=5)

    assert [row["ticker"] for row in gems] == ["RKLB"]


def test_storage_only_creates_live_position_schema(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "schema.sqlite3")
    with store.connect() as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

    assert "positions" in tables
    assert "trades" not in tables
    assert "alerts" not in tables


def test_price_service_caches_current_price_and_uses_adjusted_history() -> None:
    calls: list[dict[str, Any]] = []

    class FakeTicker:
        def __init__(self, symbol: str) -> None:
            self.symbol = symbol

        def history(self, **kwargs: Any) -> pd.DataFrame:
            calls.append(kwargs)
            return pd.DataFrame(
                {
                    "Open": [90.0, 95.0],
                    "High": [101.0, 106.0],
                    "Low": [89.0, 94.0],
                    "Close": [100.0, 105.0],
                    "Volume": [1000, 1100],
                },
                index=pd.to_datetime(["2026-05-28", "2026-05-29"]),
            )

    class FakeYFinance:
        @staticmethod
        def Ticker(symbol: str) -> FakeTicker:
            return FakeTicker(symbol)

    class FakePriceService(PriceService):
        def _load_yfinance(self) -> Any:
            return FakeYFinance

    service = FakePriceService()

    first = service.get_current_price("nvda")
    second = service.get_current_price("NVDA")
    service.get_historical_price("NVDA", "2026-05-28")

    assert first == second
    assert len(calls) == 2
    assert all(call["auto_adjust"] is True for call in calls)


# ── Bug-fix regression tests ───────────────────────────────────────────────────

def test_add_position_averages_cost_on_second_buy(tmp_path: Path) -> None:
    """add_position must compute weighted average cost, not overwrite."""
    store = InvestmentStore(tmp_path / "avg.sqlite3")
    service = PortfolioService(store=store, price_provider=StubPriceProvider())

    # First lot: 10 shares @ $100 = $1,000 cost
    service.add_position("NVDA", shares=10, avg_cost=100, buy_date="2026-01-01")
    # Second lot: 10 shares @ $200 = $2,000 cost → avg should be $150
    result = service.add_position("NVDA", shares=10, avg_cost=200, buy_date="2026-03-01")

    assert result["shares"] == 20
    assert result["avg_cost"] == 150.0
    # buy_date should remain the first lot's date
    assert result["buy_date"] == "2026-01-01"


def test_set_position_hard_replaces(tmp_path: Path) -> None:
    """set_position must overwrite shares and avg_cost directly."""
    store = InvestmentStore(tmp_path / "replace.sqlite3")
    service = PortfolioService(store=store, price_provider=StubPriceProvider())

    service.add_position("MSFT", shares=5, avg_cost=400, buy_date="2026-01-01")
    result = service.set_position("MSFT", shares=8, avg_cost=420, buy_date="2026-02-01")

    assert result["shares"] == 8
    assert result["avg_cost"] == 420.0


def test_realized_pnl_cross_year_cost_basis(tmp_path: Path) -> None:
    """Shares bought in 2025 sold in 2026 must use the 2025 buy price as cost basis."""
    from mypeice.agents.investment.trades import TradeService

    store = InvestmentStore(tmp_path / "fifo.sqlite3")
    svc = TradeService(store=store)

    # Buy 10 shares at $100 in 2025
    svc.record_buy("NVDA", shares=10, price=100, trade_date="2025-06-01")
    # Sell 5 shares at $200 in 2026
    svc.record_sell("NVDA", shares=5, price=200, trade_date="2026-03-01")

    summary = svc.realized_pnl_summary(year=2026)
    trade = summary["realized_trades"][0]

    # cost_basis should be 5 * $100 = $500, not $0
    assert trade["cost_basis"] == 500.0
    # proceeds = 5 * 200 - sec_fee ≈ $999.97
    assert trade["proceeds"] > 900
    assert trade["pnl"] > 0


# ── CSV export tests ───────────────────────────────────────────────────────────

def test_export_service_portfolio_csv(tmp_path: Path) -> None:
    from mypeice.agents.investment.export import ExportService
    from mypeice.agents.investment.trades import TradeService

    store = InvestmentStore(tmp_path / "export.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    trade_svc = TradeService(store=store)
    exporter = ExportService(portfolio_service=portfolio, trade_service=trade_svc)

    portfolio.add_position("QQQ", shares=3, avg_cost=400, buy_date="2026-01-01")
    csv_text = exporter.portfolio_csv(refresh_prices=True)

    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("ticker,shares")
    assert "QQQ" in lines[1]
    assert "current_value" in lines[0]


def test_export_service_trades_csv(tmp_path: Path) -> None:
    from mypeice.agents.investment.export import ExportService
    from mypeice.agents.investment.trades import TradeService

    store = InvestmentStore(tmp_path / "export2.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    trade_svc = TradeService(store=store)
    exporter = ExportService(portfolio_service=portfolio, trade_service=trade_svc)

    trade_svc.record_buy("NVDA", shares=10, price=100, trade_date="2026-01-10")
    trade_svc.record_sell("NVDA", shares=5, price=150, trade_date="2026-04-01")

    csv_text = exporter.trades_csv()
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("trade_id,ticker")
    # header + 2 trade rows
    assert len(lines) == 3
    assert "NVDA" in csv_text


def test_export_service_realized_pnl_csv_empty(tmp_path: Path) -> None:
    from mypeice.agents.investment.export import ExportService
    from mypeice.agents.investment.trades import TradeService

    store = InvestmentStore(tmp_path / "export3.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    trade_svc = TradeService(store=store)
    exporter = ExportService(portfolio_service=portfolio, trade_service=trade_svc)

    csv_text = exporter.realized_pnl_csv()
    assert csv_text.startswith("ticker,shares")


# ── Scheduler + email digest tests ────────────────────────────────────────────

def test_scheduler_et_hhmm_returns_valid_time_string() -> None:
    """_et_hhmm should return a HH:MM string that's parseable and within 0–23:59."""
    from mypeice.agents.investment.scheduler import _et_hhmm

    result = _et_hhmm(9, 30)
    parts = result.split(":")
    assert len(parts) == 2
    assert result == "09:30"
    assert 0 <= int(parts[0]) <= 23
    assert 0 <= int(parts[1]) <= 59


def test_scheduler_now_et_has_timezone() -> None:
    """_now_et should return a timezone-aware datetime."""
    from mypeice.agents.investment.scheduler import _now_et

    now = _now_et()
    assert now.tzinfo is not None
    # ET is UTC-4 (EDT) or UTC-5 (EST) — offset must be one of those
    offset_hours = now.utcoffset().total_seconds() / 3600  # type: ignore[union-attr]
    assert offset_hours in (-4.0, -5.0)


def test_email_digest_monthly_report_not_sent_when_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    """send_monthly_report should return sent=False with a clear reason when SMTP is not set."""
    from mypeice.agents.investment.email_digest import EmailDigestService

    monkeypatch.delenv("DIGEST_SMTP_USER", raising=False)
    monkeypatch.delenv("DIGEST_SMTP_PASS", raising=False)
    svc = EmailDigestService()
    result = svc.send_monthly_report(
        portfolio_summary={
            "total_value": 40000,
            "total_pnl": 1000,
            "total_pnl_pct": 2.5,
            "top_performer": "QQQ",
            "worst_performer": "NVDA",
            "positions": [],
        },
        month="2026-05",
    )
    assert result["sent"] is False
    assert "not configured" in result["reason"].lower()


def test_email_digest_monthly_report_builds_html() -> None:
    """_build_monthly_email should produce HTML with key portfolio values."""
    from mypeice.agents.investment.email_digest import EmailDigestService

    svc = EmailDigestService()
    summary = {
        "total_value": 42000.0,
        "total_pnl": 2000.0,
        "total_pnl_pct": 5.0,
        "top_performer": "QQQ",
        "worst_performer": "NVDA",
        "positions": [
            {"ticker": "QQQ", "current_value": 20000, "unrealized_pnl": 1500, "pnl_pct": 8.0},
            {"ticker": "NVDA", "current_value": 22000, "unrealized_pnl": 500, "pnl_pct": 2.3},
        ],
    }
    goal = {
        "on_track": False,
        "projected_final_value": 117000,
        "target_value": 200000,
        "years_remaining": 10,
        "required_annual_return_pct": 21.6,
    }
    subject, html = svc._build_monthly_email(  # noqa: SLF001
        summary, goal, None, None, None, None, "2026-05"
    )

    assert "2026-05" in subject
    assert "42,000" in html
    assert "QQQ" in html
    assert "200,000" in html
    assert "On track" in html or "Behind target" in html


# ── Benchmark tests ───────────────────────────────────────────────────────────

def test_benchmark_service_computes_alpha() -> None:
    """BenchmarkService should return correct alpha for each period."""
    from mypeice.agents.investment.benchmark import BenchmarkService

    class StubPriceRange:
        """Returns a simple linear price series: starts at 100, ends at 110 (+10%)."""
        def get_price_range(self, ticker: str, start_date: str, end_date: str):
            return [{"close": 100.0}, {"close": 105.0}, {"close": 110.0}]

    svc = BenchmarkService(price_provider=StubPriceRange())

    portfolio_perf = {
        "tracking_since": "2025-06-01",
        "current_value": 45000,
        "1W_return_pct": 5.0,
        "1M_return_pct": 8.0,
        "3M_return_pct": 12.0,
        "YTD_return_pct": 15.0,
        "all_time_return_pct": 20.0,
    }

    result = svc.compare(portfolio_perf, benchmark="QQQ")

    assert result["benchmark"] == "QQQ"
    assert len(result["periods"]) == 6  # 1W, 1M, 3M, 6M, YTD, inception

    # All benchmark returns should be 10% (stub returns 100→110)
    for p in result["periods"]:
        assert p["benchmark_return_pct"] == 10.0
        if p["portfolio_return_pct"] is not None:
            assert p["alpha_pct"] == round(p["portfolio_return_pct"] - 10.0, 2)

    # inception: portfolio 20% - benchmark 10% = alpha +10%
    inception = next(p for p in result["periods"] if p["period"] == "inception")
    assert inception["alpha_pct"] == 10.0
    assert inception["outperformed"] is True
    assert "beating" in result["verdict"].lower()


def test_benchmark_service_returns_error_without_tracking_history() -> None:
    from mypeice.agents.investment.benchmark import BenchmarkService

    class StubPriceRange:
        def get_price_range(self, ticker, start_date, end_date):
            return []

    svc = BenchmarkService(price_provider=StubPriceRange())
    result = svc.compare({})  # no tracking_since
    assert "error" in result


def test_benchmark_monthly_email_includes_alpha_table() -> None:
    """Monthly email with benchmark data should render the vs-QQQ table."""
    from mypeice.agents.investment.email_digest import EmailDigestService

    svc = EmailDigestService()
    summary = {
        "total_value": 42000.0, "total_pnl": 2000.0, "total_pnl_pct": 5.0,
        "top_performer": "QQQ", "worst_performer": "NVDA", "positions": [],
    }
    benchmark = {
        "benchmark": "QQQ",
        "verdict": "Portfolio is beating QQQ by +5.00% since inception.",
        "periods": [
            {"period": "1M", "portfolio_return_pct": 8.0,
             "benchmark_return_pct": 3.0, "alpha_pct": 5.0, "outperformed": True},
            {"period": "inception", "portfolio_return_pct": 20.0,
             "benchmark_return_pct": 15.0, "alpha_pct": 5.0, "outperformed": True},
        ],
    }
    _, html = svc._build_monthly_email(  # noqa: SLF001
        summary, None, None, None, None, benchmark, "2026-06"
    )
    assert "vs QQQ Benchmark" in html
    assert "beating QQQ" in html
    assert "+5.00%" in html


# ── Monthly target guardrail tests ────────────────────────────────────────────

def test_monthly_target_default_is_realistic(tmp_path: Path) -> None:
    """Default monthly target must be 1.5%, not 10%."""
    from mypeice.agents.investment.chat import InvestmentChatService

    chat = InvestmentChatService(
        portfolio_service=PortfolioService(
            store=InvestmentStore(tmp_path / "target.sqlite3"),
            price_provider=StubPriceProvider(),
        ),
        price_service=StubPriceProvider(),
    )
    # No percentage in message → should use 1.5% default
    result = chat._extract_monthly_target_return("我有5000美元要投，给我分配方案")  # noqa: SLF001
    assert result == 0.015


def test_monthly_target_no_longer_floored_at_10_pct(tmp_path: Path) -> None:
    """Asking for 2% monthly should NOT be bumped to 10%."""
    from mypeice.agents.investment.chat import InvestmentChatService

    chat = InvestmentChatService(
        portfolio_service=PortfolioService(
            store=InvestmentStore(tmp_path / "target2.sqlite3"),
            price_provider=StubPriceProvider(),
        ),
        price_service=StubPriceProvider(),
    )
    result = chat._extract_monthly_target_return("budget 1000 monthly target 2%")  # noqa: SLF001
    assert result == pytest.approx(0.02)


def test_report_default_monthly_target_is_1_5_pct() -> None:
    """ReportService default monthly_target_return must be 0.015, not 0.10."""
    from mypeice.agents.investment.report import ReportService

    sig = inspect.signature(ReportService.generate_current_report)
    default = sig.parameters["monthly_target_return"].default
    assert default == pytest.approx(0.015)


def test_report_annual_equivalent_in_output(tmp_path: Path) -> None:
    """Report output must include annual_equivalent_pct."""
    store = InvestmentStore(tmp_path / "rep.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    portfolio.add_position("QQQ", shares=2, avg_cost=400, buy_date="2026-01-01")

    from mypeice.agents.investment.report import ReportService
    service = ReportService(
        portfolio_service=portfolio,
        price_service=StubPriceProvider(),
        research_service=StubResearchService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(
            price_service=StubPriceProvider(),
            optimization_service=OptimizationService(price_provider=StubPriceProvider()),
        ),
    )
    report = service.generate_current_report(monthly_budget=1000, monthly_target_return=0.015)
    assert "annual_equivalent_pct" in report["allocation"]
    assert report["allocation"]["monthly_target_return_pct"] == pytest.approx(1.5)
    # 1.5%/month → ~19.6% annualised
    assert 19.0 < report["allocation"]["annual_equivalent_pct"] < 21.0
    assert "QQQ" in report["risk_note"]


def test_entry_timing_refresh_persists_hourly_advice(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "entry.sqlite3")
    price_provider = StubPriceProvider()
    portfolio = PortfolioService(store=store, price_provider=price_provider)
    portfolio.add_position("QQQ", shares=10, avg_cost=100, buy_date="2026-01-01")
    portfolio.add_position("NVDA", shares=1, avg_cost=100, buy_date="2026-01-01")

    service = EntryTimingService(
        portfolio_service=portfolio,
        price_service=price_provider,
        allocation_service=AllocationService(price_service=price_provider),
        earnings_service=StubEarningsService(),  # type: ignore[arg-type]
        store=store,
    )

    result = service.refresh(cash_available=1000, refresh_prices=True)

    assert result["agent"] == "entry_timing"
    assert result["refresh_interval_minutes"] == 60
    assert result["reasoning_lens"]["lens"] == "entry_timing"
    assert result["shared_context"]["scope"] == "shared_market_context"
    assert result["recommendations"]
    assert all("reasoning_lens" in row for row in result["recommendations"])
    assert any(row["ticker"] == "NVDA" for row in result["recommendations"])
    assert any(
        row["ticker"] == "QQQ" and row["action"] == "avoid_more"
        for row in result["recommendations"]
    )
    assert service.latest()["generated_at"] == result["generated_at"]  # type: ignore[index]


def test_entry_timing_waits_inside_earnings_window(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "entry-earnings.sqlite3")
    price_provider = StubPriceProvider()
    portfolio = PortfolioService(store=store, price_provider=price_provider)
    portfolio.add_position("QQQ", shares=10, avg_cost=100, buy_date="2026-01-01")
    portfolio.add_position("NVDA", shares=1, avg_cost=100, buy_date="2026-01-01")

    service = EntryTimingService(
        portfolio_service=portfolio,
        price_service=price_provider,
        allocation_service=AllocationService(price_service=price_provider),
        earnings_service=StubEarningsService(days_until=2),  # type: ignore[arg-type]
        store=store,
    )

    result = service.refresh(cash_available=1000, refresh_prices=True)
    nvda = next(row for row in result["recommendations"] if row["ticker"] == "NVDA")

    assert nvda["action"] == "wait_earnings"
    assert nvda["first_tranche_amount"] == 0
    assert nvda["earnings_risk"]["level"] == "high"


# ── Broker integration tests ──────────────────────────────────────────────────

def test_mock_broker_client_defaults_to_first_buy_account() -> None:
    client = MockBrokerClient()
    assert client.is_connected()
    accounts = client.get_accounts()
    assert len(accounts) == 1
    positions = client.get_positions(_ACCOUNT_HASH)
    assert positions == []
    balance = client.get_balance(_ACCOUNT_HASH)
    assert balance.cash_available == pytest.approx(40_000.0)


def test_mock_broker_seeded_profile_returns_four_positions() -> None:
    client = MockBrokerClient(profile="seeded")
    positions = client.get_positions(_ACCOUNT_HASH)
    assert len(positions) == 4
    tickers = {p.ticker for p in positions}
    assert tickers == {"QQQ", "NVDA", "MSFT", "GOOGL"}


def test_mock_broker_current_price_override() -> None:
    client = MockBrokerClient(current_prices={"NVDA": 250.0}, profile="seeded")
    positions = client.get_positions(_ACCOUNT_HASH)
    nvda = next(p for p in positions if p.ticker == "NVDA")
    assert nvda.current_price == 250.0
    assert nvda.market_value == pytest.approx(31 * 250.0)
    assert nvda.unrealized_pnl == pytest.approx(31 * (250.0 - 209.0))


def test_broker_integration_agent_sync_and_status(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "broker.sqlite3")
    client = MockBrokerClient(profile="seeded")
    agent = BrokerIntegrationAgent(client=client, store=store)

    result = agent.sync_all()
    assert result["status"] == "completed"

    status = agent.get_status()
    assert status["connected"] is True
    assert status["read_only"] is True
    assert status["trading_disabled"] is True
    assert status["positions_count"] == 4
    assert status["cash_available"] == pytest.approx(1250.32)


def test_broker_integration_reconcile_updates_portfolio(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "broker2.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    client = MockBrokerClient(profile="seeded")
    agent = BrokerIntegrationAgent(client=client, store=store, portfolio_service=portfolio)

    agent.sync_all()
    result = agent.reconcile_to_portfolio()
    assert result["status"] == "completed"
    assert result["positions_updated"] == 4

    positions = portfolio.get_positions()
    tickers = {p["ticker"] for p in positions}
    assert tickers == {"QQQ", "NVDA", "MSFT", "GOOGL"}


def test_broker_integration_reconcile_removes_stale_synced_positions(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "broker-stale.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    portfolio.set_position(
        "AVGO",
        shares=3,
        avg_cost=481.12,
        buy_date="2026-06-02",
        notes="synced from broker",
    )
    portfolio.set_position(
        "MANUAL",
        shares=1,
        avg_cost=10,
        buy_date="2026-06-02",
        notes="manual watch",
    )
    client = MockBrokerClient(profile="seeded")
    agent = BrokerIntegrationAgent(client=client, store=store, portfolio_service=portfolio)

    agent.sync_all()
    result = agent.reconcile_to_portfolio()

    tickers = {p["ticker"] for p in portfolio.get_positions()}
    assert "AVGO" not in tickers
    assert "MANUAL" in tickers
    assert result["positions_removed"] == 1


def test_broker_integration_no_full_account_number_stored(tmp_path: Path) -> None:
    """The stored account_id_hash must be a masked value, not a real account number."""
    store = InvestmentStore(tmp_path / "broker3.sqlite3")
    agent = BrokerIntegrationAgent(client=MockBrokerClient(), store=store)
    agent.sync_all()

    with store.connect() as conn:
        rows = conn.execute("SELECT account_id_hash FROM broker_accounts").fetchall()
    hashes = [r["account_id_hash"] for r in rows]
    # Must match the mock masked value, never a numeric account number
    assert all(h == _ACCOUNT_HASH for h in hashes)
    assert all(not h.isdigit() for h in hashes)


def test_schwab_client_builds_authorization_url(tmp_path: Path) -> None:
    client = SchwabBrokerClient(
        app_key="app-key",
        app_secret="secret",
        callback_url="http://127.0.0.1:8000/investment/broker/schwab/auth/callback",
        token_path=tmp_path / "tokens.json",
    )

    url = client.authorization_url(state="test-state")

    assert "response_type=code" in url
    assert "client_id=app-key" in url
    assert "state=test-state" in url
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A8000" in url


def test_schwab_profile_credentials_are_split(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCHWAB_MARKET_DATA_APP_KEY", "market-key")
    monkeypatch.setenv("SCHWAB_MARKET_DATA_APP_SECRET", "market-secret")
    monkeypatch.setenv("SCHWAB_ACCOUNT_APP_KEY", "account-key")
    monkeypatch.setenv("SCHWAB_ACCOUNT_APP_SECRET", "account-secret")

    market_client = SchwabBrokerClient(profile="market_data")
    account_client = SchwabBrokerClient(profile="account")

    assert market_client.app_key == "market-key"
    assert market_client.app_secret == "market-secret"
    assert account_client.app_key == "account-key"
    assert account_client.app_secret == "account-secret"
    assert market_client.token_path.name == "schwab_market_data_tokens.json"
    assert account_client.token_path.name == "schwab_account_tokens.json"


def test_schwab_account_profile_does_not_use_market_data_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCHWAB_MARKET_DATA_APP_KEY", "market-key")
    monkeypatch.setenv("SCHWAB_MARKET_DATA_APP_SECRET", "market-secret")
    monkeypatch.delenv("SCHWAB_ACCOUNT_APP_KEY", raising=False)
    monkeypatch.delenv("SCHWAB_ACCOUNT_APP_SECRET", raising=False)
    monkeypatch.delenv("SCHWAB_APP_KEY", raising=False)
    monkeypatch.delenv("SCHWAB_APP_SECRET", raising=False)

    account_client = SchwabBrokerClient(profile="account")

    assert not account_client.is_configured()


def test_schwab_client_saves_token_status_without_exposing_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = SchwabBrokerClient(
        app_key="app-key",
        app_secret="secret",
        callback_url="http://127.0.0.1/callback",
        token_path=tmp_path / "tokens.json",
    )

    def fake_post_token(data: dict[str, str]) -> dict[str, Any]:
        assert data["grant_type"] == "authorization_code"
        return {
            "access_token": "access",
            "refresh_token": "refresh",
            "expires_in": 1800,
            "scope": "readonly",
        }

    monkeypatch.setattr(client, "_post_token", fake_post_token)
    status = client.exchange_code("oauth-code")

    assert status == {
        "connected": True,
        "access_token_present": True,
        "refresh_token_present": True,
        "expires_in": 1800,
        "scope": "readonly",
    }
    assert "secret" not in client.token_path.read_text()
    assert client.is_connected()


def test_schwab_market_data_request_uses_marketdata_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = SchwabBrokerClient(
        app_key="app-key",
        app_secret="secret",
        callback_url="http://127.0.0.1/callback",
        token_path=tmp_path / "tokens.json",
    )
    seen: dict[str, Any] = {}

    def fake_request_base(method: str, base_url: str, path: str, params: dict[str, str] | None = None) -> dict:
        seen.update({"method": method, "base_url": base_url, "path": path, "params": params})
        return {"ok": True}

    monkeypatch.setattr(client, "_request_base", fake_request_base)

    result = client.market_data_request("GET", "chains", params={"symbol": "AVGO"})

    assert result == {"ok": True}
    assert seen["base_url"].endswith("/marketdata/v1")
    assert seen["path"] == "/chains"
    assert seen["params"] == {"symbol": "AVGO"}


def test_schwab_price_history_uses_pricehistory_params(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = SchwabBrokerClient(
        app_key="app-key",
        app_secret="secret",
        callback_url="http://127.0.0.1/callback",
        token_path=tmp_path / "tokens.json",
    )
    seen: dict[str, Any] = {}

    def fake_market_data_request(method: str, path: str, params: dict[str, str] | None = None) -> dict:
        seen.update({"method": method, "path": path, "params": params})
        return {"candles": []}

    monkeypatch.setattr(client, "market_data_request", fake_market_data_request)

    result = client.price_history("alab", frequency=1)

    assert result == {"candles": []}
    assert seen["method"] == "GET"
    assert seen["path"] == "/pricehistory"
    assert seen["params"] == {
        "symbol": "ALAB",
        "periodType": "day",
        "period": "1",
        "frequencyType": "minute",
        "frequency": "1",
        "needExtendedHoursData": "true",
        "needPreviousClose": "true",
    }


def test_price_service_rejects_insane_latest_price(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTicker:
        def history(self, **kwargs: Any) -> pd.DataFrame:
            if kwargs.get("period") == "6mo":
                return pd.DataFrame({"Close": [100.0] * 120 + [510.0], "Volume": [1000] * 121})
            return pd.DataFrame({"Close": [100.0] * 120 + [510.0], "Volume": [1000] * 121})

    class FakeYF:
        @staticmethod
        def Ticker(symbol: str) -> FakeTicker:
            return FakeTicker()

    service = PriceService()
    monkeypatch.setattr(service, "_load_yfinance", lambda: FakeYF)

    with pytest.raises(ValueError, match="sanity check failed"):
        service.get_current_price("AMD")


def test_market_discovery_validate_ticker_filters_noise(monkeypatch: pytest.MonkeyPatch) -> None:
    service = MarketDiscoveryService()
    monkeypatch.setattr(
        service,
        "_validate_ticker_live",
        lambda symbol: symbol not in {"NPR", "WSJ", "FDA", "CHIPS", "YTD", "AUM"},
    )

    result = service._deduplicate_validated(
        ["NPR", "NVDA", "WSJ", "AMD", "FDA", "CHIPS", "YTD", "AUM"],
        max_tickers=10,
    )

    assert result == ["NVDA", "AMD"]


def test_sync_analysis_returns_409_when_already_running() -> None:
    client = TestClient(main.app)
    acquired = main._sync_analysis_lock.acquire(blocking=False)
    assert acquired is True
    try:
        response = client.post(
            "/investment/broker/sync-analysis",
            json={
                "refresh_prices": False,
                "reconcile_broker": False,
                "gem_top_n": 3,
                "lookback_days": 90,
            },
        )
    finally:
        main._sync_analysis_lock.release()

    assert response.status_code == 409
    assert "already running" in response.json()["detail"]


def test_portfolio_summary_includes_position_weights(tmp_path: Path) -> None:
    store = InvestmentStore(tmp_path / "weights.sqlite3")
    portfolio = PortfolioService(store=store, price_provider=StubPriceProvider())
    portfolio.set_position("NVDA", shares=10, avg_cost=100, buy_date="2026-01-01")
    portfolio.set_position("MSFT", shares=5, avg_cost=100, buy_date="2026-01-01")

    summary = portfolio.get_portfolio_summary(refresh_prices=False)
    by_ticker = {row["ticker"]: row for row in summary["positions"]}

    assert by_ticker["NVDA"]["weight"] == pytest.approx(2 / 3, abs=1e-4)
    assert by_ticker["NVDA"]["weight_pct"] == pytest.approx(66.67, abs=0.01)
    assert by_ticker["MSFT"]["weight"] == pytest.approx(1 / 3, abs=1e-4)


# ── P1a: first_seen_at broker position timing tests ──────────────────────────


def _agent() -> BrokerIntegrationAgent:
    d = tempfile.mkdtemp()
    store = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return BrokerIntegrationAgent(client=MockBrokerClient(profile="seeded"), store=store)


def test_first_seen_at_set_on_first_sync() -> None:
    agent = _agent()
    agent._sync_positions(_ACCOUNT_HASH)
    positions = agent.get_positions()
    assert len(positions) > 0
    for pos in positions:
        assert pos["first_seen_at"] is not None


def test_first_seen_at_preserved_across_resyncs() -> None:
    agent = _agent()
    agent._sync_positions(_ACCOUNT_HASH)
    first_positions = {p["ticker"]: p["first_seen_at"] for p in agent.get_positions()}

    time.sleep(0.01)  # ensure clock advances
    agent._sync_positions(_ACCOUNT_HASH)
    second_positions = {p["ticker"]: p["first_seen_at"] for p in agent.get_positions()}

    for ticker in first_positions:
        if ticker in second_positions:
            assert second_positions[ticker] == first_positions[ticker], (
                f"{ticker}: first_seen_at changed across re-sync"
            )


def test_reconcile_uses_first_seen_at_as_buy_date() -> None:
    d = tempfile.mkdtemp()
    store = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    agent = BrokerIntegrationAgent(
        client=MockBrokerClient(profile="seeded"),
        store=store,
        portfolio_service=PortfolioService(store=store),
    )
    agent._sync_positions(_ACCOUNT_HASH)
    agent.reconcile_to_portfolio()
    positions = agent.portfolio_service.get_positions()
    assert len(positions) > 0
    for pos in positions:
        # buy_date must be a real date string, not today's date from a later re-sync
        assert pos["buy_date"] is not None
        assert len(pos["buy_date"]) == 10  # YYYY-MM-DD


def test_allocation_risk_flags_use_configured_max_position_pct() -> None:
    service = AllocationService(price_service=StubPriceProvider())  # type: ignore[arg-type]
    portfolio = {
        "total_value": 10_000,
        "positions": [
            {"ticker": "NVDA", "current_value": 2_500, "current_price": 250},
            {"ticker": "MSFT", "current_value": 7_500, "current_price": 500},
        ],
    }

    result = service.recommend_allocation(
        portfolio,
        cash_available=0,
        target_weights={"NVDA": 0.2, "MSFT": 0.8},
        optimize_targets=False,
    )

    assert any("max-position cap" in flag for flag in result["risk_flags"])
