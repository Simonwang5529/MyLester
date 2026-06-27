from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "phase12e_original_selector_reproduction.py"
_SPEC = importlib.util.spec_from_file_location("phase12e_original_selector_reproduction", _SCRIPT)
repro = importlib.util.module_from_spec(_SPEC)
sys.modules["phase12e_original_selector_reproduction"] = repro
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(repro)


def _row(
    day: str,
    ticker: str,
    score: float,
    final_rank: int,
    *,
    state: str = "ACTIONABLE_SMALL_TRADE",
    risk_bucket: str = "normal",
    market_cap_bucket: str = "large_cap",
    add_allowed: bool = False,
) -> dict:
    return {
        "date": day,
        "ticker": ticker,
        "short_horizon_state": state,
        "short_horizon_score": score,
        "short_horizon_components": {"momentum": score / 2},
        "final_rank": final_rank,
        "forward_1d": 0.01,
        "forward_3d": 0.03,
        "mae": -0.01,
        "mfe": 0.04,
        "volatility_bucket": "medium",
        "market_cap_bucket": market_cap_bucket,
        "sector": "Small Cap" if market_cap_bucket == "small_cap" else "Software",
        "risk_bucket": risk_bucket,
        "protocol_name": "risky_bucket_followthrough_protocol",
        "initial_tranche_multiplier": 1.0,
        "add_allowed": add_allowed,
        "same_day_add_allowed": False,
        "initial_position_pct": 0.15,
        "liquidity_score": 71.0,
    }


def test_recompute_selector_uses_actionable_rows_every_three_trading_days() -> None:
    rows = [
        _row("2026-01-02", "AAA", 90.0, 2),
        _row("2026-01-02", "BBB", 90.0, 1),
        _row("2026-01-02", "CCC", 80.0, 3, risk_bucket="small_cap", market_cap_bucket="small_cap"),
        _row("2026-01-02", "DDD", 95.0, 4, state="WATCH"),
        _row("2026-01-05", "EEE", 99.0, 1),
        _row("2026-01-06", "FFF", 99.0, 1),
        _row("2026-01-07", "GGG", 99.0, 1),
    ]

    artifacts = repro.recompute_phase12e_selector_artifacts(rows)

    assert [artifact["as_of"] for artifact in artifacts] == ["2026-01-02", "2026-01-07"]
    first = artifacts[0]["rows"]
    assert [row["ticker"] for row in first] == ["BBB", "AAA", "CCC"]
    assert [row["rank"] for row in first] == [1, 2, 3]
    assert first[0]["short_horizon_score"] == 90.0
    assert first[0]["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert first[0]["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert "forward_3d" not in first[0]
    assert "mae" not in first[0]


def test_original_selector_input_builder_preserves_old_momentum_fallback() -> None:
    source = {
        "active_factor_values": {
            "momentum": 91.0,
            "liquidity": 66.0,
            "volatility_score": 63.0,
        },
        "market_regime": "Neutral",
        "world_model_context": {"recent_events": []},
    }
    candidate = {
        "ticker": "AAA",
        "rs_score": 72.0,
        "flow_score": 81.0,
        "final_score": 77.0,
    }

    payload = repro.build_phase12e_original_selector_input(source=source, candidate=candidate)

    assert payload["selection_features"]["momentum_3d_score"] == 91.0
    assert payload["selection_features"]["rs_score"] == 72.0
    assert payload["selection_features"]["flow_score"] == 81.0
    assert payload["selection_features"]["liquidity_score"] == 66.0

    fallback = repro.build_phase12e_original_selector_input(
        source={"active_factor_values": {}},
        candidate=candidate,
    )
    assert fallback["selection_features"]["momentum_3d_score"] == 72.0

    defaulted = repro.build_phase12e_original_selector_input(
        source={"active_factor_values": {}},
        candidate={"ticker": "AAA", "flow_score": 81.0},
    )
    assert defaulted["selection_features"]["momentum_3d_score"] == 50.0


def test_recompute_selector_can_match_phase12e_label_coverage_gate() -> None:
    rows = [
        _row("2026-01-02", "LABELED", 80.0, 2),
        _row("2026-01-02", "MISSING", 99.0, 1),
        _row("2026-01-02", "THIRD", 70.0, 3),
    ]
    rows[1]["forward_3d"] = None

    artifacts = repro.recompute_phase12e_selector_artifacts(
        rows,
        require_phase12e_label_coverage=True,
    )

    assert [row["ticker"] for row in artifacts[0]["rows"]] == ["LABELED", "THIRD"]


def test_old_rotation_parity_evolution_ranks_with_adjusted_selector_score() -> None:
    rows = [
        {**_row("2026-01-02", "OLD", 89.0, 2), "old_evolution_rotation_alignment": 55.0},
        {**_row("2026-01-02", "HOT", 89.3, 1), "old_evolution_rotation_alignment": 100.0},
        {**_row("2026-01-02", "MID", 80.0, 3), "old_evolution_rotation_alignment": 100.0},
    ]

    artifacts = repro.recompute_phase12e_selector_artifacts(
        rows,
        evolution_mode="old_rotation_parity_v1",
    )

    first = artifacts[0]["rows"]
    assert [row["ticker"] for row in first[:2]] == ["OLD", "HOT"]
    assert first[0]["short_horizon_score"] == 89.0
    assert first[0]["selector_score"] == 89.0
    assert first[1]["short_horizon_score"] == 89.3
    assert first[1]["selector_score"] == 88.9
    assert first[1]["selector_evolution_mode"] == "old_rotation_parity_v1"


def test_old_saturation_cap_evolution_limits_crowded_top3() -> None:
    rows = [
        {
            **_row("2026-01-02", "SAT1", 95.0, 1),
            "old_evolution_rotation_alignment": 100.0,
            "old_evolution_momentum_score": 100.0,
            "old_evolution_rs_score": 100.0,
        },
        {
            **_row("2026-01-02", "SAT2", 94.0, 2),
            "old_evolution_rotation_alignment": 100.0,
            "old_evolution_momentum_score": 100.0,
            "old_evolution_rs_score": 100.0,
        },
        {
            **_row("2026-01-02", "DIVERSE", 80.0, 3),
            "old_evolution_rotation_alignment": 55.0,
            "old_evolution_momentum_score": 80.0,
            "old_evolution_rs_score": 95.0,
        },
    ]

    artifacts = repro.recompute_phase12e_selector_artifacts(
        rows,
        evolution_mode="old_saturation_cap_v2",
    )

    first = artifacts[0]["rows"]
    assert [row["ticker"] for row in first] == ["SAT1", "DIVERSE"]
    assert first[0]["selector_evolution_mode"] == "old_saturation_cap_v2"
    assert first[0]["selector_filter_tags"] == ["saturated_momentum_rotation"]
    assert first[1]["selector_filter_tags"] == []


def test_reproduction_audit_reports_row_level_field_mismatches(tmp_path: Path) -> None:
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    (old_dir / "daily_selector_2026-01-02.json").write_text(
        json.dumps(
            {
                "selector_model": "top3_15pct",
                "as_of": "2026-01-02",
                "rows": [
                    {
                        "ticker": "BBB",
                        "rank": 1,
                        "short_horizon_score": 90.0,
                        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                        "risk_bucket": "normal",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                    },
                    {
                        "ticker": "AAA",
                        "rank": 2,
                        "short_horizon_score": 91.0,
                        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                        "risk_bucket": "normal",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                    },
                    {
                        "ticker": "CCC",
                        "rank": 3,
                        "short_horizon_score": 80.0,
                        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                        "risk_bucket": "normal",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    rows = [
        _row("2026-01-02", "AAA", 90.0, 2),
        _row("2026-01-02", "BBB", 90.0, 1),
        _row("2026-01-02", "CCC", 80.0, 3, risk_bucket="small_cap", market_cap_bucket="small_cap"),
    ]

    report = repro.build_phase12e_original_selector_reproduction_audit(
        rows,
        old_artifact_dir=old_dir,
        output_dir=tmp_path / "out",
    )

    assert report["verdict"] == "FAIL_SELECTOR_REPRODUCTION_MISMATCH"
    assert report["summary"]["matched_days"] == 1
    assert report["summary"]["exact_top3_match_days"] == 1
    assert report["summary"]["exact_row_match_days"] == 0
    assert report["blocking_reasons"] == ["row_field_mismatch"]
    diffs = report["row_level_diffs"]
    assert any(row["ticker"] == "AAA" and row["field"] == "short_horizon_score" for row in diffs)
    assert any(row["ticker"] == "CCC" and row["field"] == "risk_bucket" for row in diffs)
    assert (tmp_path / "out" / "phase12e_original_selector_reproduction_report.json").exists()
    assert (tmp_path / "out" / "phase12e_original_selector_reproduction_row_diff.csv").exists()
