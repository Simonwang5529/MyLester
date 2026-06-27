from __future__ import annotations

from mypeice.agents.investment.factor_registry import (
    active_opportunity_factors,
    score_active_opportunity,
    canonical_active_factor_values,
    replay_active_factor_values,
)


def test_active_opportunity_factors_use_replay_shadow_score_when_present() -> None:
    row = {
        "capital_flow": {"score": 77.0},
        "evidence_profile": {},
        "style_rotation": {"status": "strong"},
        "active_ranking_score_replay_shadow": 68.0,
        "experience_replay_probe": {
            "decision": {
                "score_delta": -0.8,
                "confidence": 0.9,
            }
        },
    }

    factors = active_opportunity_factors(row)

    assert factors["experience_score"] == 68.0


def test_active_opportunity_factors_derive_replay_score_from_probe_decision() -> None:
    row = {
        "capital_flow": {"score": 77.0},
        "evidence_profile": {},
        "style_rotation": {"status": "strong"},
        "experience_replay_probe": {
            "decision": {
                "score_delta": -1.0,
                "confidence": 0.5,
            }
        },
    }

    factors = active_opportunity_factors(row)

    assert factors["experience_score"] == 44.0


def test_canonical_active_factor_values_promotes_shadow_fields_into_one_map() -> None:
    row = {
        "active_factor_values": {"capital_flow_score": 77.0},
        "pattern_expectation": {"shadow_projected_score": 64.0, "confidence": 0.7},
        "regime_router_shadow": {"router_score": 61.0},
        "evidence_profile": {"confirmation_score": 58.0, "predictive_signal_score": 62.0},
    }

    factors = canonical_active_factor_values(row)

    assert factors["capital_flow_score"] == 77.0
    assert factors["pattern_expectation_score"] == 64.0
    assert factors["pattern_confidence"] == 70.0
    assert factors["regime_fit_score"] == 61.0
    assert factors["confirmation_score"] == 58.0


def test_active_opportunity_factors_include_thesis_score_when_present() -> None:
    row = {
        "thesis_score": 84.0,
        "evidence_profile": {"thesis_directness_score": 61.0},
        "capital_flow": {"score": 72.0},
        "style_rotation": {"status": "strong"},
    }

    factors = active_opportunity_factors(row)

    assert factors["thesis_score"] == 84.0


def test_active_opportunity_factors_include_failure_memory_score_when_present() -> None:
    row = {
        "failure_score": 70.0,
        "survivor_score": 82.0,
        "capital_flow": {"score": 72.0},
        "style_rotation": {"status": "strong"},
    }

    factors = active_opportunity_factors(row)

    assert factors["failure_score"] == 70.0
    assert factors["survivor_score"] == 82.0
    assert factors["failure_memory_score"] == 56.0


def test_canonical_pattern_fields_fallback_to_neutral_when_confidence_zero() -> None:
    row = {
        "active_factor_values": {
            "pattern_expectation_score": 100.0,
            "pattern_confidence": 0.0,
        },
        "pattern_expectation": {"sample_count": 0},
    }

    factors = canonical_active_factor_values(row)

    assert factors["pattern_confidence"] == 0.0
    assert factors["pattern_expectation_score"] == 50.0


def test_score_active_opportunity_caps_extreme_factor_values() -> None:
    row = {
        "capital_flow": {"score": 400.0, "verdict": "mixed"},
        "active_factor_values": {
            "predictive_signal_score": 350.0,
            "failure_memory_score": 300.0,
        },
        "evidence_profile": {
            "thesis_score": 340.0,
            "thesis_directness_score": 250.0,
            "confirmation_score": 220.0,
            "confidence": "high",
        },
        "profit_quality_score": 120.0,
        "upside_quality": 180.0,
        "catalyst_quality": 300.0,
    }

    score, contribution, _ = score_active_opportunity(row)

    assert score == 100.0
    assert all(0.0 <= value <= 100.0 for value in contribution.values())
    assert "thesis_score" in contribution


def test_replay_active_factor_values_uses_shared_factor_registry_builder() -> None:
    row = {
        "capital_flow": {
            "score": 76.4,
            "relative_strength_score": 88.0,
            "components": {
                "relative_strength": 90.0,
                "volume_confirmation": 50.0,
                "theme_rotation": 84.0,
            },
            "factors": {
                "sector_rotation": {"score": 82.0},
            },
        },
        "price_features": {"return_21d": 0.20},
        "rotation_alignment_score": 55.0,
        "event_quality": 64.0,
        "catalyst_quality": 58.0,
        "extension_score": 5.0,
        "active_ranking_score_replay_shadow": 66.0,
        "pattern_expectation": {"shadow_projected_score": 66.0},
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Risk On"},
        context_profile={"sample_count": 6},
        router_shadow={"router_score": 61.0},
    )

    assert factors["capital_flow_score"] == 76.4
    assert factors["relative_strength"] == 90.0
    assert factors["sector_flow"] == 82.0
    assert factors["pattern_confidence"] == 40.0
    assert factors["regime_fit_score"] == 61.0


def test_replay_factor_values_propagate_profit_quality_score() -> None:
    row = {
        "profit_quality_score": 78.5,
        "active_factor_values": {"capital_flow_score": 65.0, "profit_quality_score": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["profit_quality_score"] == 78.5


def test_replay_factor_values_propagate_upside_quality() -> None:
    row = {
        "upside_quality": 73.0,
        "active_factor_values": {"upside_quality": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["upside_quality"] == 73.0


def test_replay_factor_values_propagate_catalyst_quality_when_present() -> None:
    row = {
        "catalyst_quality": 62.0,
        "active_factor_values": {"catalyst_quality": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["catalyst_quality"] == 62.0


def test_replay_factor_values_catalyst_quality_defaults_to_30_when_absent() -> None:
    row = {
        "active_factor_values": {},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["catalyst_quality"] == 30.0


def test_replay_failure_memory_uses_entry_state_proxy_when_cold() -> None:
    # failure_score = survivor_score = 0.0 → cold start → use entry_state proxy
    row = {
        "entry_state": "CONFIRMED",
        "failure_score": 0.0,
        "survivor_score": 0.0,
        "active_factor_values": {"failure_memory_score": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    # CONFIRMED proxy = 62.0
    assert factors["failure_memory_score"] == 62.0


def test_replay_failure_memory_confirmed_better_than_invalid() -> None:
    def run(entry_state: str) -> float:
        row = {
            "entry_state": entry_state,
            "failure_score": 0.0,
            "survivor_score": 0.0,
            "active_factor_values": {},
            "capital_flow": {
                "score": 65.0,
                "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
                "factors": {"sector_rotation": {"score": 50.0}},
            },
            "price_features": {"return_21d": 0.0},
            "rotation_alignment_score": 50.0,
        }
        return replay_active_factor_values(
            row,
            world_snapshot={"market_regime": "Neutral"},
            context_profile={"sample_count": 0},
            router_shadow={"router_score": 50.0},
        )["failure_memory_score"]

    assert run("CONFIRMED") > run("INVALID")


def test_replay_failure_memory_uses_formula_when_replay_data_present() -> None:
    # failure_score=70, survivor_score=80 → not cold → formula: 50 + (80-70)*0.5 = 55
    row = {
        "entry_state": "CONFIRMED",
        "failure_score": 70.0,
        "survivor_score": 80.0,
        "active_factor_values": {},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.0},
        "rotation_alignment_score": 50.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["failure_memory_score"] == 55.0
