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
    "flow_state_funnel_audit",
    _SCRIPTS / "flow_state_funnel_audit.py",
)
assert _SPEC and _SPEC.loader
state_funnel = importlib.util.module_from_spec(_SPEC)
sys.modules["flow_state_funnel_audit"] = state_funnel
_SPEC.loader.exec_module(state_funnel)


def _row(
    ticker: str,
    raw_flow: float,
    final_score: float,
    status: str,
    *,
    risk_state: str = "LOW",
    risk_gate_decision: str = "ENTER",
    structure_score: float = 70.0,
    rs_score: float = 70.0,
    sector_score: float = 70.0,
    catalyst_score: float = 50.0,
    risk_reasons: str = "",
    vwap_distance: float = 0.01,
    rvol: float = 1.5,
) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "timestamp": "2026-06-01T10:00:00-04:00",
        "raw_flow_score": raw_flow,
        "flow_component_score": raw_flow,
        "flow_score": final_score,
        "raw_structure_score": structure_score,
        "structure_score": structure_score,
        "raw_relative_strength_score": rs_score,
        "rs_score": rs_score,
        "raw_sector_score": sector_score,
        "sector_strength": sector_score,
        "raw_catalyst_score": catalyst_score,
        "catalyst_score": catalyst_score,
        "risk_state": risk_state,
        "risk_gate_decision": risk_gate_decision,
        "status": status,
        "risk_reasons": risk_reasons,
        "vwap_distance": vwap_distance,
        "rvol": rvol,
    }


def test_state_funnel_counts_statuses_and_high_flow_rejections() -> None:
    rows = [
        _row("A", 85, 82, "ENTRY_ALLOWED"),
        _row("B", 88, 74, "SETUP", structure_score=45, risk_reasons="no_major_chase_or_distribution_flag"),
        _row("C", 91, 80, "EXTENDED_RISK", risk_state="HIGH", risk_gate_decision="WAIT", risk_reasons="extended_vs_vwap"),
        _row("D", 72, 52, "NO_TRADE", rs_score=35, sector_score=40),
        _row("E", 50, 56, "WATCH"),
    ]

    report, rejection_rows = state_funnel.build_flow_state_funnel_report(rows)

    assert report["counts"]["UNIVERSE"] == 5
    assert report["counts"]["WATCH"] == 1
    assert report["counts"]["SETUP"] == 1
    assert report["counts"]["ENTRY_ALLOWED"] == 1
    assert report["counts"]["EXTENDED_RISK"] == 1
    assert report["counts"]["NO_TRADE"] == 1
    assert report["high_flow_rejections"]["count"] == 3
    assert report["top_rejection_categories"]["risk_gate_blocked"] == 1
    assert report["top_rejection_categories"]["structure_score_below_entry_threshold"] == 1
    assert report["top_rejection_categories"]["weighted_score_below_watch_threshold"] == 1
    assert report["shadow_state_counts"]["MOMENTUM_WATCH"] == 2
    assert report["calibration_audit"]["near_entry_setup_count"] == 1
    assert report["calibration_audit"]["risk_blocked_high_score_count"] == 1
    assert len(rejection_rows) == 3
    assert rejection_rows[0]["ticker"] == "B"
    assert rejection_rows[0]["shadow_state"] == "MOMENTUM_WATCH"
    assert rejection_rows[0]["vwap_distance"] == 0.01
    assert rejection_rows[0]["rvol"] == 1.5


def test_state_funnel_accepts_legacy_columns_from_existing_replay_csv() -> None:
    rows = [
        {
            "ticker": "NVDA",
            "flow_component_score": "75",
            "flow_score": "51.6",
            "rs_score": "53",
            "sector_strength": "43.8",
            "status": "NO_TRADE",
            "risk_state": "LOW",
            "risk_reasons": "no_major_chase_or_distribution_flag",
            "vwap_distance": "0.0019",
            "rvol": "1.28",
        }
    ]

    report, rejection_rows = state_funnel.build_flow_state_funnel_report(rows)

    assert report["high_flow_rejections"]["count"] == 1
    assert rejection_rows[0]["rejection_category"] == "weighted_score_below_watch_threshold"
    assert rejection_rows[0]["raw_flow_score"] == 75.0
