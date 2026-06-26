from __future__ import annotations

from mypeice.agents.investment.unified_opportunity_contract import (
    build_opportunity_evidence_from_unified_input,
    build_unified_scoring_input,
)


def test_unified_scoring_input_filters_execution_fields() -> None:
    discovery_payload = {
        "ticker": "SNOW",
        "as_of": "2026-06-10",
        "discovery_family": "recovery",
        "candidate_source": "macro_recovery",
        "discovery_engine": "recovery_v4",
        "discovery_engine_status": "STABLE_FOR_DISCOVERY",
        "discovery_state": "RECOVERY_SETUP",
        "discovery_confidence": 0.74,
        "discovery_reasons": ["selling pressure exhausted"],
        "discovery_metrics": {},
        "source_provenance": {},
    }
    context_payload = {
        "ticker": "SNOW",
        "as_of": "2026-06-10",
        "catalyst_present": True,
        "catalyst_type": "macro",
        "catalyst_score": 58.0,
        "catalyst_freshness_hours": 8.0,
        "event_ids": ["evt-1"],
        "event_support_level": "confirmed",
        "event_alignment": "supports_opportunity",
        "event_recency_days": 0,
        "market_regime": "Risk Off",
        "regime_support": "mixed",
        "macro_context_flags": ["rates_headwind"],
        "thesis_score": 54.0,
        "thesis_confidence": 0.66,
        "thesis_recommendation": "watch_constructive",
        "context_flags": ["event_backed"],
        "support_reasons": ["macro_support"],
        "opposition_reasons": [],
    }
    selection_features = {
        "rs_rank": 11,
        "rs_score": 64.0,
        "adjusted_rs_score": 67.0,
        "sector_flow_score": 48.0,
        "sector_relative_strength": 1.2,
        "industry_relative_strength": 0.5,
        "liquidity_score": 72.0,
        "volatility_score": 58.0,
        "alpha_score": 61.0,
        "alpha_fallback_score": 57.0,
        "momentum_3d_score": 62.0,
        "flow_score": 59.0,
        "event_score": 58.0,
        "execution_score": 64.0,
        "rs_delta_3d": 4,
        "entry_state": "constructive",
        "session_state": "regular_intraday",
        "planned_amount": 500.0,
        "actionable_today": False,
        "entry_block_reason": "too_far_from_zone",
    }

    scoring_input = build_unified_scoring_input(
        discovery_payload=discovery_payload,
        context_payload=context_payload,
        selection_features=selection_features,
    )

    assert scoring_input["ticker"] == "SNOW"
    assert scoring_input["discovery_payload"]["discovery_engine"] == "recovery_v4"
    assert scoring_input["context_payload"]["catalyst_score"] == 58.0
    assert scoring_input["selection_features"]["entry_state"] == "constructive"
    assert scoring_input["selection_features"]["rs_rank"] == 11
    assert scoring_input["selection_features"]["momentum_3d_score"] == 62.0
    assert scoring_input["selection_features"]["flow_score"] == 59.0
    assert scoring_input["selection_features"]["event_score"] == 58.0
    assert scoring_input["selection_features"]["execution_score"] == 64.0
    assert scoring_input["selection_features"]["rs_delta_3d"] == 4
    assert "planned_amount" not in scoring_input["selection_features"]
    assert "actionable_today" not in scoring_input["selection_features"]
    assert "entry_block_reason" not in scoring_input["selection_features"]


def test_unified_input_builds_current_opportunity_evidence_bridge() -> None:
    scoring_input = build_unified_scoring_input(
        discovery_payload={
            "ticker": "PLTR",
            "as_of": "2026-06-10",
            "discovery_family": "flow_stable",
            "candidate_source": "alpha_radar",
            "discovery_engine": "alpha_radar",
            "discovery_engine_status": "ACTIVE_DISCOVERY",
            "discovery_state": "FLOW_BREAKOUT_SETUP",
            "discovery_confidence": 0.81,
            "discovery_reasons": ["breakout setup"],
            "discovery_metrics": {},
            "source_provenance": {},
        },
        context_payload={
            "ticker": "PLTR",
            "as_of": "2026-06-10",
            "catalyst_present": True,
            "catalyst_type": "earnings",
            "catalyst_score": 66.0,
            "catalyst_freshness_hours": 4.0,
            "event_ids": ["evt-2"],
            "event_support_level": "confirmed",
            "event_alignment": "supports_opportunity",
            "event_recency_days": 0,
            "market_regime": "Risk On",
            "regime_support": "supports",
            "macro_context_flags": [],
            "thesis_score": 63.0,
            "thesis_confidence": 0.73,
            "thesis_recommendation": "constructive",
            "context_flags": ["event_backed", "catalyst_present"],
            "support_reasons": ["earnings_support"],
            "opposition_reasons": [],
        },
        selection_features={
            "rs_rank": 3,
            "rs_score": 78.0,
            "adjusted_rs_score": 84.0,
            "sector_flow_score": 71.0,
            "sector_relative_strength": 2.0,
            "industry_relative_strength": 1.5,
            "liquidity_score": 80.0,
            "volatility_score": 62.0,
            "alpha_score": 74.0,
            "alpha_fallback_score": 69.0,
            "rs_delta_1d": 2,
            "rs_delta_3d": 5,
            "rs_delta_5d": 7,
            "entry_state": "confirmed",
            "session_state": "regular_intraday",
        },
    )

    evidence = build_opportunity_evidence_from_unified_input(scoring_input)

    assert evidence.ticker == "PLTR"
    assert evidence.market_regime == "Risk On"
    assert evidence.catalyst_score == 66.0
    assert evidence.catalyst_type == "earnings"
    assert evidence.event_ids == ["evt-2"]
    assert evidence.rs_rank == 3
    assert evidence.adjusted_rs_score == 84.0
    assert evidence.rs_delta_1d == 2
    assert evidence.rs_delta_3d == 5
    assert evidence.rs_delta_5d == 7
    assert evidence.alpha_score == 74.0
    assert evidence.entry_state == "confirmed"
    assert evidence.session_state == "regular_intraday"
    assert evidence.thesis_score == 63.0
    assert evidence.prediction_confidence == 0.81
