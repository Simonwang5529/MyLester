from __future__ import annotations

from mypeice.agents.investment.systemic_pullback_detector import detect_systemic_pullback


def test_systemic_pullback_detector_stage_zero_when_drawdown_is_shallow() -> None:
    result = detect_systemic_pullback(
        {
            "spy_drawdown_pct": 4.9,
            "qqq_drawdown_pct": 3.0,
            "vix_shock": False,
            "liquidity_stress": False,
            "macro_panic": False,
        }
    )

    assert result["pullback_ladder_stage"] == 0
    assert result["systemic_pullback_active"] is False
    assert result["position_permission_hint"] == "NONE"


def test_systemic_pullback_detector_stage_two_for_eight_to_twelve_percent_drawdown() -> None:
    result = detect_systemic_pullback(
        {
            "spy_drawdown_pct": 7.0,
            "qqq_drawdown_pct": 9.2,
            "vix_shock": True,
            "liquidity_stress": False,
            "macro_panic": False,
        }
    )

    assert result["pullback_ladder_stage"] == 2
    assert result["systemic_pullback_active"] is True
    assert result["position_permission_hint"] == "NORMAL"


def test_systemic_pullback_detector_stage_four_requires_recovery_and_no_structural_break_for_pyramid() -> None:
    result = detect_systemic_pullback(
        {
            "spy_drawdown_pct": 16.0,
            "qqq_drawdown_pct": 18.0,
            "vix_shock": True,
            "liquidity_stress": True,
            "macro_panic": True,
            "recovery_evidence": True,
            "macro_structurally_broken": False,
        }
    )

    assert result["pullback_ladder_stage"] == 4
    assert result["systemic_pullback_active"] is True
    assert result["pyramid_allowed"] is True
    assert result["position_permission_hint"] == "PYRAMID_ALLOWED"


def test_systemic_pullback_detector_blocks_stage_four_pyramid_when_macro_is_broken() -> None:
    result = detect_systemic_pullback(
        {
            "spy_drawdown_pct": 16.0,
            "qqq_drawdown_pct": 18.0,
            "recovery_evidence": True,
            "macro_structurally_broken": True,
        }
    )

    assert result["pullback_ladder_stage"] == 4
    assert result["pyramid_allowed"] is False
    assert result["position_permission_hint"] == "LARGE"
