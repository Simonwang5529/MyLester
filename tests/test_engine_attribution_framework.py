from __future__ import annotations


def _candidate_rows() -> list[dict]:
    return [
        {
            "date": "2026-01-01",
            "ticker": "AAA",
            "flow_score": 90.0,
            "rs_score": 80.0,
            "recovery_score": 0.0,
            "rotation_score": 70.0,
            "event_score": 40.0,
            "execution_score": 60.0,
            "final_rank": 1,
            "realized_pnl": 100.0,
            "forward_1d": 0.01,
            "forward_2d": 0.015,
            "forward_3d": 0.018,
            "forward_5d": 0.02,
            "forward_10d": 0.03,
            "forward_20d": 0.05,
        },
        {
            "date": "2026-01-01",
            "ticker": "BBB",
            "flow_score": 89.0,
            "rs_score": 79.0,
            "recovery_score": 100.0,
            "rotation_score": 30.0,
            "event_score": 20.0,
            "execution_score": 30.0,
            "final_rank": 2,
            "realized_pnl": -30.0,
            "forward_1d": -0.005,
            "forward_2d": -0.008,
            "forward_3d": -0.009,
            "forward_5d": -0.01,
            "forward_10d": -0.02,
            "forward_20d": -0.04,
        },
        {
            "date": "2026-01-02",
            "ticker": "CCC",
            "flow_score": 65.0,
            "rs_score": 70.0,
            "recovery_score": 20.0,
            "rotation_score": 90.0,
            "event_score": 80.0,
            "execution_score": 70.0,
            "final_rank": 1,
            "realized_pnl": 50.0,
            "forward_1d": 0.02,
            "forward_2d": 0.025,
            "forward_3d": 0.028,
            "forward_5d": 0.01,
            "forward_10d": 0.02,
            "forward_20d": 0.03,
        },
    ]


def test_build_engine_attribution_report_summarizes_candidate_scores_and_engine_edges() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_engine_attribution_report,
    )

    report = build_engine_attribution_report(_candidate_rows())

    assert report["candidate_count"] == 3
    assert report["candidate_ledger"][0]["flow_score"] == 90.0
    assert report["candidate_ledger"][0]["forward_1d"] == 0.01
    assert report["candidate_ledger"][0]["forward_20d"] == 0.05
    assert report["engines"]["flow"]["mean_forward_20d_top_quintile"] == 0.05
    assert report["engines"]["recovery"]["mean_forward_20d_top_quintile"] == -0.04
    assert report["engines"]["recovery"]["verdict"] == "noise_or_drag"


def test_build_engine_ablation_report_measures_incremental_performance() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_engine_ablation_report,
    )

    report = build_engine_ablation_report(_candidate_rows())

    assert [row["variant"] for row in report["ablations"]] == [
        "A_flow_only",
        "B_flow_rs",
        "C_flow_rs_recovery",
        "D_flow_rs_recovery_rotation",
        "E_full_system",
    ]
    assert report["ablations"][0]["return"] == 0.04
    assert report["ablations"][2]["return"] == -0.005
    assert report["incremental_performance"][1]["added_engine"] == "recovery"
    assert report["incremental_performance"][1]["return_delta"] == -0.045
    assert "recovery" in report["engines_that_reduce_performance"]


def test_build_engine_contribution_matrix_allocates_realized_pnl_by_engine_score_weight() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_engine_contribution_matrix,
    )

    matrix = build_engine_contribution_matrix(_candidate_rows())

    assert matrix["total_realized_pnl"] == 120.0
    assert round(sum(row["pnl_attribution_pct"] for row in matrix["engine_rows"]), 6) == 1.0
    flow = next(row for row in matrix["engine_rows"] if row["engine"] == "flow")
    recovery = next(row for row in matrix["engine_rows"] if row["engine"] == "recovery")
    assert flow["attributed_pnl"] > recovery["attributed_pnl"]
    assert matrix["success_criteria"]["alpha_generators"]
    assert "recovery" in matrix["success_criteria"]["narrative_or_noise_layers"]


def test_build_short_horizon_decay_report_identifies_best_non_20d_horizon() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_short_horizon_engine_decay_report,
    )

    report = build_short_horizon_engine_decay_report(_candidate_rows())

    assert report["primary_objective"] == "short_horizon_active_profit"
    assert report["engines"]["flow"]["alpha_decay_curve"]["forward_1d"] == 0.01
    assert report["engines"]["flow"]["best_primary_horizon"] == "forward_3d"
    assert report["engines"]["recovery"]["best_primary_horizon"] == "forward_1d"


def test_build_mode_short_horizon_report_uses_mode_specific_scorers() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_mode_short_horizon_report,
    )

    report = build_mode_short_horizon_report(_candidate_rows())

    momentum = report["modes"]["momentum"]
    recovery = report["modes"]["recovery"]
    assert momentum["score_formula"] == "0.45*rs + 0.40*flow + 0.10*event + 0.05*execution"
    assert momentum["best_primary_horizon"] == "forward_3d"
    assert recovery["top_candidate"]["ticker"] == "BBB"
    assert recovery["mode_pnl_contribution"] == -30.0


def test_build_refresh_cadence_backtest_report_tests_cadence_and_topn() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_refresh_cadence_backtest_report,
    )

    report = build_refresh_cadence_backtest_report(_candidate_rows())

    row = report["modes"]["momentum"]["cadence_results"]["1d"]["top1"]
    assert row["holding_period_days"] == 1
    assert row["average_holding_period"] == 1
    assert row["hit_rate"] == 1.0
    assert "optimal_refresh_cadence" in report["modes"]["momentum"]


def test_build_topn_short_horizon_report_compares_top1_top3_top5() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_topn_short_horizon_report,
    )

    report = build_topn_short_horizon_report(_candidate_rows())

    assert set(report["topn"].keys()) == {"top1", "top3", "top5"}
    assert report["topn"]["top1"]["momentum"]["forward_1d"]["hit_rate"] == 1.0
    assert report["topn"]["top3"]["momentum"]["forward_1d"]["sample_count"] == 3


def test_build_phase5_short_horizon_summary_answers_success_criteria() -> None:
    from mypeice.agents.investment.engine_attribution_framework import (
        build_phase5_short_horizon_summary,
        build_refresh_cadence_backtest_report,
        build_short_horizon_engine_decay_report,
        build_mode_short_horizon_report,
    )

    decay = build_short_horizon_engine_decay_report(_candidate_rows())
    modes = build_mode_short_horizon_report(_candidate_rows())
    cadence = build_refresh_cadence_backtest_report(_candidate_rows())
    summary = build_phase5_short_horizon_summary(decay, modes, cadence)

    assert summary["uses_20d_as_primary"] is False
    assert summary["rs_flow_edge_1_3d"]["status"] in {"confirmed", "not_confirmed"}
    assert "optimal_refresh_cadence" in summary
