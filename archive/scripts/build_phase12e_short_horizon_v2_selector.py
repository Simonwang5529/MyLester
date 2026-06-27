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
    _load_snapshots,
    _score,
    _state,
    _suffix,
)

DEFAULT_INPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_original_30m_backfill_20260501_20260612_phase8_payload"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_short_horizon_v2_selector"
SELECTOR_MODEL = "phase12e_short_horizon_score_v2_selector"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Phase12E selector artifacts ranked by short_horizon_score_v2.")
    parser.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--lock-days", type=int, default=3)
    args = parser.parse_args()
    report = build_short_horizon_v2_selector(
        input_dir=Path(args.input_dir),
        output_dir=Path(args.output_dir),
        start_date=args.start_date,
        end_date=args.end_date,
        lock_days=max(1, int(args.lock_days)),
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def build_short_horizon_v2_selector(
    *,
    input_dir: Path,
    output_dir: Path,
    start_date: str,
    end_date: str,
    lock_days: int,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshots = [
        payload
        for payload in _load_snapshots(input_dir)
        if start_date <= str(payload.get("as_of") or "") <= end_date
    ]
    trading_days = sorted({str(payload.get("as_of") or "") for payload in snapshots if payload.get("as_of")})
    selector_days = {day for idx, day in enumerate(trading_days) if idx % lock_days == 0}
    lock: dict[str, Any] = {}
    daily_latest: dict[str, dict[str, Any]] = {}
    selected_counts: Counter[str] = Counter()
    snapshot_paths: list[str] = []
    rows_written = 0

    snapshot_dir = output_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    daily_dir = output_dir / "daily_selector_artifacts"
    daily_dir.mkdir(parents=True, exist_ok=True)

    for payload in snapshots:
        day = str(payload.get("as_of") or "")
        source_rows = _source_rows(payload)
        if day in selector_days and lock.get("selector_day") != day:
            selected, selection_diag = _select_topn_v2(source_rows)
            lock = {
                "selector_day": day,
                "selected_symbols": selected,
                "selection_diag": selection_diag,
            }
        rows = _snapshot_rows(
            source_rows,
            selected_symbols=list(lock.get("selected_symbols") or []),
            selector_day=str(lock.get("selector_day") or day),
            lock_days=lock_days,
        )
        selected_counts[day] += sum(1 for row in rows if row.get("daily_selected"))
        out_payload = {
            "artifact_type": "phase13_live_daily_selector",
            "selector_model": SELECTOR_MODEL,
            "selector_mode": SELECTOR_MODEL,
            "as_of": day,
            "generated_at": payload.get("generated_at"),
            "source": "phase12e_short_horizon_score_v2_from_available_30m_snapshots",
            "source_contract": {
                "candidate_supply": "top3 ranked by short_horizon_score_v2",
                "input_dir": str(input_dir),
                "selection": "ACTIONABLE_SMALL_TRADE -> short_horizon_score_v2 -> final/rank tie-break",
                "lock": f"{lock_days}_trading_day_selector_lock",
                "execution": "downstream run_phase13_artifact_shadow_replay simulate_shadow_run",
            },
            "lock": {
                "selector_day": lock.get("selector_day"),
                "selected_symbols": list(lock.get("selected_symbols") or []),
                "lock_days": lock_days,
            },
            "rows": rows,
        }
        snapshot_path = snapshot_dir / f"daily_selector_{day}_{_suffix(payload.get('generated_at'))}.json"
        snapshot_path.write_text(json.dumps(out_payload, indent=2, sort_keys=True), encoding="utf-8")
        daily_latest[day] = out_payload
        snapshot_paths.append(str(snapshot_path))
        rows_written += len(rows)

    for day, payload in sorted(daily_latest.items()):
        (daily_dir / f"daily_selector_{day}.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    if daily_latest:
        latest_day = sorted(daily_latest)[-1]
        (daily_dir / "daily_selector_latest.json").write_text(json.dumps(daily_latest[latest_day], indent=2, sort_keys=True), encoding="utf-8")

    report = {
        "source": "phase12e_short_horizon_score_v2_from_available_30m_snapshots",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "start_date": start_date,
        "end_date": end_date,
        "trading_days": trading_days,
        "selector_days": sorted(selector_days),
        "lock_days": lock_days,
        "input_snapshot_count": len(snapshots),
        "output_snapshot_count": len(snapshot_paths),
        "rows_written": rows_written,
        "selected_rows_by_day": dict(sorted(selected_counts.items())),
        "daily_selector_artifact_dir": str(daily_dir),
        "formula": _formula_description(),
    }
    (output_dir / "phase12e_short_horizon_score_v2_selector_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return report


def _source_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return _attach_price_only_rotation_alignment(
        [row for row in payload.get("rows") or [] if isinstance(row, dict) and row.get("ticker")]
    )


def _select_topn_v2(rows: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any]]:
    ranked = sorted(
        [
            row
            for row in rows
            if _state(row) == "ACTIONABLE_SMALL_TRADE" and _score_v2(row) is not None
        ],
        key=lambda row: (
            -float(_score_v2(row) or 0.0),
            int(row.get("rank") or row.get("rank_overall") or 999999),
            str(row.get("ticker") or ""),
        ),
    )
    return [str(row.get("ticker") or "").upper() for row in ranked[:TOPN]], {
        "ranked_actionable": len(ranked),
        "top_score_v2": _score_v2(ranked[0]) if ranked else None,
    }


def _snapshot_rows(rows: list[dict[str, Any]], *, selected_symbols: list[str], selector_day: str, lock_days: int) -> list[dict[str, Any]]:
    selected_order = {ticker: idx + 1 for idx, ticker in enumerate(selected_symbols)}
    by_ticker = {str(row.get("ticker") or "").upper(): row for row in rows if row.get("ticker")}
    output: list[dict[str, Any]] = []
    for ticker, rank in selected_order.items():
        source = by_ticker.get(ticker)
        if not source:
            continue
        row = {str(key): value for key, value in source.items() if str(key) not in FORBIDDEN_DECISION_FIELDS}
        active = _active_values(row)
        executable = _state(row) == "ACTIONABLE_SMALL_TRADE" and _entry_ready(row)
        score_v2, components = _score_v2_with_components(row)
        row.update(
            {
                "ticker": ticker,
                "rank": rank,
                "rank_overall": rank,
                "selector_rank": rank,
                "selector_model": SELECTOR_MODEL,
                "selector_mode": SELECTOR_MODEL,
                "selector_source": "phase12e_short_horizon_score_v2_selector",
                "selector_evolution_mode": "short_horizon_score_v2",
                "selector_score": score_v2,
                "short_horizon_score_v2": score_v2,
                "short_horizon_score_v2_components": components,
                "selector_lock_days": lock_days,
                "selector_lock_day": selector_day,
                "daily_selected": True,
                "daily_eligible": True,
                "first_cluster_flag": True,
                "cluster_id": f"phase12e_score_v2_{lock_days}d_lock_{selector_day}",
                "signal_state": "ACTIONABLE_SMALL_TRADE" if executable else "WATCH",
                "shadow_signal_state": "ACTIONABLE_SMALL_TRADE" if executable else "WATCH",
                "protocol_name": "risky_bucket_followthrough_protocol" if executable else "diagnostic_only",
                "shadow_protocol_name": "risky_bucket_followthrough_protocol" if executable else "diagnostic_only",
                "mapping_rule": "short_horizon_score_v2_to_initial_probe" if executable else "short_horizon_score_v2_not_entry_ready",
                "mapping_block_reason": None if executable else "not_actionable_or_missing_entry",
                "execution_tier": "initial_probe" if executable else "watch",
                "initial_probe_eligible": executable,
                "initial_probe_block_reason": None if executable else "not_actionable_or_missing_entry",
                "phase12e_compatibility_flag": executable,
                "raw_signal_source": "live_phase12e_short_horizon_score_v2_selector",
                "initial_position_pct": INITIAL_POSITION_PCT,
                "position_cap_pct": INITIAL_POSITION_PCT,
                "active_factor_values": active,
            }
        )
        output.append(row)
    return output


def _score_v2(row: dict[str, Any]) -> float | None:
    score, _components = _score_v2_with_components(row)
    return score


def _score_v2_with_components(row: dict[str, Any]) -> tuple[float | None, dict[str, Any]]:
    base = _score(row)
    if base is None:
        return None, {}
    active = _active_values(row)
    momentum = _float(active.get("momentum")) or 50.0
    rs = _float(active.get("relative_strength") or active.get("rs_score")) or 50.0
    rotation = _float(active.get("rotation_alignment")) or 50.0
    event_quality = _float(active.get("event_quality")) or 50.0
    liquidity = _float(active.get("liquidity") or row.get("liquidity_score")) or 50.0
    volatility = _float(active.get("volatility_score")) or 50.0
    rotation_support = (rotation - 50.0) * 0.10
    event_support = (event_quality - 50.0) * 0.06
    liquidity_support = max(0.0, liquidity - 50.0) * 0.04
    volatility_support = (volatility - 50.0) * 0.04
    chase_penalty = 0.0
    if momentum >= 92.0 and rs >= 92.0:
        chase_penalty += max(0.0, momentum - 92.0) * 0.25
        chase_penalty += max(0.0, rs - 92.0) * 0.20
        chase_penalty += max(0.0, rotation - 92.0) * 0.20
    if momentum >= 98.0 and rs >= 98.0 and rotation >= 95.0:
        chase_penalty += 2.5
    score = round(max(0.0, min(100.0, base + rotation_support + event_support + liquidity_support + volatility_support - chase_penalty)), 4)
    return score, {
        "base_short_horizon_score": base,
        "rotation_alignment": rotation,
        "momentum": momentum,
        "relative_strength": rs,
        "event_quality": event_quality,
        "liquidity": liquidity,
        "volatility_score": volatility,
        "rotation_support": round(rotation_support, 4),
        "event_support": round(event_support, 4),
        "liquidity_support_v2": round(liquidity_support, 4),
        "volatility_support": round(volatility_support, 4),
        "chase_penalty": round(chase_penalty, 4),
    }


def _formula_description() -> dict[str, Any]:
    return {
        "base": "old Phase8 short_horizon_score",
        "positive_terms": {
            "rotation_support": "(rotation_alignment - 50) * 0.10",
            "event_support": "(event_quality - 50) * 0.06",
            "liquidity_support": "max(0, liquidity - 50) * 0.04",
            "volatility_support": "(volatility_score - 50) * 0.04",
        },
        "negative_terms": {
            "chase_penalty": "when momentum and RS >= 92, penalize excess momentum/RS/rotation; add 2.5 when momentum and RS >= 98 and rotation >= 95",
        },
    }


if __name__ == "__main__":
    raise SystemExit(main())
