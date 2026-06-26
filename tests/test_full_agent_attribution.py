from __future__ import annotations

from types import SimpleNamespace


def _report() -> dict:
    return {
        "config": {
            "start_date": "2025-01-01",
            "end_date": "2025-06-01",
            "policy": {"deployment_rank_cap": 1},
            "max_position_pct": 0.02,
        },
        "layer_metrics": {
            "regime": {
                "Risk On": {"sample_size": 10, "hit_rate": 0.6, "avg_outcome": 0.12, "median_outcome": 0.10},
                "Neutral": {"sample_size": 5, "hit_rate": 0.4, "avg_outcome": 0.02, "median_outcome": 0.01},
                "Risk Off": {"sample_size": 3, "hit_rate": 0.5, "avg_outcome": -0.03, "median_outcome": -0.02},
            },
            "rotation": {
                "5d": {"sample_size": 10, "mean_alpha": 0.01, "median_alpha": 0.01, "win_rate": 0.6},
                "10d": {"sample_size": 10, "mean_alpha": 0.02, "median_alpha": 0.02, "win_rate": 0.7},
                "20d": {"sample_size": 10, "mean_alpha": 0.03, "median_alpha": 0.03, "win_rate": 0.8},
                "sample_size": 10,
            },
            "opportunity": {
                "top1": {"5d": {"mean_alpha": 0.04}, "10d": {"mean_alpha": 0.05}, "20d": {"mean_alpha": 0.06}, "sample_size": 9},
                "top3": {"5d": {"mean_alpha": 0.03}, "10d": {"mean_alpha": 0.04}, "20d": {"mean_alpha": 0.05}, "sample_size": 9},
                "top5": {"5d": {"mean_alpha": 0.02}, "10d": {"mean_alpha": 0.03}, "20d": {"mean_alpha": 0.04}, "sample_size": 9},
                "top10": {"5d": {"mean_alpha": 0.01}, "10d": {"mean_alpha": 0.02}, "20d": {"mean_alpha": 0.03}, "sample_size": 9},
            },
            "deployment": {
                "blocked_count": 2,
                "trade_metrics": {"trade_count": 4, "mean_alpha": 0.01},
                "failure_memory_audit": {"blocked_count": 2, "avg_blocked_alpha_20d": -0.05, "avg_alpha_saved_20d": 0.07, "positive_save_rate_20d": 0.5},
                "constructive_shadow_probe_audit": {
                    "sample_size": 4,
                    "constructive": {
                        "sample_size": 3,
                        "future_5d_alpha": 0.01,
                        "future_10d_alpha": 0.02,
                        "future_20d_alpha": 0.03,
                        "positive_20d_rate": 0.67,
                    },
                    "probe": {
                        "sample_size": 1,
                        "future_5d_alpha": -0.01,
                        "future_10d_alpha": 0.0,
                        "future_20d_alpha": 0.01,
                        "positive_20d_rate": 1.0,
                    },
                    "overall_future_20d_alpha": 0.025,
                    "overall_positive_20d_rate": 0.75,
                    "recommended_policy": "promote_constructive_to_small_probe",
                    "recommendation_reason": "Constructive validate_first blocks have positive 20D alpha on average.",
                },
                "experience_patterns": {
                    "best_contexts": [{"pattern_key": "a", "sample_count": 4, "avg_alpha": 0.11}, {"pattern_key": "b", "sample_count": 2, "avg_alpha": 0.09}],
                    "worst_contexts": [{"pattern_key": "c", "sample_count": 1, "avg_alpha": -0.04}],
                    "most_repeated_contexts": [{"pattern_key": "a", "sample_count": 4, "avg_alpha": 0.11}],
                },
            },
            "portfolio": {"total_return": 0.08, "sharpe_daily": 0.4, "sortino_daily": 0.5, "max_drawdown": -0.02, "points": 20},
            "contribution": {"top_gain_contributors": [{"ticker": "A", "pnl": 100.0}], "top_loss_contributors": [{"ticker": "B", "pnl": -50.0}]},
            "thesis": {
                "A:x:y": {"sample_size": 2, "avg_outcome": 0.12},
                "B:x:y": {"sample_size": 1, "avg_outcome": 0.03},
                "C:x:y": {"sample_size": 1, "avg_outcome": -0.01},
            },
        },
        "scorecard_rows": [
            {
                "date": "2025-02-01",
                "ticker": "ALAB",
                "entry_state": "CONFIRMED",
                "flow_gate": "probe_allowed",
                "agent_replay": {
                    "capital_flow": {"theme_rotation_score": 82.0, "verdict": "constructive"},
                    "entry_state_machine": {"deployment_limit": 1.0},
                    "opportunity_grade": {"target_position_pct": 0.02},
                },
            },
            {
                "date": "2025-02-01",
                "ticker": "MSFT",
                "entry_state": "INVALID",
                "flow_gate": "blocked",
                "agent_replay": {
                    "capital_flow": {"theme_rotation_score": 40.0, "verdict": "distribution"},
                    "entry_state_machine": {"deployment_limit": 0.0},
                    "opportunity_grade": {"target_position_pct": 0.0},
                },
            },
        ],
        "deployments": [
            {"date": "2025-02-01", "ticker": "ALAB", "amount": 2000.0, "size_pct": 0.02},
        ],
        "portfolio_curve": [
            {"date": "2025-01-01", "cash": 95000.0, "positions_value": 5000.0, "net_liquidation": 100000.0, "position_count": 1},
            {"date": "2025-01-02", "cash": 25000.0, "positions_value": 75000.0, "net_liquidation": 100000.0, "position_count": 3},
        ],
    }


def test_build_window_summary_extracts_layer_metrics() -> None:
    from mypeice.agents.investment.full_agent_attribution import build_window_summary

    summary = build_window_summary(horizon="6M", report=_report(), benchmark_comparison={"benchmarks": {}})

    assert summary["signal_flow_audit"]["candidate_generated"] == 2
    assert summary["signal_flow_audit"]["after_regime"] == 1
    assert summary["signal_flow_audit"]["after_thesis"] == 0
    assert summary["deployment_funnel"]["candidates_ranked"] == 2
    assert summary["deployment_funnel"]["passed_regime"] == 1
    assert summary["deployment_funnel"]["executed"] == 0
    assert summary["constructive_shadow_probe"]["recommended_policy"] == "promote_constructive_to_small_probe"
    assert summary["constructive_shadow_probe"]["constructive_sample_size"] == 3
    assert summary["portfolio_participation"]["days_under_25pct_invested"] == 1
    assert summary["portfolio_participation"]["days_under_10pct_invested"] == 1
    assert summary["portfolio_participation"]["days_over_50pct_invested"] == 1
    assert summary["regime"]["top1_alpha"] == 0.12
    assert summary["rotation"]["top5_alpha"] == 0.03
    assert summary["flow_rs"]["contribution_delta"] == 0.03
    assert round(summary["failure_memory"]["contribution_delta"], 2) == 0.12
    assert summary["portfolio"]["total_return"] == 0.08


def test_signal_flow_audit_detects_thesis_experience_and_failure_memory_wiring() -> None:
    from mypeice.agents.investment.portfolio_conversion_audit import build_signal_flow_audit

    report = _report()
    report["scorecard_rows"] = [
        {
            "date": "2025-02-01",
            "ticker": "ALAB",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "thesis_score": 78.0,
            "failure_score": 70.0,
            "survivor_score": 82.0,
            "failure_memory_score": 56.0,
            "agent_replay": {
                "capital_flow": {"theme_rotation_score": 82.0, "verdict": "constructive"},
                "entry_state_machine": {"deployment_limit": 1.0},
                "opportunity_grade": {"target_position_pct": 0.02},
                "experience_replay_probe": {"decision": {"score_delta": 0.6, "confidence": 0.8}},
                "failure_memory_gate": {"failure_score": 70.0, "survivor_score": 82.0},
            },
        }
    ]

    audit = build_signal_flow_audit(report)

    assert audit["candidate_generated"] == 1
    assert audit["after_thesis"] == 1
    assert audit["after_experience"] == 1
    assert audit["after_failure_memory"] == 1
    assert audit["after_sizing"] == 1


def test_build_engine_contribution_report_ranks_highest_contribution_first() -> None:
    from mypeice.agents.investment.full_agent_attribution import build_engine_contribution_report, build_window_summary

    report = build_engine_contribution_report({"6M": build_window_summary(horizon="6M", report=_report())})

    assert report["ranking"][0]["engine"] in {"regime", "failure_memory", "thesis", "experience", "portfolio"}
    assert "engine_contribution" in report


def test_compare_portfolio_to_benchmarks_uses_price_provider() -> None:
    from mypeice.agents.investment.full_agent_attribution import compare_portfolio_to_benchmarks

    provider = SimpleNamespace(
        get_price_range=lambda ticker, start_date, end_date: [
            {"close": 100.0},
            {"close": 110.0 if ticker.upper() == "QQQ" else 105.0},
        ]
    )
    comparison = compare_portfolio_to_benchmarks(price_provider=provider, report=_report(), benchmarks=("QQQ", "SPY"))

    assert comparison["benchmarks"]["QQQ"]["alpha_pct"] == -2.0


# ── Gate Unlock: candidate filter tests ───────────────────────────────────────

def _make_candidate(
    ticker: str = "NVDA",
    decision: str = "watch",
    entry_state: str = "CONFIRMED",
    event_gate: str = "none",
    flow_gate: str = "validate_only",
) -> dict:
    return {
        "ticker": ticker,
        "decision": decision,
        "entry_state": entry_state,
        "event_gate": event_gate,
        "flow_gate": flow_gate,
        "score": 70.0,
        "raw_score": 70.0,
        "ranking_score": 70.0,
    }


def _check_candidate_admitted(candidate: dict, policy_kwargs: dict) -> tuple[bool, str | None]:
    """
    Inline re-implementation of the candidate filter logic from
    _apply_portfolio_replay_day so tests don't need to spin up the full replay.
    Returns (admitted: bool, gate_unlock_path: str | None).
    """
    import sys
    sys.path.insert(0, "scripts")
    from run_production_workflow_replay import ReplayPolicy

    policy = ReplayPolicy(**policy_kwargs)

    candidate_decision = str(candidate.get("decision") or "").lower()
    candidate_entry_state = str(candidate.get("entry_state") or "").upper()
    candidate_event_gate = str(candidate.get("event_gate") or "").lower()
    candidate_flow_gate = str(candidate.get("flow_gate") or "").lower()

    allow_constructive_probe = (
        policy.constructive_small_probe
        and candidate_decision in {"watch", "validate_first"}
        and candidate_entry_state == "CONSTRUCTIVE"
        and candidate_event_gate == "validate_first"
    )
    allow_probe_allowed_invalid = (
        policy.allow_probe_allowed_invalid
        and candidate_entry_state == "INVALID"
        and candidate_flow_gate == "probe_allowed"
    )
    allow_validate_first_gate = (
        policy.allow_validate_first_gate
        and candidate_decision == "avoid"
        and candidate_event_gate == "validate_first"
        and candidate_entry_state in {"CONSTRUCTIVE", "CONFIRMED"}
    )
    blocked = (
        candidate_decision not in {"buy_probe", "watch", "validate_first"}
        and not allow_constructive_probe
        and not allow_probe_allowed_invalid
        and not allow_validate_first_gate
    )

    if allow_probe_allowed_invalid:
        path = "probe_allowed_invalid"
    elif allow_validate_first_gate:
        path = "validate_first_confirmed" if candidate_entry_state == "CONFIRMED" else "validate_first_constructive"
    else:
        path = None

    return (not blocked, path)


def test_probe_allowed_invalid_admitted_when_flag_on():
    """INVALID + flow_gate=probe_allowed enters pool when allow_probe_allowed_invalid=True."""
    candidate = _make_candidate(
        decision="watch",
        entry_state="INVALID",
        flow_gate="probe_allowed",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_probe_allowed_invalid": True})
    assert admitted is True
    assert path == "probe_allowed_invalid"


def test_probe_allowed_invalid_blocked_when_flag_off():
    """INVALID + flow_gate=probe_allowed + decision=avoid stays blocked when allow_probe_allowed_invalid=False."""
    candidate = _make_candidate(
        decision="avoid",
        entry_state="INVALID",
        flow_gate="probe_allowed",
        event_gate="validate_first",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_probe_allowed_invalid": False})
    assert admitted is False
    assert path is None


def test_validate_first_confirmed_admitted_and_tagged():
    """CONFIRMED + decision=avoid + event_gate=validate_first enters pool at validate_first_confirmed path."""
    candidate = _make_candidate(
        decision="avoid",
        entry_state="CONFIRMED",
        event_gate="validate_first",
        flow_gate="validate_only",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_validate_first_gate": True})
    assert admitted is True
    assert path == "validate_first_confirmed"


def test_validate_first_constructive_admitted_and_tagged():
    """CONSTRUCTIVE + decision=avoid + event_gate=validate_first enters pool at validate_first_constructive path."""
    candidate = _make_candidate(
        decision="avoid",
        entry_state="CONSTRUCTIVE",
        event_gate="validate_first",
        flow_gate="validate_only",
    )
    admitted, path = _check_candidate_admitted(candidate, {"allow_validate_first_gate": True})
    assert admitted is True
    assert path == "validate_first_constructive"