from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "bridge_equivalence_audit",
    _SCRIPTS / "bridge_equivalence_audit.py",
)
assert _SPEC and _SPEC.loader
bridge = importlib.util.module_from_spec(_SPEC)
sys.modules["bridge_equivalence_audit"] = bridge
_SPEC.loader.exec_module(bridge)


def _execution_payload(*, protocol: str = "risky_bucket_followthrough_protocol", risk_bucket: str = "normal") -> dict:
    return {
        "execution_status": "ready_now",
        "as_of": "2026-06-10",
        "actionable_today": True,
        "entry_status": "buy_now",
        "entry_blocked": False,
        "entry_zone": {"type": "scale_in_zone", "lower": 99, "upper": 100},
        "planned_amount": 1000,
        "allocation_planned_amount": 1000,
        "first_tranche_pct": 0.2,
        "first_tranche_amount": 200,
        "risk_bucket": risk_bucket,
        "protocol_name": protocol,
        "same_day_plan": {"today_action": "buy_now"},
    }


def _replay_row(ticker: str, rank: int, *, state: str = "ACTIONABLE_SMALL_TRADE", risk_bucket: str = "normal") -> dict:
    return {
        "date": "2026-06-10",
        "ticker": ticker,
        "rank": rank,
        "short_horizon_state": state,
        "short_horizon_score": 90 - rank,
        "protocol_name": "risky_bucket_followthrough_protocol",
        "risk_bucket": risk_bucket,
    }


def _production_row(ticker: str, rank: int, *, state: str = "ACTIONABLE_SMALL_TRADE", risk_bucket: str = "normal", protocol: str = "risky_bucket_followthrough_protocol") -> dict:
    return {
        "ticker": ticker,
        "rank": rank,
        "unified_score_payload": {
            "short_horizon_state": state,
            "short_horizon_score": 90 - rank,
        },
        "execution_qualification_payload": _execution_payload(
            protocol=protocol,
            risk_bucket=risk_bucket,
        ),
    }


def test_bridge_equivalence_passes_when_replay_and_production_match(tmp_path: Path) -> None:
    replay_rows = [
        _replay_row("AAA", 1),
        _replay_row("BBB", 2, risk_bucket="small_cap"),
        _replay_row("CCC", 3),
        _replay_row("DDD", 4, state="WATCH"),
    ]
    production_rows = [
        _production_row("AAA", 1),
        _production_row("BBB", 2, risk_bucket="small_cap"),
        _production_row("CCC", 3),
        _production_row("DDD", 4, state="WATCH"),
    ]

    report = bridge.write_bridge_equivalence_outputs(
        replay_rows,
        production_rows,
        out_dir=tmp_path,
        as_of="2026-06-10",
    )

    assert report["final_verdict"] == "BRIDGE_EQUIVALENCE_PASS"
    assert report["actionable_overlap"]["jaccard"] == 1.0
    assert report["top3_overlap"]["jaccard"] == 1.0
    assert report["protocol_assignment"]["mismatch_count"] == 0
    assert report["execution_payload_completeness"]["missing_count"] == 0
    for name in [
        "bridge_equivalence_report.json",
        "bridge_equivalence_summary.md",
        "bridge_diff_candidates.csv",
    ]:
        assert (tmp_path / name).exists()
    written = json.loads((tmp_path / "bridge_equivalence_report.json").read_text())
    assert written["final_verdict"] == report["final_verdict"]
    with (tmp_path / "bridge_diff_candidates.csv").open() as fh:
        diff_rows = list(csv.DictReader(fh))
    assert [row["ticker"] for row in diff_rows] == ["AAA", "BBB", "CCC", "DDD"]


def test_bridge_equivalence_fails_on_protocol_mismatch_and_missing_execution_payload() -> None:
    replay_rows = [
        _replay_row("AAA", 1),
        _replay_row("BBB", 2),
        _replay_row("CCC", 3),
    ]
    production_rows = [
        _production_row("AAA", 1),
        _production_row("BBB", 2, protocol="other_protocol"),
        {
            "ticker": "CCC",
            "as_of": "2026-06-10",
            "rank": 3,
            "unified_score_payload": {"short_horizon_state": "ACTIONABLE_SMALL_TRADE"},
            "execution_qualification_payload": {"execution_status": "ready_now"},
        },
    ]

    report = bridge.build_bridge_equivalence_report(
        replay_rows,
        production_rows,
        as_of="2026-06-10",
    )

    assert report["final_verdict"] == "BRIDGE_EQUIVALENCE_FAIL"
    assert report["protocol_assignment"]["mismatch_count"] == 2
    assert report["execution_payload_completeness"]["missing_count"] == 1
    assert report["gates"]["protocol_assignment_mismatch_pass"] is False
    assert report["gates"]["missing_execution_payload_pass"] is False
