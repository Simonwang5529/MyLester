from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_setup_first_selection_edge_audit.py"
_SPEC = importlib.util.spec_from_file_location("build_setup_first_selection_edge_audit", _SCRIPT)
selection_audit = importlib.util.module_from_spec(_SPEC)
sys.modules["build_setup_first_selection_edge_audit"] = selection_audit
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(selection_audit)


def test_non_overlapping_days_respects_trading_horizon() -> None:
    calendar = [f"2026-01-{day:02d}" for day in range(2, 12)]
    days = calendar[:]

    assert selection_audit._non_overlapping_days(days, 3, calendar) == [
        "2026-01-02",
        "2026-01-05",
        "2026-01-08",
        "2026-01-11",
    ]


def test_hac_verdict_uses_lag_and_reports_powered_win() -> None:
    diffs = [0.01 + (0.001 if idx % 2 else 0.0) for idx in range(40)]

    verdict = selection_audit._hac_verdict(diffs, lag=4, min_n=30)

    assert verdict["verdict"] == "hac_powered_win"
    assert verdict["effective_n"] == 40
    assert verdict["lag"] == 4
    assert verdict["mean_diff"] > 0


def test_iid_verdict_underpowered_below_min_n() -> None:
    verdict = selection_audit._iid_verdict([0.1, 0.2], min_n=3)

    assert verdict["verdict"] == "underpowered"
    assert verdict["effective_n"] == 2
