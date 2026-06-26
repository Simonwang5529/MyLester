"""Tests for classify_market_regime and WeeklyPlanService wiring."""
from __future__ import annotations

import pytest

from mypeice.agents.investment.weekly_plan import classify_market_regime


def _make_rows(closes: list[float]) -> list[dict]:
    return [{"close": c} for c in closes]


def test_classify_market_regime_risk_on():
    # Trending upward well above both SMAs, mild drawdown
    base = 100.0
    # 210 rows rising slowly
    closes = [base + i * 0.5 for i in range(210)]
    rows = _make_rows(closes)
    result = classify_market_regime(rows)
    assert result["state"] == "risk_on"
    assert result["multipliers"]["dynamic_multiplier"] == 1.0
    assert result["multipliers"]["alpha_lab_multiplier"] == 1.0


def test_classify_market_regime_cautious():
    # Create scenario where last close is below SMA50
    # Build 210 values that trend down recently so last < sma50
    closes = [200.0 - i * 0.5 for i in range(210)]
    rows = _make_rows(closes)
    result = classify_market_regime(rows)
    # Last value is much lower than earlier values → below SMA50
    assert result["state"] in ("cautious", "defensive")
    assert result["multipliers"]["alpha_lab_multiplier"] == 0.0


def test_classify_market_regime_defensive():
    # 20d drawdown <= -0.10 triggers defensive
    # Build 210 rising rows, then crash last 20
    closes = [100.0 + i * 0.1 for i in range(190)]
    peak = closes[-1]
    # Last 20 days: drop by 12%
    closes += [peak * (1 - 0.12 * (j + 1) / 20) for j in range(20)]
    rows = _make_rows(closes)
    result = classify_market_regime(rows)
    assert result["state"] == "defensive"
    assert result["multipliers"]["dynamic_multiplier"] == 0.0


def test_classify_market_regime_insufficient_data():
    rows = _make_rows([100.0] * 50)
    result = classify_market_regime(rows)
    assert result["state"] == "unknown"
    assert result["multipliers"]["core_multiplier"] == 1.0
    assert result["multipliers"]["dynamic_multiplier"] == 0.5
    assert result["multipliers"]["alpha_lab_multiplier"] == 0.0


def test_classify_market_regime_has_new_fields():
    closes = [100.0 + i * 0.5 for i in range(210)]
    rows = _make_rows(closes)
    result = classify_market_regime(rows)
    assert "qqq_drawdown_20d" in result
    assert "qqq_distance_to_sma50" in result
    assert "qqq_distance_to_sma200" in result
    assert "core_deploy_style" in result
    assert "multipliers" in result
    assert isinstance(result["multipliers"], dict)
