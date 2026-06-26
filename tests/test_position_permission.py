from __future__ import annotations

from mypeice.agents.investment.position_permission import (
    MICRO,
    NONE,
    SMALL,
    resolve_position_permission,
)


def test_position_permission_maps_noise_to_none() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_4_NOISE",
        risk_verdict="allowed",
        risk_grade="LOW",
        core_universe_flag=False,
    )

    assert result["position_permission"] == NONE
    assert result["max_position_pct"] == 0.0


def test_position_permission_maps_watch_to_micro() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_3_WATCH",
        risk_verdict="allowed",
        risk_grade="LOW",
        core_universe_flag=False,
    )

    assert result["position_permission"] == MICRO
    assert result["max_position_pct"] == 0.001


def test_position_permission_keeps_daily_trade_small_with_one_percent_ceiling() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_2_DAILY_TRADE",
        risk_verdict="allowed",
        risk_grade="LOW",
        core_universe_flag=True,
    )

    assert result["position_permission"] == SMALL
    assert result["max_position_pct"] == 0.01
    assert result["max_positions"] == 3
    assert result["tight_stop_required"] is True


def test_position_permission_freezes_core_significant_low_risk_to_small() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_1_SIGNIFICANT",
        risk_verdict="allowed",
        risk_grade="LOW",
        core_universe_flag=True,
    )

    assert result["position_permission"] == SMALL
    assert result["max_position_pct"] == 0.01


def test_position_permission_freezes_exploration_significant_to_small() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_1_SIGNIFICANT",
        risk_verdict="allowed",
        risk_grade="LOW",
        core_universe_flag=False,
    )

    assert result["position_permission"] == SMALL
    assert result["max_position_pct"] == 0.01


def test_position_permission_freezes_systemic_pullback_to_small() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_0_SYSTEMIC_PULLBACK",
        risk_verdict="allowed",
        risk_grade="MEDIUM",
        core_universe_flag=True,
        pullback_ladder_stage=4,
    )

    assert result["position_permission"] == SMALL
    assert result["max_position_pct"] == 0.01


def test_position_permission_downgrades_when_risk_is_restricted() -> None:
    result = resolve_position_permission(
        opportunity_tier="TIER_1_SIGNIFICANT",
        risk_verdict="restricted",
        risk_grade="HIGH",
        core_universe_flag=True,
    )

    assert result["position_permission"] == SMALL
    assert result["max_position_pct"] == 0.01
