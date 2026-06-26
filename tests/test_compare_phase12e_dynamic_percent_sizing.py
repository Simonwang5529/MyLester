from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "compare_phase12e_dynamic_percent_sizing.py"
_SPEC = importlib.util.spec_from_file_location("compare_phase12e_dynamic_percent_sizing", _SCRIPT)
compare = importlib.util.module_from_spec(_SPEC)
sys.modules["compare_phase12e_dynamic_percent_sizing"] = compare
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(compare)


def test_dynamic_selected_rows_filters_watch_supply_by_default(tmp_path: Path) -> None:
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
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "initial_probe_eligible": True,
                        "rank": 1,
                        "short_horizon_score": 80.0,
                    },
                    {
                        "ticker": "BBB",
                        "daily_selected": True,
                        "signal_state": "WATCH",
                        "initial_probe_eligible": False,
                        "rank": 2,
                        "short_horizon_score": 79.0,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    rows = [
        {"date": "2026-06-10", "ticker": "AAA", "forward_3d": 0.05, "mae": -0.01},
        {"date": "2026-06-10", "ticker": "BBB", "forward_3d": 0.10, "mae": -0.01},
    ]

    selected, mapping = compare.dynamic_selected_rows_from_replay(
        rows,
        selector_dir=selector_dir,
        start_date="2026-06-10",
        end_date="2026-06-10",
    )

    assert [row["ticker"] for row in selected] == ["AAA"]
    assert mapping["selected_rows"] == 2
    assert mapping["execution_eligible_rows"] == 1
    assert mapping["filtered_watch_rows"] == 1


def test_dynamic_selected_rows_can_include_watch_supply_for_stress_tests(tmp_path: Path) -> None:
    selector_dir = tmp_path / "selector"
    selector_dir.mkdir()
    (selector_dir / "daily_selector_2026-06-10.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-10",
                "rows": [
                    {"ticker": "AAA", "daily_selected": True, "signal_state": "WATCH", "rank": 1, "short_horizon_score": 80.0}
                ],
            }
        ),
        encoding="utf-8",
    )
    rows = [{"date": "2026-06-10", "ticker": "AAA", "forward_3d": 0.05, "mae": -0.01}]

    selected, mapping = compare.dynamic_selected_rows_from_replay(
        rows,
        selector_dir=selector_dir,
        start_date="2026-06-10",
        end_date="2026-06-10",
        execution_eligible_only=False,
    )

    assert [row["ticker"] for row in selected] == ["AAA"]
    assert mapping["filtered_watch_rows"] == 0
