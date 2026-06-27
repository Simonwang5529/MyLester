"""
Phase 2 - Alpha Source Discovery & Attribution.

Audit-only methodology:
- reuse the existing Phase 8 candidate panel so all analysis stays on the real replay path
- expand one row per candidate/date into a master table with flattened signals and outcomes
- measure alpha concentration by buckets, scans, funnel stages, counterfactual neighbors, and interactions
- do not change production ranking, deployment, or risk logic
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import phase8_execution_path_audit as phase8
import phase85_counterfactual_precision_audit as phase85


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_CACHE = REPO_ROOT / "tmp" / "phase2_candidate_panel.json"
DEFAULT_MASTER_CSV = REPO_ROOT / "phase2_candidate_master_table.csv"
DEFAULT_MASTER_JSON = REPO_ROOT / "phase2_candidate_master_table.json"
DEFAULT_ATTRIBUTION_JSON = REPO_ROOT / "phase2_alpha_attribution_matrix.json"
DEFAULT_SIGNAL_SCAN_JSON = REPO_ROOT / "phase2_signal_scans.json"
DEFAULT_ABLATION_JSON = REPO_ROOT / "phase2_funnel_ablation.json"
DEFAULT_NEIGHBOR_JSON = REPO_ROOT / "phase2_neighbor_boundary_tests.json"
DEFAULT_INTERACTION_JSON = REPO_ROOT / "phase2_interaction_discovery.json"
DEFAULT_FINAL_JSON = REPO_ROOT / "phase2_final_report.json"

HORIZONS = (1, 3, 5, 10, 20)
DEFAULT_GROUP_FIELDS = (
    "signal_bucket",
    "ranking_bucket",
    "funnel_stage",
    "pass_fail_condition",
    "sector",
    "liquidity_bucket",
    "execution_status",
)


def _future_alpha_key(horizon: int) -> str:
    return f"future_{horizon}d_alpha"


def _future_return_key(horizon: int) -> str:
    return "future_return" if horizon == 20 else f"future_{horizon}d_return"


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _pstdev(values: list[float]) -> float | None:
    return statistics.pstdev(values) if len(values) >= 2 else None


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = _pstdev(values)
    if not stdev:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _profit_factor(values: list[float]) -> float | None:
    gains = sum(value for value in values if value > 0)
    losses = -sum(value for value in values if value < 0)
    if losses <= 0:
        return None if gains <= 0 else math.inf
    return round(gains / losses, 6)


def _tail_loss(values: list[float]) -> float | None:
    losses = sorted(value for value in values if value < 0)
    if not losses:
        return None
    take = max(1, math.ceil(len(losses) * 0.2))
    return round(statistics.mean(losses[:take]), 6)


def _max_drawdown_proxy(values: list[float]) -> float | None:
    if not values:
        return None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in values:
        equity *= 1.0 + value
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return round(worst, 6)


def _outlier_contribution(values: list[float]) -> float | None:
    positives = sorted((value for value in values if value > 0), reverse=True)
    total = sum(positives)
    if not positives or total <= 0:
        return None
    take = max(1, math.ceil(len(positives) * 0.1))
    return round(sum(positives[:take]) / total, 6)


def _bucket_from_rank(rank: int | None) -> str:
    if rank is None:
        return "unknown"
    if rank == 1:
        return "top1"
    if rank <= 3:
        return "top3"
    if rank <= 5:
        return "top5"
    if rank <= 10:
        return "top10"
    return "rest"


def _signal_bucket(score: float | None) -> str:
    if score is None:
        return "unknown"
    if score >= 85:
        return "elite"
    if score >= 75:
        return "strong"
    if score >= 65:
        return "constructive"
    if score >= 55:
        return "borderline"
    return "weak"


def _funnel_stage(row: dict[str, Any]) -> str:
    if row.get("executed"):
        return "executed"
    if row.get("passed_deployment_gate"):
        return "deployment_pass"
    if row.get("passed_risk_gate"):
        return "risk_pass"
    if row.get("passed_eligibility_gate"):
        return "eligibility_pass"
    if row.get("passed_ranking_cutoff"):
        return "ranking_pass"
    return "candidate_pool"


def _execution_status(row: dict[str, Any]) -> str:
    if row.get("executed"):
        return "executed"
    if row.get("passed_deployment_gate"):
        return "deployment_pass_not_executed"
    if row.get("passed_risk_gate"):
        return "risk_rejected"
    if row.get("passed_eligibility_gate"):
        return "eligibility_rejected"
    if row.get("passed_ranking_cutoff"):
        return "deployment_rejected"
    return "ranking_rejected"


def _pass_fail_condition(row: dict[str, Any]) -> str:
    if row.get("executed"):
        return "executed"
    return str(row.get("rejection_reason") or row.get("rejection_stage") or "unknown")


def _news_proximity_bucket(row: dict[str, Any]) -> str:
    news_count = int(row.get("news_count") or 0)
    event_gate = str((row.get("agent_replay") or {}).get("event_gate", {}).get("event_type") or "")
    if event_gate == "earnings":
        return "earnings"
    if news_count > 0:
        return "news"
    return "price_only"


def _market_direction_bucket(row: dict[str, Any]) -> str:
    status = str(row.get("risk_gate_state") or "").lower()
    if "risk_off" in status:
        return "risk_off"
    if "neutral" in status:
        return "neutral"
    return "risk_on_or_unknown"


def _flatten_numeric(prefix: str, payload: dict[str, Any], row: dict[str, Any]) -> None:
    for key, value in (payload or {}).items():
        parsed = _safe_float(value)
        if parsed is not None:
            row[f"{prefix}{key}"] = parsed


def build_master_table_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    master_rows: list[dict[str, Any]] = []
    for source in rows:
        final_rank = int(source.get("final_rank") or 0) or None
        final_score = _safe_float(source.get("final_score"))
        master = {
            "date": str(source.get("date") or ""),
            "ticker": str(source.get("ticker") or "").upper(),
            "final_rank": final_rank,
            "ranking_bucket": _bucket_from_rank(final_rank),
            "signal_bucket": _signal_bucket(final_score),
            "funnel_stage": _funnel_stage(source),
            "execution_status": _execution_status(source),
            "pass_fail_condition": _pass_fail_condition(source),
            "selected_for_trade": bool(source.get("selected_for_trade")),
            "executed": bool(source.get("executed")),
            "rejection_reason": source.get("rejection_reason"),
            "rejection_stage": source.get("rejection_stage"),
            "decision": source.get("decision"),
            "entry_state": source.get("entry_state"),
            "event_gate": source.get("event_gate"),
            "flow_gate": source.get("flow_gate"),
            "risk_gate_allowed": bool(source.get("risk_gate_allowed", True)),
            "risk_gate_action": source.get("risk_gate_action"),
            "risk_gate_reason": source.get("risk_gate_reason"),
            "sector": source.get("sector") or "Unknown",
            "industry": source.get("industry") or "Unknown",
            "market_cap_bucket": source.get("market_cap_bucket") or "unknown",
            "liquidity_bucket": source.get("volume_bucket") or "unknown",
            "news_proximity": _news_proximity_bucket(source),
            "market_direction": _market_direction_bucket(source),
            "raw_score": _safe_float(source.get("raw_score")),
            "ranking_score": _safe_float(source.get("ranking_score")),
            "final_score": final_score,
            "thesis_score": _safe_float(source.get("thesis_score")),
            "news_count": int(source.get("news_count") or 0),
            "passed_ranking_cutoff": bool(source.get("passed_ranking_cutoff")),
            "passed_eligibility_gate": bool(source.get("passed_eligibility_gate")),
            "passed_risk_gate": bool(source.get("passed_risk_gate")),
            "passed_deployment_gate": bool(source.get("passed_deployment_gate")),
        }
        for horizon in HORIZONS:
            master[f"forward_alpha_{horizon}d"] = _safe_float(source.get(_future_alpha_key(horizon)))
            master[f"forward_return_{horizon}d"] = _safe_float(source.get(_future_return_key(horizon)))
        _flatten_numeric("signal_", source.get("active_factor_values") or {}, master)
        _flatten_numeric("price_", source.get("price_features") or {}, master)
        _flatten_numeric("component_", source.get("ranking_components") or {}, master)
        _flatten_numeric("flow_", source.get("capital_flow") or {}, master)
        master_rows.append(master)
    return master_rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row.keys()})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def compute_group_metrics(
    rows: list[dict[str, Any]],
    *,
    alpha_key: str = "forward_alpha_20d",
    return_key: str = "forward_return_20d",
) -> dict[str, Any]:
    alpha_values = [float(row[alpha_key]) for row in rows if row.get(alpha_key) is not None]
    return_values = [float(row[return_key]) for row in rows if row.get(return_key) is not None]
    return {
        "n": len(alpha_values),
        "avg_alpha": _mean(alpha_values),
        "median_alpha": _median(alpha_values),
        "hit_rate": round(sum(1 for value in alpha_values if value > 0) / len(alpha_values), 6) if alpha_values else None,
        "payoff_ratio": _profit_factor(alpha_values),
        "t_stat": _t_stat(alpha_values),
        "outlier_contribution": _outlier_contribution(alpha_values),
        "avg_return": _mean(return_values),
        "tail_loss": _tail_loss(return_values),
        "drawdown_proxy": _max_drawdown_proxy(return_values),
    }


def build_alpha_attribution_matrix(
    rows: list[dict[str, Any]],
    *,
    group_fields: tuple[str, ...] = DEFAULT_GROUP_FIELDS,
) -> dict[str, list[dict[str, Any]]]:
    report: dict[str, list[dict[str, Any]]] = {}
    for field in group_fields:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[str(row.get(field) or "unknown")].append(row)
        summary_rows: list[dict[str, Any]] = []
        for bucket, grouped_rows in sorted(groups.items()):
            payload = {"bucket": bucket}
            for horizon in HORIZONS:
                payload[f"{horizon}d"] = compute_group_metrics(
                    grouped_rows,
                    alpha_key=f"forward_alpha_{horizon}d",
                    return_key=f"forward_return_{horizon}d",
                )
            summary_rows.append(payload)
        report[field] = summary_rows
    return report


def _quantile_bins(values: list[tuple[float, dict[str, Any]]], bins: int = 10) -> list[list[dict[str, Any]]]:
    ordered = sorted(values, key=lambda item: item[0])
    if not ordered:
        return []
    out: list[list[dict[str, Any]]] = []
    size = len(ordered)
    for idx in range(bins):
        start = math.floor(idx * size / bins)
        end = math.floor((idx + 1) * size / bins)
        if end <= start:
            continue
        out.append([row for _, row in ordered[start:end]])
    return out


def _monotonic_flag(means: list[float | None]) -> bool:
    usable = [value for value in means if value is not None]
    if len(usable) < 4:
        return False
    deltas = [b - a for a, b in zip(usable, usable[1:])]
    non_negative = sum(1 for delta in deltas if delta >= -0.002)
    return non_negative >= max(1, len(deltas) - 1) and usable[-1] > usable[0]


def run_univariate_signal_scans(
    rows: list[dict[str, Any]],
    *,
    signal_columns: list[str] | None = None,
) -> list[dict[str, Any]]:
    if signal_columns is None:
        signal_columns = sorted(
            key for key in rows[0].keys() if rows and key.startswith(("signal_", "price_", "component_", "flow_"))
        )
    scans: list[dict[str, Any]] = []
    for signal in signal_columns:
        values = [(_safe_float(row.get(signal)), row) for row in rows]
        usable = [(value, row) for value, row in values if value is not None]
        if len(usable) < 20:
            continue
        bins = _quantile_bins(usable, bins=10)
        deciles: list[dict[str, Any]] = []
        means_by_horizon: dict[int, list[float | None]] = {h: [] for h in HORIZONS}
        for idx, group in enumerate(bins, start=1):
            payload = {"decile": idx, "n": len(group)}
            for horizon in HORIZONS:
                metrics = compute_group_metrics(
                    group,
                    alpha_key=f"forward_alpha_{horizon}d",
                    return_key=f"forward_return_{horizon}d",
                )
                payload[f"{horizon}d"] = metrics
                means_by_horizon[horizon].append(metrics["avg_alpha"])
            deciles.append(payload)
        monotonic_flags = {f"{h}d": _monotonic_flag(means) for h, means in means_by_horizon.items()}
        scans.append(
            {
                "signal": signal,
                "sample_size": len(usable),
                "deciles": deciles,
                "monotonic_flags": monotonic_flags,
            }
        )
    scans.sort(
        key=lambda item: (
            not item["monotonic_flags"].get("20d", False),
            -(item["deciles"][-1]["20d"]["avg_alpha"] or 0.0),
        )
    )
    return scans


def _selection_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    alpha_values = [float(row["forward_alpha_20d"]) for row in rows if row.get("forward_alpha_20d") is not None]
    return_values = [float(row["forward_return_20d"]) for row in rows if row.get("forward_return_20d") is not None]
    day_groups = defaultdict(list)
    for row in rows:
        if row.get("forward_return_20d") is None:
            continue
        day_groups[str(row.get("date") or "")].append(float(row["forward_return_20d"]))
    day_returns = [statistics.mean(values) for values in day_groups.values() if values]
    return {
        "count": len(return_values),
        "mean_alpha": _mean(alpha_values),
        "mean_return": _mean(return_values),
        "median_alpha": _median(alpha_values),
        "hit_rate": round(sum(1 for value in return_values if value > 0) / len(return_values), 6) if return_values else None,
        "drawdown_proxy": _max_drawdown_proxy(day_returns or return_values),
        "tail_loss": _tail_loss(return_values),
    }


def run_funnel_ablations(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    scenarios = {
        "original_system": [row for row in rows if row.get("executed")],
        "no_ranking": [row for row in rows if row.get("passed_eligibility_gate") and row.get("passed_risk_gate")],
        "ranking_only": [row for row in rows if row.get("passed_ranking_cutoff")],
        "no_deployment_gate": [row for row in rows if row.get("passed_risk_gate")],
        "no_risk_gate": [row for row in rows if row.get("passed_eligibility_gate")],
        "no_final_execution_constraint": [row for row in rows if row.get("passed_deployment_gate")],
    }
    return {name: _selection_metrics(selected) for name, selected in scenarios.items()}


def _pair_summary(pairs: list[dict[str, Any]], *, left_prefix: str, right_prefix: str) -> dict[str, Any]:
    spreads_alpha = []
    spreads_return = []
    by_day = []
    for pair in pairs:
        left_alpha = _safe_float(pair.get(f"{left_prefix}_future_20d_alpha"))
        right_alpha = _safe_float(pair.get(f"{right_prefix}_future_20d_alpha"))
        left_return = _safe_float(pair.get(f"{left_prefix}_future_20d_return"))
        right_return = _safe_float(pair.get(f"{right_prefix}_future_20d_return"))
        if left_alpha is not None and right_alpha is not None:
            spreads_alpha.append(left_alpha - right_alpha)
            by_day.append(1 if left_alpha > right_alpha else 0)
        if left_return is not None and right_return is not None:
            spreads_return.append(left_return - right_return)
    return {
        "pair_count": len(spreads_alpha),
        "boundary_alpha_spread_20d": _mean(spreads_alpha),
        "boundary_return_spread_20d": _mean(spreads_return),
        "t_stat_20d": _t_stat(spreads_alpha),
        "day_level_win_rate": round(sum(by_day) / len(by_day), 6) if by_day else None,
    }


def _closest_rejected_pairs(
    rows: list[dict[str, Any]],
    *,
    same_field: str | None = None,
) -> list[dict[str, Any]]:
    grouped = phase8._rows_by_date(rows)
    pairs: list[dict[str, Any]] = []
    for day_rows in grouped.values():
        executed = [row for row in day_rows if row.get("executed")]
        rejected = [row for row in day_rows if not row.get("executed")]
        for left in executed:
            candidates = rejected
            if same_field is not None:
                candidates = [
                    row for row in candidates if str(row.get(same_field) or "") == str(left.get(same_field) or "")
                ]
            if not candidates:
                continue
            right = min(
                candidates,
                key=lambda row: abs(float(row.get("final_score") or 0.0) - float(left.get("final_score") or 0.0)),
            )
            pairs.append(
                {
                    "date": left.get("date"),
                    "executed_ticker": left.get("ticker"),
                    "rejected_ticker": right.get("ticker"),
                    "executed_future_20d_alpha": left.get("forward_alpha_20d"),
                    "rejected_future_20d_alpha": right.get("forward_alpha_20d"),
                    "executed_future_20d_return": left.get("forward_return_20d"),
                    "rejected_future_20d_return": right.get("forward_return_20d"),
                }
            )
    return pairs


def run_neighbor_boundary_tests(rows: list[dict[str, Any]]) -> dict[str, Any]:
    phase85_rows = []
    for row in rows:
        phase85_rows.append(
            {
                "date": row.get("date"),
                "ticker": row.get("ticker"),
                "final_rank": row.get("final_rank"),
                "executed": row.get("executed"),
                "future_5d_alpha": row.get("forward_alpha_5d"),
                "future_10d_alpha": row.get("forward_alpha_10d"),
                "future_20d_alpha": row.get("forward_alpha_20d"),
                "future_return": row.get("forward_return_20d"),
                "sector": row.get("sector"),
                "liquidity_bucket": row.get("liquidity_bucket"),
                "final_score": row.get("final_score"),
            }
        )
    boundary_pairs = phase85.find_boundary_pairs(
        phase85_rows,
        pass_predicate=lambda row: bool(row.get("executed")),
        fail_predicate=lambda row: not bool(row.get("executed")),
        pass_label="executed",
        fail_label="rejected",
    )
    same_sector_pairs = _closest_rejected_pairs(rows, same_field="sector")
    same_liquidity_pairs = _closest_rejected_pairs(rows, same_field="liquidity_bucket")
    closest_score_pairs = _closest_rejected_pairs(rows, same_field=None)
    return {
        "accepted_vs_first_rejected": _pair_summary(boundary_pairs, left_prefix="executed", right_prefix="rejected"),
        "same_sector_rejected_neighbors": _pair_summary(same_sector_pairs, left_prefix="executed", right_prefix="rejected"),
        "same_liquidity_rejected_neighbors": _pair_summary(same_liquidity_pairs, left_prefix="executed", right_prefix="rejected"),
        "closest_rejected_score": _pair_summary(closest_score_pairs, left_prefix="executed", right_prefix="rejected"),
    }


def _interaction_metric(rows: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = compute_group_metrics(rows, alpha_key="forward_alpha_20d", return_key="forward_return_20d")
    return {
        "sample_size": metrics["n"],
        "avg_alpha_20d": metrics["avg_alpha"],
        "hit_rate_20d": metrics["hit_rate"],
        "t_stat_20d": metrics["t_stat"],
    }


def _median_split(rows: list[dict[str, Any]], signal: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    values = [(_safe_float(row.get(signal)), row) for row in rows if _safe_float(row.get(signal)) is not None]
    if len(values) < 20:
        return None
    threshold = statistics.median(value for value, _ in values)
    high = [row for value, row in values if value >= threshold]
    low = [row for value, row in values if value < threshold]
    if not high or not low:
        return None
    return high, low


def run_interaction_discovery(rows: list[dict[str, Any]], *, signal_columns: list[str]) -> dict[str, list[dict[str, Any]]]:
    report: dict[str, list[dict[str, Any]]] = {
        "signal_x_signal": [],
        "signal_x_sector": [],
        "signal_x_liquidity": [],
        "signal_x_market_direction": [],
        "signal_x_news_proximity": [],
    }
    selected_signals = signal_columns[:8]
    for idx, signal_a in enumerate(selected_signals):
        split_a = _median_split(rows, signal_a)
        if split_a is None:
            continue
        high_a, _ = split_a
        for signal_b in selected_signals[idx + 1:]:
            split_b = _median_split(rows, signal_b)
            if split_b is None:
                continue
            high_b, _ = split_b
            high_high = [
                row for row in rows
                if row in high_a and row in high_b and row.get("forward_alpha_20d") is not None
            ]
            if len(high_high) < 10:
                continue
            report["signal_x_signal"].append(
                {
                    "interaction": f"{signal_a} x {signal_b}",
                    **_interaction_metric(high_high),
                }
            )
        for field, bucket_name in (
            ("sector", "signal_x_sector"),
            ("liquidity_bucket", "signal_x_liquidity"),
            ("market_direction", "signal_x_market_direction"),
            ("news_proximity", "signal_x_news_proximity"),
        ):
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in high_a:
                groups[str(row.get(field) or "unknown")].append(row)
            for bucket, grouped_rows in groups.items():
                if len(grouped_rows) < 10:
                    continue
                report[bucket_name].append(
                    {
                        "interaction": f"{signal_a} x {field}={bucket}",
                        **_interaction_metric(grouped_rows),
                    }
                )
    for key in report:
        report[key].sort(key=lambda item: (-(item.get("avg_alpha_20d") or 0.0), -(item.get("sample_size") or 0)))
    return report


def _strong_source_candidates(
    scans: list[dict[str, Any]],
    attribution: dict[str, list[dict[str, Any]]],
    ablations: dict[str, dict[str, Any]],
    neighbor_summary: dict[str, Any],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    original_alpha = ablations.get("original_system", {}).get("mean_alpha") or 0.0
    ranking_alpha = ablations.get("ranking_only", {}).get("mean_alpha") or 0.0
    no_deployment_alpha = ablations.get("no_deployment_gate", {}).get("mean_alpha") or 0.0
    boundary_spread = (
        neighbor_summary.get("closest_rejected_score", {}).get("boundary_alpha_spread_20d") or 0.0
    )
    for scan in scans[:10]:
        top_decile = scan["deciles"][-1]["20d"]
        bottom_decile = scan["deciles"][0]["20d"]
        avg_alpha = top_decile.get("avg_alpha")
        bottom_alpha = bottom_decile.get("avg_alpha")
        monotonic = bool(scan["monotonic_flags"].get("20d"))
        if avg_alpha is None or bottom_alpha is None:
            continue
        if avg_alpha <= 0 or avg_alpha <= bottom_alpha:
            continue
        evidence_strength = "strong" if monotonic and top_decile["n"] >= 15 and avg_alpha >= 0.03 else "moderate"
        candidates.append(
            {
                "name": scan["signal"],
                "sample_size": top_decile["n"],
                "avg_alpha_20d": avg_alpha,
                "bottom_decile_alpha_20d": bottom_alpha,
                "monotonic": monotonic,
                "ablation_survives": original_alpha > 0 and ranking_alpha > 0 and no_deployment_alpha > 0,
                "neighbor_replicated": boundary_spread <= 0,
                "evidence_strength": evidence_strength,
            }
        )
    candidates.sort(key=lambda item: (item["evidence_strength"] != "strong", -(item["avg_alpha_20d"] or 0.0)))
    return candidates


def build_phase2_verdict(
    *,
    source_candidates: list[dict[str, Any]],
    boundary_summary: dict[str, Any],
    ablation_report: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    located = False
    strongest = None
    for candidate in source_candidates:
        if (
            candidate.get("sample_size", 0) >= 15
            and candidate.get("avg_alpha_20d", 0.0) > 0
            and candidate.get("monotonic")
            and candidate.get("ablation_survives")
            and not candidate.get("neighbor_replicated")
        ):
            located = True
            strongest = candidate
            break
    boundary_spread = boundary_summary.get("closest_rejected_score", {}).get("boundary_alpha_spread_20d")
    t_stat = boundary_summary.get("closest_rejected_score", {}).get("t_stat_20d")
    original_alpha = ablation_report.get("original_system", {}).get("mean_alpha")
    ranking_alpha = ablation_report.get("ranking_only", {}).get("mean_alpha")
    no_deployment_alpha = ablation_report.get("no_deployment_gate", {}).get("mean_alpha")
    pass_state = bool(
        located
        and boundary_spread is not None
        and boundary_spread > 0
        and (t_stat or 0.0) > 1.5
        and (original_alpha or 0.0) > 0
        and (ranking_alpha or 0.0) > 0
        and (no_deployment_alpha or 0.0) > 0
    )
    verdict = "pass" if pass_state else "warning" if source_candidates else "fail"
    return {
        "verdict": verdict,
        "alpha_source_located": located,
        "regime_audit_justified": pass_state,
        "funnel_optimization_justified": False,
        "evidence_strength": strongest.get("evidence_strength") if strongest else "weak",
        "strongest_source_candidate": strongest,
    }


def load_candidate_panel(raw_path: Path, cache_path: Path) -> dict[str, Any]:
    if cache_path.exists():
        cached = phase8._load_json(cache_path)
        if cached.get("coverage", {}).get("candidate_count", 0) > 0:
            return cached
    dataset = phase8._build_candidate_panel(phase8._load_json(raw_path))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(dataset, indent=2) + "\n")
    return dataset


def enrich_panel_with_forward_returns(dataset: dict[str, Any]) -> dict[str, Any]:
    config = dict(dataset.get("config") or {})
    start_date = phase8.date.fromisoformat(str(config["start_date"]))
    end_date = phase8.date.fromisoformat(str(config["end_date"]))
    benchmark = str(config.get("benchmark") or "QQQ")
    universe = tuple(dict.fromkeys(str(ticker).upper() for ticker in config.get("universe", [])))
    warmup_start = start_date - phase8.timedelta(days=120)
    fetch_end = phase8.clamp_fetch_end(end_date)
    symbols = tuple(dict.fromkeys((*universe, benchmark)))
    price_series, _ = phase8._fetch_price_series(symbols=symbols, start_date=warmup_start, end_date=fetch_end)
    for row in dataset.get("rows", []):
        ticker = str(row.get("ticker") or "").upper()
        entry_timestamp = str(row.get("entry_timestamp") or row.get("date") or "")
        if not ticker or not entry_timestamp:
            continue
        entry_day = phase8.date.fromisoformat(entry_timestamp)
        for horizon in HORIZONS:
            key = _future_return_key(horizon)
            if row.get(key) is None:
                row[key] = phase8.replay._future_return(price_series.get(ticker, []), entry_day, horizon)
    return dataset


def run_phase2(
    *,
    raw_replay: Path,
    cache_path: Path,
    master_csv: Path,
    master_json: Path,
    attribution_json: Path,
    signal_scan_json: Path,
    ablation_json: Path,
    neighbor_json: Path,
    interaction_json: Path,
    final_json: Path,
) -> dict[str, Any]:
    dataset = load_candidate_panel(raw_replay, cache_path)
    dataset = enrich_panel_with_forward_returns(dataset)
    master_rows = build_master_table_rows(dataset["rows"])
    _write_csv(master_csv, master_rows)
    master_json.write_text(json.dumps(master_rows, indent=2) + "\n")

    attribution = build_alpha_attribution_matrix(master_rows)
    attribution_json.write_text(json.dumps(attribution, indent=2) + "\n")

    signal_columns = [
        key for key in master_rows[0].keys()
        if key.startswith(("signal_", "price_", "component_", "flow_"))
    ]
    scans = run_univariate_signal_scans(master_rows, signal_columns=signal_columns)
    signal_scan_json.write_text(json.dumps(scans, indent=2) + "\n")

    ablations = run_funnel_ablations(master_rows)
    ablation_json.write_text(json.dumps(ablations, indent=2) + "\n")

    neighbor_summary = run_neighbor_boundary_tests(master_rows)
    neighbor_json.write_text(json.dumps(neighbor_summary, indent=2) + "\n")

    interactions = run_interaction_discovery(master_rows, signal_columns=signal_columns)
    interaction_json.write_text(json.dumps(interactions, indent=2) + "\n")

    candidates = _strong_source_candidates(scans, attribution, ablations, neighbor_summary)
    verdict = build_phase2_verdict(
        source_candidates=candidates,
        boundary_summary=neighbor_summary,
        ablation_report=ablations,
    )
    final_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "candidate_count": len(master_rows),
        "discovered_alpha_source_candidates": candidates[:10],
        "evidence_strength": verdict["evidence_strength"],
        "verdict": verdict["verdict"],
        "alpha_source_located": verdict["alpha_source_located"],
        "regime_audit_justified": verdict["regime_audit_justified"],
        "funnel_optimization_justified": verdict["funnel_optimization_justified"],
        "strongest_source_candidate": verdict["strongest_source_candidate"],
        "supporting_evidence": {
            "boundary_summary": neighbor_summary,
            "ablation_report": ablations,
        },
        "artifacts": {
            "master_csv": str(master_csv),
            "master_json": str(master_json),
            "attribution_json": str(attribution_json),
            "signal_scan_json": str(signal_scan_json),
            "ablation_json": str(ablation_json),
            "neighbor_json": str(neighbor_json),
            "interaction_json": str(interaction_json),
        },
    }
    final_json.write_text(json.dumps(final_payload, indent=2) + "\n")
    return final_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 2 alpha source discovery audit.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--master-csv", type=Path, default=DEFAULT_MASTER_CSV)
    parser.add_argument("--master-json", type=Path, default=DEFAULT_MASTER_JSON)
    parser.add_argument("--attribution-json", type=Path, default=DEFAULT_ATTRIBUTION_JSON)
    parser.add_argument("--signal-scan-json", type=Path, default=DEFAULT_SIGNAL_SCAN_JSON)
    parser.add_argument("--ablation-json", type=Path, default=DEFAULT_ABLATION_JSON)
    parser.add_argument("--neighbor-json", type=Path, default=DEFAULT_NEIGHBOR_JSON)
    parser.add_argument("--interaction-json", type=Path, default=DEFAULT_INTERACTION_JSON)
    parser.add_argument("--final-json", type=Path, default=DEFAULT_FINAL_JSON)
    args = parser.parse_args()

    payload = run_phase2(
        raw_replay=args.raw_replay,
        cache_path=args.cache_path,
        master_csv=args.master_csv,
        master_json=args.master_json,
        attribution_json=args.attribution_json,
        signal_scan_json=args.signal_scan_json,
        ablation_json=args.ablation_json,
        neighbor_json=args.neighbor_json,
        interaction_json=args.interaction_json,
        final_json=args.final_json,
    )
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
