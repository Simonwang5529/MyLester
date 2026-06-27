from __future__ import annotations

from mypeice.agents.investment.opportunity_tier import (
    TIER_0_SYSTEMIC_PULLBACK,
    TIER_1_SIGNIFICANT,
    TIER_2_DAILY_TRADE,
    TIER_3_WATCH,
    TIER_4_NOISE,
    load_core_universe,
    resolve_opportunity_tier,
)


def test_opportunity_tier_classifies_noise_when_score_and_evidence_are_weak() -> None:
    result = resolve_opportunity_tier(
        ticker="XYZ",
        unified_score_output={"ranking_score": 34.0, "grade": "C"},
        context_payload={"market_regime": "Neutral", "event_ids": []},
        selection_features={"rs_score": 41.0, "sector_flow_score": 38.0},
        risk_inputs={},
    )

    assert result["opportunity_tier"] == TIER_4_NOISE
    assert result["opportunity_tier_reason"] == "normal_market_noise"
    assert result["core_universe_flag"] is False


def test_opportunity_tier_loads_current_core_universe_config() -> None:
    core = load_core_universe()

    assert "DELL" in core
    assert "ASTS" in core
    assert "GLW" in core


def test_opportunity_tier_classifies_watch_when_discovery_exists_but_context_is_incomplete() -> None:
    result = resolve_opportunity_tier(
        ticker="SNOW",
        unified_score_output={"ranking_score": 56.0, "grade": "B"},
        context_payload={"market_regime": "Neutral", "event_ids": []},
        selection_features={"rs_score": 54.0, "sector_flow_score": 48.0},
        risk_inputs={},
    )

    assert result["opportunity_tier"] == TIER_3_WATCH
    assert "daily_flow" in result["opportunity_tier_missing"]


def test_opportunity_tier_promotes_positive_3d_rs_flow_to_daily_trade() -> None:
    result = resolve_opportunity_tier(
        ticker="META",
        unified_score_output={"ranking_score": 63.0, "grade": "B"},
        context_payload={"market_regime": "Neutral", "event_ids": []},
        selection_features={
            "adjusted_rs_score": 63.0,
            "rs_delta_3d": 3,
            "sector_flow_score": 58.0,
            "momentum_3d_score": 62.0,
        },
        risk_inputs={},
    )

    assert result["opportunity_tier"] == TIER_2_DAILY_TRADE
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["short_horizon_state"] == "TRADE_CANDIDATE"


def test_opportunity_tier_freezes_event_backed_significant_promotion() -> None:
    result = resolve_opportunity_tier(
        ticker="NVDA",
        unified_score_output={"ranking_score": 82.0, "grade": "A"},
        context_payload={
            "market_regime": "Risk On",
            "catalyst_present": True,
            "catalyst_score": 68.0,
            "event_ids": ["evt-1"],
        },
        selection_features={
            "adjusted_rs_score": 78.0,
            "sector_flow_score": 71.0,
            "momentum_3d_score": 76.0,
        },
        risk_inputs={},
    )

    assert result["opportunity_tier"] == TIER_2_DAILY_TRADE
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert result["frozen_large_opportunity_tiers"] == [
        TIER_1_SIGNIFICANT,
        TIER_0_SYSTEMIC_PULLBACK,
    ]
    assert result["event_catalyst_role"] == "annotation_only"
    assert result["core_universe_flag"] is True


def test_opportunity_tier_freezes_systemic_pullback_promotion() -> None:
    result = resolve_opportunity_tier(
        ticker="QQQ",
        unified_score_output={"ranking_score": 70.0, "grade": "B"},
        context_payload={"market_regime": "Risk Off", "event_ids": []},
        selection_features={
            "adjusted_rs_score": 60.0,
            "sector_flow_score": 57.0,
            "momentum_3d_score": 60.0,
        },
        risk_inputs={
            "systemic_pullback": {
                "pullback_ladder_stage": 4,
                "recovery_evidence": True,
                "macro_structurally_broken": False,
            }
        },
    )

    assert result["opportunity_tier"] == TIER_2_DAILY_TRADE
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["short_horizon_state"] in {"TRADE_CANDIDATE", "ACTIONABLE_SMALL_TRADE"}
    assert result["pullback_ladder_stage"] == 4


def test_opportunity_tier_allows_add_only_after_observed_follow_through() -> None:
    result = resolve_opportunity_tier(
        ticker="META",
        unified_score_output={"ranking_score": 68.0, "grade": "B"},
        context_payload={"market_regime": "Neutral", "event_ids": []},
        selection_features={
            "adjusted_rs_score": 66.0,
            "rs_delta_3d": 4,
            "sector_flow_score": 61.0,
            "momentum_3d_score": 65.0,
            "liquidity_score": 72.0,
            "volatility_score": 62.0,
            "observed_1d_performance": 0.012,
        },
        risk_inputs={},
    )

    assert result["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert result["small_trade_upgrade_state"] == "ADD_ALLOWED"


def test_opportunity_tier_blocks_add_when_follow_through_is_absent() -> None:
    result = resolve_opportunity_tier(
        ticker="META",
        unified_score_output={"ranking_score": 68.0, "grade": "B"},
        context_payload={"market_regime": "Neutral", "event_ids": []},
        selection_features={
            "adjusted_rs_score": 66.0,
            "rs_delta_3d": 4,
            "sector_flow_score": 61.0,
            "momentum_3d_score": 65.0,
            "liquidity_score": 72.0,
            "volatility_score": 62.0,
        },
        risk_inputs={},
    )

    assert result["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert result["small_trade_upgrade_state"] == "ADD_NOT_ALLOWED"
