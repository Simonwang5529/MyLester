from mypeice.agents.investment.shadow_live.selector_leader_filter import (
    classify_selector_leader_filter,
)


def test_leader_filter_passes_clean_relative_strength_leader() -> None:
    result = classify_selector_leader_filter(
        row={
            "active_factor_values": {
                "rs_score": 84.0,
                "momentum": 76.0,
                "flow_score": 68.0,
                "liquidity_score": 72.0,
                "rotation_alignment": 61.0,
                "extension_penalty": 0.0,
                "chasing_penalty_bucket": "none",
            }
        },
        score={},
        evidence={"entry_price": 100.0, "stop_price": 92.0},
        unified={},
    )

    assert result["leader_filter_pass"] is True
    assert result["leader_filter_status"] == "pass"
    assert result["leader_filter_role"] == "observation_only_filter_label"
    assert result["leader_filter_alpha_status"] == "not_validated_for_ranking"
    assert "rs_leader" in result["leader_filter_reasons"]
    assert result["leader_filter_score"] > 0.0


def test_leader_filter_fails_extended_momentum_even_with_high_rs() -> None:
    result = classify_selector_leader_filter(
        row={
            "active_factor_values": {
                "rs_score": 94.0,
                "momentum": 88.0,
                "flow_score": 75.0,
                "liquidity_score": 70.0,
                "extension_penalty": 13.0,
                "chasing_penalty_bucket": "extended_5d",
            }
        },
        score={},
        evidence={"entry_price": 100.0, "stop_price": 90.0},
        unified={},
    )

    assert result["leader_filter_pass"] is False
    assert result["leader_filter_status"] == "fail"
    assert "extension_or_stop_risk" in result["leader_filter_reasons"]
    assert result["leader_filter_score"] <= 0.49


def test_leader_filter_marks_insufficient_when_core_features_missing() -> None:
    result = classify_selector_leader_filter(
        row={"active_factor_values": {"rs_score": 82.0}},
        score={},
        evidence={},
        unified={},
    )

    assert result["leader_filter_pass"] is False
    assert result["leader_filter_status"] == "insufficient_features"
    assert result["leader_filter_components"]["missing_core_features"] == ["momentum", "liquidity"]


def test_leader_filter_preserves_zero_values_in_factor_fallbacks() -> None:
    result = classify_selector_leader_filter(
        row={
            "active_factor_values": {
                "rs_score": 70.0,
                "momentum": 0.0,
                "liquidity_score": 40.0,
                "flow_score": 0.0,
            },
            "selection_features": {
                "momentum_3d_score": 90.0,
                "flow_score": 90.0,
            },
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["leader_filter_status"] == "fail"
    assert result["leader_filter_pass"] is False
    assert result["leader_filter_components"]["momentum"] == 0.0
    assert result["leader_filter_components"]["flow_score"] == 0.0
    assert result["leader_filter_components"]["missing_core_features"] == []
