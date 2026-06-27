from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_models import (
    RegimeResult, CatalystSignal, SentimentDivergenceResult,
    PremarketRank, EntrySignal, SentimentHarvestRun,
)
from mypeice.agents.investment.sentiment_regime import _score_regime
from mypeice.agents.investment.sentiment_universe import (
    TIER1_SENTIMENT, TIER2_EVENT, FULL_TRADABLE_UNIVERSE,
)
from mypeice.agents.investment.watchlist import SOURCE_EVENT_TICKERS

AS_OF = "2026-06-02"


def _regime(score: int = 70, vix: float = 16.0, trade_allowed: bool = True,
            size_mult: float = 1.0) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF,
        market_regime="risk_on",
        trade_allowed=trade_allowed,
        regime_score=score,
        vix=vix,
        qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12,
        position_size_multiplier=size_mult,
        reason="test",
    )


def test_models_construct():
    r = _regime()
    assert r.trade_allowed is True
    assert r.regime_score == 70


def test_universe_tiers():
    assert "TSLA" in TIER1_SENTIMENT
    assert "NVDA" in TIER2_EVENT
    assert set(TIER2_EVENT) <= set(SOURCE_EVENT_TICKERS)
    assert {"AVGO", "MRVL", "ORCL"} <= set(TIER2_EVENT)
    assert "QQQ" not in FULL_TRADABLE_UNIVERSE
    assert len(FULL_TRADABLE_UNIVERSE) == len(set(TIER1_SENTIMENT + TIER2_EVENT))


def test_score_regime_risk_on():
    data = {
        "vix": 16.0,
        "qqq_above_50dma": True,
        "qqq_above_200dma": True,
        "qqq_vs_50dma_pct": 0.05,
        "qqq_vs_200dma_pct": 0.12,
        "spy_change_pct": 0.8,
    }
    score, regime, reason = _score_regime(data)
    assert score >= 65
    assert regime == "risk_on"
    assert "VIX" in reason


def test_score_regime_risk_off_low_score():
    data = {
        "vix": 32.0,
        "qqq_above_50dma": False,
        "qqq_above_200dma": False,
        "qqq_vs_50dma_pct": -0.08,
        "qqq_vs_200dma_pct": -0.15,
        "spy_change_pct": -1.2,
    }
    score, regime, reason = _score_regime(data)
    assert score < 40
    assert regime == "risk_off"


def test_score_regime_defensive_when_below_both_mas():
    data = {
        "vix": 18.0,
        "qqq_above_50dma": False,
        "qqq_above_200dma": False,
        "qqq_vs_50dma_pct": -0.02,
        "qqq_vs_200dma_pct": -0.05,
        "spy_change_pct": 0.2,
    }
    score, regime, reason = _score_regime(data)
    assert regime == "defensive"


def test_score_regime_vix_over_28_neutral_score():
    data = {
        "vix": 29.5,
        "qqq_above_50dma": True,
        "qqq_above_200dma": True,
        "qqq_vs_50dma_pct": 0.01,
        "qqq_vs_200dma_pct": 0.04,
        "spy_change_pct": 0.1,
    }
    score, regime, reason = _score_regime(data)
    assert 40 <= score < 65
    assert regime == "neutral"


def test_market_regime_agent_blocked_score():
    from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent

    class _LowRegimeAgent(MarketRegimeAgent):
        def _fetch_macro_data(self):
            return {
                "vix": 35.0,
                "qqq_above_50dma": False,
                "qqq_above_200dma": False,
                "qqq_vs_50dma_pct": -0.10,
                "qqq_vs_200dma_pct": -0.18,
                "spy_change_pct": -2.0,
            }

    agent = _LowRegimeAgent()
    result = agent.run(as_of="2026-06-02")
    assert result.trade_allowed is False
    assert result.regime_score < 40


def test_market_regime_agent_vix_over_28_halves_size():
    from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent

    class _HighVixAgent(MarketRegimeAgent):
        def _fetch_macro_data(self):
            return {
                "vix": 30.0,
                "qqq_above_50dma": True,
                "qqq_above_200dma": True,
                "qqq_vs_50dma_pct": 0.02,
                "qqq_vs_200dma_pct": 0.06,
                "spy_change_pct": 0.3,
            }

    result = _HighVixAgent().run(as_of="2026-06-02")
    assert result.position_size_multiplier == 0.5
