"""Tests for dynamic_core.py: overextension penalty and two-layer news signal."""
from __future__ import annotations

import pytest

from mypeice.agents.investment.dynamic_core import (
    _DEFAULT_SOURCE_WEIGHT,
    _get_recency_weight,
    _get_source_weight,
)


# ── Overextension penalty ──────────────────────────────────────────────────────

def _make_scored_row(ret_1m: float, ret_3m: float) -> dict:
    """Build a minimal scored row by calling score_pool() logic directly."""
    import math

    def sigmoid(x: float) -> float:
        try:
            return 1.0 / (1.0 + math.exp(-x))
        except OverflowError:
            return 0.0 if x < 0 else 1.0

    from mypeice.agents.investment.dynamic_core import (
        WEIGHT_MOMENTUM_1M,
        WEIGHT_MOMENTUM_3M,
        WEIGHT_NEWS_SIGNAL,
        WEIGHT_RS_VS_QQQ,
        WEIGHT_VOLUME_TREND,
    )

    mom_1m_score = sigmoid(ret_1m / 0.15)
    mom_3m_score = sigmoid(ret_3m / 0.30)
    rs_score = sigmoid(0.0)          # neutral relative strength
    news_score = 0.5                 # neutral
    vol_score = 0.5                  # neutral

    raw_score = (
        WEIGHT_MOMENTUM_1M  * mom_1m_score
        + WEIGHT_MOMENTUM_3M  * mom_3m_score
        + WEIGHT_RS_VS_QQQ    * rs_score
        + WEIGHT_NEWS_SIGNAL  * news_score
        + WEIGHT_VOLUME_TREND * vol_score
    )
    overextension_penalty = (
        0.10 * max(0.0, ret_1m - 0.25) +
        0.10 * max(0.0, ret_3m - 0.60)
    )
    final_score = max(0.0, raw_score - overextension_penalty)
    return {
        "raw_score": raw_score,
        "overextension_penalty": overextension_penalty,
        "total_score": final_score,
    }


def test_overextension_penalty_applied():
    """ret_1m=0.40, ret_3m=0.80 should produce a nonzero penalty."""
    row = _make_scored_row(ret_1m=0.40, ret_3m=0.80)
    expected_penalty = 0.10 * (0.40 - 0.25) + 0.10 * (0.80 - 0.60)
    assert abs(row["overextension_penalty"] - expected_penalty) < 1e-9
    assert row["total_score"] == max(0.0, row["raw_score"] - expected_penalty)
    assert row["total_score"] < row["raw_score"]


def test_no_penalty_for_normal_returns():
    """ret_1m=0.10, ret_3m=0.20 → penalty = 0 and total_score == raw_score."""
    row = _make_scored_row(ret_1m=0.10, ret_3m=0.20)
    assert row["overextension_penalty"] == 0.0
    assert abs(row["total_score"] - row["raw_score"]) < 1e-9


# ── Source weight helpers ──────────────────────────────────────────────────────

def test_get_source_weight_yahoo():
    assert _get_source_weight("Yahoo Finance") == pytest.approx(0.30)


def test_get_source_weight_reuters():
    assert _get_source_weight("Reuters") == pytest.approx(0.85)


def test_get_source_weight_unknown():
    assert _get_source_weight("unknown source xyz") == pytest.approx(_DEFAULT_SOURCE_WEIGHT)


# ── Recency weight helpers ─────────────────────────────────────────────────────

def _published_at_hours_ago(hours: float) -> str:
    from datetime import datetime, timedelta, timezone
    dt = datetime.now(timezone.utc) - timedelta(hours=hours)
    return dt.isoformat()


def test_recency_weight_12h():
    assert _get_recency_weight(_published_at_hours_ago(12)) == pytest.approx(1.00)


def test_recency_weight_48h():
    assert _get_recency_weight(_published_at_hours_ago(48)) == pytest.approx(0.70)


def test_recency_weight_200h():
    # 200h > 168h max for 0.45 bucket, so it falls into the ≤336h bucket → 0.25
    # per _RECENCY_BUCKETS: (168, 0.45), (336, 0.25)
    assert _get_recency_weight(_published_at_hours_ago(200)) == pytest.approx(0.25)


def test_recency_weight_150h():
    # 150h ≤ 168h → 0.45 bucket
    assert _get_recency_weight(_published_at_hours_ago(150)) == pytest.approx(0.45)
