#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from phase9_drawdown_attribution import build_phase9_replay_rows  # noqa: E402

OUT_REPORT = "phase10_risk_policy_report.json"
OUT_SUMMARY = "phase10_risk_policy_summary.md"
OUT_POLICY = "phase10_policy_comparison.csv"
OUT_BUCKET = "phase10_bucket_policy_results.csv"
OUT_STOP = "phase10_stop_policy_results.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 10 short-horizon risk-control policy replay.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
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
    report = write_phase10_risk_policy_outputs(
        rows,
        out_dir=out_dir,
        min_actionable_rows=args.min_actionable_rows,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "production_outputs_modified": False,
        "momentum_rs_flow_scoring_modified": False,
        "hard_filtered_very_high_volatility_or_small_cap": False,
        "audit_only": True,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase10_risk_policy_replay(
    rows: list[dict[str, Any]],
    *,
    min_actionable_rows: int = 30,
) -> dict[str, Any]:
    actionable = [_normalize_row(row) for row in rows if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"]
    actionable = [row for row in actionable if row.get("forward_3d") is not None and row.get("mae") is not None]
    baseline = _policy_metrics(actionable, "baseline", lambda row: 1.0)
    policy_comparison = {
        "baseline": baseline,
        "volatility_scaled_first_tranche": _with_retention(
            _policy_metrics(actionable, "volatility_scaled_first_tranche", _scaled_first_tranche_weight),
            baseline,
        ),
        "followthrough_only_add": _with_retention(
            _policy_metrics(actionable, "followthrough_only_add", _followthrough_only_add_weight),
            baseline,
        ),
        "risky_bucket_followthrough_protocol": _with_retention(
            _stopped_weighted_policy_metrics(
                actionable,
                "risky_bucket_followthrough_protocol",
                _followthrough_only_add_weight,
                _risk_protocol_stop_return,
            ),
            baseline,
        ),
    }
    soft_blocks = _soft_block_results(actionable, baseline)
    stop_results = _stop_policy_results(actionable, baseline)
    bucket_policy = _bucket_policy_results(actionable)
    verdict = _final_verdict(
        actionable,
        baseline=baseline,
        policies=policy_comparison,
        stop_results=stop_results,
        min_actionable_rows=min_actionable_rows,
    )
    return {
        "generated_from": "phase10_short_horizon_risk_control_policy_replay",
        "objective": "Reduce MAE/tail loss/stop-hit rate without changing Momentum/RS/Flow scoring or hard-filtering high-alpha risky buckets.",
        "input_row_count": len(rows),
        "actionable_row_count": len(actionable),
        "policy_comparison": policy_comparison,
        "bucket_policy_results": bucket_policy,
        "soft_block_results": soft_blocks,
        "stop_policy_results": stop_results,
        "pass_criteria": {
            "alpha_retention_min": 0.70,
            "tail_loss_improvement_min": 0.25,
            "mae_improvement_min": 0.15,
            "trade_count_reduction_max": 0.40,
            "stop_hit_rate_must_decline": True,
        },
        "hard_filter_guardrail": {
            "very_high_volatility_filtered": False,
            "small_cap_filtered": False,
        },
        "final_verdict": verdict,
    }


def write_phase10_risk_policy_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    min_actionable_rows: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase10_risk_policy_replay(rows, min_actionable_rows=min_actionable_rows)
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_POLICY, _policy_csv_rows(report["policy_comparison"]))
    _write_csv(output_dir / OUT_BUCKET, report["bucket_policy_results"])
    _write_csv(output_dir / OUT_STOP, _policy_csv_rows(report["stop_policy_results"]))
    return report


def _policy_metrics(
    rows: list[dict[str, Any]],
    policy: str,
    weight_fn: Callable[[dict[str, Any]], float],
) -> dict[str, Any]:
    weighted_rows = []
    for row in rows:
        weight = max(0.0, min(1.5, float(weight_fn(row))))
        if weight <= 0:
            continue
        weighted_rows.append((row, weight))
    weights = [weight for _, weight in weighted_rows]
    f3 = [float(row.get("forward_3d") or 0.0) * weight for row, weight in weighted_rows]
    f1 = [float(row.get("forward_1d") or 0.0) * weight for row, weight in weighted_rows]
    mae = [float(row.get("mae") or 0.0) * weight for row, weight in weighted_rows]
    mfe = [float(row.get("mfe") or 0.0) * weight for row, weight in weighted_rows]
    stop = [1.0 if bool(row.get("stop_hit")) else 0.0 for row, _ in weighted_rows]
    add_weight = sum(weight for row, weight in weighted_rows if row.get("small_trade_upgrade_state") == "ADD_ALLOWED")
    total_weight = sum(weights)
    return {
        "policy": policy,
        "trade_count": len(weighted_rows),
        "exposure_weight_sum": round(total_weight, 6),
        "avg_exposure_weight": round(total_weight / len(weighted_rows), 6) if weighted_rows else None,
        "weighted_1d_alpha": _mean(f1),
        "weighted_3d_alpha": _mean(f3),
        "weighted_mfe": _mean(mfe),
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae or f3, 0.10),
        "stop_hit_rate": _mean(stop),
        "add_allowed_weight_share": round(add_weight / total_weight, 6) if total_weight else 0.0,
    }


def _stopped_weighted_policy_metrics(
    rows: list[dict[str, Any]],
    policy: str,
    weight_fn: Callable[[dict[str, Any]], float],
    stop_fn: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    weighted_rows = []
    for row in rows:
        weight = max(0.0, min(1.5, float(weight_fn(row))))
        if weight <= 0:
            continue
        stopped = stop_fn(row)
        weighted_rows.append((row, weight, stopped))
    weights = [weight for _, weight, _ in weighted_rows]
    net = [float(stopped["net_return"]) * weight for _, weight, stopped in weighted_rows]
    mae = [float(stopped["path_mae"]) * weight for _, weight, stopped in weighted_rows]
    stops = [1.0 if stopped["stop_hit"] else 0.0 for _, _, stopped in weighted_rows]
    missed = [1.0 if stopped["missed_recovery"] else 0.0 for _, _, stopped in weighted_rows]
    add_weight = sum(
        weight
        for row, weight, _ in weighted_rows
        if row.get("small_trade_upgrade_state") == "ADD_ALLOWED"
    )
    total_weight = sum(weights)
    return {
        "policy": policy,
        "trade_count": len(weighted_rows),
        "exposure_weight_sum": round(total_weight, 6),
        "avg_exposure_weight": round(total_weight / len(weighted_rows), 6) if weighted_rows else None,
        "weighted_1d_alpha": None,
        "weighted_3d_alpha": _mean(net),
        "weighted_mfe": None,
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae or net, 0.10),
        "stop_hit_rate": _mean(stops),
        "missed_recovery_rate": _mean(missed),
        "add_allowed_weight_share": round(add_weight / total_weight, 6) if total_weight else 0.0,
    }


def _with_retention(policy: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    policy = dict(policy)
    policy["alpha_retention"] = _ratio(policy.get("weighted_3d_alpha"), baseline.get("weighted_3d_alpha"))
    policy["tail_loss_improvement"] = _improvement(policy.get("tail_loss_p10"), baseline.get("tail_loss_p10"))
    policy["mae_improvement"] = _improvement(policy.get("mae"), baseline.get("mae"))
    policy["trade_count_reduction"] = 1.0 - (policy.get("trade_count") or 0) / max(1, baseline.get("trade_count") or 1)
    policy["stop_hit_rate_delta"] = _diff(policy.get("stop_hit_rate"), baseline.get("stop_hit_rate"))
    return policy


def _scaled_first_tranche_weight(row: dict[str, Any]) -> float:
    weight = 1.0
    vol = row.get("volatility_bucket")
    sector = str(row.get("sector") or "")
    if vol == "high":
        weight = min(weight, 0.50)
    if vol == "very_high":
        weight = min(weight, 0.33)
    if sector == "Small Cap":
        weight = min(weight, 0.50)
    if vol == "very_high" and sector == "Small Cap":
        weight = min(weight, 0.25)
    return weight


def _followthrough_only_add_weight(row: dict[str, Any]) -> float:
    risky = row.get("volatility_bucket") == "very_high" or str(row.get("sector") or "") == "Small Cap"
    add_allowed = row.get("small_trade_upgrade_state") == "ADD_ALLOWED"
    if risky and add_allowed:
        return 0.75
    if risky:
        return 0.33
    if add_allowed:
        return 1.0
    return 0.50


def _soft_block_results(rows: list[dict[str, Any]], baseline: dict[str, Any]) -> dict[str, dict[str, Any]]:
    policies = {
        "block_risk_off_only": lambda row: row.get("macro_regime") != "Risk Off",
        "block_semis_only": lambda row: row.get("sector") != "Semis",
        "block_healthcare_only": lambda row: row.get("sector") != "Healthcare",
        "block_risk_off_plus_semis": lambda row: row.get("macro_regime") != "Risk Off" and row.get("sector") != "Semis",
    }
    result = {}
    for name, keep_fn in policies.items():
        kept = [row for row in rows if keep_fn(row)]
        result[name] = _with_retention(_policy_metrics(kept, name, lambda row: 1.0), baseline)
    return result


def _stop_policy_results(rows: list[dict[str, Any]], baseline: dict[str, Any]) -> dict[str, dict[str, Any]]:
    policies = {
        "fixed_stop_2pct": lambda row: _fixed_stop_return(row, 0.02),
        "fixed_stop_3pct": lambda row: _fixed_stop_return(row, 0.03),
        "fixed_stop_5pct": lambda row: _fixed_stop_return(row, 0.05),
        "atr_like_proxy_stop": _atr_like_stop_return,
        "time_stop_1d_no_followthrough": _time_stop_return,
    }
    result = {}
    baseline_tail = baseline.get("tail_loss_p10")
    for name, fn in policies.items():
        stopped = [fn(row) for row in rows]
        net = [item["net_return"] for item in stopped]
        mae = [item["path_mae"] for item in stopped]
        stop_hits = [1.0 if item["stop_hit"] else 0.0 for item in stopped]
        missed = [1.0 if item["missed_recovery"] else 0.0 for item in stopped]
        payload = {
            "policy": name,
            "trade_count": len(rows),
            "net_alpha_after_stop": _mean(net),
            "mae": _mean(mae),
            "tail_loss_p10": _percentile(mae or net, 0.10),
            "stop_hit_rate": _mean(stop_hits),
            "avoided_tail_loss": _diff(_percentile(mae or net, 0.10), baseline_tail),
            "missed_recovery_rate": _mean(missed),
        }
        payload["alpha_retention"] = _ratio(payload.get("net_alpha_after_stop"), baseline.get("weighted_3d_alpha"))
        payload["tail_loss_improvement"] = _improvement(payload.get("tail_loss_p10"), baseline_tail)
        payload["mae_improvement"] = _improvement(payload.get("mae"), baseline.get("mae"))
        payload["trade_count_reduction"] = 0.0
        payload["stop_hit_rate_delta"] = _diff(payload.get("stop_hit_rate"), baseline.get("stop_hit_rate"))
        result[name] = payload
    return result


def _bucket_policy_results(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    outputs = []
    for dimension in ("volatility_bucket", "sector"):
        buckets = sorted({str(row.get(dimension) or "Unknown") for row in rows})
        for bucket in buckets:
            members = [row for row in rows if str(row.get(dimension) or "Unknown") == bucket]
            base = _policy_metrics(members, f"{dimension}:{bucket}:baseline", lambda row: 1.0)
            scaled = _with_retention(
                _policy_metrics(members, f"{dimension}:{bucket}:scaled_first_tranche", _scaled_first_tranche_weight),
                base,
            )
            outputs.append({"dimension": dimension, "bucket": bucket, **scaled})
    return outputs


def _fixed_stop_return(row: dict[str, Any], stop: float) -> dict[str, Any]:
    mae = float(row.get("mae") or 0.0)
    f3 = float(row.get("forward_3d") or 0.0)
    hit = mae <= -stop
    return {
        "net_return": -stop if hit else f3,
        "path_mae": max(mae, -stop),
        "stop_hit": hit,
        "missed_recovery": hit and f3 > 0.0,
    }


def _atr_like_stop_return(row: dict[str, Any]) -> dict[str, Any]:
    stop_by_bucket = {"very_high": 0.07, "high": 0.05, "medium": 0.03, "low": 0.02}
    stop = stop_by_bucket.get(str(row.get("volatility_bucket") or "medium"), 0.03)
    return _fixed_stop_return(row, stop)


def _risk_protocol_stop_return(row: dict[str, Any]) -> dict[str, Any]:
    risky = row.get("volatility_bucket") == "very_high" or str(row.get("sector") or "") == "Small Cap"
    if risky:
        return _fixed_stop_return(row, 0.07)
    if row.get("volatility_bucket") == "high":
        return _fixed_stop_return(row, 0.05)
    return _fixed_stop_return(row, 0.05)


def _time_stop_return(row: dict[str, Any]) -> dict[str, Any]:
    f1 = float(row.get("forward_1d") or 0.0)
    f3 = float(row.get("forward_3d") or 0.0)
    no_followthrough = f1 <= 0.0
    net = f1 if no_followthrough else f3
    mae = min(float(row.get("mae") or 0.0), net)
    return {
        "net_return": net,
        "path_mae": mae,
        "stop_hit": no_followthrough,
        "missed_recovery": no_followthrough and f3 > f1,
    }


def _final_verdict(
    rows: list[dict[str, Any]],
    *,
    baseline: dict[str, Any],
    policies: dict[str, dict[str, Any]],
    stop_results: dict[str, dict[str, Any]],
    min_actionable_rows: int,
) -> str:
    if len(rows) < min_actionable_rows:
        return "PHASE10_SAMPLE_LIMITED"
    candidates = list(policies.values()) + list(stop_results.values())
    passing = [policy for policy in candidates if _passes_policy(policy, baseline)]
    if passing:
        return "PHASE10_RISK_POLICY_PASS"
    partial = [
        policy
        for policy in candidates
        if (policy.get("alpha_retention") or 0.0) >= 0.70
        and ((policy.get("mae_improvement") or 0.0) >= 0.15 or (policy.get("tail_loss_improvement") or 0.0) >= 0.25)
    ]
    return "PHASE10_RISK_POLICY_PARTIAL" if partial else "PHASE10_RISK_POLICY_FAIL"


def _passes_policy(policy: dict[str, Any], baseline: dict[str, Any]) -> bool:
    return (
        (policy.get("alpha_retention") or 0.0) >= 0.70
        and (policy.get("tail_loss_improvement") or 0.0) >= 0.25
        and (policy.get("mae_improvement") or 0.0) >= 0.15
        and (policy.get("trade_count_reduction") or 0.0) <= 0.40
        and (policy.get("stop_hit_rate") or 1.0) < (baseline.get("stop_hit_rate") or 0.0)
    )


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["volatility_bucket"] = str(row.get("volatility_bucket") or _volatility_bucket(row))
    normalized["sector"] = str(row.get("sector") or "Unknown")
    normalized["macro_regime"] = str(row.get("macro_regime") or "Unknown")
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
    base = report["policy_comparison"]["baseline"]
    lines = [
        "# Phase 10 Risk-Control Policy Replay",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        f"Actionable rows: {report['actionable_row_count']}",
        "",
        "## Baseline",
        f"- Weighted 3D alpha: `{base.get('weighted_3d_alpha')}`",
        f"- MAE: `{base.get('mae')}`",
        f"- Tail loss p10: `{base.get('tail_loss_p10')}`",
        f"- Stop-hit rate: `{base.get('stop_hit_rate')}`",
        "",
        "## Policy Comparison",
        "| Policy | Trades | Alpha retention | Tail improvement | MAE improvement | Stop hit |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for policy in report["policy_comparison"].values():
        lines.append(_policy_summary_row(policy))
    lines.extend(["", "## Stop Policies"])
    for policy in report["stop_policy_results"].values():
        lines.append(_policy_summary_row(policy))
    lines.append("")
    lines.append("No Momentum/RS/Flow scoring was changed. No hard filter was applied to very_high volatility or Small Cap.")
    return "\n".join(lines)


def _policy_summary_row(policy: dict[str, Any]) -> str:
    return (
        f"| {policy.get('policy')} | {policy.get('trade_count')} | {_fmt(policy.get('alpha_retention'))} | "
        f"{_fmt(policy.get('tail_loss_improvement'))} | {_fmt(policy.get('mae_improvement'))} | "
        f"{_fmt(policy.get('stop_hit_rate'))} |"
    )


def _policy_csv_rows(policies: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(payload) for payload in policies.values()]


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
    # Negative risk metrics improve when they move toward zero.
    return round((policy - baseline) / abs(baseline), 6)


def _diff(left: Any, right: Any) -> float | None:
    return round(_float(left) - _float(right), 6)


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    return f"{_float(value):.6f}"


if __name__ == "__main__":
    main()
