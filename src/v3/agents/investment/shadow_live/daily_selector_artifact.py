from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

FORBIDDEN_DECISION_FIELDS = (
    "forward_1d",
    "forward_2d",
    "forward_3d",
    "forward_5d",
    "forward_10d",
    "forward_20d",
    "future_return",
    "net_return",
    "mae",
    "mfe",
    "stopped",
    "pnl",
)


def write_live_daily_selector_artifact(
    candidate_result: dict[str, Any],
    output_dir: str | Path,
    *,
    generated_at: datetime | None = None,
    selector_model: str = "phase13_shadow_live_first_cluster",
) -> Path:
    generated_ts = _utc(generated_at or datetime.now(timezone.utc))
    trading_date = _market_date(generated_ts)
    rows = [
        _selector_row(row)
        for row in candidate_result.get("candidates", [])
        if isinstance(row, dict) and row.get("ticker")
    ]
    skipped = [
        _sanitize_row(row)
        for row in candidate_result.get("skipped_preview", [])
        if isinstance(row, dict)
    ]
    selection_trace = [
        _sanitize_row(row)
        for row in candidate_result.get("selection_trace", [])
        if isinstance(row, dict)
    ]
    payload = {
        "artifact_type": "phase13_live_daily_selector",
        "selector_model": selector_model,
        "selector_mode": candidate_result.get("selector_mode") or selector_model,
        "as_of": trading_date,
        "generated_at": generated_ts.isoformat(),
        "source": candidate_result.get("source") or "opportunity_candidate_snapshots",
        "pit_decision_fields_only": True,
        "forbidden_fields_removed": list(FORBIDDEN_DECISION_FIELDS),
        "stored_rows": candidate_result.get("stored_rows"),
        "candidate_count": candidate_result.get("candidate_count", len(rows)),
        "skipped_count": candidate_result.get("skipped_count", len(skipped)),
        "selection_trace_count": len(selection_trace),
        "selection_trace_schema": "selector_supply_trace_v1",
        "selector_lock": _sanitize_selector_lock(candidate_result.get("selector_lock")),
        "rows": sorted(rows, key=lambda row: (int(row.get("rank") or 999999), str(row.get("ticker") or ""))),
        "skipped_preview": skipped,
        "selection_trace": sorted(
            selection_trace,
            key=lambda row: (int(row.get("rank") or 999999), str(row.get("ticker") or "")),
        ),
    }
    artifact_dir = Path(output_dir) / "daily_selector_artifacts"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    path = artifact_dir / f"daily_selector_{trading_date}.json"
    snapshot_dir = artifact_dir / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = snapshot_dir / f"daily_selector_{trading_date}_{_snapshot_suffix(generated_ts)}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    snapshot_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    latest = Path(output_dir) / "latest_daily_selector_artifact.json"
    latest.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


def latest_live_daily_selector_artifact(output_dir: str | Path) -> dict[str, Any] | None:
    path = Path(output_dir) / "latest_daily_selector_artifact.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _selector_row(row: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "ticker",
        "rank",
        "rank_overall",
        "first_cluster_flag",
        "cluster_id",
        "theme_cluster_pass",
        "theme_cluster_score",
        "theme_cluster_reason",
        "setup_family",
        "setup_subtype",
        "setup_quality_score",
        "setup_quality_components",
        "score_role",
        "selector_alpha_status",
        "setup_maturity_label",
        "setup_maturity_stage",
        "setup_maturity_as_of",
        "setup_maturity_source",
        "leader_filter_pass",
        "leader_filter_status",
        "leader_filter_score",
        "leader_filter_reasons",
        "leader_filter_components",
        "leader_filter_role",
        "leader_filter_alpha_status",
        "daily_selected",
        "daily_eligible",
        "signal_state",
        "protocol_name",
        "mapping_rule",
        "mapping_block_reason",
        "execution_tier",
        "deployment_class",
        "deployment_block_reason",
        "initial_probe_eligible",
        "initial_probe_block_reason",
        "score",
        "selector_rank",
        "short_horizon_score",
        "short_horizon_state",
        "short_horizon_components",
        "opportunity_mode",
        "opportunity_tier",
        "context_payload",
        "world_model_context",
        "selection_features",
        "active_factor_values",
        "risk_inputs",
        "tier_payload",
        "unified_score_payload",
        "phase8_live_selector_payload",
        "selector_score",
        "selection_score_v2",
        "selector_raw_score",
        "selector_recent_deterioration_penalty",
        "selector_row_as_of",
        "selector_row_fresh",
        "selector_freshness_block_reason",
        "selector_evolution_mode",
        "selector_filter_tags",
        "raw_signal_source",
        "risk_bucket",
        "sector_bucket",
        "liquidity_score",
        "sector_flow_label",
        "entry_price",
        "stop_price",
        "decision_stage",
        "entry_state",
        "session_state",
        "universe_tier",
        "core_layer",
        "top3_eligible",
        "actionable_eligible",
        "paper_trade_eligible",
        "watch_only",
        "core_deployable_eligible",
        "initial_position_pct",
        "add_position_pct",
        "followthrough_add_eligible",
        "followthrough_block_reason",
        "phase12e_compatibility_flag",
        "raw_scan_hit_today",
        "scan_selected_today",
        "fresh_scorecard_row",
        "setup_source",
        "setup_source_as_of",
        "selector_lock_selected_at",
        "selector_lock_review_window_trading_days",
        "selector_lock_original_rank",
        "selector_lock_original_grade",
        "selector_lock_original_action",
    }
    clean = {key: row.get(key) for key in sorted(allowed) if key in row}
    sector_flow_score = _sector_flow_score_from_row(row)
    if sector_flow_score is not None:
        clean["sector_bucket"] = _sector_bucket_from_score(sector_flow_score)
        clean["sector_flow_label"] = _sector_flow_label(sector_flow_score)
    else:
        clean["sector_bucket"] = None
        clean["sector_flow_label"] = None
    clean["selector_source"] = "phase13_live_daily_selector_artifact"
    return clean


def _sanitize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        str(key): value
        for key, value in row.items()
        if str(key) not in FORBIDDEN_DECISION_FIELDS
    }


def _sanitize_selector_lock(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    allowed = {
        "source",
        "active",
        "selector_mode",
        "rebalance_date",
        "selected_symbols",
        "daily_scan_symbols",
        "retained_symbols",
        "expired_symbols",
        "lock_days",
        "review_policy",
        "symbols",
    }
    clean = {
        str(key): value.get(key)
        for key in sorted(allowed)
        if key in value and str(key) not in FORBIDDEN_DECISION_FIELDS
    }
    symbols = clean.get("symbols")
    if isinstance(symbols, dict):
        clean["symbols"] = {
            str(ticker): {
                str(field): field_value
                for field, field_value in window.items()
                if str(field) not in FORBIDDEN_DECISION_FIELDS
            }
            for ticker, window in symbols.items()
            if isinstance(window, dict)
        }
    return clean


def _sector_flow_score_from_row(row: dict[str, Any]) -> float | None:
    active_factor_values = row.get("active_factor_values")
    if isinstance(active_factor_values, dict):
        value = active_factor_values.get("sector_flow")
        if value is None:
            value = active_factor_values.get("flow_score")
        if value is None:
            value = active_factor_values.get("sector_flow_score")
        parsed = _float_or_none(value)
        if parsed is not None:
            return parsed

    selection_features = row.get("selection_features")
    if isinstance(selection_features, dict):
        value = selection_features.get("flow_score")
        if value is None:
            value = selection_features.get("sector_flow_score")
        if value is None:
            value = selection_features.get("sector_flow")
        parsed = _float_or_none(value)
        if parsed is not None:
            return parsed

    direct = row.get("sector_flow_score")
    parsed = _float_or_none(direct)
    if parsed is not None:
        return parsed

    return None


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _sector_flow_label(value: float) -> str:
    clipped = max(0.0, min(100.0, value))
    if clipped >= 80.0:
        return "LEADING"
    if clipped >= 60.0:
        return "IMPROVING"
    if clipped >= 40.0:
        return "NEUTRAL"
    if clipped >= 20.0:
        return "WEAKENING"
    return "LAGGING"


def _sector_bucket_from_score(value: float) -> str:
    clipped = max(0.0, min(100.0, value))
    if clipped >= 80.0:
        return "80-100"
    if clipped >= 60.0:
        return "60-79"
    if clipped >= 40.0:
        return "40-59"
    if clipped >= 20.0:
        return "20-39"
    return "0-19"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _market_date(value: datetime) -> str:
    return _utc(value).astimezone(ZoneInfo("America/New_York")).date().isoformat()


def _snapshot_suffix(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%H%M%S%f")
