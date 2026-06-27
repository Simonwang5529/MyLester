from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "audit_top15_execution_eligibility.py"
_SPEC = importlib.util.spec_from_file_location("audit_top15_execution_eligibility", _SCRIPT)
audit = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_top15_execution_eligibility"] = audit
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(audit)


def test_execution_eligibility_audit_classifies_blocked_active_candidates(tmp_path: Path) -> None:
    selector_dir = tmp_path / "selector"
    selector_dir.mkdir()
    out_dir = tmp_path / "out"
    (selector_dir / "daily_selector_2026-06-10.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-10",
                "rows": [
                    {
                        "ticker": "AAA",
                        "daily_selected": True,
                        "initial_probe_eligible": True,
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                        "rank": 1,
                        "liquidity_score": 90,
                        "entry_price": 10,
                        "stop_price": 9,
                    },
                    {
                        "ticker": "BBB",
                        "daily_selected": True,
                        "initial_probe_eligible": False,
                        "signal_state": "WATCH",
                        "short_horizon_state": "WATCH",
                        "rank": 2,
                        "liquidity_score": 95,
                        "entry_price": 20,
                        "stop_price": 18,
                    },
                    {
                        "ticker": "CCC",
                        "daily_selected": True,
                        "initial_probe_eligible": False,
                        "signal_state": "WATCH",
                        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                        "rank": 3,
                        "liquidity_score": 20,
                        "entry_price": 30,
                        "stop_price": 28,
                    },
                    {
                        "ticker": "DDD",
                        "daily_selected": True,
                        "initial_probe_eligible": False,
                        "signal_state": "WATCH",
                        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                        "rank": 4,
                        "liquidity_score": 80,
                        "entry_price": None,
                        "stop_price": 38,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    replay_rows = [
        {"date": "2026-06-10", "ticker": "BBB", "forward_3d": 0.05, "mae": -0.01},
        {"date": "2026-06-10", "ticker": "CCC", "forward_3d": -0.03, "mae": -0.06},
        {"date": "2026-06-10", "ticker": "DDD", "forward_3d": 0.02, "mae": -0.02},
    ]

    report = audit.write_audit(
        selector_dir=selector_dir,
        out_dir=out_dir,
        replay_rows=replay_rows,
        start_date="2026-06-10",
        end_date="2026-06-10",
    )

    assert report["summary"]["active_candidate_rows"] == 4
    assert report["summary"]["execution_eligible_rows"] == 1
    assert report["summary"]["blocked_active_rows"] == 3
    assert report["summary"]["blocked_forward_label_rows"] == 3
    assert report["blocker_counts"] == {
        "liquidity_below_min": 1,
        "missing_entry_or_stop": 1,
        "non_actionable_short_horizon_state": 1,
    }
    assert report["blocker_stats"]["non_actionable_short_horizon_state"]["hit_rate"] == 1.0
    assert (out_dir / "top15_execution_eligibility_audit.md").exists()


def test_execution_eligibility_audit_marks_rank_buckets(tmp_path: Path) -> None:
    selector_dir = tmp_path / "selector"
    selector_dir.mkdir()
    (selector_dir / "daily_selector_2026-06-10.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-10",
                "rows": [
                    {
                        "ticker": "AAA",
                        "daily_selected": True,
                        "initial_probe_eligible": False,
                        "signal_state": "WATCH",
                        "short_horizon_state": "WATCH",
                        "rank": 17,
                        "liquidity_score": 100,
                        "entry_price": 10,
                        "stop_price": 9,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    report = audit.write_audit(selector_dir=selector_dir, out_dir=tmp_path / "out", replay_rows=[])

    assert report["blocked_rows"][0]["rank_bucket"] == "rank_16_30"
