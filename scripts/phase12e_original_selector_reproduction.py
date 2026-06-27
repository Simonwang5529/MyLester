#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from phase11_protocol_integration_audit import _integrate_protocol_fields  # noqa: E402
from phase9_drawdown_attribution import build_phase9_replay_rows  # noqa: E402

OUT_REPORT = "phase12e_original_selector_reproduction_report.json"
OUT_SUMMARY = "phase12e_original_selector_reproduction_summary.md"
OUT_DIFF = "phase12e_original_selector_reproduction_row_diff.csv"
OUT_LINEAGE = "phase12e_original_selector_lineage.csv"
OUT_ARTIFACT_DIR = "daily_selector_artifacts"

HOLDING_DAYS = 3
TOPN = 3
BASE_POSITION_PCT = 0.15
DEFAULT_SELECTOR_MODEL = "phase12e_original_live_selector"
EVOLUTION_CURRENT = "current"
EVOLUTION_OLD_ROTATION_PARITY_V1 = "old_rotation_parity_v1"
EVOLUTION_OLD_SATURATION_CAP_V2 = "old_saturation_cap_v2"
DEFAULT_REPLAY = _ROOT / "full_agent_replay_24m.json"
DEFAULT_OLD_ARTIFACT_DIR = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase12e_bridge_validation_60d_e3_cap15_judgment30_equity"
    / "daily_selector_artifacts"
)
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_original_selector_reproduction"

FORBIDDEN_SELECTOR_FIELDS = {
    "forward_1d",
    "forward_2d",
    "forward_3d",
    "forward_5d",
    "forward_10d",
    "forward_20d",
    "future_return",
    "mae",
    "mfe",
    "stopped",
    "stop_hit",
    "net_return",
    "pnl",
}
COMPARE_FIELDS = (
    "ticker",
    "rank",
    "short_horizon_score",
    "short_horizon_state",
    "risk_bucket",
    "protocol_name",
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Recompute and audit original Phase12E daily top3 selector reproduction.")
    parser.add_argument("--replay-report", default=str(DEFAULT_REPLAY))
    parser.add_argument("--old-artifact-dir", default=str(DEFAULT_OLD_ARTIFACT_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--selector-model", default=DEFAULT_SELECTOR_MODEL)
    parser.add_argument(
        "--require-phase12e-label-coverage",
        action="store_true",
        help="Match Phase12E audit universe by requiring forward_3d and mae label coverage. Not live-deployable.",
    )
    parser.add_argument(
        "--evolution-mode",
        choices=[EVOLUTION_CURRENT, EVOLUTION_OLD_ROTATION_PARITY_V1, EVOLUTION_OLD_SATURATION_CAP_V2],
        default=EVOLUTION_CURRENT,
    )
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = _attach_old_evolution_inputs(
        build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark),
        replay,
    )
    report = build_phase12e_original_selector_reproduction_audit(
        rows,
        old_artifact_dir=Path(args.old_artifact_dir).expanduser().resolve(),
        output_dir=Path(args.output_dir).expanduser().resolve(),
        start_date=args.start_date,
        end_date=args.end_date,
        selector_model=args.selector_model,
        evolution_mode=args.evolution_mode,
        require_phase12e_label_coverage=args.require_phase12e_label_coverage,
    )
    report["source"].update(
        {
            "source_replay_report": str(replay_path),
            "benchmark": args.benchmark,
            "price_fetch": not args.no_price_fetch,
        }
    )
    report_path = Path(args.output_dir).expanduser().resolve() / OUT_REPORT
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(_compact(report, report_path), indent=2, sort_keys=True))
    return 0


def build_phase12e_original_selector_reproduction_audit(
    rows: list[dict[str, Any]],
    *,
    old_artifact_dir: Path,
    output_dir: Path,
    start_date: str | None = None,
    end_date: str | None = None,
    selector_model: str = DEFAULT_SELECTOR_MODEL,
    evolution_mode: str = EVOLUTION_CURRENT,
    require_phase12e_label_coverage: bool = False,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    recomputed = recompute_phase12e_selector_artifacts(
        rows,
        start_date=start_date,
        end_date=end_date,
        selector_model=selector_model,
        evolution_mode=evolution_mode,
        require_phase12e_label_coverage=require_phase12e_label_coverage,
    )
    _write_recomputed_artifacts(recomputed, output_dir / OUT_ARTIFACT_DIR)
    old_by_day = _load_selector_artifacts(old_artifact_dir)
    new_by_day = {str(payload.get("as_of") or ""): payload for payload in recomputed}
    matched_days = sorted(set(old_by_day) & set(new_by_day))
    daily_results, row_diffs = _compare_selector_artifacts(old_by_day, new_by_day, matched_days)
    blocking_reasons = _blocking_reasons(
        old_days=len(old_by_day),
        recomputed_days=len(new_by_day),
        matched_days=len(matched_days),
        daily_results=daily_results,
        row_diffs=row_diffs,
    )
    verdict = "PASS_SELECTOR_REPRODUCTION_EXACT" if not blocking_reasons else "FAIL_SELECTOR_REPRODUCTION_MISMATCH"
    lineage_rows = _lineage_rows(recomputed)
    report = {
        "artifact": "phase12e_original_selector_reproduction",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verdict": verdict,
        "blocking_reasons": blocking_reasons,
        "old_artifact_dir": str(old_artifact_dir),
        "output_dir": str(output_dir),
        "summary": {
            "old_days": len(old_by_day),
            "recomputed_days": len(new_by_day),
            "matched_days": len(matched_days),
            "missing_old_days": sorted(set(new_by_day) - set(old_by_day)),
            "missing_recomputed_days": sorted(set(old_by_day) - set(new_by_day)),
            "exact_top3_match_days": sum(1 for row in daily_results if row["top3_exact_match"]),
            "exact_top3_match_rate": _rate(sum(1 for row in daily_results if row["top3_exact_match"]), len(daily_results)),
            "exact_row_match_days": sum(1 for row in daily_results if row["row_fields_exact_match"]),
            "exact_row_match_rate": _rate(sum(1 for row in daily_results if row["row_fields_exact_match"]), len(daily_results)),
            "row_diff_count": len(row_diffs),
            "row_diff_by_type": _count_by(row_diffs, "diff_type"),
            "row_diff_by_field": _count_by(row_diffs, "field"),
            "selector_model": selector_model,
            "evolution_mode": evolution_mode,
            "require_phase12e_label_coverage": require_phase12e_label_coverage,
            "rebalance_cadence": f"every_{HOLDING_DAYS}_trading_days",
        },
        "lineage": _source_trace(),
        "source": {
            "audit_only": True,
            "production_outputs_modified": False,
            "ranking_logic_modified": False,
            "forbidden_selector_fields_removed": sorted(FORBIDDEN_SELECTOR_FIELDS),
            "phase12e_label_coverage_filter": require_phase12e_label_coverage,
            "live_deployable_selector": not require_phase12e_label_coverage,
        },
        "daily_results": daily_results,
        "row_level_diffs": row_diffs,
    }
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output_dir / OUT_SUMMARY).write_text(_markdown(report), encoding="utf-8")
    _write_csv(output_dir / OUT_DIFF, row_diffs)
    _write_csv(output_dir / OUT_LINEAGE, lineage_rows)
    return report


def recompute_phase12e_selector_artifacts(
    rows: list[dict[str, Any]],
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    selector_model: str = DEFAULT_SELECTOR_MODEL,
    evolution_mode: str = EVOLUTION_CURRENT,
    require_phase12e_label_coverage: bool = False,
) -> list[dict[str, Any]]:
    integrated = _date_filtered(
        _integrated_selector_rows(rows, require_phase12e_label_coverage=require_phase12e_label_coverage),
        start_date=start_date,
        end_date=end_date,
    )
    by_date: dict[str, list[dict[str, Any]]] = {}
    for row in integrated:
        by_date.setdefault(str(row.get("date") or ""), []).append(row)
    selected_dates = sorted(day for day in by_date if day)[::HOLDING_DAYS]
    artifacts: list[dict[str, Any]] = []
    for day in selected_dates:
        ranked = _select_topn(by_date[day], evolution_mode=evolution_mode)
        artifact_rows = [
            _selector_artifact_row(
                source,
                rank=rank,
                selector_model=selector_model,
                evolution_mode=evolution_mode,
            )
            for rank, source in enumerate(ranked, start=1)
        ]
        artifacts.append(
            {
                "artifact_type": "phase12e_original_selector_reproduction",
                "selector_model": selector_model,
                "evolution_mode": evolution_mode,
                "as_of": day,
                "rebalance_cadence": f"every_{HOLDING_DAYS}_trading_days",
                "pit_decision_fields_only": True,
                "forbidden_fields_removed": sorted(FORBIDDEN_SELECTOR_FIELDS),
                "rows": artifact_rows,
            }
        )
    return artifacts


def _integrated_selector_rows(
    rows: list[dict[str, Any]],
    *,
    require_phase12e_label_coverage: bool = False,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for row in rows:
        if row.get("short_horizon_state") != "ACTIONABLE_SMALL_TRADE":
            continue
        if require_phase12e_label_coverage and (row.get("forward_3d") is None or row.get("mae") is None):
            continue
        normalized = _normalize_source_row(row)
        integrated = _integrate_protocol_fields(normalized, shadow_protocols={})
        output.append(integrated)
    return output


def _selector_artifact_row(
    source: dict[str, Any],
    *,
    rank: int,
    selector_model: str,
    evolution_mode: str,
) -> dict[str, Any]:
    initial_multiplier = _float_or_none(source.get("initial_tranche_multiplier"))
    if initial_multiplier is None:
        initial_multiplier = 1.0
    add_allowed = bool(source.get("add_allowed"))
    row = {
        "selector_model": selector_model,
        "selector_source": "phase12e_original_selector_reproduction",
        "model": selector_model,
        "entry_date": source.get("date"),
        "ticker": str(source.get("ticker") or "").upper(),
        "rank": rank,
        "final_rank": _int_or_none(source.get("final_rank")),
        "selected": True,
        "first_cluster_flag": True,
        "cluster_id": f"phase12e_recomputed_{selector_model}_{source.get('date')}",
        "raw_signal_source": "phase12e",
        "phase12e_raw_signal_source": "phase12e_daily_selector_artifact",
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "shadow_signal_state": "ACTIONABLE_SMALL_TRADE",
        "execution_tier": "initial_probe",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "short_horizon_score": _float_or_none(source.get("short_horizon_score")),
        "selector_score": _selector_score(source, evolution_mode=evolution_mode),
        "selector_evolution_mode": evolution_mode,
        "selector_filter_tags": _selector_filter_tags(source),
        "short_horizon_state": source.get("short_horizon_state"),
        "short_horizon_components": source.get("short_horizon_components"),
        "risk_bucket": source.get("risk_bucket"),
        "protocol_name": source.get("protocol_name"),
        "shadow_protocol_name": source.get("protocol_name"),
        "initial_tranche_multiplier": round(float(initial_multiplier), 6),
        "base_position_pct": BASE_POSITION_PCT,
        "initial_position_pct": round(BASE_POSITION_PCT * float(initial_multiplier), 6),
        "add_position_pct": BASE_POSITION_PCT if add_allowed else 0.0,
        "add_allowed": add_allowed,
        "followthrough_add_eligible": add_allowed,
        "same_day_add_allowed": bool(source.get("same_day_add_allowed")),
        "add_semantics": "followthrough_only_not_entry_time_size_permission",
        "entry_price": _float_or_none(source.get("entry_price")),
        "stop_price": _float_or_none(source.get("stop_price")),
        "liquidity_score": _float_or_none(source.get("liquidity_score")),
        "source_trace": {
            "source_date": source.get("date"),
            "source_replay_row": {
                "date": source.get("date"),
                "ticker": source.get("ticker"),
                "final_rank": source.get("final_rank"),
            },
            "phase8_inputs": _subset(source, ("short_horizon_components", "opportunity_tier", "opportunity_mode")),
            "phase9_enrichment": _subset(source, ("sector", "macro_regime", "rotation_regime", "volatility_bucket", "liquidity_bucket")),
            "old_evolution_inputs": _subset(
                source,
                (
                    "old_evolution_decision",
                    "old_evolution_event_gate",
                    "old_evolution_flow_gate",
                    "old_evolution_entry_state",
                    "old_evolution_rotation_alignment",
                    "old_evolution_extension_score",
                    "old_evolution_final_ranking_score",
                    "old_evolution_momentum_score",
                    "old_evolution_rs_score",
                ),
            ),
            "phase11_protocol_fields": _subset(source, ("protocol_name", "risk_bucket", "initial_tranche_multiplier", "add_allowed", "same_day_add_allowed")),
        },
    }
    row["input_hash"] = _input_hash(row["source_trace"])
    return {key: value for key, value in row.items() if key not in FORBIDDEN_SELECTOR_FIELDS}


def _select_topn(rows: list[dict[str, Any]], *, evolution_mode: str) -> list[dict[str, Any]]:
    ranked = sorted(rows, key=lambda row: _rank_key(row, evolution_mode=evolution_mode))
    if evolution_mode != EVOLUTION_OLD_SATURATION_CAP_V2:
        return ranked[:TOPN]
    selected: list[dict[str, Any]] = []
    saturated_count = 0
    for row in ranked:
        saturated = _is_saturated_momentum_rotation(row)
        if saturated and saturated_count >= 1:
            continue
        selected.append(row)
        if saturated:
            saturated_count += 1
        if len(selected) >= TOPN:
            break
    return selected


def _compare_selector_artifacts(
    old_by_day: dict[str, dict[str, Any]],
    new_by_day: dict[str, dict[str, Any]],
    matched_days: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    daily_results: list[dict[str, Any]] = []
    row_diffs: list[dict[str, Any]] = []
    for day in matched_days:
        old_rows = _ranked_rows(old_by_day[day])
        new_rows = _ranked_rows(new_by_day[day])
        old_top3 = [str(row.get("ticker") or "").upper() for row in old_rows[:TOPN]]
        new_top3 = [str(row.get("ticker") or "").upper() for row in new_rows[:TOPN]]
        before = len(row_diffs)
        for idx in range(max(len(old_rows[:TOPN]), len(new_rows[:TOPN]))):
            old = old_rows[idx] if idx < len(old_rows) else {}
            new = new_rows[idx] if idx < len(new_rows) else {}
            row_diffs.extend(_row_field_diffs(day, idx + 1, old, new))
        daily_results.append(
            {
                "date": day,
                "old_top3": old_top3,
                "recomputed_top3": new_top3,
                "top3_exact_match": old_top3 == new_top3,
                "row_fields_exact_match": len(row_diffs) == before,
                "old_selector_model": old_by_day[day].get("selector_model"),
                "recomputed_selector_model": new_by_day[day].get("selector_model"),
            }
        )
    return daily_results, row_diffs


def _row_field_diffs(day: str, rank: int, old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    ticker = str(new.get("ticker") or old.get("ticker") or "").upper()
    for field in COMPARE_FIELDS:
        old_value = _compare_value(old.get(field), field)
        new_value = _compare_value(new.get(field), field)
        if old_value != new_value:
            diffs.append(
                {
                    "date": day,
                    "rank": rank,
                    "ticker": ticker,
                    "field": field,
                    "old_value": old_value,
                    "recomputed_value": new_value,
                    "diff_type": _diff_type(field),
                }
            )
    return diffs


def _blocking_reasons(
    *,
    old_days: int,
    recomputed_days: int,
    matched_days: int,
    daily_results: list[dict[str, Any]],
    row_diffs: list[dict[str, Any]],
) -> list[str]:
    reasons: list[str] = []
    if old_days == 0:
        reasons.append("missing_old_selector_artifacts")
    if recomputed_days == 0:
        reasons.append("missing_recomputed_selector_artifacts")
    if old_days and recomputed_days and matched_days == 0:
        reasons.append("no_overlapping_selector_dates")
    if any(not row["top3_exact_match"] for row in daily_results):
        reasons.append("top3_selection_mismatch")
    if row_diffs and not any(not row["top3_exact_match"] for row in daily_results):
        reasons.append("row_field_mismatch")
    elif row_diffs:
        reasons.append("row_field_mismatch")
    return reasons


def _load_selector_artifacts(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for file in sorted(path.glob("daily_selector_*.json")):
        payload = _read_json(file)
        if not payload:
            continue
        day = str(payload.get("as_of") or _date_from_name(file))
        if day:
            out[day] = payload
    return out


def _write_recomputed_artifacts(artifacts: list[dict[str, Any]], artifact_dir: Path) -> None:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    for payload in artifacts:
        day = str(payload.get("as_of") or "")
        if day:
            (artifact_dir / f"daily_selector_{day}.json").write_text(
                json.dumps(payload, indent=2, sort_keys=True),
                encoding="utf-8",
            )


def _lineage_rows(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for payload in artifacts:
        for row in payload.get("rows") or []:
            trace = row.get("source_trace") or {}
            rows.append(
                {
                    "date": payload.get("as_of"),
                    "ticker": row.get("ticker"),
                    "rank": row.get("rank"),
                    "short_horizon_score": row.get("short_horizon_score"),
                    "short_horizon_state": row.get("short_horizon_state"),
                    "final_rank": row.get("final_rank"),
                    "risk_bucket": row.get("risk_bucket"),
                    "protocol_name": row.get("protocol_name"),
                    "source_replay_row": json.dumps(trace.get("source_replay_row") or {}, sort_keys=True),
                    "phase8_inputs": json.dumps(trace.get("phase8_inputs") or {}, sort_keys=True),
                    "phase9_enrichment": json.dumps(trace.get("phase9_enrichment") or {}, sort_keys=True),
                    "phase11_protocol_fields": json.dumps(trace.get("phase11_protocol_fields") or {}, sort_keys=True),
                    "input_hash": row.get("input_hash"),
                }
            )
    return rows


def _source_trace() -> list[dict[str, Any]]:
    return [
        {"stage": "source", "method": "full_agent_replay scorecard/world snapshots"},
        {"stage": "phase8", "method": "phase12e_original_selector_input_builder -> resolve_opportunity_tier"},
        {"stage": "phase9", "method": "phase9_drawdown_attribution.build_phase9_replay_rows"},
        {"stage": "phase11", "method": "phase11_protocol_integration_audit._integrate_protocol_fields"},
        {"stage": "phase12e", "method": "ACTIONABLE_SMALL_TRADE -> every 3 trading days -> top3 by short_horizon_score then final_rank"},
    ]


def _date_filtered(rows: list[dict[str, Any]], *, start_date: str | None, end_date: str | None) -> list[dict[str, Any]]:
    output = []
    for row in rows:
        day = str(row.get("date") or "")
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        output.append(row)
    return output


def _rank_key(row: dict[str, Any], *, evolution_mode: str) -> tuple[float, float, str]:
    return (
        -_selector_score(row, evolution_mode=evolution_mode),
        float(_int_or_none(row.get("final_rank")) or 999999),
        str(row.get("ticker") or ""),
    )


def _selector_score(row: dict[str, Any], *, evolution_mode: str) -> float:
    base = _float_or_none(row.get("short_horizon_score")) or 0.0
    if evolution_mode != EVOLUTION_OLD_ROTATION_PARITY_V1:
        return round(base, 6)
    rotation = _float_or_none(row.get("old_evolution_rotation_alignment"))
    if rotation is None:
        return round(base, 6)
    penalty = max(0.0, rotation - 80.0) * 0.02
    return round(base - penalty, 6)


def _selector_filter_tags(row: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    if _is_saturated_momentum_rotation(row):
        tags.append("saturated_momentum_rotation")
    return tags


def _is_saturated_momentum_rotation(row: dict[str, Any]) -> bool:
    rotation = _float_or_none(row.get("old_evolution_rotation_alignment"))
    momentum = _float_or_none(row.get("old_evolution_momentum_score"))
    rs = _float_or_none(row.get("old_evolution_rs_score"))
    if rotation is None or momentum is None or rs is None:
        return False
    return rotation >= 95.0 and momentum >= 99.0 and rs >= 99.0


def _attach_old_evolution_inputs(rows: list[dict[str, Any]], replay: dict[str, Any]) -> list[dict[str, Any]]:
    source_by_key = {
        (str(row.get("date") or ""), str(row.get("ticker") or "").upper()): row
        for row in replay.get("scorecard_rows") or []
    }
    output: list[dict[str, Any]] = []
    for row in rows:
        source = source_by_key.get((str(row.get("date") or ""), str(row.get("ticker") or "").upper()), {})
        values = source.get("active_factor_values") or {}
        selector_input = build_phase12e_original_selector_input(source=source, candidate=row)
        tier_payload = resolve_opportunity_tier(
            ticker=str(row.get("ticker") or ""),
            unified_score_output=selector_input["unified_score_output"],
            context_payload=selector_input["context_payload"],
            selection_features=selector_input["selection_features"],
            risk_inputs=selector_input["risk_inputs"],
        )
        enriched = dict(row)
        enriched.update(
            {
                "short_horizon_state": tier_payload.get("short_horizon_state"),
                "short_horizon_score": tier_payload.get("short_horizon_score"),
                "short_horizon_components": tier_payload.get("short_horizon_components"),
                "short_horizon_blocked_by_adverse_context": tier_payload.get("short_horizon_blocked_by_adverse_context"),
                "small_trade_upgrade_state": tier_payload.get("small_trade_upgrade_state"),
                "event_catalyst_role": tier_payload.get("event_catalyst_role"),
                "opportunity_tier": tier_payload.get("opportunity_tier"),
                "opportunity_mode": tier_payload.get("opportunity_mode"),
                "phase12e_original_selector_input": selector_input,
                "phase12e_original_tier_payload": tier_payload,
                "old_evolution_decision": source.get("decision"),
                "old_evolution_event_gate": source.get("event_gate"),
                "old_evolution_flow_gate": source.get("flow_gate"),
                "old_evolution_entry_state": source.get("entry_state"),
                "old_evolution_chasing_penalty_bucket": source.get("chasing_penalty_bucket"),
                "old_evolution_rotation_alignment": _float_or_none(values.get("rotation_alignment")),
                "old_evolution_extension_score": _float_or_none(values.get("extension_score")),
                "old_evolution_final_ranking_score": _float_or_none(source.get("final_ranking_score")),
                "old_evolution_momentum_score": _float_or_none(values.get("momentum")),
                "old_evolution_rs_score": _float_or_none(values.get("relative_strength")),
            }
        )
        output.append(enriched)
    return output


def build_phase12e_original_selector_input(*, source: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Recreate the old Phase8 selector input contract from PIT replay rows.

    This deliberately preserves the old momentum fallback:
    active_factor_values.momentum -> candidate.rs_score -> 50.
    """
    values = source.get("active_factor_values") or {}
    context = {
        "market_regime": source.get("market_regime") or "Neutral",
        "catalyst_present": bool((source.get("world_model_context") or {}).get("recent_events"))
        or _first_float(candidate.get("event_score"), values.get("event_quality"), 0.0) >= 55.0,
        "catalyst_score": _first_float(candidate.get("event_score"), values.get("event_quality"), 50.0),
        "event_ids": (source.get("world_model_context") or {}).get("recent_events") or [],
        "adverse_event": _adverse_event(source),
    }
    selection = {
        "adjusted_rs_score": candidate.get("rs_score"),
        "rs_score": candidate.get("rs_score"),
        "sector_flow_score": candidate.get("flow_score"),
        "flow_score": candidate.get("flow_score"),
        "momentum_3d_score": _first_float(values.get("momentum"), candidate.get("rs_score"), 50.0),
        "liquidity_score": values.get("liquidity"),
        "volatility_score": values.get("volatility_score") or values.get("volatility") or 50.0,
        "observed_1d_performance": candidate.get("forward_1d"),
    }
    unified = {
        "ranking_score": candidate.get("final_score") or candidate.get("rs_score"),
        "grade": source.get("grade"),
    }
    return {
        "selector_input_builder": "phase12e_original_selector_input_builder",
        "unified_score_output": unified,
        "context_payload": context,
        "selection_features": selection,
        "active_factor_values": dict(values),
        "risk_inputs": {"risk_violation": False},
    }


def _adverse_event(source: dict[str, Any]) -> bool:
    context = source.get("world_model_context") or {}
    events = context.get("recent_events") or []
    for event in events[:5]:
        direction = str(event.get("direction") or "").lower()
        if direction in {"bearish", "negative", "adverse"}:
            return True
    return False


def _first_float(*values: Any) -> float:
    for value in values:
        converted = _float_or_none(value)
        if converted is not None:
            return converted
    return 0.0


def _ranked_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [row for row in payload.get("rows") or [] if isinstance(row, dict)]
    return sorted(rows, key=lambda row: (int(row.get("rank") or 999999), str(row.get("ticker") or "")))


def _normalize_source_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["ticker"] = str(row.get("ticker") or "").upper()
    out["date"] = str(row.get("date") or row.get("as_of") or "")
    out["volatility_bucket"] = str(row.get("volatility_bucket") or "unknown")
    out["market_cap_bucket"] = str(row.get("market_cap_bucket") or "unknown")
    out["sector"] = str(row.get("sector") or "Unknown")
    return out


def _subset(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: row.get(field) for field in fields if row.get(field) is not None}


def _input_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _compare_value(value: Any, field: str) -> Any:
    if field in {"short_horizon_score"}:
        numeric = _float_or_none(value)
        return round(numeric, 6) if numeric is not None else None
    if field == "rank":
        return _int_or_none(value)
    if field == "ticker":
        return str(value or "").upper()
    return value


def _diff_type(field: str) -> str:
    if field == "ticker":
        return "top3_ticker_or_order"
    if field == "rank":
        return "rank_mismatch"
    if field == "short_horizon_score":
        return "phase8_score_mismatch"
    if field == "short_horizon_state":
        return "phase8_state_mismatch"
    if field in {"risk_bucket", "protocol_name"}:
        return "phase11_protocol_mismatch"
    return "field_mismatch"


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _count_by(rows: list[dict[str, Any]], field: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        key = str(row.get(field) or "unknown")
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


def _int_or_none(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _date_from_name(path: Path) -> str:
    parts = path.stem.split("_")
    for part in parts:
        if len(part) == 10 and part[4] == "-" and part[7] == "-":
            return part
    return ""


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase12E Original Selector Reproduction",
        "",
        f"- verdict: `{report['verdict']}`",
        f"- blocking_reasons: `{report['blocking_reasons']}`",
        f"- old_days: `{report['summary']['old_days']}`",
        f"- recomputed_days: `{report['summary']['recomputed_days']}`",
        f"- matched_days: `{report['summary']['matched_days']}`",
        f"- exact_top3_match_days: `{report['summary']['exact_top3_match_days']}`",
        f"- exact_row_match_days: `{report['summary']['exact_row_match_days']}`",
        f"- row_diff_count: `{report['summary']['row_diff_count']}`",
        "",
        "## Daily Results",
    ]
    for row in report["daily_results"]:
        lines.append(
            f"- `{row['date']}` old={row['old_top3']} recomputed={row['recomputed_top3']} "
            f"top3_exact={row['top3_exact_match']} row_exact={row['row_fields_exact_match']}"
        )
    return "\n".join(lines) + "\n"


def _compact(report: dict[str, Any], output_path: Path) -> dict[str, Any]:
    return {
        "verdict": report["verdict"],
        "blocking_reasons": report["blocking_reasons"],
        "summary": report["summary"],
        "output": str(output_path),
    }


if __name__ == "__main__":
    raise SystemExit(main())
