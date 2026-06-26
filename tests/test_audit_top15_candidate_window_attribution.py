from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "audit_top15_candidate_window_attribution.py"
_SPEC = importlib.util.spec_from_file_location("audit_top15_candidate_window_attribution", _SCRIPT)
audit = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_top15_candidate_window_attribution"] = audit
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(audit)


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    import csv

    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_attribution_classifies_original_trade_loss_chain(tmp_path: Path) -> None:
    original = tmp_path / "original.csv"
    dynamic = tmp_path / "dynamic.csv"
    selector_dir = tmp_path / "selector"
    out_dir = tmp_path / "out"
    selector_dir.mkdir()
    _write_csv(
        original,
        [
            {"model": "top3_15pct", "entry_date": "2026-06-10", "ticker": "AAA", "net_return": 0.10, "pnl": 100.0},
            {"model": "top3_15pct", "entry_date": "2026-06-10", "ticker": "BBB", "net_return": 0.08, "pnl": 80.0},
            {"model": "top3_15pct", "entry_date": "2026-06-10", "ticker": "CCC", "net_return": -0.05, "pnl": -50.0},
        ],
    )
    _write_csv(
        dynamic,
        [
            {"model": "top3_15pct", "entry_date": "2026-06-10", "ticker": "AAA", "net_return": 0.10, "pnl": 100.0},
            {"model": "top3_15pct", "entry_date": "2026-06-10", "ticker": "DDD", "net_return": 0.03, "pnl": 30.0},
        ],
    )
    (selector_dir / "daily_selector_2026-06-10.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-10",
                "rows": [
                    {"ticker": "AAA", "daily_selected": True, "signal_state": "ACTIONABLE_SMALL_TRADE", "rank": 1},
                    {"ticker": "BBB", "daily_selected": True, "signal_state": "WATCH", "rank": 2},
                    {"ticker": "CCC", "daily_selected": False, "signal_state": "WATCH", "rank": 3},
                    {"ticker": "DDD", "daily_selected": True, "signal_state": "ACTIONABLE_SMALL_TRADE", "rank": 4},
                ],
            }
        ),
        encoding="utf-8",
    )

    report = audit.write_attribution(
        original_trades_path=original,
        dynamic_trades_path=dynamic,
        selector_dir=selector_dir,
        out_dir=out_dir,
        model="top3_15pct",
    )

    by_ticker = {row["ticker"]: row for row in report["original_trade_attribution"]}
    assert by_ticker["AAA"]["attribution_status"] == "traded_by_dynamic"
    assert by_ticker["BBB"]["attribution_status"] == "active_but_not_execution_eligible"
    assert by_ticker["CCC"]["attribution_status"] == "not_active_candidate"
    assert report["summary"]["missed_positive_original_pnl"] == 80.0
    assert report["summary"]["dynamic_added_pnl"] == 30.0
    assert report["dynamic_added_trades"][0]["ticker"] == "DDD"
    assert (out_dir / "top15_candidate_window_attribution.md").exists()


def test_attribution_flags_execution_eligible_original_not_in_dynamic_top3(tmp_path: Path) -> None:
    original = tmp_path / "original.csv"
    dynamic = tmp_path / "dynamic.csv"
    selector_dir = tmp_path / "selector"
    out_dir = tmp_path / "out"
    selector_dir.mkdir()
    _write_csv(
        original,
        [{"model": "top3_15pct", "entry_date": "2026-06-10", "ticker": "AAA", "net_return": 0.10, "pnl": 100.0}],
    )
    _write_csv(dynamic, [])
    (selector_dir / "daily_selector_2026-06-10.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-10",
                "rows": [{"ticker": "AAA", "daily_selected": True, "signal_state": "ACTIONABLE_SMALL_TRADE", "rank": 5}],
            }
        ),
        encoding="utf-8",
    )

    report = audit.write_attribution(
        original_trades_path=original,
        dynamic_trades_path=dynamic,
        selector_dir=selector_dir,
        out_dir=out_dir,
        model="top3_15pct",
    )

    assert report["original_trade_attribution"][0]["attribution_status"] == "execution_eligible_not_in_dynamic_trade_basket"
