from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "backfill_phase13_pit_selector_snapshots.py"
_SPEC = importlib.util.spec_from_file_location("backfill_phase13_pit_selector_snapshots", _SCRIPT)
pit_backfill = importlib.util.module_from_spec(_SPEC)
sys.modules["backfill_phase13_pit_selector_snapshots"] = pit_backfill
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(pit_backfill)


class FakeStore:
    def __init__(self, rows_by_date: dict[str, list[dict]]) -> None:
        self.rows_by_date = rows_by_date

    def available_dates(self, start: str, end: str) -> list[str]:
        return [day for day in sorted(self.rows_by_date) if start <= day <= end]

    def get_candidates(self, date: str | None = None) -> list[dict]:
        return list(self.rows_by_date.get(str(date), []))


def _candidate(ticker: str, rank: int = 1) -> dict:
    return {
        "ticker": ticker,
        "selected": 1,
        "grade": "A",
        "action": "probe",
        "rank_overall": rank,
        "score_json": json.dumps({"ranking_score": 80.0, "short_horizon_score": 80.0}),
        "evidence_json": json.dumps(
            {
                "entry_price": 28.5,
                "stop_price": 27.0,
                "liquidity_score": 70.0,
                "active_factor_values": {"momentum": 75.0, "rs_score": 80.0, "flow_score": 70.0},
            }
        ),
        "rules_json": "[]",
    }


def test_pit_selector_snapshot_backfill_runs_capture_then_feasibility_audit(tmp_path: Path) -> None:
    rows_by_date = {
        f"2026-01-{day:02d}": [_candidate("AAA")]
        for day in range(2, 10)
    }
    output_dir = tmp_path / "capture"
    audit_dir = tmp_path / "audit"

    payload = pit_backfill.backfill_phase13_pit_selector_snapshots(
        start="2026-01-02",
        end="2026-01-09",
        output_dir=output_dir,
        audit_output_dir=audit_dir,
        store=FakeStore(rows_by_date),
        current_universe={"universe": []},
        horizons=(1, 5),
        min_effective_n=1.0,
        audit_roots=[output_dir],
    )

    assert payload["status"] == "PIT_SNAPSHOTS_BACKFILLED_POWERED_READY"
    assert payload["capture_report"]["captured_day_count"] == 6
    assert payload["capture_report"]["selector_snapshot_count"] == 78
    assert payload["remaining_days_to_power"] == {"1": 0, "5": 0}
    assert (output_dir / "pit_selector_snapshot_backfill_report.json").exists()
    assert (audit_dir / "pit_universe_feasibility_audit.json").exists()


def test_pit_selector_snapshot_backfill_reports_no_available_scorecard_days(tmp_path: Path) -> None:
    payload = pit_backfill.backfill_phase13_pit_selector_snapshots(
        start="2026-01-02",
        end="2026-01-07",
        output_dir=tmp_path / "capture",
        audit_output_dir=tmp_path / "audit",
        store=FakeStore({}),
        current_universe={"universe": []},
        horizons=(1,),
        min_effective_n=1.0,
        audit_roots=[tmp_path / "capture"],
    )

    assert payload["status"] == "NO_NEW_PERSISTED_SCORECARD_DAYS_AVAILABLE"
    assert payload["capture_report"]["captured_day_count"] == 0
    assert payload["feasibility_audit"]["verdict"]["status"] == "NO_PIT_UNIVERSE_SOURCE_FOUND"


def test_pit_selector_snapshot_backfill_cli_writes_report(tmp_path: Path) -> None:
    output_dir = tmp_path / "capture"
    audit_dir = tmp_path / "audit"
    result = subprocess.run(
        [
            sys.executable,
            str(_SCRIPT),
            "--start",
            "2026-01-02",
            "--end",
            "2026-01-03",
            "--output-dir",
            str(output_dir),
            "--audit-output-dir",
            str(audit_dir),
            "--horizon",
            "1",
            "--min-effective-n",
            "1",
        ],
        check=True,
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )

    stdout = json.loads(result.stdout)
    assert "status" in stdout
    assert (output_dir / "pit_selector_snapshot_backfill_report.md").exists()
