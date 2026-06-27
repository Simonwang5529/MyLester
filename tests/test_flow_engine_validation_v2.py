from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "flow_engine_validation_v2",
    _SCRIPTS / "flow_engine_validation_v2.py",
)
assert _SPEC and _SPEC.loader
flow_v2 = importlib.util.module_from_spec(_SPEC)
sys.modules["flow_engine_validation_v2"] = flow_v2
_SPEC.loader.exec_module(flow_v2)


def _row(
    day: str,
    ticker: str,
    flow_score: float,
    *,
    final_score: float,
    flow_gate: str = "validate_only",
    ret_1d: float = 0.0,
    ret_2d: float = 0.0,
    ret_3d: float = 0.0,
    ret_5d: float = 0.0,
    spy_1d: float = 0.0,
    spy_2d: float = 0.0,
    spy_3d: float = 0.0,
    spy_5d: float = 0.0,
    qqq_1d: float = 0.0,
    qqq_2d: float = 0.0,
    qqq_3d: float = 0.0,
    qqq_5d: float = 0.0,
    entry_state: str = "CONFIRMED",
    extension_score: float = 20.0,
    beta_to_qqq: float = 1.0,
) -> dict:
    row = {
        "date": day,
        "ticker": ticker,
        "flow_gate": flow_gate,
        "entry_state": entry_state,
        "grade": "A",
        "sector": "Software",
        "industry": "Cloud Software",
        "final_ranking_score": final_score,
        "capital_flow": {
            "score": flow_score,
            "components": {
                "relative_strength": flow_score,
                "relative_volume": flow_score,
                "accumulation_distribution": flow_score,
                "sector_rotation": flow_score,
            },
        },
        "extension_score": extension_score,
        "beta_to_qqq": beta_to_qqq,
    }
    for horizon, ret, spy, qqq in (
        (1, ret_1d, spy_1d, qqq_1d),
        (2, ret_2d, spy_2d, qqq_2d),
        (3, ret_3d, spy_3d, qqq_3d),
        (5, ret_5d, spy_5d, qqq_5d),
    ):
        row[f"future_{horizon}d_return_v2"] = ret
        row[f"spy_future_{horizon}d_return_v2"] = spy
        row[f"qqq_future_{horizon}d_return_v2"] = qqq
        row[f"future_{horizon}d_alpha_vs_spy"] = round(ret - spy, 6)
        row[f"future_{horizon}d_alpha_vs_qqq"] = round(ret - qqq, 6)
    return row


def test_entry_allowed_event_study_uses_t1_t2_t3_t5_vs_spy_and_qqq() -> None:
    rows = [
        _row(
            "2026-01-02",
            "A",
            85,
            final_score=50,
            flow_gate="probe_allowed",
            ret_1d=0.03,
            ret_2d=0.04,
            ret_3d=0.05,
            ret_5d=0.06,
            spy_1d=0.01,
            spy_2d=0.01,
            spy_3d=0.01,
            spy_5d=0.01,
            qqq_1d=0.02,
            qqq_2d=0.02,
            qqq_3d=0.02,
            qqq_5d=0.02,
        ),
        _row("2026-01-02", "B", 35, final_score=90, flow_gate="blocked", ret_3d=-0.02, ret_5d=-0.03),
    ]

    report = flow_v2.compute_entry_allowed_event_study(rows)

    assert report["event_count"] == 1
    assert report["t_plus_1_alpha_vs_spy"]["average_alpha"] == 0.02
    assert report["t_plus_2_alpha_vs_qqq"]["average_alpha"] == 0.02
    assert report["t_plus_3_alpha_vs_qqq"]["success_rate"] == 1.0
    assert report["t_plus_5_alpha_vs_spy"]["average_alpha"] == 0.05


def test_flow_bucket_analysis_reports_fixed_20_point_buckets() -> None:
    rows = [
        _row("2026-01-02", "A", 10, final_score=50, ret_1d=0.01, ret_3d=0.02, ret_5d=0.03),
        _row("2026-01-02", "B", 85, final_score=40, ret_1d=0.03, ret_3d=0.04, ret_5d=0.05),
    ]

    csv_rows, summary = flow_v2.compute_flow_buckets(rows)

    assert [row["flow_bucket"] for row in csv_rows] == ["0-20", "20-40", "40-60", "60-80", "80-100"]
    assert summary["0-20"]["future_5d_return"] == 0.03
    assert summary["80-100"]["future_3d_return"] == 0.04


def test_top5_portfolio_compares_flow_against_existing_alpha_ranking() -> None:
    rows = []
    for idx in range(6):
        rows.append(
            _row(
                "2026-01-02",
                f"F{idx}",
                100 - idx,
                final_score=10 + idx,
                ret_3d=0.03,
                spy_3d=0.01,
                qqq_3d=0.01,
            )
        )
        rows.append(
            _row(
                "2026-01-02",
                f"A{idx}",
                10 + idx,
                final_score=100 - idx,
                ret_3d=0.01,
                spy_3d=0.01,
                qqq_3d=0.01,
            )
        )

    _csv_rows, summary = flow_v2.compute_top5_portfolio(rows)

    assert summary["flow_top5"]["mean_alpha_vs_qqq"] == 0.02
    assert summary["current_alpha_engine_top5"]["mean_alpha_vs_qqq"] == 0.0
    assert summary["comparison"]["flow_minus_current_alpha_engine_alpha_vs_qqq"] == 0.02


def test_failure_audit_collects_flow_ge_80_negative_5d_alpha_and_taxonomy() -> None:
    rows = [
        _row(
            "2026-01-02",
            "A",
            90,
            final_score=80,
            flow_gate="validate_only",
            ret_5d=-0.04,
            qqq_5d=0.01,
            entry_state="INVALID",
            extension_score=80,
            beta_to_qqq=2.0,
        ),
        _row("2026-01-02", "B", 88, final_score=70, flow_gate="probe_allowed", ret_5d=0.04, qqq_5d=0.01),
        _row("2026-01-02", "C", 70, final_score=60, flow_gate="probe_allowed", ret_5d=-0.04, qqq_5d=0.01),
    ]

    failures, summary = flow_v2.compute_failure_audit(rows)

    assert summary["candidate_count"] == 2
    assert summary["failure_count"] == 1
    assert summary["opportunity_precision"] == 0.5
    assert failures[0]["ticker"] == "A"
    assert "overextended_price" in failures[0]["failure_reasons"]
    assert "not_actually_entry_allowed" in failures[0]["failure_reasons"]
