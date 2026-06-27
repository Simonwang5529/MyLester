from __future__ import annotations

import json
import tempfile
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from mypeice.api import main
from mypeice.agents.investment.market_memory import MarketMemoryService
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, EntrySignal, PremarketRank,
    RegimeResult, SentimentDivergenceResult, SentimentHarvestRun,
)
from mypeice.agents.investment.storage import InvestmentStore

AS_OF = "2026-06-02"
client = TestClient(main.app)


def _regime(trade_allowed: bool = True) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=trade_allowed,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=1.0, reason="test",
    )


def _mock_run() -> SentimentHarvestRun:
    return SentimentHarvestRun(
        as_of=AS_OF,
        generated_at="2026-06-02T08:00:00Z",
        regime=_regime(),
        catalysts=[
            CatalystSignal(ticker="TSLA", as_of=AS_OF, catalyst_score=70,
                           reason="analyst upgrade", news_intensity=2,
                           analyst_intensity=2, earnings_surprise_prob=0,
                           social_activity_spike=1),
        ],
        divergences=[
            SentimentDivergenceResult(
                ticker="TSLA", as_of=AS_OF,
                sentiment_score=70.0, price_reaction_score=30.0,
                emotion_gap=40.0, direction="long_setup",
            ),
        ],
        ranked=[
            PremarketRank(ticker="TSLA", as_of=AS_OF, rank=1,
                          composite_score=0.80, emotion_gap=40.0,
                          catalyst_score=70, direction="long_setup"),
        ],
        entry_signals=[
            EntrySignal(ticker="TSLA", as_of=AS_OF, signal_type="orb_long",
                        entry_price=200.0, or_high=202.0, or_low=196.0,
                        vwap=199.5, vwap_confirms=True, volume_confirms=True,
                        position_size_multiplier=1.0),
        ],
    )


def test_regime_endpoint_returns_200():
    with patch(
        "mypeice.api.main.MarketRegimeAgent",
        return_value=type("A", (), {"run": lambda self, **_: _regime()})(),
    ):
        resp = client.get("/sentiment/regime")
    assert resp.status_code == 200
    data = resp.json()
    assert "market_regime" in data
    assert "regime_score" in data
    assert "trade_allowed" in data


def test_harvest_endpoint_returns_summary():
    mock_log = type("L", (), {"save_run": lambda self, r: None})()
    mock_harvester = type("H", (), {"run": lambda self, **_: _mock_run()})()
    with patch("mypeice.api.main.SentimentHarvester", return_value=mock_harvester), \
         patch("mypeice.api.main.SentimentSignalLog", return_value=mock_log):
        resp = client.post("/sentiment/harvest")
    assert resp.status_code == 200
    data = resp.json()
    assert data["trade_allowed"] is True
    assert data["regime_score"] == 72
    assert data["catalysts_scanned"] == 1
    assert data["ranked_count"] == 1
    assert data["entry_signals_count"] == 1
    assert len(data["entry_signals"]) == 1
    assert data["entry_signals"][0]["ticker"] == "TSLA"


def test_signals_endpoint_returns_list():
    mock_log = type("L", (), {
        "list_signals": lambda self, days=7: [
            {"ticker": "TSLA", "signal_type": "orb_long", "as_of": AS_OF,
             "catalyst_score": 70, "emotion_gap": 40.0}
        ]
    })()
    with patch("mypeice.api.main.SentimentSignalLog", return_value=mock_log):
        resp = client.get("/sentiment/signals?days=7")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert data[0]["ticker"] == "TSLA"


def test_emotion_hunter_endpoint_returns_required_shape(tmp_path):
    mock_agent = type("E", (), {
        "run": lambda self, max_discovered=12, deadline_seconds=12.0: {
            "as_of": "2026-06-03",
            "top_10_emotion_candidates": [{"ticker": "TSLA", "emotion_score": 88}],
            "best_3_opportunities": [{"ticker": "TSLA"}],
            "actionable_candidates": [{"ticker": "TSLA"}],
            "crowded_trades": [],
            "emotion_leaderboard": [{"ticker": "TSLA"}],
            "opening_risk_level": "medium",
            "final_recommendation": {"action": "probe_only", "candidate_tickers": ["TSLA"]},
        }
    })()
    memory = MarketMemoryService(store=InvestmentStore(tmp_path / "market-memory.sqlite3"))
    with patch("mypeice.api.main.emotion_hunter_agent", mock_agent), \
            patch("mypeice.api.main.market_memory_service", memory):
        resp = client.get("/investment/emotion-hunter")
    assert resp.status_code == 200
    data = resp.json()
    assert data["opening_risk_level"] == "medium"
    assert data["top_10_emotion_candidates"][0]["ticker"] == "TSLA"
    assert data["final_recommendation"]["action"] == "probe_only"
    assert data["market_memory"]["observations_saved"] == 1
