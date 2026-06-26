from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from mypeice.agents.investment.allocation import AllocationService
from mypeice.agents.investment.chat import InvestmentChatService
from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.gem_backtest import GemBacktestService
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.report import ReportService
from mypeice.agents.investment.research import ResearchService
from mypeice.agents.investment.signal_backtest import SignalBacktestService
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.verification import VerificationService


class ReplayPriceProvider:
    def __init__(self, series_by_ticker: dict[str, list[dict[str, Any]]]) -> None:
        self.series_by_ticker = {k.upper(): v for k, v in series_by_ticker.items()}

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        rows = self.series_by_ticker[ticker.upper()]
        last = rows[-1]
        prev = rows[-2] if len(rows) > 1 else last
        change_pct = 0.0
        if prev.get("close"):
            change_pct = round(((last["close"] - prev["close"]) / prev["close"]) * 100, 2)
        return {
            "ticker": ticker.upper(),
            "price": float(last["close"]),
            "change_pct": change_pct,
            "volume": int(last.get("volume", 0)),
            "timestamp": f"{last['date']}T16:00:00-04:00",
        }

    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]:
        rows = self.series_by_ticker[ticker.upper()]
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        return [row for row in rows if start <= date.fromisoformat(row["date"]) <= end]


class ReplayResearchService(ResearchService):
    def __init__(self, briefs: dict[str, dict[str, Any]], price_provider: ReplayPriceProvider) -> None:
        super().__init__(timeout_seconds=0.1)
        self.briefs = {k.upper(): v for k, v in briefs.items()}
        self.price_provider = price_provider

    def build_research_brief(self, ticker: str) -> dict[str, Any]:
        symbol = ticker.upper()
        if symbol in self.briefs:
            return self.briefs[symbol]
        return {
            "agent": "research",
            "ticker": symbol,
            "summary": f"{symbol} research brief: mixed replay signal.",
            "sentiment": {"label": "mixed", "counts": {"bullish": 1, "bearish": 1, "neutral": 0}},
            "news": [],
            "analyst_recommendations": {"price_targets": {}, "evidence": []},
            "api_key_status": {"brave_search": False, "serpapi": False},
        }


class ReplayOrchestrator:
    def __init__(self, services: dict[str, Any]) -> None:
        self.services = services
        self.trace: list[dict[str, Any]] = []

    def run(self, question: str, extra_context: str = "") -> dict[str, Any]:
        lower = f"{question} {extra_context}".lower()
        tool_calls: list[dict[str, Any]] = []
        data_sources: list[str] = []
        if "risk" in lower or "crash" in lower:
            result = self.services["portfolio_service"].get_portfolio_summary(refresh_prices=False)
            tool_calls.append({"tool": "get_portfolio_summary"})
            data_sources.append("get_portfolio_summary")
            payload = {
                "summary": "Replay LLM: risk is manageable but downside exists.",
                "action": "set_alert",
                "amount_usd": None,
                "tickers": [p["ticker"] for p in result.get("positions", [])[:3]],
                "reasoning": ["Used portfolio state and deterministic replay rules."],
                "risks": ["Replay harness uses mocked LLM output."],
                "confidence": "medium",
                "data_sources": data_sources,
            }
            self.trace.append({"question": question, "tool_calls": tool_calls, "result": payload})
            return payload
        if "research" in lower or "news" in lower:
            ticker = _extract_ticker(question) or _extract_ticker(extra_context) or "NVDA"
            brief = self.services["research_service"].build_research_brief(ticker)
            tool_calls.append({"tool": "research_ticker", "input": {"ticker": ticker}})
            data_sources.append("research_ticker")
            payload = {
                "summary": brief["summary"],
                "action": "no_action",
                "amount_usd": None,
                "tickers": [ticker],
                "reasoning": ["Replay LLM forwards the research brief as structured output."],
                "risks": ["No live LLM call; deterministic replay."],
                "confidence": "high",
                "data_sources": data_sources,
            }
            self.trace.append({"question": question, "tool_calls": tool_calls, "result": payload})
            return payload
        if "allocation" in lower or "cash" in lower:
            summary = self.services["portfolio_service"].get_portfolio_summary(refresh_prices=False)
            alloc = self.services["allocation_service"].recommend_allocation(summary, cash_available=500)
            tool_calls.append({"tool": "recommend_allocation", "input": {"cash_available": 500}})
            data_sources.append("recommend_allocation")
            payload = {
                "summary": alloc["recommendation"],
                "action": "rebalance",
                "amount_usd": 500,
                "tickers": [p["ticker"] for p in summary.get("positions", [])[:2]],
                "reasoning": ["Replay LLM used allocation engine output."],
                "risks": ["Mocked decision path may differ from live tool-calling model."],
                "confidence": "medium",
                "data_sources": data_sources,
            }
            self.trace.append({"question": question, "tool_calls": tool_calls, "result": payload})
            return payload
        payload = {
            "summary": "Replay LLM: no_action.",
            "action": "no_action",
            "amount_usd": None,
            "tickers": [],
            "reasoning": ["Default replay path."],
            "risks": [],
            "confidence": "low",
            "data_sources": [],
        }
        self.trace.append({"question": question, "tool_calls": tool_calls, "result": payload})
        return payload


class ReplayDiscoveryService:
    def build_universe(self, max_tickers: int = 80) -> list[str]:
        return ["NVDA", "MSFT", "GOOGL", "QQQ", "RKLB"]


@dataclass
class ReplayHarness:
    price_provider: ReplayPriceProvider
    research_service: ReplayResearchService
    portfolio_service: PortfolioService
    allocation_service: AllocationService
    chat_service: InvestmentChatService
    report_service: ReportService
    gem_backtest_service: GemBacktestService
    signal_backtest_service: SignalBacktestService
    verification_service: VerificationService
    orchestrator: ReplayOrchestrator
    classifier: EventClassifier

    @classmethod
    def build(cls, *, series_by_ticker: dict[str, list[dict[str, Any]]], briefs: dict[str, dict[str, Any]]) -> "ReplayHarness":
        price_provider = ReplayPriceProvider(series_by_ticker)
        db_path = Path(tempfile.mkdtemp(prefix="mypeice-replay-")) / "replay.sqlite3"
        store = InvestmentStore(db_path)
        portfolio_service = PortfolioService(store=store, price_provider=price_provider)
        allocation_service = AllocationService(price_service=price_provider)
        research_service = ReplayResearchService(briefs, price_provider)
        chat_service = InvestmentChatService(
            portfolio_service=portfolio_service,
            price_service=price_provider,
            research_service=research_service,
            allocation_service=allocation_service,
        )
        report_service = ReportService(
            portfolio_service=portfolio_service,
            price_service=price_provider,
            research_service=research_service,
            allocation_service=allocation_service,
            discovery_service=ReplayDiscoveryService(),
        )
        gem_backtest_service = GemBacktestService(price_provider=price_provider)
        signal_backtest_service = SignalBacktestService(store=store, price_provider=price_provider)
        services = {
            "price_service": price_provider,
            "portfolio_service": portfolio_service,
            "research_service": research_service,
            "allocation_service": allocation_service,
        }
        return cls(
            price_provider=price_provider,
            research_service=research_service,
            portfolio_service=portfolio_service,
            allocation_service=allocation_service,
            chat_service=chat_service,
            report_service=report_service,
            gem_backtest_service=gem_backtest_service,
            signal_backtest_service=signal_backtest_service,
            verification_service=VerificationService(),
            orchestrator=ReplayOrchestrator(services),
            classifier=EventClassifier(),
        )


def build_synthetic_replay_window(days: int = 20) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    today = date.today()
    start = today - timedelta(days=days - 1)
    tickers = {
        "QQQ": (400.0, 0.8),
        "NVDA": (100.0, 1.6),
        "MSFT": (300.0, 0.5),
        "GOOGL": (150.0, 0.7),
        "RKLB": (6.0, 0.15),
    }
    series_by_ticker: dict[str, list[dict[str, Any]]] = {}
    for ticker, (base, step) in tickers.items():
        rows = []
        for i in range(days):
            current = start + timedelta(days=i)
            rows.append({
                "ticker": ticker,
                "date": current.isoformat(),
                "close": round(base + i * step, 2),
                "volume": 1_000_000 + i * 10_000,
            })
        series_by_ticker[ticker] = rows

    briefs = {
        "NVDA": {
            "agent": "research",
            "ticker": "NVDA",
            "summary": "NVDA research brief: public-source signal is bullish from replay evidence.",
            "sentiment": {"label": "bullish", "counts": {"bullish": 3, "bearish": 0, "neutral": 1}},
            "news": [
                {
                    "title": "Nvidia posts strong replay earnings",
                    "source": "Reuters",
                    "url": "https://example.com/nvda",
                    "published_at": f"{today.isoformat()}T12:00:00+00:00",
                    "sentiment": "bullish",
                }
            ],
            "analyst_recommendations": {"price_targets": {"targetMeanPrice": 140.0}, "evidence": []},
            "api_key_status": {"brave_search": False, "serpapi": False},
        }
    }
    events = [
        {
            "title": "NVDA raises guidance after strong earnings",
            "source": "Reuters",
            "url": "https://example.com/nvda-guidance",
            "published_at": f"{today.isoformat()}T12:00:00+00:00",
            "summary": "Nvidia raises guidance after earnings beat.",
            "sentiment": "bullish",
            "primary_ticker": "NVDA",
        },
        {
            "title": "MSFT faces antitrust scrutiny",
            "source": "Reuters",
            "url": "https://example.com/msft-antitrust",
            "published_at": f"{today.isoformat()}T12:00:00+00:00",
            "summary": "Microsoft antitrust concerns return.",
            "sentiment": "bearish",
            "primary_ticker": "MSFT",
        },
    ]
    return series_by_ticker, briefs, events


def replay_day_summary(harness: ReplayHarness, events: list[dict[str, Any]]) -> dict[str, Any]:
    classified = harness.classifier.classify_many(events)
    verification = harness.verification_service.verify_coverage(
        "NVDA",
        classified,
        {"per_source": {"ticker:NVDA": {"status": "ok"}, "ticker:MSFT": {"status": "ok"}}},
    )
    chat_research = harness.chat_service.handle_message("search latest NVDA news")
    chat_action = harness.chat_service.handle_message("best allocation with $500 cash")
    report = harness.report_service.generate_current_report(monthly_budget=500, hidden_gem_limit=3)
    orchestrator = harness.orchestrator.run("Should I buy NVDA?", extra_context="include research")
    gem_candidates = harness.gem_backtest_service.get_current_candidates(universe=["NVDA", "MSFT", "GOOGL", "RKLB"], top_n=2)
    signal_summary = harness.signal_backtest_service.summary("NVDA", event_type="general_news")
    return {
        "classified_count": len(classified),
        "verification": verification,
        "chat_research": chat_research,
        "chat_action": chat_action,
        "report": report,
        "orchestrator": orchestrator,
        "gem_candidates": gem_candidates,
        "signal_summary": signal_summary,
        "trace_count": len(harness.orchestrator.trace),
    }


def _extract_ticker(text: str) -> str | None:
    for ticker in ("NVDA", "MSFT", "GOOGL", "QQQ", "RKLB"):
        if ticker in text.upper():
            return ticker
    return None
