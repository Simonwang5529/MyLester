#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.execution_qualification import qualify_execution  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from phase9_drawdown_attribution import build_phase9_replay_rows  # noqa: E402

OUT_REPORT = "phase11_protocol_integration_report.json"
OUT_SUMMARY = "phase11_protocol_integration_summary.md"
OUT_BUCKET = "phase11_protocol_bucket_results.csv"
OUT_FIELD = "phase11_protocol_field_validation.csv"

REQUIRED_PROTOCOL_FIELDS = [
    "protocol_name",
    "risk_bucket",
    "initial_tranche_multiplier",
    "add_allowed",
    "same_day_add_allowed",
    "invalidation_stop_type",
]
PROTOCOL_NAME = "risky_bucket_followthrough_protocol"
ADD_ALLOWED = "ADD_ALLOWED"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 11B risk protocol integration audit.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--shadow-output", default=None)
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--min-actionable-rows", type=int, default=30)
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    shadow_output = None
    if args.shadow_output:
        shadow_output = load_json(Path(args.shadow_output).expanduser().resolve())
    report = write_phase11_protocol_integration_outputs(
        rows,
        shadow_output=shadow_output,
        out_dir=out_dir,
        min_actionable_rows=args.min_actionable_rows,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "shadow_output": str(Path(args.shadow_output).expanduser().resolve()) if args.shadow_output else None,
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "broker_connected": False,
        "auto_ordering_enabled": False,
        "large_or_pyramid_enabled": False,
        "tier_1_or_tier_0_reenabled": False,
        "momentum_rs_flow_scoring_modified": False,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase11_protocol_integration_audit(
    rows: list[dict[str, Any]],
    *,
    shadow_output: dict[str, Any] | None = None,
    min_actionable_rows: int = 30,
) -> dict[str, Any]:
    actionable = [_normalize_row(row) for row in rows if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"]
    actionable = [row for row in actionable if row.get("forward_3d") is not None and row.get("mae") is not None]
    shadow_protocols = _shadow_protocol_map(shadow_output)
    integrated_rows = [_integrate_protocol_fields(row, shadow_protocols=shadow_protocols) for row in actionable]

    field_rows = [_field_validation_row(row) for row in integrated_rows]
    missing_required = sum(1 for row in field_rows if not row["field_complete"])
    assignment_errors = sum(1 for row in field_rows if row["assignment_error"])
    same_day_add_violations = sum(1 for row in field_rows if row["same_day_add_violation"])
    add_source_violations = sum(1 for row in field_rows if row["add_allowed_source_violation"])
    baseline = _baseline_metrics(integrated_rows)
    protocol = _protocol_adjusted_metrics(integrated_rows)
    protocol = _with_phase10_thresholds(protocol, baseline)
    bucket_results = _bucket_results(integrated_rows)
    add_allowed = _add_allowed_validation(integrated_rows)
    final_verdict = _final_verdict(
        integrated_rows,
        field_completeness_rate=(
            round(1.0 - missing_required / len(field_rows), 6) if field_rows else 0.0
        ),
        assignment_errors=assignment_errors,
        same_day_add_violations=same_day_add_violations,
        add_source_violations=add_source_violations,
        protocol=protocol,
        baseline=baseline,
        min_actionable_rows=min_actionable_rows,
    )
    return {
        "generated_from": "phase11b_risk_protocol_integration_audit",
        "objective": "Validate risky_bucket_followthrough_protocol integration in shadow execution and replay risk outcomes.",
        "input_row_count": len(rows),
        "actionable_row_count": len(integrated_rows),
        "field_validation": {
            "required_fields": REQUIRED_PROTOCOL_FIELDS,
            "field_completeness_rate": round(1.0 - missing_required / len(field_rows), 6) if field_rows else 0.0,
            "missing_required_field_count": missing_required,
        },
        "field_validation_rows": field_rows,
        "protocol_assignment_error_count": assignment_errors,
        "same_day_add_violation_count": same_day_add_violations,
        "add_allowed_source_violation_count": add_source_violations,
        "risk_improvement": {
            "baseline": baseline,
            "protocol_adjusted": protocol,
        },
        "bucket_results": bucket_results,
        "add_allowed_validation": add_allowed,
        "pass_criteria": {
            "field_completeness_rate": 1.0,
            "protocol_assignment_error_count": 0,
            "same_day_add_violation_count": 0,
            "alpha_retention_min": 0.70,
            "tail_loss_improvement_min": 0.25,
            "mae_improvement_min": 0.15,
            "trade_count_reduction_max": 0.40,
            "stop_hit_rate_must_decline": True,
        },
        "guardrails": {
            "broker_connected": False,
            "auto_ordering_enabled": False,
            "large_or_pyramid_enabled": False,
            "tier_1_or_tier_0_reenabled": False,
            "momentum_rs_flow_scoring_modified": False,
            "hard_filtered_very_high_volatility_or_small_cap": False,
        },
        "final_verdict": final_verdict,
    }


def write_phase11_protocol_integration_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    shadow_output: dict[str, Any] | None = None,
    min_actionable_rows: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase11_protocol_integration_audit(
        rows,
        shadow_output=shadow_output,
        min_actionable_rows=min_actionable_rows,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_BUCKET, report["bucket_results"])
    _write_csv(output_dir / OUT_FIELD, report["field_validation_rows"])
    return report


def _integrate_protocol_fields(
    row: dict[str, Any],
    *,
    shadow_protocols: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    integrated = dict(row)
    shadow = shadow_protocols.get((str(row.get("date") or ""), str(row.get("ticker") or "").upper()))
    if shadow:
        integrated.update({key: shadow.get(key) for key in REQUIRED_PROTOCOL_FIELDS if key in shadow})
    if all(field in integrated for field in REQUIRED_PROTOCOL_FIELDS):
        return integrated

    execution = qualify_execution(
        ticker=str(row.get("ticker") or "UNKNOWN"),
        as_of=str(row.get("date") or row.get("as_of") or ""),
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_mode": "DAILY_ACTIVE_PROFIT",
            "opportunity_mode_eligible": True,
            "short_horizon_state": row.get("short_horizon_state"),
            "small_trade_upgrade_state": row.get("small_trade_upgrade_state"),
            "volatility_bucket": row.get("volatility_bucket"),
            "market_cap_bucket": row.get("market_cap_bucket"),
            "sector": row.get("sector"),
            "position_permission": "SMALL",
            "max_position_pct": 0.0025,
        },
        execution_inputs={
            "planned_amount": 250.0,
            "allocation_planned_amount": 250.0,
            "entry_zone": {"type": "audit_replay"},
            "distance_to_upper_pct": 0.0,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.20,
            "opportunity_mode": "DAILY_ACTIVE_PROFIT",
            "opportunity_mode_eligible": True,
            "short_horizon_state": row.get("short_horizon_state"),
            "small_trade_upgrade_state": row.get("small_trade_upgrade_state"),
            "volatility_bucket": row.get("volatility_bucket"),
            "market_cap_bucket": row.get("market_cap_bucket"),
            "sector": row.get("sector"),
        },
    )
    integrated.update({field: execution.get(field) for field in REQUIRED_PROTOCOL_FIELDS})
    return integrated


def _shadow_protocol_map(shadow_output: dict[str, Any] | None) -> dict[tuple[str, str], dict[str, Any]]:
    if not shadow_output:
        return {}
    result: dict[tuple[str, str], dict[str, Any]] = {}
    as_of = str(shadow_output.get("as_of") or "")
    for candidate in shadow_output.get("candidates") or []:
        ticker = str(candidate.get("ticker") or "").upper()
        execution = candidate.get("execution_qualification_payload") or {}
        key = (str(candidate.get("date") or candidate.get("as_of") or as_of), ticker)
        result[key] = dict(execution)
    return result


def _field_validation_row(row: dict[str, Any]) -> dict[str, Any]:
    missing = [field for field in REQUIRED_PROTOCOL_FIELDS if row.get(field) is None]
    expected = _expected_protocol_assignment(row)
    assignment_error = any(row.get(key) != value for key, value in expected.items())
    add_allowed_expected = str(row.get("small_trade_upgrade_state") or "").upper() == ADD_ALLOWED
    return {
        "date": row.get("date"),
        "ticker": row.get("ticker"),
        "protocol_name": row.get("protocol_name"),
        "risk_bucket": row.get("risk_bucket"),
        "initial_tranche_multiplier": row.get("initial_tranche_multiplier"),
        "add_allowed": bool(row.get("add_allowed")),
        "same_day_add_allowed": bool(row.get("same_day_add_allowed")),
        "invalidation_stop_type": row.get("invalidation_stop_type"),
        "field_complete": not missing,
        "missing_fields": ",".join(missing),
        "expected_risk_bucket": expected["risk_bucket"],
        "expected_initial_tranche_multiplier": expected["initial_tranche_multiplier"],
        "assignment_error": assignment_error,
        "same_day_add_violation": bool(row.get("same_day_add_allowed")),
        "add_allowed_source_violation": bool(row.get("add_allowed")) != add_allowed_expected,
    }


def _expected_protocol_assignment(row: dict[str, Any]) -> dict[str, Any]:
    very_high = str(row.get("volatility_bucket") or "") == "very_high"
    small_cap = str(row.get("market_cap_bucket") or "") == "small_cap" or str(row.get("sector") or "") == "Small Cap"
    if very_high and small_cap:
        return {
            "risk_bucket": "very_high_volatility_small_cap",
            "initial_tranche_multiplier": 0.25,
        }
    if very_high:
        return {
            "risk_bucket": "very_high_volatility",
            "initial_tranche_multiplier": 0.33,
        }
    if small_cap:
        return {
            "risk_bucket": "small_cap",
            "initial_tranche_multiplier": 0.50,
        }
    return {
        "risk_bucket": "normal",
        "initial_tranche_multiplier": 1.0,
    }


def _baseline_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f3 = [_float(row.get("forward_3d")) for row in rows]
    f1 = [_float(row.get("forward_1d")) for row in rows]
    mae = [_float(row.get("mae")) for row in rows]
    mfe = [_float(row.get("mfe")) for row in rows]
    stops = [1.0 if bool(row.get("stop_hit")) else 0.0 for row in rows]
    return {
        "policy": "baseline_actionable_small_trade",
        "trade_count": len(rows),
        "exposure_weight_sum": float(len(rows)),
        "weighted_1d_alpha": _mean(f1),
        "weighted_3d_alpha": _mean(f3),
        "weighted_mfe": _mean(mfe),
        "weighted_MAE": _mean(mae),
        "weighted_tail_loss_p10": _percentile(mae, 0.10),
        "weighted_stop_hit_rate": _mean(stops),
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae, 0.10),
        "stop_hit_rate": _mean(stops),
    }


def _protocol_adjusted_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    weighted = []
    for row in rows:
        weight = _protocol_exposure_weight(row)
        stopped = _protocol_stop_return(row)
        weighted.append((row, weight, stopped))
    f3 = [item["net_return"] for _, _, item in weighted]
    f1 = [_float(row.get("forward_1d")) for row, _, _ in weighted]
    mfe = [_float(row.get("mfe")) for row, _, _ in weighted]
    weights = [weight for _, weight, _ in weighted]
    mae = [item["path_mae"] * weight for _, weight, item in weighted]
    stops = [1.0 if item["stop_hit"] else 0.0 for _, _, item in weighted]
    return {
        "policy": PROTOCOL_NAME,
        "trade_count": len(weighted),
        "exposure_weight_sum": round(sum(weight for _, weight, _ in weighted), 6),
        "weighted_1d_alpha": _weighted_mean(f1, weights),
        "weighted_3d_alpha": _weighted_mean(f3, weights),
        "weighted_mfe": _weighted_mean(mfe, weights),
        "weighted_MAE": _mean(mae),
        "weighted_tail_loss_p10": _percentile(mae, 0.10),
        "weighted_stop_hit_rate": _mean(stops),
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae, 0.10),
        "stop_hit_rate": _mean(stops),
    }


def _protocol_exposure_weight(row: dict[str, Any]) -> float:
    initial = max(0.0, min(1.0, _float(row.get("initial_tranche_multiplier"))))
    add_allowed = bool(row.get("add_allowed"))
    risky = str(row.get("risk_bucket") or "normal") != "normal"
    if risky and add_allowed:
        return max(initial, 0.75)
    if risky:
        return initial
    if add_allowed:
        return 1.0
    return min(initial, 0.50)


def _with_phase10_thresholds(policy: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    enriched = dict(policy)
    enriched["alpha_retention"] = _ratio(policy.get("weighted_3d_alpha"), baseline.get("weighted_3d_alpha"))
    enriched["tail_loss_improvement"] = _improvement(policy.get("weighted_tail_loss_p10"), baseline.get("weighted_tail_loss_p10"))
    enriched["mae_improvement"] = _improvement(policy.get("weighted_MAE"), baseline.get("weighted_MAE"))
    enriched["trade_count_reduction"] = 1.0 - (policy.get("trade_count") or 0) / max(1, baseline.get("trade_count") or 1)
    enriched["stop_hit_rate_delta"] = _diff(policy.get("weighted_stop_hit_rate"), baseline.get("weighted_stop_hit_rate"))
    return enriched


def _protocol_stop_return(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("risk_bucket") == "normal":
        return {
            "net_return": _float(row.get("forward_3d")),
            "path_mae": _float(row.get("mae")),
            "stop_hit": bool(row.get("stop_hit")),
            "missed_recovery": False,
        }
    stop = 0.07
    return _fixed_stop_return(row, stop)


def _fixed_stop_return(row: dict[str, Any], stop: float) -> dict[str, Any]:
    mae = _float(row.get("mae"))
    f3 = _float(row.get("forward_3d"))
    hit = mae <= -stop
    return {
        "net_return": -stop if hit else f3,
        "path_mae": max(mae, -stop),
        "stop_hit": hit,
        "missed_recovery": hit and f3 > 0.0,
    }


def _bucket_results(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results = []
    for bucket in sorted({str(row.get("risk_bucket") or "unknown") for row in rows}):
        members = [row for row in rows if str(row.get("risk_bucket") or "unknown") == bucket]
        base = _baseline_metrics(members)
        protocol = _with_phase10_thresholds(_protocol_adjusted_metrics(members), base)
        results.append({
            "risk_bucket": bucket,
            "count": len(members),
            "avg_initial_tranche_multiplier": _mean([_float(row.get("initial_tranche_multiplier")) for row in members]),
            "baseline_3d_alpha": base.get("weighted_3d_alpha"),
            "protocol_weighted_3d_alpha": protocol.get("weighted_3d_alpha"),
            "baseline_MAE": base.get("weighted_MAE"),
            "protocol_weighted_MAE": protocol.get("weighted_MAE"),
            "baseline_tail_loss_p10": base.get("weighted_tail_loss_p10"),
            "protocol_weighted_tail_loss_p10": protocol.get("weighted_tail_loss_p10"),
            "baseline_stop_hit_rate": base.get("weighted_stop_hit_rate"),
            "protocol_stop_hit_rate": protocol.get("weighted_stop_hit_rate"),
            "alpha_retention": protocol.get("alpha_retention"),
            "tail_loss_improvement": protocol.get("tail_loss_improvement"),
            "mae_improvement": protocol.get("mae_improvement"),
        })
    return results


def _add_allowed_validation(rows: list[dict[str, Any]]) -> dict[str, Any]:
    add_rows = [row for row in rows if str(row.get("small_trade_upgrade_state") or "") == ADD_ALLOWED]
    non_add = [row for row in rows if str(row.get("small_trade_upgrade_state") or "") != ADD_ALLOWED]
    return {
        "semantics": "conditional_observation_only_not_entry_time_size_permission",
        "add_allowed": _group_metrics(add_rows),
        "non_add_actionable": _group_metrics(non_add),
    }


def _group_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f3 = [_float(row.get("forward_3d")) for row in rows]
    mae = [_float(row.get("mae")) for row in rows]
    return {
        "count": len(rows),
        "forward_3d_alpha": _mean(f3),
        "hit_rate": _mean([1.0 if value > 0 else 0.0 for value in f3]),
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae, 0.10),
    }


def _final_verdict(
    rows: list[dict[str, Any]],
    *,
    field_completeness_rate: float,
    assignment_errors: int,
    same_day_add_violations: int,
    add_source_violations: int,
    protocol: dict[str, Any],
    baseline: dict[str, Any],
    min_actionable_rows: int,
) -> str:
    if len(rows) < min_actionable_rows:
        return "PHASE11_SAMPLE_LIMITED"
    field_pass = (
        field_completeness_rate == 1.0
        and assignment_errors == 0
        and same_day_add_violations == 0
        and add_source_violations == 0
    )
    risk_pass = _passes_phase10_thresholds(protocol, baseline)
    if field_pass and risk_pass:
        return "PHASE11_PROTOCOL_INTEGRATION_PASS"
    if field_pass or risk_pass:
        return "PHASE11_PROTOCOL_INTEGRATION_PARTIAL"
    return "PHASE11_PROTOCOL_INTEGRATION_FAIL"


def _passes_phase10_thresholds(policy: dict[str, Any], baseline: dict[str, Any]) -> bool:
    return (
        (policy.get("alpha_retention") or 0.0) >= 0.70
        and (policy.get("tail_loss_improvement") or 0.0) >= 0.25
        and (policy.get("mae_improvement") or 0.0) >= 0.15
        and (policy.get("trade_count_reduction") or 0.0) <= 0.40
        and (policy.get("weighted_stop_hit_rate") or 1.0) < (baseline.get("weighted_stop_hit_rate") or 0.0)
    )


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["ticker"] = str(row.get("ticker") or "").upper()
    normalized["date"] = str(row.get("date") or row.get("as_of") or "")
    normalized["volatility_bucket"] = str(row.get("volatility_bucket") or _volatility_bucket(row))
    normalized["market_cap_bucket"] = str(row.get("market_cap_bucket") or "unknown")
    normalized["sector"] = str(row.get("sector") or "Unknown")
    normalized["stop_hit"] = bool(row.get("stop_hit")) or _float(row.get("mae")) <= -0.04
    return normalized


def _volatility_bucket(row: dict[str, Any]) -> str:
    mfe = _float(row.get("mfe"))
    mae = _float(row.get("mae"))
    proxy = max(0.0, mfe - mae)
    if proxy >= 0.16:
        return "very_high"
    if proxy >= 0.10:
        return "high"
    if proxy >= 0.06:
        return "medium"
    return "low"


def _summary_markdown(report: dict[str, Any]) -> str:
    base = report["risk_improvement"]["baseline"]
    protocol = report["risk_improvement"]["protocol_adjusted"]
    lines = [
        "# Phase 11B Protocol Integration Audit",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        f"Actionable rows: {report['actionable_row_count']}",
        "",
        "## Field Validation",
        f"- Field completeness rate: `{report['field_validation']['field_completeness_rate']}`",
        f"- Protocol assignment errors: `{report['protocol_assignment_error_count']}`",
        f"- Same-day add violations: `{report['same_day_add_violation_count']}`",
        f"- ADD source violations: `{report['add_allowed_source_violation_count']}`",
        "",
        "## Risk Improvement",
        "| Metric | Baseline | Protocol |",
        "|---|---:|---:|",
        f"| Weighted 3D alpha | {_fmt(base.get('weighted_3d_alpha'))} | {_fmt(protocol.get('weighted_3d_alpha'))} |",
        f"| Weighted MAE | {_fmt(base.get('weighted_MAE'))} | {_fmt(protocol.get('weighted_MAE'))} |",
        f"| Weighted tail loss p10 | {_fmt(base.get('weighted_tail_loss_p10'))} | {_fmt(protocol.get('weighted_tail_loss_p10'))} |",
        f"| Weighted stop-hit rate | {_fmt(base.get('weighted_stop_hit_rate'))} | {_fmt(protocol.get('weighted_stop_hit_rate'))} |",
        "",
        "## Phase 10 Criteria",
        f"- Alpha retention: `{_fmt(protocol.get('alpha_retention'))}`",
        f"- Tail loss improvement: `{_fmt(protocol.get('tail_loss_improvement'))}`",
        f"- MAE improvement: `{_fmt(protocol.get('mae_improvement'))}`",
        f"- Trade count reduction: `{_fmt(protocol.get('trade_count_reduction'))}`",
        "",
        "ADD_ALLOWED remains `conditional_observation_only_not_entry_time_size_permission`.",
        "No broker connection, auto-ordering, LARGE/PYRAMID, TIER_1/TIER_0 re-enable, or Momentum/RS/Flow scoring change is part of this audit.",
    ]
    return "\n".join(lines)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _weighted_mean(values: list[float], weights: list[float]) -> float | None:
    total_weight = sum(weights)
    if not values or total_weight == 0:
        return None
    return round(sum(value * weight for value, weight in zip(values, weights)) / total_weight, 6)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = int((len(ordered) - 1) * percentile)
    return round(ordered[idx], 6)


def _float(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except Exception:
        return 0.0


def _ratio(left: Any, right: Any) -> float | None:
    denominator = _float(right)
    if denominator == 0:
        return None
    return round(_float(left) / denominator, 6)


def _improvement(policy_value: Any, baseline_value: Any) -> float | None:
    baseline = _float(baseline_value)
    policy = _float(policy_value)
    if baseline == 0:
        return None
    return round((policy - baseline) / abs(baseline), 6)


def _diff(left: Any, right: Any) -> float | None:
    return round(_float(left) - _float(right), 6)


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    return f"{_float(value):.6f}"


if __name__ == "__main__":
    main()
