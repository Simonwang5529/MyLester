from __future__ import annotations

import pandas as pd
import pytest

from mypeice.agents.investment.shadow_live.retention_signal import compute_trend_persistence_score


def _make_bars(dates_closes: list[tuple[str, float]]) -> pd.DataFrame:
    """Build a minimal 30m-bar DataFrame from (date, close) pairs."""
    index = [pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=14) for d, _ in dates_closes]
    closes = [c for _, c in dates_closes]
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": [1000] * len(closes)},
        index=index,
    )


def _ts(date: str) -> pd.Timestamp:
    return pd.Timestamp(date, tz="UTC") + pd.Timedelta(hours=20)


def test_rising_position_scores_high():
    bars = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 105.0), ("2026-05-05", 110.0)])
    score = compute_trend_persistence_score("MRVL", "2026-05-01", _ts("2026-05-05"), 100.0, {"MRVL": bars})
    assert score is not None
    assert score > 60, f"Expected >60 for rising position, got {score}"


def test_falling_position_scores_low():
    bars = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 95.0), ("2026-05-05", 90.0)])
    score = compute_trend_persistence_score("CLS", "2026-05-01", _ts("2026-05-05"), 100.0, {"CLS": bars})
    assert score is not None
    assert score < 40, f"Expected <40 for falling position, got {score}"


def test_rising_beats_falling():
    bars_win = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 107.0), ("2026-05-05", 110.0)])
    bars_lose = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 93.0), ("2026-05-05", 90.0)])
    score_win = compute_trend_persistence_score("WIN", "2026-05-01", _ts("2026-05-05"), 100.0, {"WIN": bars_win})
    score_lose = compute_trend_persistence_score("LOSE", "2026-05-01", _ts("2026-05-05"), 100.0, {"LOSE": bars_lose})
    assert score_win is not None and score_lose is not None
    assert score_win > score_lose


def test_returns_none_when_ticker_missing():
    score = compute_trend_persistence_score("MISSING", "2026-05-01", _ts("2026-05-05"), 100.0, {})
    assert score is None


def test_returns_none_for_empty_dataframe():
    score = compute_trend_persistence_score("EMPTY", "2026-05-01", _ts("2026-05-05"), 100.0, {"EMPTY": pd.DataFrame()})
    assert score is None


def test_returns_none_for_zero_entry_price():
    bars = _make_bars([("2026-05-01", 100.0), ("2026-05-05", 110.0)])
    score = compute_trend_persistence_score("X", "2026-05-01", _ts("2026-05-05"), 0.0, {"X": bars})
    assert score is None


def test_no_bars_before_entry_returns_none():
    bars = _make_bars([("2026-04-28", 100.0), ("2026-04-29", 102.0)])
    score = compute_trend_persistence_score("X", "2026-05-01", _ts("2026-05-05"), 100.0, {"X": bars})
    assert score is None


def test_score_bounded_0_to_100():
    bars = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 130.0), ("2026-05-05", 150.0)])
    score = compute_trend_persistence_score("X", "2026-05-01", _ts("2026-05-05"), 100.0, {"X": bars})
    assert score is not None
    assert 0.0 <= score <= 100.0

    bars2 = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 70.0), ("2026-05-05", 60.0)])
    score2 = compute_trend_persistence_score("Y", "2026-05-01", _ts("2026-05-05"), 100.0, {"Y": bars2})
    assert score2 is not None
    assert 0.0 <= score2 <= 100.0


def test_flat_position_scores_near_midpoint():
    bars = _make_bars([("2026-05-01", 100.0), ("2026-05-02", 100.2), ("2026-05-05", 99.8)])
    score = compute_trend_persistence_score("FLAT", "2026-05-01", _ts("2026-05-05"), 100.0, {"FLAT": bars})
    assert score is not None
    assert 35.0 <= score <= 65.0, f"Flat position should be near midpoint, got {score}"


def test_versions_match_when_warmup_is_unavailable():
    bars = _make_bars(
        [
            ("2026-05-01", 100.0),
            ("2026-05-02", 101.0),
            ("2026-05-03", 102.0),
            ("2026-05-04", 101.0),
            ("2026-05-05", 102.0),
        ]
    )
    score_v1 = compute_trend_persistence_score("FLAT", "2026-05-03", _ts("2026-05-05"), 101.0, {"FLAT": bars}, version="v1")
    score_v2 = compute_trend_persistence_score("FLAT", "2026-05-03", _ts("2026-05-05"), 101.0, {"FLAT": bars}, version="v2")
    assert score_v1 is not None and score_v2 is not None
    assert score_v1 == score_v2


def test_v2_reversal_like_context_can_improve_score():
    bars = _make_bars(
        [
            ("2026-05-15", 120.0),
            ("2026-05-16", 118.0),
            ("2026-05-17", 116.0),
            ("2026-05-18", 114.0),
            ("2026-05-19", 112.0),
            ("2026-05-20", 110.0),
            ("2026-05-21", 108.0),
            ("2026-05-22", 106.0),
            ("2026-05-23", 104.0),
            ("2026-05-24", 102.0),
            ("2026-05-25", 101.0),
            ("2026-05-26", 100.0),
            ("2026-05-27", 100.0),
            ("2026-05-28", 101.0),
            ("2026-05-29", 102.0),
            ("2026-05-30", 85.0),
            ("2026-05-31", 85.5),
        ]
    )
    score_v1 = compute_trend_persistence_score("REV", "2026-05-30", _ts("2026-05-31"), 85.0, {"REV": bars}, version="v1")
    score_v2 = compute_trend_persistence_score("REV", "2026-05-30", _ts("2026-05-31"), 85.0, {"REV": bars}, version="v2")
    assert score_v1 is not None and score_v2 is not None
    assert score_v2 >= score_v1
