from __future__ import annotations

import json

from mypeice.agents.investment.layered_opportunity_shadow import (
    DEFAULT_SHADOW_OUTPUT_PATH,
    build_shadow_pipeline_snapshot,
)
from mypeice.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence


def test_shadow_pipeline_writes_layered_output_with_decision_provenance(tmp_path) -> None:
    evidence = OpportunityEvidence(
        ticker="PLTR",
        sources=[
            CandidateSource(
                source="alpha_radar",
                reason="alpha radar explosive candidate",
                confidence=0.7,
            )
        ],
        portfolio_role="new_candidate",
        holding_horizon="not_held",
        current_weight_pct=0.0,
        market_regime="Risk Off",
        session_state="regular_intraday",
        rs_rank=4,
        rs_class="strong",
        rs_score=77.0,
        trend_1w_pct=0.04,
        trend_1m_pct=None,
        planner_label="unavailable",
        entry_state="confirmed",
        alpha_score=74.0,
        prediction_confidence=0.81,
        catalyst_score=66.0,
        catalyst_freshness_hours=4.0,
        catalyst_type="earnings",
        event_ids=["evt-1"],
        liquidity_score=80.0,
        avg_dollar_volume=1_500_000.0,
        volatility_score=62.0,
        entry_price=100.0,
        stop_price=95.0,
        sector="Software",
        industry="Application Software",
        classification_source="rules",
        classification_confidence=0.92,
        classification_review_needed=False,
        sector_flow_score=71.0,
        sector_relative_strength=2.0,
        industry_relative_strength=1.5,
        adjusted_rs_score=84.0,
        rs_delta_1d=3,
        rs_delta_3d=5,
        rs_delta_5d=8,
        alpha_fallback_score=69.0,
        thesis_score=63.0,
        thesis_confidence=0.73,
        thesis_recommendation="constructive",
        thesis_eps_growth_ttm=None,
        rank_reason=["RS rank #4", "Earnings support"],
    )

    output_path = tmp_path / "shadow_output.json"
    payload = build_shadow_pipeline_snapshot(
        evidence_records=[evidence],
        account_context={
            "account_value": 100_000.0,
            "cash_available": 20_000.0,
            "as_of": "2026-06-10",
        },
        radar_by_ticker={
            "PLTR": {
                "ticker": "PLTR",
                "score": 74.0,
                "has_catalyst": True,
                "near_breakout": True,
                "intraday_volume_ratio": 2.1,
            }
        },
        output_path=output_path,
    )

    assert output_path.exists()
    written = json.loads(output_path.read_text())
    assert written["as_of"] == "2026-06-10"
    assert written["mode"] == "shadow"
    assert written["candidate_count"] == 1

    candidate = written["candidates"][0]
    assert candidate["ticker"] == "PLTR"
    assert candidate["discovery_payload"]["discovery_engine"] == "alpha_radar"
    assert candidate["context_payload"]["market_regime"] == "Risk Off"
    assert candidate["unified_score_payload"]["grade"] in {"A", "B", "C", "S"}
    assert candidate["unified_score_payload"]["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert candidate["unified_score_payload"]["opportunity_tier"] == "TIER_3_WATCH"
    assert candidate["unified_score_payload"]["short_horizon_state"] == "IGNORE"
    assert candidate["risk_qualification_payload"]["risk_verdict"] == "restricted"
    assert candidate["risk_qualification_payload"]["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert candidate["risk_qualification_payload"]["opportunity_tier"] == "TIER_3_WATCH"
    assert candidate["risk_qualification_payload"]["position_permission"] == "MICRO"
    assert candidate["execution_qualification_payload"]["execution_status"] == "watch_only"
    assert candidate["execution_qualification_payload"]["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert candidate["execution_qualification_payload"]["opportunity_tier"] == "TIER_3_WATCH"
    assert candidate["execution_qualification_payload"]["position_permission"] == "MICRO"

    provenance = candidate["decision_provenance"]
    assert provenance["discovered_by"] == "alpha_radar"
    assert "macro_layer" in provenance["supported_by"]
    assert provenance["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert provenance["opportunity_tier"] == "TIER_3_WATCH"
    assert provenance["position_permission"] == "MICRO"
    assert "rs" in provenance["opportunity_score_source"]
    assert provenance["blocked_by"] == "execution_layer"
    assert provenance["execution_status"] == "watch_only"

    assert payload == written


def test_shadow_pipeline_default_output_lands_in_runtime_shadow_live(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    payload = build_shadow_pipeline_snapshot(
        evidence_records=[],
        account_context={
            "account_value": 100_000.0,
            "cash_available": 20_000.0,
            "as_of": "2026-06-10",
        },
    )

    output_path = tmp_path / DEFAULT_SHADOW_OUTPUT_PATH
    assert output_path.exists()
    written = json.loads(output_path.read_text())
    assert written["generated_from"] == "current_scorecard_shadow_pipeline"
    assert written["candidate_count"] == 0
    assert payload == written
