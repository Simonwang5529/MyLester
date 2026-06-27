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

from mypeice.agents.investment.shadow_live.daily_selector_artifact import FORBIDDEN_DECISION_FIELDS

NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")
DEFAULT_INPUT_DIR = _ROOT / "runtime" / "shadow_live" / "new_pool_60d_backtest" / "e3_2026-05-01_2026-06-12_core20_ext10_cluster_gate" / "daily_selector_artifacts"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_legacy_60d_shadow_capture"
DEFAULT_REFERENCE_CANDIDATES = _ROOT / "runtime" / "shadow_live" / "new_pool_60d_backtest" / "phase13_candidates.current_new_pool.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Normalize legacy selector artifacts into Phase13 shadow-live artifact snapshots.")
    parser.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--reference-candidates", default=str(DEFAULT_REFERENCE_CANDIDATES))
    args = parser.parse_args()
    report = normalize_legacy_selector_artifacts(
        input_dir=Path(args.input_dir),
        output_dir=Path(args.output_dir),
        reference_candidates_path=Path(args.reference_candidates),
    )
    print(json.dumps(report, indent=2, sort_keys=True))


def normalize_legacy_selector_artifacts(
    *,
    input_dir: Path,
    output_dir: Path,
    reference_candidates_path: Path | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact_dir = output_dir / "daily_selector_artifacts"
    snapshot_dir = artifact_dir / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    references = _reference_candidates(reference_candidates_path)
    input_paths = sorted(input_dir.glob("daily_selector_*.json"))
    daily_paths_written: list[str] = []
    snapshot_paths_written: list[str] = []
    row_count = 0

    for path in input_paths:
        payload = _read_json(path)
        if not payload:
            continue
        day = str(payload.get("as_of") or _day_from_path(path) or "")
        if not day:
            continue
        rows = [
            _normalize_row(row, day=day, references=references)
            for row in payload.get("rows", [])
            if isinstance(row, dict) and row.get("ticker")
        ]
        rows = sorted(rows, key=lambda row: (int(row.get("rank") or 999999), str(row.get("ticker") or "")))
        row_count += len(rows)
        for generated_at in _regular_session_30m_utc(day):
            phase13_payload = {
                "artifact_type": "phase13_live_daily_selector",
                "selector_model": "legacy_selector_normalized_phase13_30m",
                "as_of": day,
                "generated_at": generated_at.isoformat(),
                "source": "legacy_daily_selector_artifacts_normalized_to_shadow_live",
                "pit_decision_fields_only": True,
                "forbidden_fields_removed": list(FORBIDDEN_DECISION_FIELDS),
                "stored_rows": len(rows),
                "candidate_count": len(rows),
                "skipped_count": 0,
                "rows": rows,
                "skipped_preview": [],
            }
            daily_path = artifact_dir / f"daily_selector_{day}.json"
            snapshot_path = snapshot_dir / f"daily_selector_{day}_{generated_at.strftime('%H%M%S%f')}.json"
            text = json.dumps(phase13_payload, indent=2, sort_keys=True)
            daily_path.write_text(text, encoding="utf-8")
            snapshot_path.write_text(text, encoding="utf-8")
            daily_paths_written.append(str(daily_path))
            snapshot_paths_written.append(str(snapshot_path))
    report = {
        "source": "legacy_daily_selector_artifacts_normalized_to_phase13_shadow_live",
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "reference_candidates_path": str(reference_candidates_path) if reference_candidates_path else None,
        "input_artifact_count": len(input_paths),
        "normalized_candidate_rows": row_count,
        "selector_snapshot_count": len(snapshot_paths_written),
        "daily_overwrite_count": len({path for path in daily_paths_written}),
        "daily_paths_written": sorted({path for path in daily_paths_written}),
        "snapshot_paths_written": snapshot_paths_written,
    }
    (output_dir / "legacy_selector_normalization_report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output_dir / "legacy_selector_normalization_report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _normalize_row(row: dict[str, Any], *, day: str, references: dict[str, dict[str, Any]]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    ref = references.get(ticker, {})
    rank = int(row.get("rank") or row.get("rank_overall") or 999999)
    first_cluster = bool(row.get("first_cluster_flag", rank <= 3))
    daily_selected = bool(row.get("daily_selected", row.get("selected", True)))
    add_allowed = bool(row.get("followthrough_add_eligible", row.get("add_allowed", False)))
    universe_tier = str(ref.get("universe_tier") or row.get("universe_tier") or "CORE").upper()
    paper_trade_eligible = bool(ref.get("paper_trade_eligible", universe_tier == "CORE"))
    watch_only = bool(ref.get("watch_only", universe_tier != "CORE"))
    deployment_class = "CORE_DEPLOYABLE" if paper_trade_eligible and not watch_only else "EXTENDED_ALPHA_QUALIFIED"
    normalized = {
        "ticker": ticker,
        "rank": rank,
        "rank_overall": rank,
        "first_cluster_flag": first_cluster,
        "cluster_id": row.get("cluster_id") or ("first_valid_cluster" if first_cluster else None),
        "theme_cluster_pass": bool(row.get("theme_cluster_pass", False)),
        "theme_cluster_score": row.get("theme_cluster_score"),
        "theme_cluster_reason": row.get("theme_cluster_reason"),
        "daily_selected": daily_selected,
        "daily_eligible": daily_selected,
        "signal_state": "ACTIONABLE_SMALL_TRADE" if daily_selected else "WATCH",
        "protocol_name": "risky_bucket_followthrough_protocol" if daily_selected else "diagnostic_only",
        "mapping_rule": "legacy_selector_normalized_to_initial_probe" if daily_selected else "legacy_selector_watch",
        "mapping_block_reason": None if daily_selected else "not_daily_selected",
        "execution_tier": "initial_probe" if daily_selected else "watch",
        "deployment_class": deployment_class,
        "deployment_block_reason": None,
        "initial_probe_eligible": daily_selected,
        "initial_probe_block_reason": None if daily_selected else "not_daily_selected",
        "short_horizon_score": _first(row.get("short_horizon_score"), ref.get("short_horizon_score"), ref.get("score")),
        "raw_signal_source": "phase12e_raw_signal",
        "raw_signal_entry_date": row.get("entry_date") or day,
        "risk_bucket": row.get("risk_bucket") or ref.get("risk_bucket"),
        "liquidity_score": _first(row.get("liquidity_score"), ref.get("liquidity_score")),
        "entry_price": _first(row.get("entry_price"), ref.get("entry_price")),
        "stop_price": _first(row.get("stop_price"), ref.get("stop_price")),
        "entry_state": ref.get("entry_state") or row.get("entry_state"),
        "session_state": ref.get("session_state") or row.get("session_state") or "regular_intraday",
        "universe_tier": universe_tier,
        "core_layer": ref.get("core_layer") or row.get("core_layer"),
        "top3_eligible": bool(ref.get("top3_eligible", rank <= 3)),
        "actionable_eligible": bool(ref.get("actionable_eligible", True)),
        "paper_trade_eligible": paper_trade_eligible,
        "watch_only": watch_only,
        "core_deployable_eligible": bool(paper_trade_eligible and not watch_only),
        "initial_position_pct": _first(row.get("initial_position_pct"), ref.get("initial_position_pct"), 0.02),
        "add_position_pct": _first(row.get("add_position_pct"), ref.get("add_position_pct"), 0.0),
        "followthrough_add_eligible": add_allowed,
        "followthrough_block_reason": None if add_allowed else "add_not_allowed",
        "phase12e_compatibility_flag": True,
        "selector_source": "legacy_phase12e_daily_selector_normalized_to_phase13",
        "legacy_selector_source": row.get("selector_source"),
        "legacy_model": row.get("model"),
    }
    return {key: value for key, value in normalized.items() if key not in FORBIDDEN_DECISION_FIELDS}


def _reference_candidates(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.exists():
        return {}
    payload = _read_json(path)
    rows: list[Any]
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("candidates") or payload.get("rows") or []
    else:
        rows = []
    return {
        str(row.get("ticker") or "").upper(): row
        for row in rows
        if isinstance(row, dict) and row.get("ticker")
    }


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _day_from_path(path: Path) -> str | None:
    stem = path.stem
    prefix = "daily_selector_"
    return stem[len(prefix):] if stem.startswith(prefix) else None


def _regular_session_30m_utc(day: str) -> list[datetime]:
    local_date = pd.Timestamp(day).date()
    start = datetime.combine(local_date, time(9, 30), tzinfo=NY)
    return [(start + pd.Timedelta(minutes=30 * offset)).astimezone(UTC) for offset in range(13)]


def _first(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _markdown(report: dict[str, Any]) -> str:
    return "\n".join(
        [
            "# Legacy Selector Normalization",
            "",
            f"- input artifacts: `{report['input_artifact_count']}`",
            f"- normalized candidate rows: `{report['normalized_candidate_rows']}`",
            f"- selector snapshots: `{report['selector_snapshot_count']}`",
            f"- daily overwrites: `{report['daily_overwrite_count']}`",
        ]
    ) + "\n"


if __name__ == "__main__":
    main()
