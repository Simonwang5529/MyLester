from __future__ import annotations

from mypeice.agents.investment.opportunity_adapter import (
    build_context_payload,
    build_discovery_payload_from_alpha_radar,
    build_discovery_payload_from_recovery_v4,
)


def test_recovery_v4_discovery_payload_is_stable_for_discovery_only() -> None:
    row = {
        "ticker": "SNOW",
        "status": "RECOVERY_SETUP",
        "stop_falling_signals": 3,
        "damage": {"drawdown_from_20d_high_pct": -0.14},
        "decline_reason": {"origin": "macro", "favorability": "unfavorable"},
        "relative_strength": {"recovery_vs_benchmark": 0.03},
        "explanation": "Selling pressure likely exhausted.",
    }

    payload = build_discovery_payload_from_recovery_v4(
        row,
        as_of="2026-06-10",
        candidate_source="macro_recovery",
    )

    assert payload["ticker"] == "SNOW"
    assert payload["discovery_family"] == "recovery"
    assert payload["candidate_source"] == "macro_recovery"
    assert payload["discovery_engine"] == "recovery_v4"
    assert payload["discovery_engine_status"] == "STABLE_FOR_DISCOVERY"
    assert payload["discovery_state"] == "RECOVERY_SETUP"
    assert payload["discovery_metrics"]["stop_falling_signals"] == 3
    assert payload["source_provenance"]["role"] == "stop_falling_candidate_discovery_only"
    assert "action" not in payload
    assert "planned_amount" not in payload
    assert "ranking_score" not in payload


def test_alpha_radar_discovery_payload_does_not_carry_execution_fields() -> None:
    row = {
        "ticker": "PLTR",
        "score": 78.5,
        "has_catalyst": True,
        "near_breakout": True,
        "intraday_volume_ratio": 2.4,
        "esm_state": "CONFIRMED",
        "esm_action": "deploy_confirmed",
        "esm_deployment_limit": 500.0,
    }

    payload = build_discovery_payload_from_alpha_radar(row, as_of="2026-06-10")

    assert payload["ticker"] == "PLTR"
    assert payload["discovery_family"] == "flow_stable"
    assert payload["candidate_source"] == "alpha_radar"
    assert payload["discovery_engine"] == "alpha_radar"
    assert payload["discovery_metrics"]["radar_score"] == 78.5
    assert payload["discovery_metrics"]["intraday_volume_ratio"] == 2.4
    assert payload["source_provenance"]["near_breakout"] is True
    assert payload["source_provenance"]["has_catalyst"] is True
    assert "esm_action" not in payload
    assert "esm_deployment_limit" not in payload
    assert "action" not in payload


def test_context_payload_combines_event_macro_and_thesis_without_scoring_output() -> None:
    payload = build_context_payload(
        ticker="NVDA",
        as_of="2026-06-10",
        event_rows=[
            {
                "id": "evt-1",
                "event_type": "earnings",
                "direction": "positive",
                "as_of": "2026-06-10T12:00:00Z",
            }
        ],
        macro_context={
            "market_regime": "Risk Off",
            "regime_support": "mixed",
            "macro_context_flags": ["rates_headwind"],
        },
        thesis_profile={
            "thesis_score": 61.0,
            "thesis_confidence": 0.72,
            "thesis_recommendation": "constructive_watch",
        },
        catalyst_context={
            "catalyst_present": True,
            "catalyst_type": "earnings",
            "catalyst_score": 66.0,
            "catalyst_freshness_hours": 6.0,
        },
    )

    assert payload["ticker"] == "NVDA"
    assert payload["event_ids"] == ["evt-1"]
    assert payload["event_support_level"] == "confirmed"
    assert payload["event_alignment"] == "supports_opportunity"
    assert payload["market_regime"] == "Risk Off"
    assert payload["regime_support"] == "mixed"
    assert payload["thesis_score"] == 61.0
    assert payload["catalyst_score"] == 66.0
    assert "ranking_score" not in payload
    assert "grade" not in payload
    assert "action" not in payload
