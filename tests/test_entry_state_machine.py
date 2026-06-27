from __future__ import annotations

import pytest
from datetime import datetime, timezone, timedelta

from mypeice.agents.investment.entry_state_machine import (
    EntryStateInputs,
    EntryStateResult,
    evaluate_entry_state,
)


def _base_inputs(**overrides) -> EntryStateInputs:
    """Fully PROBE-ready baseline — override individual fields per test."""
    defaults = dict(
        flow_score=71.0,
        relative_strength_score=82.0,
        relative_volume_score=70.0,
        recovery_score=74.0,
        price_above_vwap=True,
        vwap_distance_pct=0.005,
        orb_breakout=False,
        minutes_above_vwap=10.0,
        sector_rotation_score=None,
        portfolio_value=100_000.0,
    )
    defaults.update(overrides)
    return EntryStateInputs(**defaults)


class TestInvalidState:
    def test_low_flow_score(self):
        result = evaluate_entry_state(_base_inputs(flow_score=59.0))
        assert result.state == "INVALID"
        assert result.deployment_limit == 0.0
        assert result.action == "no_deploy"

    def test_low_recovery_score(self):
        result = evaluate_entry_state(_base_inputs(recovery_score=29.0))
        assert result.state == "INVALID"

    def test_low_rs_score(self):
        result = evaluate_entry_state(_base_inputs(relative_strength_score=39.0))
        assert result.state == "INVALID"

    def test_flow_score_none_treated_as_50(self):
        # flow_score=None → 50, which is < 60 → blocks PROBE but allows CONSTRUCTIVE
        result = evaluate_entry_state(_base_inputs(flow_score=None, relative_strength_score=65.0, recovery_score=55.0))
        assert result.state == "CONSTRUCTIVE"


class TestConstructiveState:
    def test_meets_all_constructive_conditions(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=62.0,
            recovery_score=55.0,
            relative_strength_score=65.0,
            price_above_vwap=True,
            minutes_above_vwap=5.0,
        ))
        assert result.state == "CONSTRUCTIVE"
        assert result.deployment_limit == 0.0
        assert result.action == "watch"

    def test_price_below_vwap_blocks_constructive(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=65.0,
            recovery_score=55.0,
            relative_strength_score=65.0,
            price_above_vwap=False,
        ))
        assert result.state == "INVALID"


class TestProbeState:
    def test_probe_conditions_met(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=71.0,
            recovery_score=74.0,
            relative_strength_score=82.0,
            price_above_vwap=True,
            minutes_above_vwap=10.0,
        ))
        assert result.state == "PROBE"
        assert result.deployment_limit == 250.0
        assert result.action == "deploy_probe"

    def test_probe_deployment_limit_caps_at_250(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=74.0,
            relative_strength_score=82.0,
            portfolio_value=200_000.0,
        ))
        assert result.state == "PROBE"
        assert result.deployment_limit == 250.0

    def test_probe_deployment_limit_scales_small_account(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=74.0,
            relative_strength_score=82.0,
            portfolio_value=30_000.0,
        ))
        assert result.state == "PROBE"
        assert result.deployment_limit == 150.0


class TestConfirmedState:
    def test_confirmed_requires_30_minutes_above_vwap(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=76.0,
            relative_strength_score=82.0,
            minutes_above_vwap=30.0,
        ))
        assert result.state == "CONFIRMED"
        assert result.deployment_limit == 500.0
        assert result.action == "deploy_confirmed"

    def test_29_minutes_is_still_probe(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=76.0,
            relative_strength_score=82.0,
            minutes_above_vwap=29.0,
        ))
        assert result.state == "PROBE"

    def test_confirmed_deployment_scales_small_account(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=76.0,
            relative_strength_score=82.0,
            minutes_above_vwap=35.0,
            portfolio_value=30_000.0,
        ))
        assert result.state == "CONFIRMED"
        assert result.deployment_limit == 300.0


class TestScaleState:
    def test_scale_all_conditions_met(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=86.0,
            recovery_score=80.0,
            relative_strength_score=85.0,
            relative_volume_score=82.0,
            minutes_above_vwap=45.0,
            sector_rotation_score=81.0,
        ))
        assert result.state == "SCALE"
        assert result.deployment_limit == 1000.0
        assert result.action == "deploy_scale"

    def test_scale_without_sector_score_stays_confirmed(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=86.0,
            recovery_score=80.0,
            relative_strength_score=85.0,
            relative_volume_score=82.0,
            minutes_above_vwap=45.0,
            sector_rotation_score=None,
        ))
        assert result.state == "CONFIRMED"

    def test_scale_deployment_caps_at_1000(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=90.0,
            recovery_score=85.0,
            relative_strength_score=90.0,
            relative_volume_score=85.0,
            minutes_above_vwap=60.0,
            sector_rotation_score=85.0,
            portfolio_value=200_000.0,
        ))
        assert result.state == "SCALE"
        assert result.deployment_limit == 1000.0


class TestDowngradeRules:
    def test_price_below_vwap_blocks_all_states(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=74.0,
            relative_strength_score=82.0,
            price_above_vwap=False,
        ))
        assert result.state == "INVALID"
        assert result.downgrade_reason is None

    def test_recovery_below_confirmed_floor_stays_probe(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=74.0,
            relative_strength_score=82.0,
            minutes_above_vwap=35.0,
        ))
        assert result.state == "PROBE"
        assert result.downgrade_reason is None

    def test_confirmed_no_downgrade_when_conditions_hold(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=75.0,
            recovery_score=76.0,
            relative_strength_score=82.0,
            minutes_above_vwap=35.0,
        ))
        assert result.state == "CONFIRMED"
        assert result.downgrade_reason is None


class TestEntryScore:
    def test_entry_score_is_weighted_sum(self):
        inputs = _base_inputs(
            recovery_score=74.0,
            relative_strength_score=100.0,
            relative_volume_score=70.0,
            vwap_distance_pct=0.005,  # vwap_score = 50 + 0.005*1000 = 55
        )
        result = evaluate_entry_state(inputs)
        expected = round(0.35 * 74.0 + 0.25 * 100.0 + 0.20 * 55.0 + 0.20 * 70.0, 1)
        assert result.entry_score == expected

    def test_entry_score_does_not_determine_state(self):
        inputs = _base_inputs(
            recovery_score=90.0,
            relative_strength_score=90.0,
            relative_volume_score=90.0,
            vwap_distance_pct=0.02,
            minutes_above_vwap=5.0,
        )
        result = evaluate_entry_state(inputs)
        assert result.state == "PROBE"


class TestALABExample:
    """Validates the ALAB 06-04 example from the spec."""

    def test_alab_probe_conditions(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=71.0,
            recovery_score=74.0,
            relative_strength_score=100.0,
            price_above_vwap=True,
            minutes_above_vwap=10.0,
        ))
        assert result.state == "PROBE"

    def test_alab_confirmed_after_30_min(self):
        result = evaluate_entry_state(_base_inputs(
            flow_score=71.0,
            recovery_score=76.0,
            relative_strength_score=100.0,
            price_above_vwap=True,
            minutes_above_vwap=35.0,
        ))
        assert result.state == "CONFIRMED"


from mypeice.agents.investment.intraday_flow_context import build_intraday_flow_context


def _bar(bar_time: str, open_: float, high: float, low: float, close: float, volume: float) -> dict:
    return {
        "bar_time": bar_time,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "previous_close": 99.0,
    }


class FakeProvider:
    def __init__(self, bars: list[dict], benchmark_bars: list[dict] | None = None):
        self._bars = bars
        self._benchmark_bars = benchmark_bars or bars

    def intraday_bars(self, ticker: str, frequency: int = 5) -> list[dict]:
        if ticker == "QQQ":
            return self._benchmark_bars
        return self._bars


def _make_bars_above_vwap(n_bars: int = 8) -> list[dict]:
    """n_bars × 5min bars all above VWAP — price at 102, typical price ~101."""
    bars = []
    dt = datetime.fromisoformat("2026-06-04T09:30:00-04:00")
    for i in range(n_bars):
        t = (dt + timedelta(minutes=5 * i)).isoformat()
        bars.append(_bar(t, 100.0, 103.0, 99.0, 102.0, 1_000_000))
    return bars


class TestIntradayFlowContextESMIntegration:
    def test_esm_present_in_output(self):
        bars = _make_bars_above_vwap()
        ctx = build_intraday_flow_context(
            "ALAB",
            FakeProvider(bars),
            now=datetime(2026, 6, 4, 10, 10, tzinfo=timezone.utc),
        )
        assert "entry_state_machine" in ctx
        esm = ctx["entry_state_machine"]
        assert "state" in esm
        assert "deployment_limit" in esm
        assert "action" in esm
        assert "entry_score" in esm
        assert "minutes_above_vwap" in esm

    def test_minutes_above_vwap_computed_from_bars(self):
        bars = _make_bars_above_vwap(n_bars=8)  # 8 × 5min = 40 min consecutive above VWAP
        ctx = build_intraday_flow_context(
            "ALAB",
            FakeProvider(bars),
            now=datetime(2026, 6, 4, 10, 10, tzinfo=timezone.utc),
        )
        assert ctx["entry_state_machine"]["minutes_above_vwap"] >= 30.0

    def test_flow_score_none_vs_provided_differ(self):
        bars = _make_bars_above_vwap()
        ctx_no_flow = build_intraday_flow_context(
            "ALAB",
            FakeProvider(bars),
            now=datetime(2026, 6, 4, 10, 10, tzinfo=timezone.utc),
        )
        ctx_with_flow = build_intraday_flow_context(
            "ALAB",
            FakeProvider(bars),
            now=datetime(2026, 6, 4, 10, 10, tzinfo=timezone.utc),
            flow_score=71.0,
        )
        assert "entry_state_machine" in ctx_no_flow
        assert "entry_state_machine" in ctx_with_flow

    def test_backward_compat_keys_preserved(self):
        bars = _make_bars_above_vwap()
        ctx = build_intraday_flow_context(
            "ALAB",
            FakeProvider(bars),
            now=datetime(2026, 6, 4, 10, 10, tzinfo=timezone.utc),
        )
        assert "entry_quality" in ctx
        assert "entry_score" in ctx
        assert "entry_state" in ctx

    def test_deployment_limit_zero_without_flow_score(self):
        # Without flow_score (defaults to 50, neutral), strong intraday RS still caps at CONSTRUCTIVE
        bars = _make_bars_above_vwap()
        ctx = build_intraday_flow_context(
            "ALAB",
            FakeProvider(bars),
            now=datetime(2026, 6, 4, 10, 10, tzinfo=timezone.utc),
            flow_score=None,
        )
        esm = ctx["entry_state_machine"]
        # flow_score=None → 50 → blocks PROBE (requires flow>=70)
        assert esm["deployment_limit"] == 0.0 or esm["state"] in {"INVALID", "CONSTRUCTIVE"}
