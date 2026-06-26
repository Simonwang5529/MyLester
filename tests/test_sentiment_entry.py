from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_entry import EntryEngine, _compute_or, _compute_vwap
from mypeice.agents.investment.sentiment_models import EntrySignal, PremarketRank, RegimeResult

AS_OF = "2026-06-02"


def _regime(trade_allowed: bool = True, size_mult: float = 1.0) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=trade_allowed,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=size_mult, reason="test",
    )


def _rank(ticker: str = "TSLA", direction: str = "long_setup") -> PremarketRank:
    return PremarketRank(
        ticker=ticker, as_of=AS_OF, rank=1,
        composite_score=0.75, emotion_gap=40.0, catalyst_score=70,
        direction=direction,
    )


def _bars(
    or_high: float = 200.0,
    or_low: float = 190.0,
    current_close: float = 202.0,
    current_volume: int = 3_000_000,
    base_volume: int = 1_000_000,
) -> list[dict]:
    """Generate mock 5m bars: 3 opening range bars + 1 breakout bar."""
    return [
        {"time": "09:30", "open": 195.0, "high": or_high, "low": or_low,
         "close": 195.0, "volume": base_volume},
        {"time": "09:35", "open": 195.0, "high": 198.0, "low": 193.0,
         "close": 196.0, "volume": base_volume},
        {"time": "09:40", "open": 196.0, "high": 199.0, "low": 194.0,
         "close": 197.0, "volume": base_volume},
        # Breakout bar at 09:45
        {"time": "09:45", "open": 197.0, "high": current_close + 1.0,
         "low": 196.0, "close": current_close, "volume": current_volume},
    ]


def test_compute_or():
    bars = _bars(or_high=202.0, or_low=191.0)
    high, low = _compute_or(bars)
    assert high == 202.0
    assert low == 191.0


def test_compute_vwap_positive():
    bars = _bars()
    vwap = _compute_vwap(bars)
    assert vwap > 0


def test_orb_long_signal():
    """Price breaks above OR_High, above VWAP, volume confirms → orb_long."""
    bars = _bars(or_high=200.0, or_low=190.0, current_close=202.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank(direction="long_setup"))
    assert signal.signal_type == "orb_long"
    assert signal.executed is False
    assert signal.mode == "signal_only"


def test_orb_short_signal():
    """Price breaks below OR_Low, below VWAP, volume confirms → orb_short."""
    bars = _bars(or_high=200.0, or_low=190.0, current_close=188.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank(direction="fade_setup"))
    assert signal.signal_type == "orb_short"


def test_no_signal_when_price_inside_range():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=195.0)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank())
    assert signal.signal_type == "no_signal"


def test_no_signal_when_regime_blocked():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=202.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(trade_allowed=False), _rank())
    assert signal.signal_type == "no_signal"


def test_no_signal_when_insufficient_bars():
    engine = EntryEngine(_bars_provider=lambda _: [])
    signal = engine.evaluate("TSLA", _regime(), _rank())
    assert signal.signal_type == "no_signal"


def test_position_size_multiplier_propagated():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=202.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(size_mult=0.5), _rank())
    assert signal.position_size_multiplier == 0.5


def test_or_high_low_set_on_no_signal():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=195.0)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank())
    assert signal.or_high == 200.0
    assert signal.or_low == 190.0
