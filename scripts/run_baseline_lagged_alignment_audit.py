#!/usr/bin/env python3
"""Build a timestamp-alignment audit for baseline vs lagged-6m replay.

Focus:
- row-level timestamp lineage for baseline and lagged replay
- baseline-vs-lagged ranking/trade/deployment comparison
- hard validation gates for time alignment safety

No strategy-score logic is changed; this script only executes replay runs and
inspects outputs.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE
from mypeice.agents.investment.weekly_plan import RANKING_MODE_NEXTGEN
from run_production_workflow_replay import run_replay, ReplayPolicy
from run_real_month_news_backtest import _visible_news
from run_real_month_news_backtest import fetch_real_events


def _to_path(v: str) -> Path:
    return Path(v).expanduser().resolve()


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_str(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


def _parse_date(value: Any) -> date | None:
    s = _to_str(value)
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except Exception:
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        except Exception:
            return None


def _parse_dt(value: Any) -> datetime | None:
    s = _to_str(value)
    if not s:
        return None
    s2 = s.replace("Z", "+00:00")
    if len(s2) == 10:
        try:
            return datetime.fromisoformat(s2).replace(tzinfo=timezone.utc)
        except Exception:
            return None
    try:
        dt = datetime.fromisoformat(s2)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _iso_ts(day: date | None, hhmmss: tuple[int, int, int] = (0, 0, 0)) -> str | None:
    if day is None:
        return None
    h, m, s = hhmmss
    return datetime.combine(day, time(h, m, s), tzinfo=timezone.utc).isoformat()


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


def _extract_universe(raw: str, max_tickers: int) -> tuple[str, ...]:
    items = [item.strip().upper() for item in raw.split(",") if item.strip()]
    if not items:
        return tuple(DEFAULT_ALPHA_UNIVERSE[:max_tickers])
    return tuple(items[:max_tickers])


def _run_replay_capture(args: argparse.Namespace, policy: ReplayPolicy, lag_features: bool) -> dict[str, Any]:
    return run_replay(
        start_date=_parse_date(args.start_date),
        end_date=_parse_date(args.end_date),
        universe=tuple(args.universe),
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
        enforce_forbidden_decision_fields=False,
    )


def _build_news_windows(
    universe: tuple[str, ...],
    start_date: date,
    end_date: date,
    news_window_days: int,
) -> dict[str, list[dict[str, Any]]]:
    events, _coverage = fetch_real_events(
        universe,
        start_date=start_date,
        end_date=end_date,
        timeout_seconds=10.0,
    )
    events_by_ticker: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        ticker = _to_str(event.get("primary_ticker") or "").upper()
        if not ticker:
            continue
        events_by_ticker.setdefault(ticker, []).append(event)
    return {
        ticker: [
            event
            for event in sorted(
                rows,
                key=lambda row: _to_str(row.get("published_at")) or "",
            )
        ]
        for ticker, rows in events_by_ticker.items()
    }


def _latest_visible_event_ts(
    ticker: str,
    as_of: date,
    events_by_ticker: dict[str, list[dict[str, Any]]],
    news_window_days: int,
) -> str | None:
    candidates = _visible_news(events_by_ticker.get(ticker, []), checkpoint=as_of, window_days=news_window_days)
    if not candidates:
        return None
    latest = max(
        (
            _parse_dt(item.get("published_at"))
            for item in candidates
            if _parse_dt(item.get("published_at")) is not None
        ),
        default=None,
    )
    if latest is None:
        return None
    return latest.isoformat()


def _build_row_timeline(
    rows: list[dict[str, Any]],
    deployments: list[dict[str, Any]],
    world_snapshots: list[dict[str, Any]],
    args: argparse.Namespace,
    events_by_ticker: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    deploy_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for dep in deployments or []:
        if not isinstance(dep, dict):
            continue
        action = str(dep.get("action") or "").lower()
        if action not in {"probe", "none"}:
            continue
        ticker = _to_str(dep.get("ticker") or "").upper()
        signal_date = _to_str(dep.get("date"))
        entry_date = _to_str(dep.get("entry_date"))
        if not ticker or not signal_date:
            continue
        deploy_by_key[(ticker, signal_date)] = dep
    world_by_day = {
        _to_str(item.get("date")): item for item in (world_snapshots or []) if _to_str(item.get("date"))
    }

    cache_event_ts: dict[tuple[str, str], str | None] = {}
    row_outputs: list[dict[str, Any]] = []
    row_fail_count = 0
    row_warn_count = 0
    row_pass_count = 0
    summary_events = Counter()

    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ticker = _to_str(row.get("ticker") or "").upper()
        signal_date = _to_str(row.get("date"))
        signal_dt = _parse_date(signal_date)
        signal_ts = _iso_ts(signal_dt, (16, 0, 0))
        if not ticker or not signal_dt:
            continue
        dep = deploy_by_key.get((ticker, signal_date), {})
        execution_date_s = _to_str(dep.get("entry_date")) or _to_str(dep.get("date"))
        execution_dt = _parse_date(execution_date_s)
        order_ts = _iso_ts(_parse_date(_to_str(dep.get("date"))), (16, 0, 0))
        fill_ts = _iso_ts(execution_dt, (16, 0, 0))

        feature_asof_s = _to_str(row.get("lag_source_date"))
        feature_asof_dt = _parse_date(feature_asof_s) if feature_asof_s else signal_dt
        if row.get("lag_feature_applied") and not feature_asof_s:
            feature_asof_dt = signal_dt
        feature_asof_ts = _iso_ts(feature_asof_dt, (16, 0, 0))

        price_bar_ts = _iso_ts(signal_dt, (16, 0, 0))
        regime_snapshot = world_by_day.get(signal_date)
        regime_asof_ts = _to_str(regime_snapshot.get("date")) if isinstance(regime_snapshot, dict) else None

        event_ts_key = (ticker, signal_date)
        if event_ts_key not in cache_event_ts:
            cache_event_ts[event_ts_key] = _latest_visible_event_ts(
                ticker=ticker,
                as_of=signal_dt,
                events_by_ticker=events_by_ticker,
                news_window_days=args.news_window_days,
            )
        event_asof_ts = cache_event_ts[event_ts_key]

        # This replay path does not carry explicit per-row fundamental provenance in scorecard rows.
        fundamental_asof_ts = None
        fundamental_used = False

        event_used = bool(row.get("event_gate") or (row.get("agent_replay") or {}).get("event_gate"))
        execution_safe = False
        execution_window = str(row.get("next_execution_window") or "").lower()
        if execution_window in {"now", "premarket", "regular_intraday", "intraday"}:
            execution_safe = True

        checks = []
        if feature_asof_dt and signal_dt and feature_asof_dt > signal_dt:
            row_fail_count += 1
            checks.append({
                "rule": "feature_asof_lag_violation",
                "status": "FAIL",
                "reason": "feature_asof_timestamp exceeds decision_timestamp",
            })
        if row.get("score") is not None and price_bar_ts and signal_ts:
            ps = _parse_dt(price_bar_ts)
            ss = _parse_dt(signal_ts)
            if ps and ss and ps > ss and not execution_safe:
                row_fail_count += 1
                checks.append({
                    "rule": "price_bar_after_decision_violation",
                    "status": "FAIL",
                    "reason": "price bar timestamp after decision without execution-safe marker",
                })
        if event_used and not event_asof_ts:
            row_fail_count += 1
            checks.append({
                "rule": "event_asof_missing",
                "status": "FAIL",
                "reason": "event-based signal features used but event_asof_timestamp not reconstructed",
            })
        if fundamental_used and not fundamental_asof_ts:
            row_fail_count += 1
            checks.append({
                "rule": "fundamental_asof_missing",
                "status": "FAIL",
                "reason": "fundamental-derived fields used but no fundamental_asof_timestamp",
            })
        if execution_dt and execution_dt == signal_dt and not execution_safe:
            row_fail_count += 1
            checks.append({
                "rule": "same_day_close_execution",
                "status": "FAIL",
                "reason": "execution on same decision date without explicit same-day-open evidence",
            })

        if not checks:
            row_pass_count += 1
        elif all(item["status"] == "INSUFFICIENT" for item in checks):
            row_warn_count += 1
        else:
            row_warn_count += 0

        summary_events.update(["PASS" if not checks else "FAIL"])

        row_outputs.append({
            "ticker": ticker,
            "signal_date": signal_date,
            "signal_timestamp": signal_ts,
            "execution_date": execution_date_s,
            "execution_timestamp": fill_ts,
            "order_timestamp": order_ts,
            "fill_timestamp": fill_ts,
            "price_bar_timestamp": price_bar_ts,
            "feature_asof_timestamp": feature_asof_ts,
            "regime_asof_timestamp": regime_asof_ts,
            "event_asof_timestamp": event_asof_ts,
            "fundamental_asof_timestamp": fundamental_asof_ts,
            "decision": row.get("decision"),
            "score": row.get("score"),
            "final_ranking_score": row.get("final_ranking_score"),
            "validation": {
                "checks": checks,
                "safe": not checks,
            },
        })

    return {
        "rows": row_outputs,
        "checks": {
            "checked_rows": len(row_outputs),
            "pass_rows": row_pass_count,
            "warn_rows": row_warn_count,
            "fail_rows": row_fail_count,
            "pass_rate": round(row_pass_count / max(1, len(row_outputs)), 4) if row_outputs else 0.0,
        },
        "event_rule_counts": dict(summary_events),
    }


def _daily_top_ranks(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    by_day: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        day = _to_str(row.get("date"))
        ticker = _to_str(row.get("ticker") or "").upper()
        if not day or not ticker:
            continue
        score = _to_float(row.get("final_ranking_score"))
        if score is None:
            score = _to_float(row.get("score"))
        if score is None:
            continue
        by_day[day].append((ticker, score))
    ordered = {}
    for day, items in by_day.items():
        ordered[day] = [ticker for ticker, _ in sorted(items, key=lambda p: p[1], reverse=True)]
    return ordered


def _top5_jaccard(a: list[str], b: list[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    a_set = set(a[:5])
    b_set = set(b[:5])
    inter = len(a_set & b_set)
    union = len(a_set | b_set)
    return inter / union if union else 0.0


def _compare_ranking(
    baseline_rows: list[dict[str, Any]],
    lagged_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    base = _daily_top_ranks(baseline_rows)
    lag = _daily_top_ranks(lagged_rows)
    all_days = sorted(set(base) | set(lag))
    top1_changed = 0
    top1_jaccards = []
    jaccard_values = []
    score_deltas = []

    baseline_by_key = {(r.get("date"), str((r.get("ticker") or "").upper())): _to_float(r.get("final_ranking_score")) for r in baseline_rows}
    lag_by_key = {(r.get("date"), str((r.get("ticker") or "").upper())): _to_float(r.get("final_ranking_score")) for r in lagged_rows}
    for day in all_days:
        base_top = base.get(day) or []
        lag_top = lag.get(day) or []
        if base_top:
            if not lag_top or base_top[0] != lag_top[0]:
                top1_changed += 1
            top1_jaccards.append(_top5_jaccard(base_top, lag_top))
        for ticker in set(base.get(day, [])).intersection(lag.get(day, [])):
            baseline_score = baseline_by_key.get((day, ticker))
            lag_score = lag_by_key.get((day, ticker))
            if baseline_score is not None and lag_score is not None:
                score_deltas.append(round((lag_score - baseline_score), 6))

    if baseline_by_key:
        jaccard_values = [v for v in top1_jaccards if v is not None]
    distribution = sorted(score_deltas)
    score_delta_stats = {
        "count": len(score_deltas),
        "min": round(min(distribution), 6) if distribution else None,
        "max": round(max(distribution), 6) if distribution else None,
        "mean": round(sum(distribution) / len(distribution), 6) if distribution else None,
        "median": round(statistics.median(distribution), 6) if distribution else None,
        "p10": round(_safe_quantile(distribution, 0.10), 6) if distribution else None,
        "p90": round(_safe_quantile(distribution, 0.90), 6) if distribution else None,
    }

    return {
        "sample_day_count": len(all_days),
        "top1_ticker_changed_count": top1_changed,
        "top1_stability_rate": (
            round(1.0 - (top1_changed / len(all_days)), 6) if all_days else None
        ),
        "top5_jaccard_by_date": {
            "sample_day_count": len(jaccard_values),
            "mean": round(sum(jaccard_values) / len(jaccard_values), 6) if jaccard_values else None,
            "values": jaccard_values[:30],
            "median": round(statistics.median(jaccard_values), 6) if jaccard_values else None,
        },
        "score_delta_distribution": score_delta_stats,
        "score_delta_samples": score_deltas[:120],
    }


def _extract_deployment_dates(report: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for dep in report.get("deployments") or []:
        if not isinstance(dep, dict):
            continue
        if str(dep.get("action") or "").lower() != "probe":
            continue
        dt = _to_str(dep.get("entry_date")) or _to_str(dep.get("date"))
        if dt:
            out.add(dt)
    return out


def _normalize_trade_key(trade: dict[str, Any]) -> tuple[str, str, str]:
    return (
        _to_str(trade.get("ticker") or "").upper(),
        _to_str(trade.get("entry_date") or ""),
        _to_str(trade.get("exit_date") or ""),
    )


def _trade_summary(trades: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        key = _normalize_trade_key(trade)
        if key and key[0]:
            out[key] = {
                "ticker": key[0],
                "entry_date": key[1],
                "exit_date": key[2],
                "alpha": _to_float(trade.get("alpha")),
                "alpha_pct": _to_float(trade.get("alpha_pct")),
                "pnl": _to_float(trade.get("pnl")),
                "exit_trigger": _to_str(trade.get("exit_trigger")),
            }
    return out


def _compare_trades(
    baseline_trades: list[dict[str, Any]],
    lagged_trades: list[dict[str, Any]],
) -> dict[str, Any]:
    base_map = _trade_summary(baseline_trades)
    lag_map = _trade_summary(lagged_trades)

    base_keys = set(base_map)
    lag_keys = set(lag_map)
    dropped = sorted(base_keys - lag_keys)
    added = sorted(lag_keys - base_keys)

    dropped_alpha = sum(_to_float(v.get("alpha")) or 0.0 for k, v in base_map.items() if k in dropped)
    added_alpha = sum(_to_float(v.get("alpha")) or 0.0 for k, v in lag_map.items() if k in added)

    overlap_by_ticker = []
    for ticker in sorted(set(k[0] for k in base_keys) | set(k[0] for k in lag_keys)):
        base_t = sorted([k for k in base_keys if k[0] == ticker])
        lag_t = sorted([k for k in lag_keys if k[0] == ticker])
        if set(base_t) != set(lag_t):
            overlap_by_ticker.append({
                "ticker": ticker,
                "baseline_rows": [base_map[k] for k in base_t],
                "lagged_rows": [lag_map[k] for k in lag_t],
            })

    return {
        "baseline_trade_count": len(base_map),
        "lagged_trade_count": len(lag_map),
        "dropped_trade_count": len(dropped),
        "new_trade_count": len(added),
        "dropped_trades_sample": [
            dict(key=k, value=base_map[k]) for k in dropped[:50]
        ],
        "new_trades_sample": [
            dict(key=k, value=lag_map[k]) for k in added[:50]
        ],
        "trade_entry_exit_differences_by_ticker_sample": overlap_by_ticker[:60],
        "alpha_contribution_by_changed_trades": {
            "baseline_only_alpha": round(dropped_alpha, 6),
            "lagged_only_alpha": round(added_alpha, 6),
            "delta_alpha": round(added_alpha - dropped_alpha, 6),
        },
    }


def _build_portfolio_deltas(
    base_report: dict[str, Any],
    lag_report: dict[str, Any],
) -> dict[str, Any]:
    base_pf = (base_report.get("layer_metrics") or {}).get("portfolio", {})
    lag_pf = (lag_report.get("layer_metrics") or {}).get("portfolio", {})
    base_alpha = _to_float(base_pf.get("total_return"))
    lag_alpha = _to_float(lag_pf.get("total_return"))
    base_sharpe = _to_float(base_pf.get("sharpe_daily"))
    lag_sharpe = _to_float(lag_pf.get("sharpe_daily"))
    base_dd = _to_float(base_pf.get("max_drawdown"))
    lag_dd = _to_float(lag_pf.get("max_drawdown"))
    return {
        "baseline": {
            "alpha": base_alpha,
            "sharpe_daily": base_sharpe,
            "max_drawdown": base_dd,
            "trades": (base_report.get("layer_metrics") or {}).get("deployment", {}).get("trade_metrics", {}).get("trade_count"),
            "deployments": (base_report.get("layer_metrics") or {}).get("deployment", {}).get("deployment_count"),
        },
        "lagged": {
            "alpha": lag_alpha,
            "sharpe_daily": lag_sharpe,
            "max_drawdown": lag_dd,
            "trades": (lag_report.get("layer_metrics") or {}).get("deployment", {}).get("trade_metrics", {}).get("trade_count"),
            "deployments": (lag_report.get("layer_metrics") or {}).get("deployment", {}).get("deployment_count"),
        },
        "delta": {
            "alpha_delta": None if base_alpha is None or lag_alpha is None else round(lag_alpha - base_alpha, 6),
            "sharpe_delta": None if base_sharpe is None or lag_sharpe is None else round(lag_sharpe - base_sharpe, 6),
            "drawdown_delta": None if base_dd is None or lag_dd is None else round(lag_dd - base_dd, 6),
            "trade_delta": (len(lag_report.get("trades") or [])) - (len(base_report.get("trades") or [])),
            "deployment_delta": _extract_deployment_dates(lag_report).__len__() - _extract_deployment_dates(base_report).__len__(),
        },
    }


def _compare_deployments(
    baseline_report: dict[str, Any],
    lag_report: dict[str, Any],
) -> dict[str, Any]:
    base_days = _extract_deployment_dates(baseline_report)
    lag_days = _extract_deployment_dates(lag_report)
    return {
        "baseline_deployment_dates": sorted(base_days),
        "lagged_deployment_dates": sorted(lag_days),
        "dropped_deployment_dates": sorted(base_days - lag_days),
        "new_deployment_dates": sorted(lag_days - base_days),
    }


def _build_output(args: argparse.Namespace, baseline_raw: dict[str, Any], lagged_raw: dict[str, Any]) -> dict[str, Any]:
    start_date = _parse_date(args.start_date)
    end_date = _parse_date(args.end_date)
    if start_date is None or end_date is None:
        raise ValueError("invalid date in inputs")

    events_by_ticker = _build_news_windows(
        tuple(args.universe),
        start_date=start_date,
        end_date=end_date,
        news_window_days=args.news_window_days,
    )

    baseline_timeline = _build_row_timeline(
        rows=baseline_raw.get("scorecard_rows") or [],
        deployments=baseline_raw.get("deployments") or [],
        world_snapshots=baseline_raw.get("world_snapshots") or [],
        args=args,
        events_by_ticker=events_by_ticker,
    )
    lag_timeline = _build_row_timeline(
        rows=lagged_raw.get("scorecard_rows") or [],
        deployments=lagged_raw.get("deployments") or [],
        world_snapshots=lagged_raw.get("world_snapshots") or [],
        args=args,
        events_by_ticker=events_by_ticker,
    )

    ranking_compare = _compare_ranking(
        baseline_rows=baseline_raw.get("scorecard_rows") or [],
        lagged_rows=lagged_raw.get("scorecard_rows") or [],
    )
    deployment_compare = _compare_deployments(baseline_raw, lagged_raw)
    trade_compare = _compare_trades(
        baseline_trades=baseline_raw.get("trades") or [],
        lagged_trades=lagged_raw.get("trades") or [],
    )
    portfolio_delta = _build_portfolio_deltas(baseline_raw, lagged_raw)

    overall_fail = (
        baseline_timeline["checks"]["fail_rows"]
        + lag_timeline["checks"]["fail_rows"]
    )
    overall_checked = (
        baseline_timeline["checks"]["checked_rows"]
        + lag_timeline["checks"]["checked_rows"]
    )
    status = "PASS" if overall_checked and overall_fail == 0 else ("INSUFFICIENT_EVIDENCE" if overall_checked == 0 else "FAIL")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "start_date": args.start_date,
            "end_date": args.end_date,
            "universe": list(args.universe),
            "benchmark": args.benchmark,
            "ranking_mode": args.ranking_mode,
            "news_window_days": args.news_window_days,
            "max_position_pct": args.max_position_pct,
            "initial_cash": args.initial_cash,
            "rebalance_days": args.rebalance_days,
        },
        "summary": {
            "status": status,
            "checked_rows": overall_checked,
            "fail_rows": overall_fail,
            "baseline_checks": baseline_timeline["checks"],
            "lagged_checks": lag_timeline["checks"],
        },
        "baseline_timestamp_rows": baseline_timeline["rows"],
        "lagged_timestamp_rows": lag_timeline["rows"],
        "comparison": {
            "ranking_changes": ranking_compare,
            "deployments": deployment_compare,
            "trades": trade_compare,
            "portfolio": portfolio_delta,
        },
    }


def _write_markdown(report: dict[str, Any], path: Path) -> None:
    summary = report.get("summary", {})
    comp = report.get("comparison", {})
    ranking = comp.get("ranking_changes", {})
    portfolio = comp.get("portfolio", {})
    trades = comp.get("trades", {})
    deployments = comp.get("deployments", {})
    lines: list[str] = []
    lines.append("# Baseline vs Lagged Alignment Audit")
    lines.append("")
    lines.append(f"- status: {summary.get('status')}")
    lines.append(f"- checked_rows: {summary.get('checked_rows')}")
    lines.append(f"- fail_rows: {summary.get('fail_rows')}")
    lines.append("")
    lines.append("## Baseline and Lagged Portfolio Metrics")
    lines.append(f"- baseline alpha: {portfolio.get('baseline', {}).get('alpha')}")
    lines.append(f"- lagged alpha: {portfolio.get('lagged', {}).get('alpha')}")
    lines.append(f"- alpha_delta: {portfolio.get('delta', {}).get('alpha_delta')}")
    lines.append(f"- sharpe_delta: {portfolio.get('delta', {}).get('sharpe_delta')}")
    lines.append(f"- drawdown_delta: {portfolio.get('delta', {}).get('drawdown_delta')}")
    lines.append("")
    lines.append("## Ranking alignment")
    lines.append(f"- sample days: {ranking.get('sample_day_count')}")
    lines.append(f"- top1_ticker_changed_count: {ranking.get('top1_ticker_changed_count')}")
    lines.append(f"- top1_stability_rate: {ranking.get('top1_stability_rate')}")
    lines.append(f"- top5_jaccard_mean: {ranking.get('top5_jaccard_by_date', {}).get('mean')}")
    lines.append("")
    lines.append("## Deployment date shifts")
    lines.append(f"- dropped_deployment_dates: {deployments.get('dropped_deployment_dates', [])}")
    lines.append(f"- new_deployment_dates: {deployments.get('new_deployment_dates', [])}")
    lines.append("")
    lines.append("## Trade shifts")
    lines.append(f"- baseline_trades: {trades.get('baseline_trade_count')}")
    lines.append(f"- lagged_trades: {trades.get('lagged_trade_count')}")
    lines.append(f"- dropped_trades: {trades.get('dropped_trade_count')}")
    lines.append(f"- new_trades: {trades.get('new_trade_count')}")
    lines.append(f"- baseline_only_alpha: {trades.get('alpha_contribution_by_changed_trades', {}).get('baseline_only_alpha')}")
    lines.append(f"- lagged_only_alpha: {trades.get('alpha_contribution_by_changed_trades', {}).get('lagged_only_alpha')}")
    lines.append(f"- alpha_delta_by_changed: {trades.get('alpha_contribution_by_changed_trades', {}).get('delta_alpha')}")
    lines.append("")
    if summary.get("status") != "PASS":
        lines.append("## Attention")
        lines.append("- Alignment gates produced failures; inspect per-row `validation.checks` in JSON for exact row-level reasons.")
    else:
        lines.append("## Attention")
        lines.append("- No alignment gate failures detected in this run.")
    path.write_text("\n".join(lines), encoding="utf-8")


def _parse_args() -> argparse.Namespace:
    today = datetime.now(timezone.utc).date()
    p = argparse.ArgumentParser(
        description="Build baseline vs lagged timestamp-alignment report for 6m replay."
    )
    p.add_argument("--start-date", default=(today - timedelta(days=183)).isoformat())
    p.add_argument("--end-date", default=today.isoformat())
    p.add_argument("--benchmark", default="QQQ")
    p.add_argument("--rebalance-days", type=int, default=1)
    p.add_argument("--initial-cash", type=float, default=100_000.0)
    p.add_argument("--max-position-pct", type=float, default=0.02)
    p.add_argument("--news-window-days", type=int, default=3)
    p.add_argument("--min-dollar-volume", type=float, default=5_000_000.0)
    p.add_argument("--universe", default=",".join(DEFAULT_ALPHA_UNIVERSE))
    p.add_argument("--max-tickers", type=int, default=24)
    p.add_argument("--no-news-fetch", action="store_true")
    p.add_argument(
        "--ranking-mode",
        default=RANKING_MODE_NEXTGEN,
        choices=(RANKING_MODE_NEXTGEN,),
    )
    p.add_argument(
        "--output-json",
        default="baseline_vs_lagged_alignment_audit.json",
    )
    p.add_argument(
        "--output-md",
        default="baseline_vs_lagged_alignment_audit.md",
    )
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    args.start_date = args.start_date
    args.end_date = args.end_date
    args.universe = _extract_universe(args.universe, args.max_tickers)
    args.benchmark = args.benchmark.upper()
    args.ranking_mode = args.ranking_mode.upper()
    start = _parse_date(args.start_date)
    end = _parse_date(args.end_date)

    base_policy = ReplayPolicy(enable_experience_read=True, enable_experience_write=True)
    lag_policy = ReplayPolicy(enable_experience_read=True, enable_experience_write=True)

    baseline_raw = _run_replay_capture(args, base_policy, lag_features=False)
    lagged_raw = _run_replay_capture(args, lag_policy, lag_features=True)

    report = _build_output(args, baseline_raw, lagged_raw)

    out_json = _to_path(args.output_json)
    out_md = _to_path(args.output_md)
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _write_markdown(report, out_md)
    print("baseline_vs_lagged_alignment_audit.json:", out_json)
    print("baseline_vs_lagged_alignment_audit.md:", out_md)


if __name__ == "__main__":
    main()
