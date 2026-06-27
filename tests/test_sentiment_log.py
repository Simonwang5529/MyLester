from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path

import pytest
from mypeice.agents.investment.sentiment_log import SentimentSignalLog
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, EntrySignal, PremarketRank,
    RegimeResult, SentimentDivergenceResult, SentimentHarvestRun,
)
from mypeice.agents.investment.storage import InvestmentStore

AS_OF = date.today().isoformat()


def _make_store() -> InvestmentStore:
    tmp = tempfile.mktemp(suffix=".db")
    return InvestmentStore(db_path=tmp)


def _regime() -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=True,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=1.0, reason="test",
    )


def _entry_signal(ticker: str, stype: str = "orb_long") -> EntrySignal:
    return EntrySignal(
        ticker=ticker, as_of=AS_OF, signal_type=stype,
        entry_price=100.0, or_high=102.0, or_low=98.0, vwap=100.5,
        vwap_confirms=True, volume_confirms=True,
        position_size_multiplier=1.0,
    )


def _rank(ticker: str) -> PremarketRank:
    return PremarketRank(
        ticker=ticker, as_of=AS_OF, rank=1,
        composite_score=0.75, emotion_gap=40.0,
        catalyst_score=70, direction="long_setup",
    )


def _run(entry_signals=None, ranked=None) -> SentimentHarvestRun:
    return SentimentHarvestRun(
        as_of=AS_OF,
        generated_at=f"{AS_OF}T08:00:00Z",
        regime=_regime(),
        catalysts=[],
        divergences=[],
        ranked=ranked or [],
        entry_signals=entry_signals or [],
    )


def test_save_entry_signals_persists_rows():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("TSLA"), _entry_signal("CRDO", "orb_short")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    assert len(rows) == 2
    tickers = {r["ticker"] for r in rows}
    assert "TSLA" in tickers
    assert "CRDO" in tickers


def test_save_pre_market_only_when_no_entry_signals():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(ranked=[_rank("ARM"), _rank("PLTR")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    assert len(rows) == 2
    assert all(r["signal_type"] == "pre_market_only" for r in rows)


def test_list_signals_filters_by_days():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("TSLA")])
    log.save_run(run)
    rows_7 = log.list_signals(days=7)
    rows_0 = log.list_signals(days=0)
    assert len(rows_7) == 1
    assert len(rows_0) == 1


def test_executed_always_false():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("NVDA")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    assert rows[0]["executed"] == 0


def test_raw_json_stored():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("META")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    raw = json.loads(rows[0]["raw_json"])
    assert raw["ticker"] == "META"
