#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact

DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_historical_capture_60d"
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build PIT-like historical Phase13 shadow-live selector captures.")
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--include-diagnostics", action="store_true")
    parser.add_argument("--current-universe", default=str(DEFAULT_UNIVERSE))
    args = parser.parse_args()

    report = build_historical_shadow_capture(
        start=args.start,
        end=args.end,
        output_dir=Path(args.output_dir),
        limit=args.limit,
        include_diagnostics=args.include_diagnostics,
        current_universe=Path(args.current_universe),
    )
    print(json.dumps(report, indent=2, sort_keys=True))


def build_historical_shadow_capture(
    *,
    start: str,
    end: str,
    output_dir: Path,
    store: Any | None = None,
    limit: int = 120,
    include_diagnostics: bool = True,
    current_universe: dict[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    scorecard_store = store or _HistoricalScorecardStore()
    requested_days = _trading_days(start, end)
    available_days = _available_dates(scorecard_store, start, end)
    captured_days: list[str] = []
    written_paths: list[str] = []
    rows_by_day: dict[str, int] = {}

    for day in available_days:
        if day not in requested_days:
            continue
        day_store = _DateBoundStore(scorecard_store, day)
        candidate_result = build_phase13_candidates(
            limit=limit,
            include_diagnostics=include_diagnostics,
            store=day_store,
            current_universe=current_universe,
        )
        rows_by_day[day] = int(candidate_result.get("candidate_count") or 0)
        if not candidate_result.get("candidates"):
            continue
        captured_days.append(day)
        for generated_at in _regular_session_30m_utc(day):
            path = write_live_daily_selector_artifact(
                candidate_result,
                output_dir,
                generated_at=generated_at,
                selector_model="phase13_historical_shadow_capture_30m",
            )
            written_paths.append(str(path))

    report = {
        "source": "persisted_opportunity_scorecard_snapshots",
        "capture_contract": {
            "candidate_supply": "OpportunityScorecardStore.get_candidates(as_of) persisted snapshots",
            "cadence": "30m regular session timestamps, 09:30 <= t < 16:00 America/New_York",
            "not_allowed": "Phase12E trade ledger reconstruction as supply",
        },
        "start": start,
        "end": end,
        "requested_trading_days": requested_days,
        "available_scorecard_days": available_days,
        "captured_days": captured_days,
        "missing_persisted_scorecard_days": [day for day in requested_days if day not in available_days],
        "candidate_rows_by_day": rows_by_day,
        "selector_snapshot_count": _snapshot_count(output_dir),
        "output_dir": str(output_dir),
        "daily_selector_artifact_dir": str(output_dir / "daily_selector_artifacts"),
        "daily_overwrite_paths_written": written_paths,
    }
    (output_dir / "historical_shadow_capture_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "historical_shadow_capture_report.md").write_text(_markdown(report), encoding="utf-8")
    return report


class _HistoricalScorecardStore(OpportunityScorecardStore):
    def available_dates(self, start: str, end: str) -> list[str]:
        with self._store.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT as_of FROM opportunity_candidate_snapshots "
                "WHERE as_of >= ? AND as_of <= ? ORDER BY as_of ASC",
                (start, end),
            ).fetchall()
        return [str(row[0]) for row in rows]


class _DateBoundStore:
    def __init__(self, store: Any, day: str) -> None:
        self._store = store
        self._day = day

    def get_candidates(self) -> list[dict[str, Any]]:
        return self._store.get_candidates(self._day)


def _available_dates(store: Any, start: str, end: str) -> list[str]:
    if hasattr(store, "available_dates"):
        return list(store.available_dates(start, end))
    return [day for day in _trading_days(start, end) if store.get_candidates(day)]


def _trading_days(start: str, end: str) -> list[str]:
    days = pd.date_range(start=start, end=end, freq="B")
    return [day.date().isoformat() for day in days]


def _regular_session_30m_utc(day: str) -> list[datetime]:
    local_date = pd.Timestamp(day).date()
    start = datetime.combine(local_date, time(9, 30), tzinfo=NY)
    stamps: list[datetime] = []
    for offset in range(13):
        stamps.append((start + pd.Timedelta(minutes=30 * offset)).astimezone(UTC))
    return stamps


def _snapshot_count(output_dir: Path) -> int:
    return len(list((output_dir / "daily_selector_artifacts" / "snapshots").glob("daily_selector_*.json")))


def _markdown(report: dict[str, Any]) -> str:
    return "\n".join(
        [
            "# Phase13 Historical Shadow Capture",
            "",
            f"- source: `{report['source']}`",
            f"- window: `{report['start']}` to `{report['end']}`",
            f"- requested trading days: `{len(report['requested_trading_days'])}`",
            f"- available scorecard days: `{len(report['available_scorecard_days'])}`",
            f"- captured days: `{len(report['captured_days'])}`",
            f"- selector snapshots: `{report['selector_snapshot_count']}`",
            f"- missing persisted scorecard days: `{len(report['missing_persisted_scorecard_days'])}`",
            "",
            "## Captured Days",
            "",
            "\n".join(f"- `{day}`: {report['candidate_rows_by_day'].get(day, 0)} candidates" for day in report["captured_days"]),
        ]
    ).rstrip() + "\n"


if __name__ == "__main__":
    main()
