from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_catalyst import (
    CatalystScanner,
    _compute_catalyst_score,
    _score_ticker_events,
)
from mypeice.agents.investment.sentiment_models import CatalystSignal

AS_OF = "2026-06-02"


def test_compute_catalyst_score_all_zeros():
    assert _compute_catalyst_score(0, 0, 0, 0) == 0


def test_compute_catalyst_score_all_max():
    # 3+3+3+3 = 12, 12/12*100 = 100
    assert _compute_catalyst_score(3, 3, 3, 3) == 100


def test_compute_catalyst_score_partial():
    score = _compute_catalyst_score(2, 1, 0, 1)
    assert 0 < score < 100
    assert isinstance(score, int)


def test_score_ticker_events_no_events():
    sig = _score_ticker_events("TSLA", [], as_of=AS_OF)
    assert sig.ticker == "TSLA"
    assert sig.catalyst_score == 0
    assert sig.news_intensity == 0
    assert sig.analyst_intensity == 0


def test_score_ticker_events_analyst_upgrade():
    events = [
        {
            "event_type": "analyst_rating",
            "direction": "bullish",
            "affected_tickers": ["TSLA"],
            "headline": "Goldman upgrades TSLA to buy",
        },
        {
            "event_type": "analyst_price_target",
            "direction": "bullish",
            "affected_tickers": ["TSLA"],
            "headline": "Goldman raises TSLA target to 350",
        },
    ]
    sig = _score_ticker_events("TSLA", events, as_of=AS_OF)
    assert sig.analyst_intensity == 2
    assert sig.catalyst_score > 0


def test_score_ticker_events_earnings():
    events = [
        {
            "event_type": "earnings",
            "direction": "bullish",
            "affected_tickers": ["CRDO"],
            "headline": "CRDO beats EPS estimates",
        },
    ]
    sig = _score_ticker_events("CRDO", events, as_of=AS_OF)
    assert sig.earnings_surprise_prob == 1
    assert sig.catalyst_score > 0


def test_score_ticker_events_only_other_tickers_ignored():
    events = [
        {
            "event_type": "analyst_rating",
            "direction": "bullish",
            "affected_tickers": ["NVDA"],
            "headline": "NVDA upgraded",
        },
    ]
    sig = _score_ticker_events("TSLA", events, as_of=AS_OF)
    assert sig.analyst_intensity == 0
    assert sig.catalyst_score == 0


def test_catalyst_scanner_scan_returns_signal_per_ticker():
    class _MockCollector:
        def collect_all(self):
            return [
                {
                    "event_type": "analyst_rating",
                    "direction": "bullish",
                    "affected_tickers": ["ARM"],
                    "headline": "ARM upgraded",
                },
            ]

    class _MockClassifier:
        def classify_many(self, events):
            return events  # already classified

    scanner = CatalystScanner(
        collector=_MockCollector(),
        classifier=_MockClassifier(),
    )
    signals = scanner.scan(["ARM", "WULF"], as_of=AS_OF)
    assert len(signals) == 2
    arm = next(s for s in signals if s.ticker == "ARM")
    wulf = next(s for s in signals if s.ticker == "WULF")
    assert arm.analyst_intensity >= 1
    assert wulf.catalyst_score == 0
