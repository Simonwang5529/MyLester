from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]


def _row(
    day: str,
    ticker: str,
    score: float,
    alpha: float | None,
    *,
    leader_status: str,
    leader_score: float,
    setup_family: str = "momentum_breakout",
) -> dict:
    return {
        "as_of": day,
        "timestamp": f"{day}T13:30:00Z",
        "ticker": ticker,
        "rank": int(score),
        "score": score,
        "leader_filter_status": leader_status,
        "leader_filter_pass": leader_status == "pass",
        "leader_filter_score": leader_score,
        "setup_family": setup_family,
        "fwd_5d_alpha_vs_qqq": alpha,
        "fwd_10d_alpha_vs_qqq": alpha,
        "fwd_21d_alpha_vs_qqq": alpha,
    }


def test_leader_filter_edge_summary_confirms_observation_only_edge_when_powered() -> None:
    from mypeice.agents.investment.shadow_live.phase13_leader_filter_edge_summary import (
        build_leader_filter_edge_summary,
    )

    rows = []
    for day_idx in range(3):
        day = f"2026-05-{day_idx + 1:02d}"
        for idx in range(6):
            rows.append(
                _row(
                    day,
                    f"P{day_idx}{idx}",
                    60.0 + idx,
                    0.08 + idx * 0.001,
                    leader_status="pass",
                    leader_score=0.9,
                )
            )
            rows.append(
                _row(
                    day,
                    f"F{day_idx}{idx}",
                    100.0 + idx,
                    -0.03 - idx * 0.001,
                    leader_status="fail",
                    leader_score=0.1,
                    setup_family="extended_momentum_risk",
                )
            )

    summary = build_leader_filter_edge_summary(
        rows,
        horizons=(10,),
        top_n=3,
        min_effective_n=2.0,
        newey_west_lag_by_horizon={10: 0},
        min_cross_section=8,
    )

    horizon = summary["horizons"]["10"]

    assert summary["primary_verdict"] == "EDGE_CONFIRMED_OBSERVATION_ONLY"
    assert horizon["pass_vs_fail_daily_spread"]["mean_pass_minus_fail"] > 0
    assert horizon["leader_filter_score_daily_ic"]["fama_macbeth"]["mean_rho_day"] > 0
    assert horizon["baseline_topN_vs_leader_filtered_topN"]["mean_leader_minus_baseline"] > 0
    assert horizon["setup_family_x_leader_filter_status"]["cells"][0]["promotes_edge"] is False
    assert summary["leader_filter_instrumentation"]["pass_fail_row_count"] == len(rows)
    assert summary["evidence_grade"]["promotion_status"] == "promotes_nothing"


def test_leader_filter_edge_summary_blocks_when_forward_coverage_is_low() -> None:
    from mypeice.agents.investment.shadow_live.phase13_leader_filter_edge_summary import (
        build_leader_filter_edge_summary,
    )

    rows = []
    for idx in range(10):
        alpha = 0.05 if idx < 5 else None
        rows.append(
            _row(
                "2026-05-01",
                f"P{idx}",
                80.0 - idx,
                alpha,
                leader_status="pass" if idx < 5 else "fail",
                leader_score=0.9 if idx < 5 else 0.1,
            )
        )

    summary = build_leader_filter_edge_summary(
        rows,
        horizons=(21,),
        min_effective_n=2.0,
        newey_west_lag_by_horizon={21: 0},
    )

    horizon = summary["horizons"]["21"]

    assert horizon["coverage"]["coverage_ratio"] == 0.5
    assert horizon["verdict"] == "NOT_EVALUATED_FORWARD_COVERAGE"
    assert summary["primary_verdict"] == "NOT_EVALUATED_FORWARD_COVERAGE"


def test_cli_writes_leader_filter_edge_summary_artifacts(tmp_path: Path) -> None:
    dataset_path = tmp_path / "candidate_selection_dataset.csv"
    output_dir = tmp_path / "leader_summary"
    rows = []
    for day_idx in range(3):
        day = f"2026-05-{day_idx + 1:02d}"
        for idx in range(6):
            rows.append(_row(day, f"P{day_idx}{idx}", 60.0 + idx, 0.06, leader_status="pass", leader_score=0.9))
            rows.append(_row(day, f"F{day_idx}{idx}", 100.0 + idx, -0.02, leader_status="fail", leader_score=0.1))

    with dataset_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_phase13_leader_filter_edge_summary.py"),
            "--candidate-dataset",
            str(dataset_path),
            "--output-dir",
            str(output_dir),
            "--top-n",
            "3",
            "--newey-west-lag-5d",
            "0",
            "--newey-west-lag-10d",
            "0",
            "--newey-west-lag-21d",
            "0",
        ],
        check=True,
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )

    stdout = json.loads(result.stdout)
    payload = json.loads((output_dir / "leader_filter_edge_summary.json").read_text(encoding="utf-8"))
    markdown = (output_dir / "leader_filter_edge_summary.md").read_text(encoding="utf-8")

    assert stdout["primary_verdict"] == "INSUFFICIENT_POWER"
    assert payload["warning"] == "observation-only research artifact; promotes no execution rule"
    assert "Phase13 Leader Filter Edge Summary" in markdown
    assert "Leader Filter Instrumentation" in markdown
    assert "Setup Family x Leader Filter" in markdown
