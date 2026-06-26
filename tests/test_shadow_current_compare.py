from __future__ import annotations

from mypeice.agents.investment.shadow_current_compare import (
    audit_explanation_completeness,
    compare_current_vs_shadow,
)


def test_compare_current_vs_shadow_reports_overlap_delta_and_completeness() -> None:
    current_scorecard = {
        "s_opportunities": [],
        "a_opportunities": [
            {"ticker": "A", "ranking_score": 90.0},
            {"ticker": "B", "ranking_score": 80.0},
        ],
        "b_opportunities": [
            {"ticker": "C", "ranking_score": 70.0},
        ],
        "c_watch": [
            {"ticker": "D", "ranking_score": 60.0},
        ],
    }
    shadow_output = {
        "candidates": [
            {
                "ticker": "A",
                "unified_score_payload": {"ranking_score": 92.0, "score_reasons": ["rs", "event"]},
                "risk_qualification_payload": {"risk_verdict": "allowed"},
                "execution_qualification_payload": {"execution_status": "ready_now"},
                "decision_provenance": {
                    "discovered_by": "alpha_radar",
                    "supported_by": ["macro_layer"],
                    "opportunity_score_source": ["flow_stable", "rs"],
                    "blocked_by": None,
                    "execution_status": "ready_now",
                },
                "discovery_payload": {"discovery_reasons": ["x"]},
                "context_payload": {"support_reasons": ["y"]},
            },
            {
                "ticker": "C",
                "unified_score_payload": {"ranking_score": 68.0, "score_reasons": ["recovery", "event"]},
                "risk_qualification_payload": {"risk_verdict": "blocked"},
                "execution_qualification_payload": {"execution_status": "watch_only"},
                "decision_provenance": {
                    "discovered_by": "recovery_v4",
                    "supported_by": ["event_layer"],
                    "opportunity_score_source": ["recovery", "event", "rs"],
                    "blocked_by": "risk_layer",
                    "execution_status": "watch_only",
                },
                "discovery_payload": {"discovery_reasons": ["x"]},
                "context_payload": {"support_reasons": ["y"]},
            },
            {
                "ticker": "E",
                "unified_score_payload": {"ranking_score": 75.0, "score_reasons": ["flow", "thesis"]},
                "risk_qualification_payload": {"risk_verdict": "restricted"},
                "execution_qualification_payload": {"execution_status": "wait_pullback"},
                "decision_provenance": {
                    "discovered_by": "alpha_radar",
                    "supported_by": ["thesis_layer"],
                    "opportunity_score_source": ["flow_stable", "rs"],
                    "blocked_by": "execution_layer",
                    "execution_status": "wait_pullback",
                },
                "discovery_payload": {"discovery_reasons": ["x"]},
                "context_payload": {"support_reasons": ["y"]},
            },
        ]
    }

    report = compare_current_vs_shadow(current_scorecard, shadow_output)

    assert report["candidate_overlap_rate"] == 0.4
    assert report["top5_overlap_rate"] == 0.4
    assert report["top10_overlap_rate"] == 0.4
    assert report["shadow_only_candidates"] == ["E"]
    assert report["current_only_candidates"] == ["B", "D"]
    assert report["score_rank_correlation"] == 1.0
    assert report["risk_block_delta"] == {"current_blocked": 0, "shadow_blocked": 1, "delta": 1}
    assert report["execution_status_delta"] == {
        "current": {"ready_now": 4},
        "shadow": {"ready_now": 1, "wait_pullback": 1, "watch_only": 1},
    }
    assert report["explanation_completeness_rate"] == 1.0
    assert report["provenance_completeness_rate"] == 1.0


def test_audit_explanation_completeness_reports_missing_sections_per_ticker() -> None:
    shadow_output = {
        "candidates": [
            {
                "ticker": "A",
                "discovery_payload": {"discovery_reasons": ["x"]},
                "context_payload": {"support_reasons": ["y"]},
                "unified_score_payload": {"score_reasons": ["z"]},
            },
            {
                "ticker": "B",
                "discovery_payload": {"discovery_reasons": []},
                "context_payload": {"support_reasons": []},
                "unified_score_payload": {"score_reasons": []},
            },
            {
                "ticker": "C",
                "discovery_payload": {"discovery_reasons": ["x"]},
                "context_payload": {"support_reasons": []},
                "unified_score_payload": {"score_reasons": ["z"]},
            },
        ]
    }

    audit = audit_explanation_completeness(shadow_output)

    assert audit["candidate_count"] == 3
    assert audit["complete_count"] == 1
    assert audit["completeness_rate"] == 0.3333
    assert audit["missing_by_ticker"] == {
        "B": ["discovery", "context", "unified_score"],
        "C": ["context"],
    }
    assert audit["missing_section_counts"] == {
        "discovery": 1,
        "context": 2,
        "unified_score": 1,
    }
