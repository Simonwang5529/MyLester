from __future__ import annotations

from typing import Any
import pytest

from mypeice.agents.investment.sentiment_harvester import SentimentHarvester
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, EntrySignal, PremarketRank,
    RegimeResult, SentimentDivergenceResult,
)

AS_OF = "2026-06-02"


def _regime(trade_allowed: bool = True) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=trade_allowed,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=1.0, reason="test",
    )


class _MockRegimeAgent:
    def __init__(self, regime: RegimeResult):
        self._regime = regime
    def run(self, as_of=None):
        return self._regime


class _MockCatalystScanner:
    def __init__(self, signals: list):
        self._signals = signals
    def scan(self, universe=None, as_of=None):
        return self._signals


class _MockDivergenceAgent:
    def __init__(self, results: dict):
        self._results = results
    def analyze(self, catalyst, premarket_return_pct, relative_volume,
                gap_size_pct, sector_return_pct=0.0):
        ticker = catalyst.ticker
        if ticker in self._results:
            return self._results[ticker]
        return SentimentDivergenceResult(
            ticker=ticker, as_of=AS_OF,
            sentiment_score=50.0, price_reaction_score=30.0,
            emotion_gap=20.0, direction="neutral",
        )


class _MockRanker:
    def __init__(self, ranked: list):
        self._ranked = ranked
    def rank(self, divergences, catalysts, top_n=5):
        return self._ranked


class _MockEntryEngine:
    def __init__(self, signal_type: str = "no_signal"):
        self._type = signal_type
    def evaluate(self, ticker, regime, rank, as_of=None):
        return EntrySignal(
            ticker=ticker, as_of=AS_OF, signal_type=self._type,
            entry_price=100.0 if self._type != "no_signal" else None,
            or_high=102.0, or_low=98.0, vwap=100.5,
            vwap_confirms=(self._type != "no_signal"),
            volume_confirms=(self._type != "no_signal"),
            position_size_multiplier=1.0,
        )


class _MockPriceService:
    def get_current_price(self, ticker: str) -> dict[str, Any]:
        return {"ticker": ticker, "price": 100.0, "change_pct": 1.5,
                "volume": 2_000_000, "timestamp": "2026-06-02T09:00:00"}
    def get_price_range(self, ticker: str, start: str, end: str) -> list[dict[str, Any]]:
        return [{"ticker": ticker, "date": f"2026-05-{i:02d}", "open": 98.0,
                 "high": 101.0, "low": 97.0, "close": 100.0, "volume": 1_000_000}
                for i in range(1, 22)]


def _make_cat(ticker: str) -> CatalystSignal:
    return CatalystSignal(
        ticker=ticker, as_of=AS_OF, catalyst_score=65, reason="test",
        news_intensity=2, analyst_intensity=1, earnings_surprise_prob=1,
        social_activity_spike=1,
    )


def _make_rank(ticker: str) -> PremarketRank:
    return PremarketRank(
        ticker=ticker, as_of=AS_OF, rank=1, composite_score=0.72,
        emotion_gap=35.0, catalyst_score=65, direction="long_setup",
    )


def test_early_exit_when_regime_blocked():
    harvester = SentimentHarvester(
        regime_agent=_MockRegimeAgent(_regime(trade_allowed=False)),
        catalyst_scanner=_MockCatalystScanner([]),
        price_service=_MockPriceService(),
    )
    run = harvester.run(as_of=AS_OF)
    assert run.regime.trade_allowed is False
    assert run.catalysts == []
    assert run.entry_signals == []


def test_full_run_produces_entry_signals():
    tickers = ["TSLA", "CRDO"]
    cats = [_make_cat(t) for t in tickers]
    ranks = [_make_rank(t) for t in tickers]
    harvester = SentimentHarvester(
        regime_agent=_MockRegimeAgent(_regime()),
        catalyst_scanner=_MockCatalystScanner(cats),
        divergence_agent=_MockDivergenceAgent({}),
        ranker=_MockRanker(ranks),
        entry_engine=_MockEntryEngine("orb_long"),
        price_service=_MockPriceService(),
        universe=tickers,
    )
    run = harvester.run(as_of=AS_OF)
    assert len(run.catalysts) == 2
    assert len(run.ranked) == 2
    assert len(run.entry_signals) == 2
    assert all(s.signal_type == "orb_long" for s in run.entry_signals)


def test_run_as_of_date_propagated():
    harvester = SentimentHarvester(
        regime_agent=_MockRegimeAgent(_regime()),
        catalyst_scanner=_MockCatalystScanner([]),
        price_service=_MockPriceService(),
    )
    run = harvester.run(as_of=AS_OF)
    assert run.as_of == AS_OF


def test_fetch_premarket_stats_returns_primitives():
    harvester = SentimentHarvester(price_service=_MockPriceService())
    stats = harvester._fetch_premarket_stats("TSLA")
    assert "premarket_return_pct" in stats
    assert "relative_volume" in stats
    assert "gap_size_pct" in stats
    assert "sector_return_pct" in stats
    assert isinstance(stats["relative_volume"], float)
