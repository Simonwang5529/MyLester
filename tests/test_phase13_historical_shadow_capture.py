from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_phase13_historical_shadow_capture.py"
_SPEC = importlib.util.spec_from_file_location("build_phase13_historical_shadow_capture", _SCRIPT)
historical_capture = importlib.util.module_from_spec(_SPEC)
sys.modules["build_phase13_historical_shadow_capture"] = historical_capture
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(historical_capture)


class FakeStore:
    def __init__(self, rows_by_date: dict[str, list[dict]]) -> None:
        self.rows_by_date = rows_by_date

    def available_dates(self, start: str, end: str) -> list[str]:
        return [day for day in sorted(self.rows_by_date) if start <= day <= end]

    def get_candidates(self, date: str | None = None) -> list[dict]:
        return list(self.rows_by_date.get(str(date), []))


def test_historical_shadow_capture_writes_30m_selector_snapshots_from_persisted_scorecards(tmp_path: Path) -> None:
    store = FakeStore(
        {
            "2026-06-10": [
                {
                    "ticker": "CELH",
                    "selected": 1,
                    "grade": "A",
                    "action": "probe",
                    "rank_overall": 1,
                    "score_json": json.dumps({"ranking_score": 80, "short_horizon_score": 80}),
                    "evidence_json": json.dumps({"entry_price": 28.5, "stop_price": 27.0, "liquidity_score": 70}),
                    "rules_json": "[]",
                }
            ]
        }
    )

    report = historical_capture.build_historical_shadow_capture(
        start="2026-06-10",
        end="2026-06-10",
        output_dir=tmp_path,
        store=store,
        limit=5,
        include_diagnostics=False,
        current_universe={"universe": []},
    )

    snapshots = sorted((tmp_path / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))
    assert report["source"] == "persisted_opportunity_scorecard_snapshots"
    assert report["captured_days"] == ["2026-06-10"]
    assert report["selector_snapshot_count"] == 13
    assert len(snapshots) == 13
    payload = json.loads(snapshots[0].read_text(encoding="utf-8"))
    assert payload["source"] == "opportunity_candidate_snapshots"
    assert payload["rows"][0]["ticker"] == "CELH"


def test_historical_shadow_capture_reports_missing_persisted_scorecard_days(tmp_path: Path) -> None:
    store = FakeStore({"2026-06-10": []})

    report = historical_capture.build_historical_shadow_capture(
        start="2026-06-08",
        end="2026-06-10",
        output_dir=tmp_path,
        store=store,
        current_universe={"universe": []},
    )

    assert report["requested_trading_days"] == ["2026-06-08", "2026-06-09", "2026-06-10"]
    assert report["missing_persisted_scorecard_days"] == ["2026-06-08", "2026-06-09"]
