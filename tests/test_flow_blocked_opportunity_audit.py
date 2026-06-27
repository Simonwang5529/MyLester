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
    "flow_blocked_opportunity_audit",
    _SCRIPTS / "flow_blocked_opportunity_audit.py",
)
assert _SPEC and _SPEC.loader
blocked_audit = importlib.util.module_from_spec(_SPEC)
sys.modules["flow_blocked_opportunity_audit"] = blocked_audit
_SPEC.loader.exec_module(blocked_audit)


def _row(
    ticker: str,
    status: str,
    *,
    raw_flow: float,
    final_score: float,
    ret1: float,
    ret3: float,
    ret5: float,
    qqq1: float = 0.0,
    qqq3: float = 0.0,
    qqq5: float = 0.0,
) -> dict[str, Any]:
    row = {
        "ticker": ticker,
        "timestamp": "2026-06-01T10:00:00-04:00",
        "status": status,
        "raw_flow_score": raw_flow,
        "flow_component_score": raw_flow,
        "flow_score": final_score,
        "risk_state": "HIGH" if status == "EXTENDED_RISK" else "LOW",
        "risk_gate_decision": "WAIT" if status == "EXTENDED_RISK" else "ENTER",
        "risk_reasons": "extended_vs_vwap" if status == "EXTENDED_RISK" else "no_major_chase_or_distribution_flag",
        "vwap_distance": 0.04 if status == "EXTENDED_RISK" else 0.02,
        "rvol": 2.0,
    }
    for horizon, ret, qqq in ((1, ret1, qqq1), (3, ret3, qqq3), (5, ret5, qqq5)):
        row[f"future_{horizon}d_return"] = ret
        row[f"future_{horizon}d_alpha_vs_qqq"] = round(ret - qqq, 6)
        row[f"future_{horizon}d_alpha_vs_spy"] = round(ret - qqq, 6)
    return row


def test_blocked_opportunity_audit_measures_setup_and_momentum_watch_events() -> None:
    rows = [
        _row("A", "SETUP", raw_flow=68, final_score=72, ret1=0.02, ret3=0.04, ret5=0.05),
        _row("B", "EXTENDED_RISK", raw_flow=82, final_score=80, ret1=0.03, ret3=-0.02, ret5=-0.04),
        _row("C", "NO_TRADE", raw_flow=50, final_score=45, ret1=-0.01, ret3=-0.02, ret5=-0.03),
    ]

    report, event_rows = blocked_audit.build_blocked_opportunity_report(rows)

    assert report["events"]["SETUP"]["event_count"] == 1
    assert report["events"]["SETUP"]["future_5d_return"]["mean"] == 0.05
    assert report["events"]["SETUP"]["future_5d_return"]["profitable_if_entered_rate"] == 1.0
    assert report["events"]["MOMENTUM_WATCH"]["event_count"] == 1
    assert report["events"]["MOMENTUM_WATCH"]["future_1d_alpha_vs_qqq"]["mean"] == 0.03
    assert report["events"]["MOMENTUM_WATCH"]["future_5d_return"]["profitable_if_entered_rate"] == 0.0
    assert report["answer"]["flow_detects_pre_gate_opportunities"] is True
    assert len(event_rows) == 2
