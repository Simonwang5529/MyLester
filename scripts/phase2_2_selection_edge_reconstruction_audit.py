"""
Phase 2.2 - Selection Edge Reconstruction Audit.

Audit-only methodology:
- treat Emerging Tech and Energy as opportunity universes rather than validated alpha
- remove theme-level basket effects before evaluating selection edge
- test within-theme ranking and execution quality without changing production logic
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import phase2_1_source_isolation_audit as phase21


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_CACHE = REPO_ROOT / "tmp" / "phase2_2_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "phase2_2_selection_edge_reconstruction_report.json"
DEFAULT_MD = REPO_ROOT / "phase2_2_selection_edge_reconstruction_summary.md"
THEMES = ("Emerging Tech", "Energy")
RANK_COLUMNS = [
    "ranking_score",
    "flow_relative_strength_20d",
    "flow_theme_rotation_score",
    "signal_capital_flow_score",
    "signal_predictive_signal_score",
    "signal_momentum",
    "signal_sector_flow",
    "signal_industry_flow",
]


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


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if not stdev:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0) / len(values), 6) if values else None


def _outlier_contribution(values: list[float]) -> float | None:
    positives = sorted((value for value in values if value > 0), reverse=True)
    total = sum(positives)
    if not positives or total <= 0:
        return None
    take = max(1, math.ceil(len(positives) * 0.1))
    return round(sum(positives[:take]) / total, 6)


def _bucket_metrics(rows: list[dict[str, Any]], *, metric_prefix: str = "forward_return") -> dict[str, Any]:
    metrics: dict[str, Any] = {"basket_size": len(rows)}
    for horizon in (1, 5, 10, 20):
        returns = [float(row[f"forward_return_{horizon}d"]) for row in rows if row.get(f"forward_return_{horizon}d") is not None]
        alphas = [float(row[f"forward_alpha_{horizon}d"]) for row in rows if row.get(f"forward_alpha_{horizon}d") is not None]
        metrics[f"equal_weight_return_{horizon}d"] = _mean(returns)
        metrics[f"equal_weight_alpha_{horizon}d"] = _mean(alphas)
        if horizon == 20:
            metrics["median_return"] = _median(returns)
            metrics["hit_rate"] = _hit_rate(returns)
    return metrics


def build_theme_level_opportunity_universe(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("date") or "")].append(row)
    out: dict[str, dict[str, Any]] = {}
    for day, day_rows in grouped.items():
        emerging = [row for row in day_rows if row.get("theme_cluster") == "Emerging Tech"]
        energy = [row for row in day_rows if row.get("theme_cluster") == "Energy"]
        both = [row for row in day_rows if row.get("theme_cluster") in THEMES]
        non_theme = [row for row in day_rows if row.get("theme_cluster") not in THEMES]
        out[day] = {
            "Emerging Tech candidates": _bucket_metrics(emerging),
            "Energy candidates": _bucket_metrics(energy),
            "Emerging Tech + Energy candidates": _bucket_metrics(both),
            "non-theme candidates": _bucket_metrics(non_theme),
        }
    return out


def compute_theme_neutral_alpha(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row.get("date") or ""), str(row.get("theme_cluster") or ""))].append(row)
    enriched: list[dict[str, Any]] = []
    for row in rows:
        theme_rows = grouped[(str(row.get("date") or ""), str(row.get("theme_cluster") or ""))]
        rejected_rows = [candidate for candidate in theme_rows if not candidate.get("executed")]
        updated = dict(row)
        for horizon in (1, 5, 10, 20):
            own_return = _safe_float(row.get(f"forward_return_{horizon}d"))
            peer_rows = [
                candidate for candidate in theme_rows
                if str(candidate.get("ticker") or "") != str(row.get("ticker") or "")
            ]
            basket_returns = [
                float(candidate[f"forward_return_{horizon}d"])
                for candidate in peer_rows
                if candidate.get(f"forward_return_{horizon}d") is not None
            ]
            rejected_returns = [
                float(candidate[f"forward_return_{horizon}d"])
                for candidate in rejected_rows
                if candidate.get(f"forward_return_{horizon}d") is not None
            ]
            theme_mean = statistics.mean(basket_returns) if basket_returns else None
            rejected_mean = statistics.mean(rejected_returns) if rejected_returns else theme_mean
            updated[f"theme_neutral_alpha_{horizon}d"] = (
                round(float(own_return) - float(theme_mean), 6)
                if own_return is not None and theme_mean is not None
                else None
            )
            updated[f"theme_neutral_alpha_vs_rejected_{horizon}d"] = (
                round(float(own_return) - float(rejected_mean), 6)
                if own_return is not None and rejected_mean is not None
                else None
            )
        enriched.append(updated)
    return enriched


def summarize_theme_neutral_alpha(rows: list[dict[str, Any]]) -> dict[str, Any]:
    executed = [row for row in rows if row.get("executed")]
    report: dict[str, Any] = {}
    for horizon in (1, 5, 10, 20):
        values = [
            float(row[f"theme_neutral_alpha_{horizon}d"])
            for row in executed
            if row.get(f"theme_neutral_alpha_{horizon}d") is not None
        ]
        rejected_values = [
            float(row[f"theme_neutral_alpha_vs_rejected_{horizon}d"])
            for row in executed
            if row.get(f"theme_neutral_alpha_vs_rejected_{horizon}d") is not None
        ]
        report[f"{horizon}d"] = {
            "mean": _mean(values),
            "median": _median(values),
            "hit_rate": _hit_rate(values),
            "t_stat": _t_stat(values),
            "sample_size": len(values),
            "mean_vs_rejected": _mean(rejected_values),
            "median_vs_rejected": _median(rejected_values),
        }
    return report


def _group_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [float(row["forward_return_20d"]) for row in rows if row.get("forward_return_20d") is not None]
    alphas = [float(row["forward_alpha_20d"]) for row in rows if row.get("forward_alpha_20d") is not None]
    neutral = [float(row["theme_neutral_alpha_20d"]) for row in rows if row.get("theme_neutral_alpha_20d") is not None]
    pnl_values = [float(row["pnl"]) for row in rows if row.get("pnl") is not None]
    total_abs = sum(abs(value) for value in pnl_values)
    max_abs = max((abs(value) for value in pnl_values), default=None)
    return {
        "sample_size": len(rows),
        "mean_return": _mean(returns),
        "mean_alpha": _mean(alphas),
        "theme_neutral_alpha": _mean(neutral),
        "hit_rate": _hit_rate(neutral or returns),
        "t_stat": _t_stat(neutral or returns),
        "max_single_trade_contribution": (
            round(max_abs / total_abs, 6) if max_abs is not None and total_abs > 0 else None
        ),
        "outlier_contribution": _outlier_contribution(neutral or returns),
    }


def run_within_theme_selection_test(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped_by_theme_date: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped_by_theme_date[(str(row.get("theme_cluster") or ""), str(row.get("date") or ""))].append(row)

    report: dict[str, dict[str, Any]] = {}
    for theme in THEMES:
        theme_rows = [row for row in rows if row.get("theme_cluster") == theme]
        if not theme_rows:
            continue
        executed: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        random_candidates: list[dict[str, Any]] = []
        top_liquidity: list[dict[str, Any]] = []
        top_ranking: list[dict[str, Any]] = []
        equal_weight: list[dict[str, Any]] = []
        for (row_theme, _day), day_rows in grouped_by_theme_date.items():
            if row_theme != theme:
                continue
            day_sorted = sorted(day_rows, key=lambda row: float(row.get("ranking_score") or 0.0), reverse=True)
            day_rejected = [row for row in day_sorted if not row.get("executed")]
            day_executed = [row for row in day_sorted if row.get("executed")]
            executed.extend(day_executed)
            rejected.extend(day_rejected)
            if day_rows:
                random_candidates.append(day_rows[0])
                equal_weight.append(_synthetic_basket_row(day_rows, theme, "equal_weight"))
                top_ranking.append(day_sorted[0])
                liquidity_sorted = sorted(day_rows, key=lambda row: _liquidity_rank(row.get("liquidity_bucket")))
                top_liquidity.append(liquidity_sorted[0])
        report[theme] = {
            "executed trades": _group_summary(executed),
            "same-date same-theme rejected candidates": _group_summary(rejected),
            "same-date same-theme random candidates": _group_summary(random_candidates),
            "same-date same-theme top liquidity candidates": _group_summary(top_liquidity),
            "same-date same-theme top ranking_score candidates": _group_summary(top_ranking),
            "same-date same-theme equal-weight basket": _group_summary(equal_weight),
        }
    return report


def _liquidity_rank(bucket: Any) -> int:
    order = {"very_high": 0, "high": 1, "normal": 2, "low": 3}
    return order.get(str(bucket or ""), 9)


def _synthetic_basket_row(rows: list[dict[str, Any]], theme: str, label: str) -> dict[str, Any]:
    base = {"ticker": label, "theme_cluster": theme}
    for horizon in (1, 5, 10, 20):
        returns = [float(row[f"forward_return_{horizon}d"]) for row in rows if row.get(f"forward_return_{horizon}d") is not None]
        alphas = [float(row[f"forward_alpha_{horizon}d"]) for row in rows if row.get(f"forward_alpha_{horizon}d") is not None]
        base[f"forward_return_{horizon}d"] = statistics.mean(returns) if returns else None
        base[f"forward_alpha_{horizon}d"] = statistics.mean(alphas) if alphas else None
        neutral = [float(row[f"theme_neutral_alpha_{horizon}d"]) for row in rows if row.get(f"theme_neutral_alpha_{horizon}d") is not None]
        base[f"theme_neutral_alpha_{horizon}d"] = statistics.mean(neutral) if neutral else None
    base["pnl"] = None
    return base


def _quantile_bins(values: list[tuple[float, dict[str, Any]]], parts: int) -> list[list[dict[str, Any]]]:
    ordered = sorted(values, key=lambda item: item[0])
    out: list[list[dict[str, Any]]] = []
    size = len(ordered)
    for idx in range(parts):
        start = math.floor(idx * size / parts)
        end = math.floor((idx + 1) * size / parts)
        if end <= start:
            continue
        out.append([row for _, row in ordered[start:end]])
    return out


def run_rank_quality_inside_theme(rows: list[dict[str, Any]], *, rank_columns: list[str] = RANK_COLUMNS) -> dict[str, list[dict[str, Any]]]:
    report: dict[str, list[dict[str, Any]]] = {}
    for theme in THEMES:
        theme_rows = [row for row in rows if row.get("theme_cluster") == theme]
        theme_report: list[dict[str, Any]] = []
        for column in rank_columns:
            usable = [(_safe_float(row.get(column)), row) for row in theme_rows if _safe_float(row.get(column)) is not None and row.get("theme_neutral_alpha_20d") is not None]
            if len(usable) < 10:
                continue
            parts = 10 if len(usable) >= 30 else 5
            bins = _quantile_bins(usable, parts)
            deciles: list[dict[str, Any]] = []
            means: list[float | None] = []
            for idx, group in enumerate(bins, start=1):
                neutral = [float(row["theme_neutral_alpha_20d"]) for row in group if row.get("theme_neutral_alpha_20d") is not None]
                deciles.append({"bucket": idx, "n": len(group), "mean_theme_neutral_alpha_20d": _mean(neutral), "t_stat_20d": _t_stat(neutral)})
                means.append(_mean(neutral))
            top = deciles[-1]["mean_theme_neutral_alpha_20d"]
            bottom = deciles[0]["mean_theme_neutral_alpha_20d"]
            monotonic = all(
                means[idx] is not None and means[idx + 1] is not None and means[idx + 1] >= means[idx] - 0.002
                for idx in range(len(means) - 1)
            )
            top_group = bins[-1]
            bottom_group = bins[0]
            spreads = [
                float(row["theme_neutral_alpha_20d"]) for row in top_group if row.get("theme_neutral_alpha_20d") is not None
            ] + [
                -float(row["theme_neutral_alpha_20d"]) for row in bottom_group if row.get("theme_neutral_alpha_20d") is not None
            ]
            theme_report.append(
                {
                    "rank_column": column,
                    "bucket_type": "decile" if parts == 10 else "quintile",
                    "buckets": deciles,
                    "top_bottom_spread_20d": round((top or 0.0) - (bottom or 0.0), 6) if top is not None and bottom is not None else None,
                    "monotonicity": monotonic,
                    "t_stat_20d": _t_stat(spreads),
                }
            )
        report[theme] = theme_report
    return report


def run_execution_boundary_inside_theme(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row.get("theme_cluster") or ""), str(row.get("date") or ""))].append(row)
    pairs: list[dict[str, Any]] = []
    for (theme, _day), day_rows in grouped.items():
        executed_rows = [row for row in day_rows if row.get("executed")]
        rejected_rows = [row for row in day_rows if not row.get("executed")]
        for executed in executed_rows:
            candidates = [
                row for row in rejected_rows
                if str(row.get("liquidity_bucket") or "") == str(executed.get("liquidity_bucket") or "")
            ]
            if not candidates:
                candidates = rejected_rows
            if not candidates:
                continue
            best = min(
                candidates,
                key=lambda row: (
                    abs(float(row.get("ranking_score") or 0.0) - float(executed.get("ranking_score") or 0.0)),
                    str(row.get("beta_bucket") or "") != str(executed.get("beta_bucket") or ""),
                    str(row.get("news_proximity") or "") != str(executed.get("news_proximity") or ""),
                ),
            )
            pairs.append(
                {
                    "theme_cluster": theme,
                    "executed_ticker": executed.get("ticker"),
                    "matched_rejected_ticker": best.get("ticker"),
                    "spread_20d": round(float(executed.get("theme_neutral_alpha_20d") or 0.0) - float(best.get("theme_neutral_alpha_20d") or 0.0), 6),
                }
            )
    spreads = [float(pair["spread_20d"]) for pair in pairs]
    overall = {
        "sample_size": len(spreads),
        "mean_spread_20d": _mean(spreads),
        "median_spread_20d": _median(spreads),
        "win_rate": _hit_rate(spreads),
        "t_stat_20d": _t_stat(spreads),
    }
    return {"overall": overall, "pairs": pairs}


def build_phase2_2_verdict(
    *,
    theme_neutral_summary: dict[str, Any],
    within_theme_report: dict[str, Any],
    boundary_report: dict[str, Any],
) -> dict[str, Any]:
    neutral_20d = theme_neutral_summary.get("20d", {})
    boundary = boundary_report.get("overall", {})
    sample = int(boundary.get("sample_size") or 0)
    pass_condition = bool(
        sample >= 20
        and (_safe_float(neutral_20d.get("mean")) or 0.0) > 0
        and (_safe_float(neutral_20d.get("median")) or 0.0) > 0
        and (_safe_float(neutral_20d.get("hit_rate")) or 0.0) > 0.55
        and (_safe_float(boundary.get("mean_spread_20d")) or 0.0) > 0
        and (_safe_float(boundary.get("median_spread_20d")) or 0.0) > 0
        and (_safe_float(boundary.get("win_rate")) or 0.0) > 0.55
        and (_safe_float(boundary.get("t_stat_20d")) or 0.0) > 1.5
    )
    if sample < 10:
        final_verdict = "INSUFFICIENT_THEME_SAMPLE"
    elif pass_condition:
        final_verdict = "WITHIN_THEME_SELECTION_ALPHA_CONFIRMED"
    else:
        executed_edges = []
        comparator_edges = []
        for theme_payload in within_theme_report.values():
            executed_edges.append(_safe_float(theme_payload.get("executed trades", {}).get("theme_neutral_alpha")) or 0.0)
            for key in (
                "same-date same-theme rejected candidates",
                "same-date same-theme random candidates",
                "same-date same-theme equal-weight basket",
                "same-date same-theme top liquidity candidates",
                "same-date same-theme top ranking_score candidates",
            ):
                comparator_edges.append(_safe_float(theme_payload.get(key, {}).get("theme_neutral_alpha")) or 0.0)
        if executed_edges and comparator_edges and max(executed_edges) <= max(comparator_edges):
            final_verdict = "THEME_BASKET_ONLY_NO_SELECTION_EDGE"
        else:
            final_verdict = "WEAK_WITHIN_THEME_SIGNAL_UNCONFIRMED"
    return {"final_verdict": final_verdict, "pass_condition_met": pass_condition}


def build_summary_markdown(
    *,
    verdict: dict[str, Any],
    theme_neutral_summary: dict[str, Any],
    boundary_report: dict[str, Any],
) -> str:
    return "\n".join(
        [
            "# Phase 2.2 Selection Edge Reconstruction Summary",
            "",
            f"- Final verdict: `{verdict['final_verdict']}`",
            f"- Pass condition met: `{verdict['pass_condition_met']}`",
            f"- 20d theme-neutral mean: `{theme_neutral_summary['20d'].get('mean')}`",
            f"- 20d theme-neutral median: `{theme_neutral_summary['20d'].get('median')}`",
            f"- 20d theme-neutral hit rate: `{theme_neutral_summary['20d'].get('hit_rate')}`",
            f"- Boundary mean spread 20d: `{boundary_report['overall'].get('mean_spread_20d')}`",
            f"- Boundary win rate: `{boundary_report['overall'].get('win_rate')}`",
            f"- Boundary t-stat 20d: `{boundary_report['overall'].get('t_stat_20d')}`",
            "",
        ]
    )


def run_phase2_2(
    *,
    raw_replay: Path,
    cache_path: Path,
    out_json: Path,
    out_md: Path,
) -> dict[str, Any]:
    rows = phase21.build_audit_rows(raw_replay, cache_path)
    rows = compute_theme_neutral_alpha(rows)
    universe = build_theme_level_opportunity_universe(rows)
    neutral_summary = summarize_theme_neutral_alpha(rows)
    within_theme = run_within_theme_selection_test(rows)
    rank_quality = run_rank_quality_inside_theme(rows)
    boundary = run_execution_boundary_inside_theme(rows)
    verdict = build_phase2_2_verdict(
        theme_neutral_summary=neutral_summary,
        within_theme_report=within_theme,
        boundary_report=boundary,
    )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "theme_level_opportunity_universe": universe,
        "theme_neutral_alpha": neutral_summary,
        "within_theme_selection_test": within_theme,
        "rank_quality_inside_theme": rank_quality,
        "execution_boundary_inside_theme": boundary,
        "final_verdict": verdict["final_verdict"],
        "pass_condition_met": verdict["pass_condition_met"],
    }
    out_json.write_text(json.dumps(payload, indent=2) + "\n")
    out_md.write_text(build_summary_markdown(verdict=verdict, theme_neutral_summary=neutral_summary, boundary_report=boundary))
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 2.2 selection edge reconstruction audit.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    args = parser.parse_args()
    payload = run_phase2_2(
        raw_replay=args.raw_replay,
        cache_path=args.cache_path,
        out_json=args.out_json,
        out_md=args.out_md,
    )
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
