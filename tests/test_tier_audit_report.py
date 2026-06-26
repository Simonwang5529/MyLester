from __future__ import annotations

from mypeice.agents.investment.tier_audit_report import build_tier_audit_report


def test_tier_audit_report_summarizes_candidate_tiers_and_permissions() -> None:
    report = build_tier_audit_report(
        {
            "as_of": "2026-06-10",
            "candidates": [
                {
                    "ticker": "NVDA",
                    "discovery_payload": {"discovery_engine": "alpha_radar"},
                    "context_payload": {"event_ids": ["evt-1"]},
                    "unified_score_payload": {
                        "opportunity_tier": "TIER_1_SIGNIFICANT",
                        "opportunity_mode": "SIGNIFICANT_OPPORTUNITY",
                    },
                    "risk_qualification_payload": {
                        "position_permission": "LARGE",
                        "risk_grade": "LOW",
                        "max_position_pct": 0.05,
                    },
                    "execution_qualification_payload": {
                        "execution_status": "ready_now",
                        "planned_amount": 5000.0,
                    },
                },
                {
                    "ticker": "META",
                    "discovery_payload": {"discovery_engine": "flow"},
                    "context_payload": {"event_ids": []},
                    "unified_score_payload": {
                        "opportunity_tier": "TIER_2_DAILY_TRADE",
                        "opportunity_mode": "DAILY_ACTIVE_PROFIT",
                    },
                    "risk_qualification_payload": {
                        "position_permission": "SMALL",
                        "risk_grade": "LOW",
                        "max_position_pct": 0.01,
                    },
                    "execution_qualification_payload": {
                        "execution_status": "ready_now",
                        "planned_amount": 250.0,
                    },
                },
            ],
        }
    )

    assert report["as_of"] == "2026-06-10"
    assert report["candidate_count"] == 2
    assert report["tier_counts"]["TIER_1_SIGNIFICANT"] == 1
    assert report["tier_counts"]["TIER_2_DAILY_TRADE"] == 1
    assert report["permission_counts"]["LARGE"] == 1
    assert report["permission_counts"]["SMALL"] == 1
    assert report["candidates"][0]["answers"]["what_tier_is_it"] == "TIER_1_SIGNIFICANT"
    assert report["candidates"][0]["answers"]["how_much_capital_is_allowed"] == 0.05
