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
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.daily_selector_artifact import FORBIDDEN_DECISION_FIELDS  # noqa: E402

DEFAULT_INPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_original_30m_backfill_20260501_20260612_phase8_payload"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_old_saturation_v2_30m_full_20260601_20260612"
SELECTOR_MODEL = "phase12e_old_saturation_cap_v2_30m_full"
LOCK_DAYS = 3
TOPN = 3
INITIAL_POSITION_PCT = 0.15


def main() -> int:
    parser = argparse.ArgumentParser(description="Build full 30m v2 selector artifacts from available Phase8 30m snapshots.")
    parser.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--lock-days", type=int, default=LOCK_DAYS)
    args = parser.parse_args()
    report = build_phase12e_v2_30m_selector_from_snapshots(
        input_dir=Path(args.input_dir),
        output_dir=Path(args.output_dir),
        start_date=args.start_date,
        end_date=args.end_date,
        lock_days=max(1, int(args.lock_days)),
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def build_phase12e_v2_30m_selector_from_snapshots(
    *,
    input_dir: Path,
    output_dir: Path,
    start_date: str,
    end_date: str,
    lock_days: int = LOCK_DAYS,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshots = [
        payload
        for payload in _load_snapshots(input_dir)
        if start_date <= str(payload.get("as_of") or "") <= end_date
    ]
    trading_days = sorted({str(payload.get("as_of") or "") for payload in snapshots if payload.get("as_of")})
    rebalance_days = {day for idx, day in enumerate(trading_days) if idx % lock_days == 0}
    daily_latest: dict[str, dict[str, Any]] = {}
    lock: dict[str, Any] = {}
    selected_counts: Counter[str] = Counter()
    saturated_selected = 0
    saturated_skipped = 0
    rows_written = 0
    snapshot_paths: list[str] = []

    snapshot_dir = output_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    daily_dir = output_dir / "daily_selector_artifacts"
    daily_dir.mkdir(parents=True, exist_ok=True)

    for payload in snapshots:
        day = str(payload.get("as_of") or "")
        source_rows = _attach_price_only_rotation_alignment(
            [row for row in payload.get("rows") or [] if isinstance(row, dict) and row.get("ticker")]
        )
        if day in rebalance_days and lock.get("rebalance_day") != day:
            selected, selection_diag = _select_v2_topn(source_rows)
            lock = {
                "rebalance_day": day,
                "selected_symbols": selected,
                "selection_diag": selection_diag,
            }
            saturated_selected += int(selection_diag.get("saturated_selected") or 0)
            saturated_skipped += int(selection_diag.get("saturated_skipped") or 0)
        rows = _snapshot_rows(
            source_rows,
            selected_symbols=list(lock.get("selected_symbols") or []),
            rebalance_day=str(lock.get("rebalance_day") or day),
        )
        selected_counts[day] += sum(1 for row in rows if row.get("daily_selected"))
        out_payload = {
            "artifact_type": "phase13_live_daily_selector",
            "selector_model": SELECTOR_MODEL,
            "selector_mode": "phase12e_old_saturation_cap_v2",
            "as_of": day,
            "generated_at": payload.get("generated_at"),
            "source": "phase12e_v2_30m_selector_from_available_snapshots",
            "source_contract": {
                "candidate_supply": "available 30m Phase8 selector snapshots",
                "input_dir": str(input_dir),
                "selection": "short_horizon_score ranked ACTIONABLE_SMALL_TRADE with old_saturation_cap_v2 cap when rotation/momentum/relative_strength are available",
                "lock": f"{lock_days}_trading_day_selector_lock",
                "execution": "downstream run_phase13_artifact_shadow_replay simulate_shadow_run",
            },
            "lock": {
                "rebalance_day": lock.get("rebalance_day"),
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
        "source": "phase12e_v2_30m_selector_from_available_snapshots",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "start_date": start_date,
        "end_date": end_date,
        "trading_days": trading_days,
        "rebalance_days": sorted(rebalance_days),
        "lock_days": lock_days,
        "input_snapshot_count": len(snapshots),
        "output_snapshot_count": len(snapshot_paths),
        "rows_written": rows_written,
        "selected_rows_by_day": dict(sorted(selected_counts.items())),
        "saturated_selected_count": saturated_selected,
        "saturated_skipped_count": saturated_skipped,
        "daily_selector_artifact_dir": str(daily_dir),
    }
    (output_dir / "phase12e_v2_30m_selector_from_snapshots_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return report


def _load_snapshots(input_dir: Path) -> list[dict[str, Any]]:
    snapshot_dir = input_dir / "daily_selector_artifacts" / "snapshots"
    paths = sorted(snapshot_dir.glob("daily_selector_*.json"))
    out: list[dict[str, Any]] = []
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            out.append(payload)
    return sorted(out, key=lambda row: str(row.get("generated_at") or ""))


def _select_v2_topn(rows: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any]]:
    ranked = sorted(
        [row for row in rows if _state(row) == "ACTIONABLE_SMALL_TRADE" and _score(row) is not None],
        key=lambda row: (-float(_score(row) or 0.0), int(row.get("rank") or row.get("rank_overall") or 999999), str(row.get("ticker") or "")),
    )
    selected: list[str] = []
    saturated_selected = 0
    saturated_skipped = 0
    for row in ranked:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        saturated = _is_saturated(row)
        if saturated and saturated_selected >= 1:
            saturated_skipped += 1
            continue
        selected.append(ticker)
        if saturated:
            saturated_selected += 1
        if len(selected) >= TOPN:
            break
    return selected, {
        "ranked_actionable": len(ranked),
        "saturated_selected": saturated_selected,
        "saturated_skipped": saturated_skipped,
    }


def _attach_price_only_rotation_alignment(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill missing rotation_alignment from the current PIT 30m snapshot.

    Old replay rows may already carry world/scorecard-derived rotation fields.
    The 30m backfill payloads often do not, so this computes a conservative
    price-only proxy from relative strength percentile inside the row's peer
    group, falling back to the full snapshot when the peer group is too small.
    """
    if not rows:
        return []
    global_rank = _percentile_by_ticker(rows)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(_sector_key(row), []).append(row)
    group_rank = {
        key: _percentile_by_ticker(group_rows)
        for key, group_rows in grouped.items()
        if len(group_rows) >= 3
    }
    enriched: list[dict[str, Any]] = []
    for row in rows:
        active = _active_values(row)
        if _float(active.get("rotation_alignment")) is not None:
            enriched.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        group_scores = group_rank.get(_sector_key(row)) or {}
        rotation = group_scores.get(ticker, global_rank.get(ticker))
        if rotation is None:
            enriched.append(row)
            continue
        clone = dict(row)
        clone_active = dict(clone.get("active_factor_values") or {})
        clone_active["rotation_alignment"] = round(float(rotation), 4)
        clone_active["rotation_alignment_source"] = "price_only_30m_peer_rs_percentile"
        clone["active_factor_values"] = clone_active
        enriched.append(clone)
    return enriched


def _percentile_by_ticker(rows: list[dict[str, Any]]) -> dict[str, float]:
    scored: list[tuple[str, float]] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        rs = _float(_active_values(row).get("relative_strength") or _active_values(row).get("rs_score"))
        if ticker and rs is not None:
            scored.append((ticker, rs))
    if not scored:
        return {}
    ranked = sorted(scored, key=lambda item: (item[1], item[0]))
    if len(ranked) == 1:
        return {ranked[0][0]: 50.0}
    return {
        ticker: (idx / (len(ranked) - 1)) * 100.0
        for idx, (ticker, _score_value) in enumerate(ranked)
    }


def _sector_key(row: dict[str, Any]) -> str:
    return str(
        row.get("sector")
        or row.get("industry")
        or row.get("core_layer")
        or row.get("universe_tier")
        or "GLOBAL"
    ).upper()


def _snapshot_rows(rows: list[dict[str, Any]], *, selected_symbols: list[str], rebalance_day: str) -> list[dict[str, Any]]:
    selected_order = {ticker: idx + 1 for idx, ticker in enumerate(selected_symbols)}
    ranked = sorted(
        rows,
        key=lambda row: (
            0 if str(row.get("ticker") or "").upper() in selected_order else 1,
            selected_order.get(str(row.get("ticker") or "").upper(), int(row.get("rank") or row.get("rank_overall") or 999999)),
            -float(_score(row) or -1.0),
            str(row.get("ticker") or ""),
        ),
    )
    output: list[dict[str, Any]] = []
    for idx, source in enumerate(ranked, start=1):
        row = {str(key): value for key, value in source.items() if str(key) not in FORBIDDEN_DECISION_FIELDS}
        ticker = str(row.get("ticker") or "").upper()
        selected = ticker in selected_order
        active = _active_values(row)
        executable = selected and _entry_ready(row)
        selector_rank = selected_order.get(ticker, idx)
        row.update(
            {
                "ticker": ticker,
                "rank": selector_rank if selected else idx,
                "rank_overall": selector_rank if selected else idx,
                "selector_rank": selector_rank,
                "selector_model": SELECTOR_MODEL,
                "selector_mode": "phase12e_old_saturation_cap_v2",
                "selector_source": "phase12e_v2_30m_selector_from_available_snapshots",
                "selector_evolution_mode": "old_saturation_cap_v2",
                "selector_score": _score(row),
                "selector_filter_tags": ["saturated_momentum_rotation"] if _is_saturated(row) else [],
                "selector_lock_rebalance_day": rebalance_day,
                "daily_selected": selected,
                "daily_eligible": selected,
                "first_cluster_flag": selected,
                "cluster_id": f"phase12e_v2_3d_lock_{rebalance_day}" if selected else None,
                "signal_state": "ACTIONABLE_SMALL_TRADE" if executable else "WATCH",
                "shadow_signal_state": "ACTIONABLE_SMALL_TRADE" if executable else "WATCH",
                "protocol_name": "risky_bucket_followthrough_protocol" if executable else "diagnostic_only",
                "shadow_protocol_name": "risky_bucket_followthrough_protocol" if executable else "diagnostic_only",
                "mapping_rule": "phase12e_old_saturation_cap_v2_30m_full_to_initial_probe" if executable else "not_selected_or_not_entry_ready",
                "mapping_block_reason": None if executable else ("not_daily_selected" if not selected else "missing_entry_or_stop_or_liquidity"),
                "execution_tier": "initial_probe" if executable else "watch",
                "initial_probe_eligible": executable,
                "initial_probe_block_reason": None if executable else ("not_daily_selected" if not selected else "missing_entry_or_stop_or_liquidity"),
                "phase12e_compatibility_flag": executable,
                "raw_signal_source": "live_phase12e_old_saturation_cap_v2_selector" if selected else row.get("raw_signal_source"),
                "initial_position_pct": INITIAL_POSITION_PCT if selected else row.get("initial_position_pct"),
                "position_cap_pct": INITIAL_POSITION_PCT if selected else row.get("position_cap_pct"),
                "active_factor_values": active,
            }
        )
        if selected:
            output.append(row)
    return output


def _entry_ready(row: dict[str, Any]) -> bool:
    liquidity = _float(row.get("liquidity_score"))
    return row.get("entry_price") is not None and row.get("stop_price") is not None and liquidity is not None and liquidity >= 45.0


def _state(row: dict[str, Any]) -> str | None:
    return str(row.get("short_horizon_state") or (row.get("tier_payload") or {}).get("short_horizon_state") or "") or None


def _score(row: dict[str, Any]) -> float | None:
    return _float(row.get("short_horizon_score") or (row.get("tier_payload") or {}).get("short_horizon_score"))


def _active_values(row: dict[str, Any]) -> dict[str, Any]:
    active = dict(row.get("active_factor_values") or {})
    unified = row.get("unified_score_payload") if isinstance(row.get("unified_score_payload"), dict) else {}
    active.setdefault("momentum", unified.get("momentum_3d_score") or unified.get("momentum_score"))
    active.setdefault("relative_strength", active.get("rs_score") or unified.get("rs_score"))
    active.setdefault("flow_score", unified.get("flow_score") or unified.get("sector_flow_score"))
    active.setdefault("liquidity", row.get("liquidity_score") or unified.get("liquidity_score"))
    active.setdefault("volatility_score", unified.get("volatility_score"))
    return active


def _is_saturated(row: dict[str, Any]) -> bool:
    active = _active_values(row)
    rotation = _float(active.get("rotation_alignment"))
    momentum = _float(active.get("momentum"))
    relative_strength = _float(active.get("relative_strength") or active.get("rs_score"))
    if rotation is None or momentum is None or relative_strength is None:
        return False
    return rotation >= 95.0 and momentum >= 99.0 and relative_strength >= 99.0


def _float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _suffix(value: Any) -> str:
    text = str(value or "")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text.replace("-", "").replace(":", "").replace("+", "").replace("T", "_")[-12:] or "unknown"
    return parsed.astimezone(timezone.utc).strftime("%H%M%S%f")


if __name__ == "__main__":
    raise SystemExit(main())
