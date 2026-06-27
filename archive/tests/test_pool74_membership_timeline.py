from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_pool74_membership_timeline.py"
_SPEC = importlib.util.spec_from_file_location("build_pool74_membership_timeline", _SCRIPT)
timeline = importlib.util.module_from_spec(_SPEC)
sys.modules["build_pool74_membership_timeline"] = timeline
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(timeline)


def test_build_pool74_membership_timeline_labels_price_and_pit_evidence(tmp_path: Path) -> None:
    universe_path = tmp_path / "universe.json"
    universe_path.write_text(
        timeline.json.dumps(
            {
                "universe": [
                    {"ticker": "AAA", "added_at": "2026-06-24T00:00:00+00:00"},
                    {"ticker": "BBB", "added_at": "2026-06-24T00:00:00+00:00"},
                ]
            }
        ),
        encoding="utf-8",
    )
    panel_path = tmp_path / "panel.csv"
    panel_path.write_text(
        "ticker,date,open,high,low,close,volume\n"
        "AAA,2026-01-02,10,10,10,10,1\n"
        "AAA,2026-01-05,11,11,11,11,1\n"
        "BBB,2026-01-05,20,20,20,20,1\n",
        encoding="utf-8",
    )
    pit_root = tmp_path / "pit"
    pit_root.mkdir()
    (pit_root / "daily_selector_2026-01-05.json").write_text(
        timeline.json.dumps(
            {
                "as_of": "2026-01-05",
                "rows": [
                    {"ticker": "AAA"},
                ],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "membership.json"

    report = timeline.build_pool74_membership_timeline(
        universe_path=universe_path,
        daily_panel_path=panel_path,
        pit_artifact_root=pit_root,
        start_date="2026-01-02",
        end_date="2026-01-05",
        output_json_path=output,
    )

    by_ticker = {row["ticker"]: row for row in report["tickers"]}
    assert by_ticker["AAA"]["membership_start_by_mode"]["current_pool_all_dates"] == "2026-01-02"
    assert by_ticker["AAA"]["membership_start_by_mode"]["pit_confirmed"] == "2026-01-05"
    assert by_ticker["BBB"]["membership_start_by_mode"]["current_pool_all_dates"] == "2026-01-05"
    assert by_ticker["BBB"]["membership_start_by_mode"]["pit_confirmed"] is None
    assert report["daily_membership_counts"]["2026-01-02"]["current_pool_all_dates"] == 1
    assert report["daily_membership_counts"]["2026-01-05"]["pit_confirmed"] == 1
    assert output.exists()
    assert output.with_suffix(".md").exists()
