#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.shadow_live.daily_selector_artifact import FORBIDDEN_DECISION_FIELDS  # noqa: E402
from build_phase12e_v2_30m_selector_from_snapshots import (  # noqa: E402
    INITIAL_POSITION_PCT,
    TOPN,
    _active_values,
    _attach_price_only_rotation_alignment,
    _entry_ready,
    _float,
    _is_saturated,
    _load_snapshots,
    _score,
    _select_v2_topn,
    _state,
    _suffix,
)

DEFAULT_INPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_original_30m_backfill_20260501_20260612_phase8_payload"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_daily_top3_per_ticker_3d_review_20260501_20260612"
SELECTOR_MODEL = "phase12e_daily_top3_per_ticker_3d_review"
REVIEW_DAYS = 3


def main() -> int:
    parser = argparse.ArgumentParser(description="Build daily top3 supply with per-ticker 3 trading-day review diagnostics.")
    parser.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    args = parser.parse_args()
    report = build_daily_top3_per_ticker_review(
        input_dir=Path(args.input_dir),
        output_dir=Path(args.output_dir),
        start_date=args.start_date,
        end_date=args.end_date,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def build_daily_top3_per_ticker_review(
    *,
    input_dir: Path,
    output_dir: Path,
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshots = [
        payload
        for payload in _load_snapshots(input_dir)
        if start_date <= str(payload.get("as_of") or "") <= end_date
    ]
    snapshots_by_day: dict[str, list[dict[str, Any]]] = {}
    for payload in snapshots:
        day = str(payload.get("as_of") or "")
        if day:
            snapshots_by_day.setdefault(day, []).append(payload)
    trading_days = sorted(snapshots_by_day)
    daily_selection: dict[str, dict[str, Any]] = {}
    saturated_selected = 0
    saturated_skipped = 0
    for day in trading_days:
        first_snapshot = sorted(snapshots_by_day[day], key=lambda row: str(row.get("generated_at") or ""))[0]
        source_rows = _source_rows(first_snapshot)
        selected, diag = _select_v2_topn(source_rows)
        daily_selection[day] = {
            "selected_symbols": selected,
            "selection_diag": diag,
            "generated_at": first_snapshot.get("generated_at"),
        }
        saturated_selected += int(diag.get("saturated_selected") or 0)
        saturated_skipped += int(diag.get("saturated_skipped") or 0)

    daily_latest: dict[str, dict[str, Any]] = {}
    snapshot_dir = output_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    daily_dir = output_dir / "daily_selector_artifacts"
    daily_dir.mkdir(parents=True, exist_ok=True)
    selected_counts: Counter[str] = Counter()
    rows_written = 0
    diagnostic_rows_written = 0
    snapshot_count = 0

    for payload in snapshots:
        day = str(payload.get("as_of") or "")
        source_rows = _source_rows(payload)
        selected_symbols = list((daily_selection.get(day) or {}).get("selected_symbols") or [])
        rows = _snapshot_rows(source_rows, selected_symbols=selected_symbols, selection_day=day)
        diagnostics = _diagnostic_rows(source_rows, selected_symbols=selected_symbols, selection_day=day)
        selected_counts[day] += sum(1 for row in rows if row.get("daily_selected"))
        out_payload = {
            "artifact_type": "phase13_live_daily_selector",
            "selector_model": SELECTOR_MODEL,
            "selector_mode": SELECTOR_MODEL,
            "as_of": day,
            "generated_at": payload.get("generated_at"),
            "source": "phase12e_daily_top3_per_ticker_3d_review_from_available_snapshots",
            "source_contract": {
                "candidate_supply": "daily top3 selected once per trading day from first available 30m snapshot",
                "diagnostic_rows": "full snapshot rows for per-ticker 3 trading-day review only",
                "input_dir": str(input_dir),
                "selection": "short_horizon_score ranked ACTIONABLE_SMALL_TRADE with old_saturation_cap_v2 cap",
                "position_review": f"per_ticker_{REVIEW_DAYS}_trading_day_review",
                "execution": "downstream run_phase13_artifact_shadow_replay simulate_shadow_run",
            },
            "daily_selection": {
                "selection_day": day,
                "selection_generated_at": (daily_selection.get(day) or {}).get("generated_at"),
                "selected_symbols": selected_symbols,
                "topn": TOPN,
            },
            "rows": rows,
            "diagnostic_rows": diagnostics,
        }
        snapshot_path = snapshot_dir / f"daily_selector_{day}_{_suffix(payload.get('generated_at'))}.json"
        snapshot_path.write_text(json.dumps(out_payload, indent=2, sort_keys=True), encoding="utf-8")
        daily_latest[day] = out_payload
        rows_written += len(rows)
        diagnostic_rows_written += len(diagnostics)
        snapshot_count += 1

    for day, payload in sorted(daily_latest.items()):
        (daily_dir / f"daily_selector_{day}.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    if daily_latest:
        latest_day = sorted(daily_latest)[-1]
        (daily_dir / "daily_selector_latest.json").write_text(json.dumps(daily_latest[latest_day], indent=2, sort_keys=True), encoding="utf-8")

    report = {
        "source": "phase12e_daily_top3_per_ticker_3d_review_from_available_snapshots",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "start_date": start_date,
        "end_date": end_date,
        "trading_days": trading_days,
        "daily_evaluation_days": trading_days,
        "input_snapshot_count": len(snapshots),
        "output_snapshot_count": snapshot_count,
        "rows_written": rows_written,
        "diagnostic_rows_written": diagnostic_rows_written,
        "selected_rows_by_day": dict(sorted(selected_counts.items())),
        "saturated_selected_count": saturated_selected,
        "saturated_skipped_count": saturated_skipped,
        "daily_selector_artifact_dir": str(daily_dir),
        "review_days": REVIEW_DAYS,
    }
    (output_dir / "phase12e_daily_top3_per_ticker_3d_review_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return report


def _source_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return _attach_price_only_rotation_alignment(
        [row for row in payload.get("rows") or [] if isinstance(row, dict) and row.get("ticker")]
    )


def _snapshot_rows(rows: list[dict[str, Any]], *, selected_symbols: list[str], selection_day: str) -> list[dict[str, Any]]:
    selected_order = {ticker: idx + 1 for idx, ticker in enumerate(selected_symbols)}
    by_ticker = {str(row.get("ticker") or "").upper(): row for row in rows if row.get("ticker")}
    output: list[dict[str, Any]] = []
    for ticker, rank in selected_order.items():
        source = by_ticker.get(ticker)
        if not source:
            continue
        row = _clean_row(source)
        active = _active_values(row)
        actionable = _state(row) == "ACTIONABLE_SMALL_TRADE"
        executable = actionable and _entry_ready(row)
        row.update(
            {
                "ticker": ticker,
                "rank": rank,
                "rank_overall": rank,
                "selector_rank": rank,
                "selector_model": SELECTOR_MODEL,
                "selector_mode": SELECTOR_MODEL,
                "selector_source": "phase12e_daily_top3_per_ticker_3d_review",
                "selector_evolution_mode": "daily_top3_per_ticker_3d_review",
                "selector_score": _score(row),
                "selector_filter_tags": ["saturated_momentum_rotation"] if _is_saturated(row) else [],
                "selector_review_days": REVIEW_DAYS,
                "selector_selection_day": selection_day,
                "daily_selected": True,
                "daily_eligible": True,
                "first_cluster_flag": True,
                "cluster_id": f"phase12e_daily_top3_{selection_day}",
                "signal_state": "ACTIONABLE_SMALL_TRADE" if executable else "WATCH",
                "shadow_signal_state": "ACTIONABLE_SMALL_TRADE" if executable else "WATCH",
                "protocol_name": "risky_bucket_followthrough_protocol" if executable else "diagnostic_only",
                "shadow_protocol_name": "risky_bucket_followthrough_protocol" if executable else "diagnostic_only",
                "mapping_rule": "daily_top3_per_ticker_3d_review_to_initial_probe" if executable else "daily_top3_not_currently_actionable",
                "mapping_block_reason": None if executable else "not_actionable_or_missing_entry",
                "execution_tier": "initial_probe" if executable else "watch",
                "initial_probe_eligible": executable,
                "initial_probe_block_reason": None if executable else "not_actionable_or_missing_entry",
                "phase12e_compatibility_flag": executable,
                "raw_signal_source": "live_phase12e_daily_top3_per_ticker_3d_review_selector",
                "initial_position_pct": INITIAL_POSITION_PCT,
                "position_cap_pct": INITIAL_POSITION_PCT,
                "active_factor_values": active,
            }
        )
        output.append(row)
    return output


def _diagnostic_rows(rows: list[dict[str, Any]], *, selected_symbols: list[str], selection_day: str) -> list[dict[str, Any]]:
    selected = set(selected_symbols)
    diagnostics: list[dict[str, Any]] = []
    ranked = sorted(
        rows,
        key=lambda row: (-float(_score(row) or 0.0), int(row.get("rank") or row.get("rank_overall") or 999999), str(row.get("ticker") or "")),
    )
    for idx, source in enumerate(ranked, start=1):
        row = _clean_row(source)
        ticker = str(row.get("ticker") or "").upper()
        row.update(
            {
                "ticker": ticker,
                "rank": idx,
                "rank_overall": idx,
                "selector_model": SELECTOR_MODEL,
                "selector_mode": SELECTOR_MODEL,
                "selector_selection_day": selection_day,
                "daily_selected": ticker in selected,
                "signal_state": "WATCH",
                "shadow_signal_state": "WATCH",
                "protocol_name": "diagnostic_only",
                "active_factor_values": _active_values(row),
            }
        )
        diagnostics.append(row)
    return diagnostics


def _clean_row(source: dict[str, Any]) -> dict[str, Any]:
    row = {str(key): value for key, value in source.items() if str(key) not in FORBIDDEN_DECISION_FIELDS}
    active = dict(row.get("active_factor_values") or {})
    for key, value in _active_values(row).items():
        if _float(active.get(key)) is None:
            active[key] = value
    row["active_factor_values"] = active
    return row


if __name__ == "__main__":
    raise SystemExit(main())
