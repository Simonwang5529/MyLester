"""Tests for exit_plan module."""
from __future__ import annotations

import pytest

from mypeice.agents.investment.config import ACCOUNT_RISK_PCT, RISK_PROFILES
from mypeice.agents.investment.exit_plan import (
    NoOpExitPlanService,
    build_fallback_exit_plan,
)

_MODERATE = RISK_PROFILES["moderate"]  # stop_loss_pct = 0.15


def test_build_fallback_exit_plan_basic():
    plan = build_fallback_exit_plan(
        ticker="TEST",
        entry_zone=100.0,
        atr_14=5.0,
        swing_low=88.0,
        risk_profile=_MODERATE,
        account_value=40_000.0,
    )
    assert plan["initial_stop"] >= 80.0, "stop must not exceed 20% distance"
    assert 110.0 <= plan["take_profit_1"] <= 118.0, f"tp1={plan['take_profit_1']}"
    assert 118.0 <= plan["take_profit_2"] <= 130.0, f"tp2={plan['take_profit_2']}"
    assert plan["position_size_shares"] > 0
    assert plan["ticker"] == "TEST"
    assert plan["generated_by"] == "fallback"


def test_take_profit_caps_applied():
    # Very tight stop → R-multiples push TP past bands; verify clamping
    plan = build_fallback_exit_plan(
        ticker="CLAMP",
        entry_zone=100.0,
        atr_14=0.1,   # tiny ATR → very tight stop → big R multiples if not capped
        swing_low=99.0,
        risk_profile=_MODERATE,
        account_value=40_000.0,
    )
    # tp1 must be within [+10%, +18%] (floor clamped to ~110 in this case)
    assert plan["take_profit_1"] >= 109.99  # ~+10%
    assert plan["take_profit_1"] <= 118.01  # ~+18%
    # tp2 must be within [+18%, +30%]
    assert plan["take_profit_2"] >= 117.99  # ~+18%
    assert plan["take_profit_2"] <= 130.01  # ~+30%

    # Wide stop → R-multiples might be below lower band; verify floor clamping
    plan2 = build_fallback_exit_plan(
        ticker="FLOOR",
        entry_zone=100.0,
        atr_14=30.0,  # huge ATR → stop near 20% cap, wide stop → small R multiples
        swing_low=80.0,
        risk_profile=_MODERATE,
        account_value=40_000.0,
    )
    assert plan2["take_profit_1"] >= 100.0 * 1.10
    assert plan2["take_profit_2"] >= 100.0 * 1.18


def test_risk_per_share_zero_handled():
    """When initial_stop == entry_zone, position_size_shares must be 0 with no crash."""
    from mypeice.agents.investment.config import RiskProfile

    # Craft a profile with 0% stop loss so pct_stop == entry_zone
    zero_stop_profile = RiskProfile(
        level="conservative",
        monthly_deploy_pct=0.05,
        max_position_pct=0.10,
        gem_allocation_pct=0.05,
        stop_loss_pct=0.0,   # 0% → pct_stop = entry_zone * 1.0
        regime_filter_pct=None,
        slippage_bps=30,
        label="ZeroStop",
    )
    # Use entry=100, atr tiny, swing_low at entry → all candidates ≈ entry
    # The cap at 0.80 * entry_zone saves us from negative stops, but
    # pct_stop = 100 * (1-0) = 100 → capped to max(100, 80) = 100.
    # So risk_per_share = 100 - 100 = 0
    plan = build_fallback_exit_plan(
        ticker="ZERO",
        entry_zone=100.0,
        atr_14=0.0,
        swing_low=100.0,
        risk_profile=zero_stop_profile,
        account_value=40_000.0,
    )
    assert plan["position_size_shares"] == 0
    assert plan["risk_per_share"] == 0.0


def test_trailing_stop_structure():
    plan = build_fallback_exit_plan(
        ticker="TS",
        entry_zone=50.0,
        atr_14=2.0,
        swing_low=44.0,
        risk_profile=_MODERATE,
        account_value=10_000.0,
    )
    ts = plan["trailing_stop"]
    assert ts["activation"]["type"] == "profit_pct"
    assert ts["activation"]["value"] == 0.15
    assert ts["rule"]["type"] == "close_below_ema"
    assert ts["rule"]["ema_days"] == 10


def test_noop_service_returns_empty():
    svc = NoOpExitPlanService()
    result = svc.generate(
        "NVDA",
        entry_status="buy_now",
        entry_zone=100.0,
        risk_profile=_MODERATE,
        account_value=40_000.0,
    )
    assert result == {}
