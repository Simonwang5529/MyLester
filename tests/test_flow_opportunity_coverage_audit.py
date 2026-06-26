from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "flow_opportunity_coverage_audit",
    _SCRIPTS / "flow_opportunity_coverage_audit.py",
)
assert _SPEC and _SPEC.loader
coverage_audit = importlib.util.module_from_spec(_SPEC)
sys.modules["flow_opportunity_coverage_audit"] = coverage_audit
_SPEC.loader.exec_module(coverage_audit)


def _row(
    day: str,
    ticker: str,
    status: str,
    *,
    raw_flow: float,
    final_score: float,
    rs_score: float,
    sector_score: float,
    ret1: float,
    qqq1: float,
    ret3: float,
    qqq3: float,
    ret5: float,
    qqq5: float,
    risk_state: str = "LOW",
    risk_reasons: str = "no_major_chase_or_distribution_flag",
    sector_etf: str = "XLK",
    vwap_distance: float = 0.01,
    rvol: float = 1.5,
    volume_acceleration: float = 0.02,
) -> dict[str, Any]:
    row = {
        "as_of": day,
        "timestamp": f"{day}T14:00:00+00:00",
        "ticker": ticker,
        "status": status,
        "flow_score": final_score,
        "raw_flow_score": raw_flow,
        "raw_structure_score": 72.0,
        "raw_relative_strength_score": rs_score,
        "raw_sector_score": sector_score,
        "risk_state": risk_state,
        "risk_gate_decision": "WAIT" if status == "EXTENDED_RISK" else "ENTER",
        "risk_reasons": risk_reasons,
        "vwap_distance": vwap_distance,
        "rvol": rvol,
        "volume_acceleration_slope_5m": volume_acceleration,
        "sector_etf": sector_etf,
    }
    for horizon, ret, qqq in ((1, ret1, qqq1), (3, ret3, qqq3), (5, ret5, qqq5)):
        row[f"future_{horizon}d_return"] = ret
        row[f"future_{horizon}d_alpha_vs_qqq"] = round(ret - qqq, 6)
        row[f"future_{horizon}d_alpha_vs_spy"] = round(ret - qqq, 6)
    return row


def test_opportunity_coverage_audit_measures_recall_and_missed_taxonomy() -> None:
    rows = [
        _row(
            "2026-06-02",
            "NVDA",
            "WATCH",
            raw_flow=65,
            final_score=62,
            rs_score=70,
            sector_score=74,
            ret1=0.03,
            qqq1=0.00,
            ret3=0.06,
            qqq3=0.01,
            ret5=0.07,
            qqq5=0.01,
        ),
        _row(
            "2026-06-02",
            "AVGO",
            "NO_TRADE",
            raw_flow=52,
            final_score=50,
            rs_score=58,
            sector_score=72,
            ret1=0.025,
            qqq1=0.00,
            ret3=0.045,
            qqq3=0.00,
            ret5=0.03,
            qqq5=0.00,
        ),
        _row(
            "2026-06-02",
            "MRVL",
            "EXTENDED_RISK",
            raw_flow=78,
            final_score=79,
            rs_score=92,
            sector_score=75,
            ret1=0.01,
            qqq1=0.00,
            ret3=0.055,
            qqq3=0.00,
            ret5=0.08,
            qqq5=0.01,
            risk_state="HIGH",
            risk_reasons="extended_vs_vwap",
            vwap_distance=0.04,
            rvol=3.4,
        ),
        _row(
            "2026-06-03",
            "AMD",
            "ENTRY_ALLOWED",
            raw_flow=72,
            final_score=81,
            rs_score=88,
            sector_score=76,
            ret1=0.015,
            qqq1=0.00,
            ret3=0.045,
            qqq3=-0.005,
            ret5=0.03,
            qqq5=0.00,
        ),
        _row(
            "2026-06-03",
            "TSLA",
            "NO_TRADE",
            raw_flow=67,
            final_score=57,
            rs_score=40,
            sector_score=71,
            ret1=0.022,
            qqq1=0.00,
            ret3=0.02,
            qqq3=0.00,
            ret5=0.01,
            qqq5=0.00,
        ),
    ]

    report, missed_rows = coverage_audit.build_opportunity_coverage_report(rows)

    assert report["verdict"] == "FIE_RECALL_FAIL_DETECTION_LAYER_BROKEN"
    assert report["validation_scope"]["hard_gate_horizons"] == ["1D", "3D"]
    assert report["validation_scope"]["diagnostic_horizons"] == ["5D"]

    one_day = report["recall_by_horizon"]["1D"]
    three_day = report["recall_by_horizon"]["3D"]
    five_day = report["recall_by_horizon"]["5D"]

    assert one_day["realized_opportunity_count"] == 3
    assert one_day["detected_count"] == 1
    assert one_day["missed_count"] == 2
    assert one_day["recall_rate"] == 0.333333
    assert one_day["raw_flow_score_gte_60_detected_count"] == 2

    assert three_day["realized_opportunity_count"] == 4
    assert three_day["detected_count"] == 3
    assert three_day["missed_count"] == 1
    assert three_day["recall_rate"] == 0.75

    assert five_day["realized_opportunity_count"] == 2
    assert five_day["detected_count"] == 2
    assert five_day["missed_count"] == 0

    assert report["primary_recall"]["realized_opportunity_count"] == 7
    assert report["primary_recall"]["detected_count"] == 4
    assert report["primary_recall"]["recall_rate"] == 0.571429

    by_ticker = report["recall_by_ticker"]
    assert by_ticker["NVDA"]["primary_detected_count"] == 2
    assert by_ticker["MRVL"]["primary_detected_count"] == 1
    assert by_ticker["TSLA"]["primary_missed_count"] == 1

    assert report["mrvl_concentration"]["is_mrvl_dominant"] is False
    assert "MRVL" in report["mrvl_concentration"]["top_realized_tickers_by_3D_alpha"]
    assert "NVDA" in report["mrvl_concentration"]["top_realized_tickers_by_1D_alpha"]

    assert len(missed_rows) == 3
    assert {(row["ticker"], row["horizon"]) for row in missed_rows} == {
        ("AVGO", "1D"),
        ("AVGO", "3D"),
        ("TSLA", "1D"),
    }
    reason_lookup = {(row["ticker"], row["horizon"]): row["miss_reason"] for row in missed_rows}
    assert reason_lookup[("AVGO", "1D")] == "low_raw_flow"
    assert reason_lookup[("TSLA", "1D")] == "low_RS_score"


def test_markdown_surfaces_verdict_and_primary_recall() -> None:
    report = {
        "verdict": "FIE_RECALL_FAIL_DETECTION_LAYER_BROKEN",
        "validation_scope": {
            "objective": "FIE is a 1-3 trading day short-term opportunity radar.",
            "hard_gate_horizons": ["1D", "3D"],
            "diagnostic_horizons": ["5D"],
            "not_evaluated_as": [
                "10D hard gate",
                "20D hard gate",
                "long-horizon alpha factor",
                "cross-sectional 20D ranking factor",
            ],
        },
        "primary_recall": {
            "realized_opportunity_count": 7,
            "detected_count": 4,
            "missed_count": 3,
            "recall_rate": 0.571429,
        },
        "recall_by_horizon": {
            "1D": {"realized_opportunity_count": 3, "detected_count": 1, "missed_count": 2, "recall_rate": 0.333333},
            "3D": {"realized_opportunity_count": 4, "detected_count": 3, "missed_count": 1, "recall_rate": 0.75},
            "5D": {"realized_opportunity_count": 2, "detected_count": 2, "missed_count": 0, "recall_rate": 1.0},
        },
        "mrvl_concentration": {
            "is_mrvl_dominant": False,
            "top_realized_tickers_by_1D_alpha": ["NVDA", "AVGO", "TSLA"],
            "top_realized_tickers_by_3D_alpha": ["MRVL", "NVDA", "AMD"],
            "top_realized_tickers_by_5D_alpha": ["MRVL", "NVDA"],
            "top_detected_tickers": ["NVDA", "AMD", "MRVL"],
        },
        "decision_rule_assessment": {
            "case": "Case D: FIE missed actual winners",
            "next_action": "do not tune entry threshold; fix detection layer first",
        },
        "missed_opportunity_taxonomy": {"low_raw_flow": 2, "low_RS_score": 1},
    }

    text = coverage_audit.build_markdown(report)

    assert "FIE_RECALL_FAIL_DETECTION_LAYER_BROKEN" in text
    assert "1-3 trading day short-term opportunity radar" in text
    assert "do not tune entry threshold; fix detection layer first" in text
