from mypeice.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)


def test_classifies_theme_rotation_before_score_rank() -> None:
    result = classify_selector_setup_family(
        row={"rank_overall": 1, "selection_score_v2": 96.0},
        score={},
        evidence={},
        unified={
            "theme_cluster_pass": True,
            "theme_cluster_score": 0.83,
            "theme_cluster_reason": "semiconductor peer basket strong",
        },
    )

    assert result["setup_family"] == "theme_rotation"
    assert result["score_role"] == "coarse_filter_only"
    assert result["selector_alpha_status"] == "not_validated_for_ranking"
    assert "theme_cluster_pass" in result["setup_quality_components"]


def test_classifies_theme_rotation_from_rotation_alignment() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 95.0,
                "momentum": 88.0,
                "rotation_alignment": 100.0,
                "chasing_penalty_bucket": "none",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "theme_rotation"
    assert result["setup_subtype"] == "rotation_alignment_confirmed"


def test_classifies_momentum_breakout_from_rs_momentum_clean_extension() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 93.0,
                "momentum": 91.0,
                "rotation_alignment": 35.0,
                "extension_score": 5.0,
                "extension_penalty": 0.0,
                "chasing_penalty_bucket": "none",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "momentum_breakout"
    assert result["setup_subtype"] == "rs_momentum_clean_extension"
    assert result["setup_state"] == "actionable_now"
    assert result["entry_quality"] == "entry_ready"
    assert result["extension_risk"] == "low"
    assert result["invalidation_quality"] == "unknown"
    assert result["days_in_setup"] is None


def test_classifies_extended_momentum_risk_when_stop_is_wide() -> None:
    result = classify_selector_setup_family(
        row={"selection_score_v2": 92.0},
        score={},
        evidence={"entry_price": 100.0, "stop_price": 82.0},
        unified={"short_horizon_score": 92.0},
    )

    assert result["setup_family"] == "extended_momentum_risk"
    assert result["setup_subtype"] == "wide_stop_high_score"
    assert result["setup_quality_score"] < 0.5


def test_classifies_extended_momentum_risk_from_chasing_bucket() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 86.0,
                "momentum": 86.0,
                "extension_penalty": 12.0,
                "chasing_penalty_bucket": "extended_5d",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "extended_momentum_risk"
    assert result["setup_subtype"] == "extended_or_chasing"


def test_extended_momentum_risk_marks_watch_or_do_not_chase_state() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 86.0,
                "momentum": 86.0,
                "extension_penalty": 12.0,
                "chasing_penalty_bucket": "extended_5d",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "extended_momentum_risk"
    assert result["setup_state"] == "extended_do_not_chase"
    assert result["entry_quality"] == "avoid_chase"
    assert result["extension_risk"] == "high"


def test_classifies_episodic_pivot_from_event_quality() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "event_quality": 82.0,
                "rs_score": 74.0,
                "momentum": 80.0,
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "episodic_pivot"
    assert result["setup_subtype"] == "event_quality_momentum"


def test_classifies_stage2_pullback_from_existing_stage_fields() -> None:
    result = classify_selector_setup_family(
        row={},
        score={},
        evidence={
            "selection_features": {
                "setup_maturity_stage": "STAGE_2_ADVANCE",
                "setup_maturity_label": "SETUP_READY",
            }
        },
        unified={},
    )

    assert result["setup_family"] == "stage2_pullback"
    assert result["setup_subtype"] == "stage2_setup_ready"
    assert result["setup_quality_components"]["setup_maturity_stage"] == "STAGE_2_ADVANCE"


def test_defaults_unclassified_without_required_evidence() -> None:
    result = classify_selector_setup_family(row={}, score={}, evidence={}, unified={})

    assert result == {
        "setup_family": "unclassified",
        "setup_subtype": "insufficient_setup_evidence",
        "setup_quality_score": 0.0,
        "setup_quality_components": {},
        "setup_state": "no_current_edge",
        "entry_quality": "insufficient_evidence",
        "extension_risk": "unknown",
        "invalidation_quality": "unknown",
        "days_in_setup": None,
        "score_role": "coarse_filter_only",
        "selector_alpha_status": "not_validated_for_ranking",
    }


def test_v1_1_metadata_remains_observation_only_contract() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 93.0,
                "momentum": 91.0,
                "chasing_penalty_bucket": "none",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["score_role"] == "coarse_filter_only"
    assert result["selector_alpha_status"] == "not_validated_for_ranking"
    assert "ranking_gate" not in result
    assert "sizing" not in result
    assert "broker_order" not in result
