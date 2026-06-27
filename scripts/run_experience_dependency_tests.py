#!/usr/bin/env python3
"""Run focused dependency tests for the production replay workflow.

Outputs:
  - experience_ablation_report.json
  - lag_test_report.json

The script intentionally compares:
  - Baseline vs experience read/write off/on ablation
  - Baseline vs one-day feature-lag replay (lagged features)
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE
from mypeice.agents.investment.weekly_plan import RANKING_MODE_NEXTGEN
from run_production_workflow_replay import ReplayPolicy, run_replay


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    q = max(0.0, min(1.0, q))
    idx = q * (len(values) - 1)
    lo = int(idx)
    hi = min(len(values) - 1, lo + 1)
    frac = idx - lo
    if lo == hi:
        return values[lo]
    return values[lo] * (1.0 - frac) + values[hi] * frac


def _score_distribution(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scores: list[float] = []
    for row in rows:
        score = _to_float(row.get("final_ranking_score"))
        if score is None:
            score = _to_float(row.get("ranking_score"))
        if score is None:
            score = _to_float(row.get("score"))
        if score is not None:
            scores.append(score)
    if not scores:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "p10": None,
            "p50": None,
            "p90": None,
            "min": None,
            "max": None,
        }
    scores = sorted(scores)
    n = len(scores)
    return {
        "count": n,
        "mean": round(sum(scores) / n, 6),
        "median": round(statistics.median(scores), 6),
        "p10": round(_safe_quantile(scores, 0.10), 6),
        "p50": round(_safe_quantile(scores, 0.50), 6),
        "p90": round(_safe_quantile(scores, 0.90), 6),
        "min": round(scores[0], 6),
        "max": round(scores[-1], 6),
    }


def _daily_rankings(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    buckets: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        day = row.get("date")
        if not day:
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        if not ticker:
            continue
        score = _to_float(row.get("final_ranking_score"))
        if score is None:
            score = _to_float(row.get("ranking_score"))
        if score is None:
            score = _to_float(row.get("score"))
        if score is None:
            continue
        buckets[str(day)].append((ticker, score))
    ordered: dict[str, list[str]] = {}
    for key, items in buckets.items():
        ordered[key] = [
            ticker
            for ticker, _ in sorted(items, key=lambda item: item[1], reverse=True)
        ]
    return ordered


def _compare_rankings(
    baseline_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    base_by_day = _daily_rankings(baseline_rows)
    cand_by_day = _daily_rankings(candidate_rows)
    all_days = sorted(set(base_by_day) | set(cand_by_day))
    top1_match = 0
    top1_total = 0
    top5_jaccard = []
    rank_shift = []
    top1_changed = 0

    for day in all_days:
        base_order = base_by_day.get(day) or []
        cand_order = cand_by_day.get(day) or []
        if not base_order or not cand_order:
            continue

        top1_total += 1
        if base_order[0] == cand_order[0]:
            top1_match += 1
        else:
            top1_changed += 1

        base_top5 = base_order[:5]
        cand_top5 = cand_order[:5]
        inter = set(base_top5) & set(cand_top5)
        union = set(base_top5) | set(cand_top5)
        if union:
            top5_jaccard.append(len(inter) / len(union))

        base_rank = {ticker: idx for idx, ticker in enumerate(base_order, start=1)}
        cand_rank = {ticker: idx for idx, ticker in enumerate(cand_order, start=1)}
        common = set(base_rank) & set(cand_rank)
        for ticker in common:
            if base_rank[ticker] <= 20 and cand_rank[ticker] <= 20:
                rank_shift.append(abs(base_rank[ticker] - cand_rank[ticker]))

    top1_match_rate = round(top1_match / top1_total, 6) if top1_total else None
    top5_jaccard_mean = (
        round(sum(top5_jaccard) / len(top5_jaccard), 6) if top5_jaccard else None
    )
    median_rank_shift = (
        round(statistics.median(rank_shift), 6) if rank_shift else None
    )
    mean_rank_shift = round(sum(rank_shift) / len(rank_shift), 6) if rank_shift else None
    return {
        "sample_day_count": len(all_days),
        "top1_match_rate": top1_match_rate,
        "top1_changed_count": top1_changed,
        "top1_stability_rate": top1_match_rate,
        "top5_jaccard_mean": top5_jaccard_mean,
        "median_abs_rank_delta_top20": median_rank_shift,
        "mean_abs_rank_delta_top20": mean_rank_shift,
    }


def _extract_summary(report: dict[str, Any]) -> dict[str, Any]:
    lm = report["layer_metrics"]
    portfolio = lm["portfolio"]
    deployment = lm["deployment"]
    trade_metrics = deployment["trade_metrics"]
    return {
        "scorecard_count": len(report.get("scorecard_rows") or []),
        "candidate_count": len(report.get("scorecard_rows") or []),
        "portfolio": {
            "alpha": portfolio.get("total_return"),
            "sharpe_daily": portfolio.get("sharpe_daily"),
            "max_drawdown": portfolio.get("max_drawdown"),
            "points": portfolio.get("points"),
        },
        "deployment_count": deployment.get("deployment_count", 0),
        "trade_count": trade_metrics.get("trade_count", 0),
        "trades": len(report.get("trades") or []),
        "score_distribution": _score_distribution(report.get("scorecard_rows") or []),
    }


def _case_payload(
    name: str,
    start_date: date,
    end_date: date,
    universe: tuple[str, ...],
    args: argparse.Namespace,
    policy: ReplayPolicy,
    *,
    lag_features: bool = False,
    enforce_forbidden_decision_fields: bool = True,
) -> dict[str, Any]:
    report = run_replay(
        start_date=start_date,
        end_date=end_date,
        universe=universe,
        benchmark=args.benchmark,
        rebalance_days=args.rebalance_days,
        initial_cash=args.initial_cash,
        max_position_pct=args.max_position_pct,
        news_window_days=args.news_window_days,
        min_dollar_volume=args.min_dollar_volume,
        fetch_news=not args.no_news_fetch,
        policy=policy,
        ranking_mode=args.ranking_mode,
        lag_features=lag_features,
        enforce_forbidden_decision_fields=enforce_forbidden_decision_fields,
    )
    summary = _extract_summary(report)
    summary["policy"] = {
        "experience_read": policy.enable_experience_read,
        "experience_write": policy.enable_experience_write,
        "lag_features": lag_features,
        "enforce_forbidden_decision_fields": enforce_forbidden_decision_fields,
    }
    summary["scorecard_rows"] = len(report.get("scorecard_rows") or [])
    summary["funnel"] = {
        "candidate_generated": len(report.get("scorecard_rows") or []),
        "scorecard_rows": len(report.get("scorecard_rows") or []),
        "trades": len(report.get("trades") or []),
        "status": "PASS"
        if (report.get("scorecard_rows") and report.get("trades") is not None)
        else "EMPTY",
    }
    return {"name": name, "report_path": "", "summary": summary, "raw": report}


def _delta(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round(b - a, 6)


def _build_ablation_report(
    baseline_name: str,
    results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    baseline_summary = results[baseline_name]["summary"]
    out = []
    for row in results.values():
        summary = row["summary"]
        out.append(
            {
                "test": row["name"],
                "alpha": summary["portfolio"]["alpha"],
                "sharpe_daily": summary["portfolio"]["sharpe_daily"],
                "max_drawdown": summary["portfolio"]["max_drawdown"],
                "trades": summary["trade_count"],
                "deployments": summary["deployment_count"],
                "score_distribution": summary["score_distribution"],
                "ranking_changes": _compare_rankings(
                    results[baseline_name]["raw"]["scorecard_rows"],
                    row["raw"]["scorecard_rows"],
                ),
                "candidate_count": summary["candidate_count"],
                "trade_funnel": summary["funnel"],
            }
        )
    ablation = []
    for name, row in results.items():
        if name == baseline_name:
            continue
        delta_summary = {
            "test": name,
            "alpha_delta": _delta(
                baseline_summary["portfolio"]["alpha"],
                row["summary"]["portfolio"]["alpha"],
            ),
            "sharpe_delta": _delta(
                baseline_summary["portfolio"]["sharpe_daily"],
                row["summary"]["portfolio"]["sharpe_daily"],
            ),
            "drawdown_delta": _delta(
                baseline_summary["portfolio"]["max_drawdown"],
                row["summary"]["portfolio"]["max_drawdown"],
            ),
            "trade_delta": (
                row["summary"]["trade_count"]
                - baseline_summary["trade_count"]
            ),
            "deployment_delta": (
                row["summary"]["deployment_count"]
                - baseline_summary["deployment_count"]
            ),
        }
        ablation.append(delta_summary)
    return {
        "summary": out,
        "pairwise_delta_to_baseline": ablation,
        "funnel_status": {
            test_name: row["summary"]["funnel"]
            for test_name, row in results.items()
        },
        "portfolio_metric_focus": "alpha / sharpe_daily / max_drawdown",
    }


def _build_lag_report(
    baseline: dict[str, Any],
    lagged: dict[str, Any],
) -> dict[str, Any]:
    return {
        "test": "lagged_features_replay_6m",
        "baseline": {
            "alpha": baseline["summary"]["portfolio"]["alpha"],
            "sharpe_daily": baseline["summary"]["portfolio"]["sharpe_daily"],
            "max_drawdown": baseline["summary"]["portfolio"]["max_drawdown"],
            "trades": baseline["summary"]["trade_count"],
            "deployments": baseline["summary"]["deployment_count"],
            "score_distribution": baseline["summary"]["score_distribution"],
            "ranking_changes": _compare_rankings(
                baseline["raw"]["scorecard_rows"],
                baseline["raw"]["scorecard_rows"],
            ),
        },
        "lagged_features": {
            "alpha": lagged["summary"]["portfolio"]["alpha"],
            "sharpe_daily": lagged["summary"]["portfolio"]["sharpe_daily"],
            "max_drawdown": lagged["summary"]["portfolio"]["max_drawdown"],
            "trades": lagged["summary"]["trade_count"],
            "deployments": lagged["summary"]["deployment_count"],
            "score_distribution": lagged["summary"]["score_distribution"],
            "ranking_changes": _compare_rankings(
                baseline["raw"]["scorecard_rows"],
                lagged["raw"]["scorecard_rows"],
            ),
        },
        "delta": {
            "alpha_delta": _delta(
                baseline["summary"]["portfolio"]["alpha"],
                lagged["summary"]["portfolio"]["alpha"],
            ),
            "sharpe_delta": _delta(
                baseline["summary"]["portfolio"]["sharpe_daily"],
                lagged["summary"]["portfolio"]["sharpe_daily"],
            ),
            "drawdown_delta": _delta(
                baseline["summary"]["portfolio"]["max_drawdown"],
                lagged["summary"]["portfolio"]["max_drawdown"],
            ),
            "trade_delta": (
                lagged["summary"]["trade_count"]
                - baseline["summary"]["trade_count"]
            ),
            "deployment_delta": (
                lagged["summary"]["deployment_count"]
                - baseline["summary"]["deployment_count"]
            ),
        },
        "funnel_status": {
            "baseline": baseline["summary"]["funnel"],
            "lagged": lagged["summary"]["funnel"],
        },
    }


def _safe_path(v: str) -> Path:
    return Path(v).expanduser().resolve()


def _parse_universe(raw: str, max_tickers: int) -> tuple[str, ...]:
    items = [item.strip().upper() for item in raw.split(",") if item.strip()]
    if not items:
        return tuple(DEFAULT_ALPHA_UNIVERSE[:max_tickers])
    return tuple(items[:max_tickers])


def _parse_args() -> argparse.Namespace:
    today = datetime.now().date()
    parser = argparse.ArgumentParser(
        description="Compare experience read/write ablation and lagged-features replay safety.",
    )
    parser.add_argument("--start-date", default=(today - timedelta(days=183)).isoformat())
    parser.add_argument("--end-date", default=today.isoformat())
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--rebalance-days", type=int, default=1)
    parser.add_argument("--initial-cash", type=float, default=100_000.0)
    parser.add_argument("--max-position-pct", type=float, default=0.02)
    parser.add_argument("--news-window-days", type=int, default=3)
    parser.add_argument("--min-dollar-volume", type=float, default=5_000_000.0)
    parser.add_argument("--universe", default=",".join(DEFAULT_ALPHA_UNIVERSE))
    parser.add_argument("--max-tickers", type=int, default=24)
    parser.add_argument("--no-news-fetch", action="store_true")
    parser.add_argument(
        "--ranking-mode",
        default=RANKING_MODE_NEXTGEN,
        choices=(RANKING_MODE_NEXTGEN,),
    )
    parser.add_argument(
        "--experience-ablation-report",
        default="experience_ablation_report.json",
    )
    parser.add_argument("--lag-test-report", default="lag_test_report.json")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    start_date = date.fromisoformat(args.start_date)
    end_date = date.fromisoformat(args.end_date)
    universe = _parse_universe(args.universe, max_tickers=args.max_tickers)

    run_kwargs = dict(
        start_date=start_date,
        end_date=end_date,
        universe=universe,
        benchmark=args.benchmark.upper(),
        rebalance_days=args.rebalance_days,
        initial_cash=args.initial_cash,
        max_position_pct=args.max_position_pct,
        news_window_days=args.news_window_days,
        min_dollar_volume=args.min_dollar_volume,
        news_fetch=not args.no_news_fetch,
        ranking_mode=args.ranking_mode,
    )

    cases: dict[str, dict[str, Any]] = {}

    base_policy = ReplayPolicy(enable_experience_read=True, enable_experience_write=True)
    cases["baseline"] = _case_payload("Baseline", start_date, end_date, universe, args, base_policy)
    cases["read_write_off"] = _case_payload(
        "Read+Write Off",
        start_date,
        end_date,
        universe,
        args,
        ReplayPolicy(enable_experience_read=False, enable_experience_write=False),
    )
    cases["read_only"] = _case_payload(
        "Read Only",
        start_date,
        end_date,
        universe,
        args,
        ReplayPolicy(enable_experience_read=True, enable_experience_write=False),
    )
    cases["write_only"] = _case_payload(
        "Write Only",
        start_date,
        end_date,
        universe,
        args,
        ReplayPolicy(enable_experience_read=False, enable_experience_write=True),
    )

    ablation_report = {
        "generated_at": datetime.now().isoformat(),
        "config": run_kwargs,
        "tests": _build_ablation_report("baseline", cases),
    }

    lag_baseline = cases["baseline"]
    lagged = _case_payload(
        "Lagged",
        start_date,
        end_date,
        universe,
        args,
        base_policy,
        lag_features=True,
    )
    lag_report = {
        "generated_at": datetime.now().isoformat(),
        "config": run_kwargs,
        "test": _build_lag_report(lag_baseline, lagged),
    }

    out_ablation = _safe_path(args.experience_ablation_report)
    out_lag = _safe_path(args.lag_test_report)
    out_ablation.write_text(json.dumps(ablation_report, indent=2, default=str), encoding="utf-8")
    out_lag.write_text(json.dumps(lag_report, indent=2, default=str), encoding="utf-8")

    print("experience_ablation_report:", out_ablation)
    print("lag_test_report:", out_lag)


if __name__ == "__main__":
    main()
