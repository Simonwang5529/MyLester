from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location("phase13_walkforward_attribution", _SCRIPTS / "phase13_walkforward_attribution.py")
assert _SPEC and _SPEC.loader
walkforward = importlib.util.module_from_spec(_SPEC)
sys.modules["phase13_walkforward_attribution"] = walkforward
_SPEC.loader.exec_module(walkforward)


def test_promotion_summary_requires_consistent_windows() -> None:
    windows = [
        {
            "status": "ok",
            "summary": {
                "overlay_beats_score": True,
                "overlay_beats_raw": True,
                "overlay_minus_score_return": 0.02,
                "overlay_minus_raw_return": 0.01,
            },
        },
        {
            "status": "ok",
            "summary": {
                "overlay_beats_score": False,
                "overlay_beats_raw": True,
                "overlay_minus_score_return": -0.01,
                "overlay_minus_raw_return": 0.03,
            },
        },
    ]

    summary = walkforward._promotion_summary(windows)

    assert summary["completed_windows"] == 2
    assert summary["overlay_beats_score_windows"] == 1
    assert summary["overlay_beats_raw_windows"] == 2
    assert summary["avg_overlay_minus_score_return"] == 0.005
    assert summary["recommendation"] == "do_not_promote_needs_more_evidence"


def test_window_summary_compares_overlay_against_score_and_raw() -> None:
    attribution = {
        "variants": {
            "score": {
                "portfolio_total_return": 0.10,
                "portfolio_final_equity": 11000.0,
                "entries": [
                    {"timestamp": "t1", "ticker": "AAA", "quantity": 1, "realized_pnl": -5.0},
                ],
            },
            "raw_baseline": {
                "portfolio_total_return": 0.12,
                "portfolio_final_equity": 11200.0,
                "entries": [
                    {"timestamp": "t1", "ticker": "AAA", "quantity": 1, "realized_pnl": -5.0},
                ],
            },
            "score_momentum_52w": {
                "portfolio_total_return": 0.14,
                "portfolio_final_equity": 11400.0,
                "entries": [
                    {"timestamp": "t2", "ticker": "BBB", "quantity": 1, "realized_pnl": 10.0},
                ],
            },
        },
        "comparisons": [
            {
                "label": "score_momentum_52w",
                "net_realized_delta_from_entry_diff": 15.0,
                "added_entry_count": 1,
                "removed_entry_count": 1,
                "trace_top3_change": {"changed_top3_count": 3},
            }
        ],
    }

    summary = walkforward._window_summary(attribution)

    assert summary["overlay_minus_score_return"] == 0.04
    assert summary["overlay_minus_raw_return"] == 0.02
    assert summary["overlay_vs_score_entry_diff_realized"] == 15.0
    assert summary["overlay_vs_raw_entry_diff_realized"] == 15.0
    assert summary["overlay_beats_score"] is True
    assert summary["overlay_beats_raw"] is True
