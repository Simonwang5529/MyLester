from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


_ROOT = Path(__file__).resolve().parents[1]


def _row(
    as_of: str,
    timestamp: str,
    ticker: str,
    score: float,
    rank: int,
    alpha: float,
    *,
    selected: bool = False,
    eligible: bool = False,
) -> dict:
    return {
        "as_of": as_of,
        "timestamp": timestamp,
        "ticker": ticker,
        "score": score,
        "rank": rank,
        "fwd_21d_alpha_vs_qqq": alpha,
        "fwd_21d_return": alpha + 0.01,
        "fwd_10d_alpha_vs_qqq": alpha,
        "fwd_10d_return": alpha + 0.01,
        "fwd_5d_alpha_vs_qqq": alpha / 2,
        "fwd_5d_return": alpha / 2 + 0.01,
        "fwd_3d_alpha_vs_qqq": alpha / 3,
        "fwd_3d_return": alpha / 3 + 0.01,
        "selected_for_buy": selected,
        "eligible_but_not_bought": eligible,
    }


def test_snapshot_rank_ics_is_tie_aware_and_skips_tiny_cross_sections() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        snapshot_rank_ics,
    )

    rows = [
        _row("2026-05-01", "2026-05-01T13:30:00Z", "AAA", 100, 1, 0.30),
        _row("2026-05-01", "2026-05-01T13:30:00Z", "BBB", 90, 2, 0.20),
        _row("2026-05-01", "2026-05-01T13:30:00Z", "CCC", 90, 3, 0.20),
        _row("2026-05-01", "2026-05-01T13:30:00Z", "DDD", 80, 4, 0.10),
        _row("2026-05-01", "2026-05-01T14:00:00Z", "AAA", 100, 1, 0.30),
        _row("2026-05-01", "2026-05-01T14:00:00Z", "BBB", 90, 2, 0.20),
    ]

    ics = snapshot_rank_ics(
        rows,
        predictor="score",
        outcome="fwd_10d_alpha_vs_qqq",
        population="full",
        min_cross_section=4,
    )

    assert len(ics) == 1
    assert ics[0]["timestamp"] == "2026-05-01T13:30:00Z"
    assert ics[0]["rho"] == pytest.approx(1.0)
    assert ics[0]["n"] == 4


def test_daily_aggregate_ics_collapses_intraday_pseudoreplication() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        daily_aggregate_ics,
    )

    snapshot_ics = [
        {"as_of": "2026-05-01", "timestamp": f"t{i}", "rho": 0.1 + i * 0.01, "n": 72}
        for i in range(13)
    ] + [
        {"as_of": "2026-05-04", "timestamp": "t0", "rho": 0.4, "n": 72},
    ]

    daily = daily_aggregate_ics(snapshot_ics)

    assert [row["as_of"] for row in daily] == ["2026-05-01", "2026-05-04"]
    assert daily[0]["snapshot_count"] == 13
    assert daily[0]["rho_day"] == pytest.approx(0.16)


def test_fama_macbeth_reports_newey_west_and_effective_n() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        fama_macbeth,
    )

    daily = [
        {"as_of": f"2026-05-{idx + 1:02d}", "rho_day": rho}
        for idx, rho in enumerate([0.10, 0.20, 0.15, 0.25])
    ]

    result = fama_macbeth(daily, newey_west_lag=1)

    assert result["n_days"] == 4
    assert result["effective_n"] == pytest.approx(2.0)
    assert result["mean_rho_day"] == pytest.approx(0.175)
    assert result["newey_west_se"] is not None
    assert result["t_stat"] is not None
    assert result["p_value"] is not None


def test_quantile_monotonicity_detects_score_gradient() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        quantile_monotonicity,
    )

    rows = [
        _row("2026-05-01", "t", f"T{idx}", score, idx + 1, alpha)
        for idx, (score, alpha) in enumerate(
            [(10, -0.04), (20, -0.02), (30, 0.01), (40, 0.03), (50, 0.05), (60, 0.07), (70, 0.09), (80, 0.12)]
        )
    ]

    result = quantile_monotonicity(
        rows,
        predictor="score",
        outcome="fwd_10d_alpha_vs_qqq",
        n_buckets=4,
    )

    assert result["bucket_count"] == 4
    assert result["top_minus_bottom_median"] > 0
    assert result["monotonicity_rho"] == pytest.approx(1.0)


def test_layer_feature_panels_reports_selector_layer_group_separation() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        layer_feature_panels,
    )

    rows = []
    for idx in range(6):
        row = _row("2026-05-01", "t", f"FC{idx}", 90 - idx, idx + 1, 0.08 + idx * 0.001)
        row.update({"first_cluster_flag": True, "risk_bucket": "very_high_momentum"})
        rows.append(row)
    for idx in range(6):
        row = _row("2026-05-01", "t", f"NF{idx}", 70 - idx, idx + 7, -0.03 - idx * 0.001)
        row.update({"first_cluster_flag": False, "risk_bucket": "base"})
        rows.append(row)

    panels = layer_feature_panels(
        rows,
        categorical_features=("first_cluster_flag", "risk_bucket"),
        continuous_features=(),
        min_group_n=3,
    )

    first_cluster = panels["categorical"]["first_cluster_flag"]
    risk_bucket = panels["categorical"]["risk_bucket"]

    assert first_cluster["status"] == "evaluated"
    assert first_cluster["best_group"] == "True"
    assert first_cluster["worst_group"] == "False"
    assert first_cluster["aggregation"] == "daily_mean_by_as_of"
    assert first_cluster["ranking_metric"] == "daily_mean_outcome"
    assert first_cluster["daily_mean_spread"] > 0
    assert risk_bucket["groups"][0]["feature"] == "risk_bucket"


def test_categorical_layer_panel_ranks_by_daily_mean_not_pooled_median() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        layer_feature_panels,
    )

    rows = []
    for idx in range(100):
        row = _row("2026-05-01", "t1", f"A{idx}", 90, idx + 1, -0.01)
        row["setup_family"] = "extended_momentum_risk"
        rows.append(row)
    row = _row("2026-05-04", "t2", "A_tail", 90, 101, 1.00)
    row["setup_family"] = "extended_momentum_risk"
    rows.append(row)

    for day in ("2026-05-01", "2026-05-04"):
        for idx in range(10):
            row = _row(day, f"{day}T13:30:00Z", f"B{day}{idx}", 70, idx + 1, 0.05)
            row["setup_family"] = "unclassified"
            rows.append(row)

    panels = layer_feature_panels(
        rows,
        categorical_features=("setup_family",),
        continuous_features=(),
        min_group_n=20,
    )

    setup_family = panels["categorical"]["setup_family"]
    groups = {group["value"]: group for group in setup_family["groups"]}

    assert setup_family["status"] == "evaluated"
    assert setup_family["best_group"] == "extended_momentum_risk"
    assert setup_family["worst_group"] == "unclassified"
    assert setup_family["edge_evaluation_status"] == "not_evaluated_low_power"
    assert setup_family["low_power"] is True
    assert setup_family["promotes_edge"] is False
    assert groups["extended_momentum_risk"]["pooled_median_outcome"] < groups["unclassified"]["pooled_median_outcome"]
    assert groups["extended_momentum_risk"]["daily_mean_outcome"] > groups["unclassified"]["daily_mean_outcome"]
    assert groups["extended_momentum_risk"]["day_count"] == 2
    assert groups["extended_momentum_risk"]["effective_n"] == pytest.approx(2 / 22)
    assert groups["extended_momentum_risk"]["low_power"] is True


def test_categorical_layer_panel_blocks_edge_read_when_forward_coverage_low() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        layer_feature_panels,
    )

    rows = []
    for idx in range(10):
        row = _row("2026-05-01", "t1", f"P{idx}", 90, idx + 1, 0.05)
        row["leader_filter_status"] = "pass"
        if idx >= 6:
            row["fwd_21d_alpha_vs_qqq"] = None
        rows.append(row)
    for idx in range(10):
        row = _row("2026-05-01", "t1", f"F{idx}", 70, idx + 11, -0.02)
        row["leader_filter_status"] = "fail"
        if idx >= 6:
            row["fwd_21d_alpha_vs_qqq"] = None
        rows.append(row)

    panels = layer_feature_panels(
        rows,
        categorical_features=("leader_filter_status",),
        continuous_features=(),
        min_group_n=5,
    )

    panel = panels["categorical"]["leader_filter_status"]

    assert panel["status"] == "evaluated"
    assert panel["edge_evaluation_status"] == "not_evaluated_forward_coverage"
    assert panel["forward_coverage_sufficient"] is False
    assert panel["coverage_ratio"] == pytest.approx(0.6)
    assert panel["promotes_edge"] is False


def test_layer_feature_panels_runs_continuous_layer_daily_ic_with_guard() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        layer_feature_panels,
    )

    rows = []
    for day in ("2026-05-01", "2026-05-04"):
        for idx in range(8):
            row = _row(day, f"{day}T13:30:00Z", f"T{idx}", 100 - idx, idx + 1, 0.01 * idx)
            row["stop_distance_pct"] = 0.05 + idx * 0.01
            rows.append(row)

    panels = layer_feature_panels(
        rows,
        categorical_features=("missing_layer",),
        continuous_features=("stop_distance_pct",),
        min_cross_section=8,
        newey_west_lag=1,
    )

    missing = panels["categorical"]["missing_layer"]
    stop_distance = panels["continuous"]["stop_distance_pct"]

    assert missing["status"] == "not_evaluated_min_group_n"
    assert stop_distance["status"] == "evaluated"
    assert stop_distance["daily_ic_count"] == 2
    assert stop_distance["fama_macbeth"]["mean_rho_day"] > 0


def test_setup_quality_score_panel_uses_classified_subset_when_full_pool_degenerates() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        layer_feature_panels,
    )

    rows = []
    for day in ("2026-05-01", "2026-05-04"):
        for idx in range(20):
            row = _row(day, f"{day}T13:30:00Z", f"U{day}{idx}", 50, idx + 1, -0.01 + idx * 0.0001)
            row["setup_family"] = "unclassified"
            row["setup_quality_score"] = 0.0
            rows.append(row)
        for idx, (quality, alpha) in enumerate(((0.25, 0.01), (0.80, 0.12))):
            row = _row(day, f"{day}T13:30:00Z", f"C{day}{idx}", 90, idx + 21, alpha)
            row["setup_family"] = "momentum_breakout"
            row["setup_quality_score"] = quality
            rows.append(row)

    panels = layer_feature_panels(
        rows,
        categorical_features=(),
        continuous_features=("setup_quality_score",),
        min_cross_section=2,
        newey_west_lag=1,
    )

    setup_quality = panels["continuous"]["setup_quality_score"]

    assert setup_quality["evaluation_population"] == "classified_setup_family"
    assert setup_quality["daily_ic_count"] == 2
    assert setup_quality["fama_macbeth"]["mean_rho_day"] == pytest.approx(1.0)
    assert setup_quality["full_population"]["zero_value_rate"] > 0.9
    assert setup_quality["classified_subset"]["valid_row_count"] == 4


def test_build_grid_adds_family_matched_horizon_diagnostics() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import build_grid

    rows = []
    for idx, (ten_day, twenty_one_day) in enumerate(((0.10, -0.05), (0.20, -0.03))):
        row = _row("2026-05-01", "t1", f"EMR_M{idx}", 90, idx + 1, ten_day)
        row["setup_family"] = "extended_momentum_risk"
        row["fwd_10d_alpha_vs_qqq"] = ten_day
        row["fwd_21d_alpha_vs_qqq"] = twenty_one_day
        rows.append(row)
    for idx, ten_day in enumerate((0.01, 0.03)):
        row = _row("2026-05-04", "t2", f"EMR_O{idx}", 80, idx + 3, ten_day)
        row["setup_family"] = "extended_momentum_risk"
        row["fwd_10d_alpha_vs_qqq"] = ten_day
        row["fwd_21d_alpha_vs_qqq"] = None
        rows.append(row)
    for idx, ten_day in enumerate((0.04, 0.06)):
        row = _row("2026-05-01", "t1", f"UNC{idx}", 70, idx + 5, ten_day)
        row["setup_family"] = "unclassified"
        row["fwd_10d_alpha_vs_qqq"] = ten_day
        row["fwd_21d_alpha_vs_qqq"] = ten_day + 0.02
        rows.append(row)

    grid = build_grid(rows, min_cross_section=2, newey_west_lag_by_horizon={21: 21})
    diagnostics = grid["matched_horizon_diagnostics"]
    emr = diagnostics["families"]["extended_momentum_risk"]

    assert diagnostics["status"] == "evaluated"
    assert diagnostics["segments"] == ["10d_full", "10d_21d_matched", "10d_only_no21d"]
    assert emr["10d_full"]["row_count"] == 4
    assert emr["10d_full"]["day_count"] == 2
    assert emr["10d_full"]["daily_mean_10d_alpha"] == pytest.approx(0.085)
    assert emr["10d_21d_matched"]["row_count"] == 2
    assert emr["10d_21d_matched"]["daily_mean_10d_alpha"] == pytest.approx(0.15)
    assert emr["10d_21d_matched"]["daily_mean_21d_alpha"] == pytest.approx(-0.04)
    assert emr["10d_only_no21d"]["row_count"] == 2
    assert emr["10d_only_no21d"]["daily_mean_10d_alpha"] == pytest.approx(0.02)


def test_matched_horizon_diagnostics_mark_early_subset_as_hypothesis_not_finding() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import build_grid

    rows = []
    for idx in range(3):
        row = _row("2026-05-01", "t1", f"EMR{idx}", 90, idx + 1, 0.10)
        row["setup_family"] = "extended_momentum_risk"
        row["fwd_10d_alpha_vs_qqq"] = 0.10
        row["fwd_21d_alpha_vs_qqq"] = -0.02
        rows.append(row)
    for idx in range(3):
        row = _row("2026-05-20", "t2", f"LATE{idx}", 70, idx + 4, 0.01)
        row["setup_family"] = "extended_momentum_risk"
        row["fwd_10d_alpha_vs_qqq"] = 0.01
        row["fwd_21d_alpha_vs_qqq"] = None
        rows.append(row)

    grid = build_grid(rows, min_cross_section=2, newey_west_lag_by_horizon={21: 21})
    matched = grid["matched_horizon_diagnostics"]["families"]["extended_momentum_risk"]["10d_21d_matched"]

    assert matched["effective_n"] == pytest.approx(0.045455)
    assert matched["as_of_start"] == "2026-05-01"
    assert matched["as_of_end"] == "2026-05-01"
    assert "regime_confounded_early_subset" in matched["interpretation_flags"]
    assert "directional_hypothesis_not_finding" in matched["interpretation_flags"]


@pytest.mark.parametrize(
    ("primary_cell", "expected"),
    [
        (
            {
                "fama_macbeth": {"n_days": 8, "effective_n": 8, "mean_rho_day": 0.2, "p_value": 0.01},
                "quantile_monotonicity": {"top_minus_bottom_median": 0.05, "monotonicity_rho": 1.0},
            },
            "INSUFFICIENT_SAMPLE",
        ),
        (
            {
                "fama_macbeth": {"n_days": 30, "effective_n": 2.727, "mean_rho_day": 0.2, "p_value": 0.40},
                "quantile_monotonicity": {"top_minus_bottom_median": 0.05, "monotonicity_rho": 1.0},
            },
            "DIRECTIONAL_SIGNAL_INSUFFICIENT_POWER",
        ),
        (
            {
                "fama_macbeth": {"n_days": 80, "effective_n": 40, "mean_rho_day": 0.2, "p_value": 0.01},
                "quantile_monotonicity": {"top_minus_bottom_median": 0.05, "monotonicity_rho": 1.0},
            },
            "SELECTION_EDGE_CONFIRMED",
        ),
        (
            {
                "fama_macbeth": {"n_days": 80, "effective_n": 40, "mean_rho_day": -0.1, "p_value": 0.80},
                "quantile_monotonicity": {"top_minus_bottom_median": -0.01, "monotonicity_rho": -0.5},
            },
            "NO_POSITIVE_EDGE_INSUFFICIENT_POWER",
        ),
        (
            {
                "fama_macbeth": {"n_days": 80, "effective_n": 40, "mean_rho_day": -0.2, "p_value": 0.01},
                "quantile_monotonicity": {"top_minus_bottom_median": -0.05, "monotonicity_rho": -1.0},
            },
            "NO_SELECTION_EDGE",
        ),
    ],
)
def test_selection_edge_verdict_covers_all_guarded_outcomes(primary_cell: dict, expected: str) -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        selection_edge_verdict,
    )

    verdict = selection_edge_verdict(primary_cell)

    assert verdict["verdict"] == expected


def test_selection_edge_verdict_does_not_call_low_power_wrong_sign_no_edge() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        selection_edge_verdict,
    )

    verdict = selection_edge_verdict(
        {
            "fama_macbeth": {
                "n_days": 22,
                "effective_n": 2.0,
                "mean_rho_day": -0.040733,
                "p_value": 0.403877,
            },
            "quantile_monotonicity": {
                "top_minus_bottom_median": -0.042651,
                "monotonicity_rho": -0.8,
            },
        }
    )

    assert verdict["verdict"] == "NO_POSITIVE_EDGE_INSUFFICIENT_POWER"
    assert verdict["low_power"] is True
    assert verdict["correct_sign"] is False


def test_selection_edge_verdict_guards_holding_aligned_forward_coverage() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
        selection_edge_verdict,
    )

    verdict = selection_edge_verdict(
        {
            "fama_macbeth": {
                "n_days": 30,
                "effective_n": 30,
                "mean_rho_day": 0.2,
                "p_value": 0.01,
            },
            "quantile_monotonicity": {
                "top_minus_bottom_median": 0.05,
                "monotonicity_rho": 1.0,
            },
        },
        primary_coverage={"coverage_ratio": 0.25, "min_coverage_ratio": 0.8},
    )

    assert verdict["verdict"] == "NOT_EVALUATED_FORWARD_COVERAGE"
    assert verdict["forward_coverage_sufficient"] is False


def test_build_grid_uses_daily_aggregate_not_intraday_row_count() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import build_grid

    rows = []
    for day in ("2026-05-01", "2026-05-04"):
        for snap in range(13):
            ts = f"{day}T{13 + snap // 2:02d}:{30 if snap % 2 else 0:02d}:00Z"
            for idx in range(8):
                rows.append(_row(day, ts, f"T{idx}", 100 - idx, idx + 1, 0.08 - idx * 0.01))

    grid = build_grid(rows, min_cross_section=8, newey_west_lag_by_horizon={10: 1})
    primary = grid["primary_cell"]

    assert primary["snapshot_ic_count"] == 26
    assert primary["daily_ic_count"] == 2
    assert primary["fama_macbeth"]["n_days"] == 2
    assert grid["verdict"]["verdict"] == "INSUFFICIENT_SAMPLE"


def test_build_grid_includes_21d_horizon_and_forward_coverage() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import build_grid

    rows = []
    for day_idx, day in enumerate(("2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06")):
        for idx in range(8):
            row = _row(day, f"{day}T13:30:00Z", f"T{idx}", 100 - idx, idx + 1, 0.08 - idx * 0.01)
            row["daily_panel_end_date"] = "2026-06-16"
            if day_idx >= 2:
                row["fwd_21d_alpha_vs_qqq"] = None
                row["fwd_21d_return"] = None
            rows.append(row)

    grid = build_grid(rows, min_cross_section=8, newey_west_lag_by_horizon={21: 1})
    primary = grid["primary_cell"]
    coverage_21d = grid["horizon_coverage"][21]["alpha"]

    assert primary["horizon"] == 21
    assert primary["outcome"] == "fwd_21d_alpha_vs_qqq"
    assert primary["status"] == "not_evaluated_forward_coverage"
    assert coverage_21d["row_count"] == 32
    assert coverage_21d["computable_row_count"] == 16
    assert coverage_21d["truncated_as_of_start"] == "2026-05-05"
    assert coverage_21d["panel_end_date"] == "2026-06-16"
    assert grid["verdict"]["verdict"] == "NOT_EVALUATED_FORWARD_COVERAGE"


def test_build_grid_marks_empty_eligible_cells_not_evaluated() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import build_grid

    rows = []
    for day in ("2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"):
        for snap in range(2):
            ts = f"{day}T{13 + snap}:30:00Z"
            for idx in range(8):
                rows.append(_row(day, ts, f"T{idx}", 100 - idx, idx + 1, 0.08 - idx * 0.01))

    grid = build_grid(rows, min_cross_section=8, newey_west_lag_by_horizon={10: 1})
    eligible_cells = [cell for cell in grid["cells"] if cell["population"] == "eligible"]

    assert eligible_cells
    assert all(cell["status"] == "not_evaluated_min_cross_section" for cell in eligible_cells)
    assert grid["population_notes"]["eligible"].startswith("No eligible/competitive")


def test_build_grid_includes_selector_layer_panels() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import build_grid

    rows = []
    for day in ("2026-05-01", "2026-05-04"):
        for snap in range(2):
            ts = f"{day}T{13 + snap}:30:00Z"
            for idx in range(8):
                row = _row(day, ts, f"T{idx}", 100 - idx, idx + 1, 0.08 - idx * 0.01)
                row["first_cluster_flag"] = idx < 4
                row["risk_bucket"] = "very_high_momentum" if idx < 4 else "base"
                row["setup_family"] = "momentum_breakout" if idx < 4 else "extended_momentum_risk"
                row["setup_quality_score"] = 0.9 - idx * 0.05
                row["leader_filter_status"] = "pass" if idx < 4 else "fail"
                row["leader_filter_pass"] = idx < 4
                row["leader_filter_score"] = 0.85 - idx * 0.06
                row["stop_distance_pct"] = 0.05 + idx * 0.01
                rows.append(row)

    grid = build_grid(rows, min_cross_section=8, newey_west_lag_by_horizon={10: 1})

    assert grid["layer_panels"]["outcome"] == "fwd_21d_alpha_vs_qqq"
    assert grid["evidence_grade"]["promotion_status"] == "promotes_nothing"
    assert grid["evidence_grade"]["source_contract"] == "phase13_selection_attribution_candidate_dataset"
    assert "first_cluster_flag" in grid["layer_panels"]["categorical"]
    assert "leader_filter_status" in grid["layer_panels"]["categorical"]
    assert "leader_filter_pass" in grid["layer_panels"]["categorical"]
    assert "setup_family" in grid["layer_panels"]["categorical"]
    assert "leader_filter_score" in grid["layer_panels"]["continuous"]
    assert "setup_quality_score" in grid["layer_panels"]["continuous"]
    assert "stop_distance_pct" in grid["layer_panels"]["continuous"]


def test_cli_writes_selection_edge_grid_artifacts(tmp_path: Path) -> None:
    dataset_path = tmp_path / "candidate_selection_dataset.csv"
    output_dir = tmp_path / "edge_grid"
    rows = []
    for day_idx, day in enumerate(["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]):
        for snap in range(2):
            ts = f"{day}T{13 + snap}:30:00Z"
            for idx in range(8):
                row = _row(day, ts, f"T{idx}", 100 - idx, idx + 1, 0.06 - idx * 0.01 + day_idx * 0.001)
                row["first_cluster_flag"] = idx < 4
                row["risk_bucket"] = "very_high_momentum" if idx < 4 else "base"
                row["stop_distance_pct"] = 0.05 + idx * 0.01
                row["setup_family"] = "extended_momentum_risk" if idx < 4 else "unclassified"
                rows.append(row)

    with dataset_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_phase13_selection_edge_grid.py"),
            "--candidate-dataset",
            str(dataset_path),
            "--output-dir",
            str(output_dir),
            "--newey-west-lag-10d",
            "1",
        ],
        check=True,
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )

    payload = json.loads(result.stdout)
    grid = json.loads((output_dir / "grid.json").read_text(encoding="utf-8"))
    markdown = (output_dir / "grid.md").read_text(encoding="utf-8")
    daily_ic = (output_dir / "daily_ic.csv").read_text(encoding="utf-8")

    assert payload["verdict"] == "INSUFFICIENT_SAMPLE"
    assert grid["primary_cell"]["daily_ic_count"] == 4
    assert grid["evidence_grade"]["promotion_status"] == "promotes_nothing"
    assert "layer_panels" in grid
    assert "verdict: `INSUFFICIENT_SAMPLE`" in markdown
    assert "## Evidence Grade" in markdown
    assert "source_contract: `phase13_selection_attribution_candidate_dataset`" in markdown
    assert "## Layer Panels" in markdown
    assert "## Matched Horizon Diagnostics" in markdown
    assert "### Setup Family Groups" in markdown
    assert "extended_momentum_risk" in markdown
    assert "regime_confounded_early_subset" in markdown
    assert "## Forward Coverage" in markdown
    assert "fwd_21d_alpha_vs_qqq" in markdown
    assert "first_cluster_flag" in markdown
    assert "attribution-only, promotes nothing" in markdown
    assert "as_of,predictor,population,horizon,outcome,rho_day" in daily_ic
