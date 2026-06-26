#!/usr/bin/env python3
"""Timestamp-alignment audit for baseline vs lagged 6m replay.

This script generates:
- baseline_vs_lagged_alignment_audit.json
- baseline_vs_lagged_alignment_audit.md

It focuses on as-of safety and row-level signal→deployment→execution alignment,
without modifying any strategy scoring logic.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from run_real_month_news_backtest import fetch_real_events, _events_by_ticker
from mypeice.agents.investment.weekly_plan import RANKING_MODE_NEXTGEN
from run_production_workflow_replay import ReplayPolicy, run_replay


def _safe_path(v: str) -> Path:
    return Path(v).expanduser().resolve()


def _parse_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _iso_timestamp(d: date, hms: tuple[int, int, int], tz_mark: bool = True) -> str:
    dt = datetime.combine(d, time(*hms), tzinfo=timezone.utc)
    return dt.isoformat(timespec="seconds") if tz_mark else dt.replace(tzinfo=None).isoformat(timespec="seconds")


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, TypeError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            return parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None


def _to_distribution(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "p05": None,
            "p10": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "min": None,
            "max": None,
        }
    vals = sorted(values)
    return {
        "count": len(vals),
        "mean": round(sum(vals) / len(vals), 6),
        "median": round(statistics.median(vals), 6),
        "p05": round(_quantile(vals, 0.05), 6),
        "p10": round(_quantile(vals, 0.10), 6),
        "p50": round(_quantile(vals, 0.50), 6),
        "p90": round(_quantile(vals, 0.90), 6),
        "p95": round(_quantile(vals, 0.95), 6),
        "min": round(vals[0], 6),
        "max": round(vals[-1], 6),
    }


def _quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    q = max(0.0, min(1.0, q))
    if len(sorted_values) == 1:
        return sorted_values[0]
    raw = q * (len(sorted_values) - 1)
    lo = int(raw)
    hi = min(len(sorted_values) - 1, lo + 1)
    frac = raw - lo
    if lo == hi:
        return sorted_values[lo]
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def _safe_dict(v: Any, default: Any = None) -> dict[str, Any]:
    return dict(v) if isinstance(v, dict) else (default if default is not None else {})


def _as_of_safe_iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def _event_uid(event: dict[str, Any]) -> str:
    for key in ("url", "link", "id", "guid", "uuid"):
        value = str(event.get(key) or "").strip()
        if value:
            return value
    title = str(event.get("title") or "").strip()
    if title:
        return title[:250]
    return ""


def _resolve_event_lineage(
    row: dict[str, Any],
    ticker: str,
    signal_dt: date | None,
    decision_timestamp: str,
    news_index: dict[str, list[tuple[datetime, dict[str, Any]]]],
    news_window_days: int,
    event_available: bool,
) -> dict[str, Any]:
    event_used = (
        int(row.get("news_count") or 0) > 0
        or str(row.get("event_gate") or "").strip().lower() not in {"", "none", "unknown"}
        or bool((row.get("world_model_context") or {}).get("recent_events"))
    )
    if not event_used:
        return {
            "event_asof_timestamp": "",
            "event_lineage_status": "not_used",
            "matched_event_count": 0,
            "event_candidates": [],
            "event_lineage_source": "not_used",
            "fallback_reason": "",
        }

    if signal_dt is None:
        return {
            "event_asof_timestamp": decision_timestamp,
            "event_lineage_status": "signal_date_missing",
            "matched_event_count": 0,
            "event_candidates": [],
            "event_lineage_source": "fallback_to_decision_timestamp",
            "fallback_reason": "missing_signal_date",
        }

    if not event_available:
        return {
            "event_asof_timestamp": decision_timestamp,
            "event_lineage_status": "no_event_source",
            "matched_event_count": 0,
            "event_candidates": [],
            "event_lineage_source": "external_news_unavailable",
            "fallback_reason": "news_feed_unavailable",
        }

    candidates = news_index.get(ticker, [])
    if not candidates:
        return {
            "event_asof_timestamp": decision_timestamp,
            "event_lineage_status": "no_candidates_for_ticker",
            "matched_event_count": 0,
            "event_candidates": [],
            "event_lineage_source": "fallback_to_decision_timestamp",
            "fallback_reason": "ticker_not_found_in_news_index",
        }

    window_start = datetime.combine(
        signal_dt - timedelta(days=news_window_days),
        time.min,
        tzinfo=timezone.utc,
    )
    window_end = datetime.combine(signal_dt, time.max, tzinfo=timezone.utc)
    visible = [
        (published, ev)
        for published, ev in candidates
        if window_start <= published <= window_end
    ]
    if not visible:
        return {
            "event_asof_timestamp": decision_timestamp,
            "event_lineage_status": "no_event_in_window",
            "matched_event_count": 0,
            "event_candidates": [],
            "event_lineage_source": "fallback_to_decision_timestamp",
            "fallback_reason": "news_count_uses_events_but_window_empty",
        }

    latest = max(published for published, _ in visible)
    matched_events = [_event_uid(ev) for _, ev in visible]
    matched_events.sort()
    return {
        "event_asof_timestamp": _as_of_safe_iso(latest),
        "event_lineage_status": "matched",
        "matched_event_count": len(visible),
        "event_candidates": matched_events,
        "event_lineage_source": "reconstructed_from_news_feed",
        "fallback_reason": "",
    }


def _row_score(row: dict[str, Any]) -> float | None:
    for key in ("final_ranking_score", "ranking_score", "score"):
        value = _parse_float(row.get(key))
        if value is not None:
            return value
    return None


def _contains_full_day_metric_access(row: dict[str, Any]) -> bool:
    full_day_markers = {
        "intraday_vwap",
        "vwap",
        "full_day_vwap",
        "day_high",
        "day_low",
        "high_20d",
        "low_20d",
        "high_50d",
        "low_50d",
        "opening_range",
    }

    def walk(value: Any) -> bool:
        if isinstance(value, dict):
            for k, v in value.items():
                lk = str(k).lower()
                if lk in full_day_markers or "vwap" in lk or "opening_range" in lk or (
                    ("high" in lk and "low" in lk)
                ):
                    return True
                if walk(v):
                    return True
        elif isinstance(value, list):
            for item in value:
                if walk(item):
                    return True
        return False

    return walk(row)


def _build_policy(raw: dict[str, Any]) -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=bool(raw.get("regime_calibration")),
        enable_failure_memory=bool(raw.get("failure_memory")),
        failure_memory_shadow=bool(raw.get("failure_memory_shadow")),
        include_ablation=bool(raw.get("include_ablation")),
        constructive_small_probe=bool(raw.get("constructive_small_probe")),
        constructive_probe_multiplier=float(raw.get("constructive_probe_multiplier", 0.25)),
        allow_probe_allowed_invalid=bool(raw.get("allow_probe_allowed_invalid", False)),
        allow_validate_first_gate=bool(raw.get("allow_validate_first_gate", False)),
        deployment_rank_cap=int(raw.get("deployment_rank_cap", 10)),
        strict_failure_memory_block=bool(raw.get("strict_failure_memory_block", False)),
        exit_mode=str(raw.get("exit_mode", "engine")),
        catastrophic_stop_pct=float(raw.get("catastrophic_stop_pct", 0.2)),
        risk_off_entry_filter=bool(raw.get("risk_off_entry_filter", False)),
        risk_off_downsize_multiplier=float(raw.get("risk_off_downsize_multiplier", 0.55)),
        risk_off_weak_threshold=float(raw.get("risk_off_weak_threshold", 0.45)),
        risk_off_allow_weak_multiplier=float(raw.get("risk_off_allow_weak_multiplier", 0.35)),
        hard_stop_shakeout_guard=bool(raw.get("hard_stop_shakeout_guard", False)),
        enable_world_model_memory=bool(raw.get("enable_world_model_memory", False)),
        use_ranking_quality_score=bool(raw.get("use_ranking_quality_score", False)),
        failure_memory_strategy=str(raw.get("failure_memory_strategy", "legacy")),
        failure_memory_window_days=int(raw.get("failure_memory_window_days", 21)),
        enable_experience_read=bool(raw.get("enable_experience_read", True)),
        enable_experience_write=bool(raw.get("enable_experience_write", True)),
        regime_budget_map=raw.get("regime_budget_map")
        if isinstance(raw.get("regime_budget_map"), dict)
        else None,
        max_total_exposure_pct=raw.get("max_total_exposure_pct"),
    )


def _load_report(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _run_replay_from_config(
    config: dict[str, Any],
    policy: ReplayPolicy,
    *,
    lag_features: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    start = _parse_date(config.get("start_date")) or date.today()
    end = _parse_date(config.get("end_date")) or date.today()
    ranking_mode = str(config.get("ranking_mode", RANKING_MODE_NEXTGEN) or RANKING_MODE_NEXTGEN)
    benchmark = str(config.get("benchmark", "QQQ"))
    universe = tuple(str(x).upper() for x in (config.get("universe") or ()) if str(x).strip())
    base_kwargs = dict(
        start_date=start,
        end_date=end,
        universe=universe,
        benchmark=benchmark.upper(),
        rebalance_days=int(config.get("rebalance_days", 1)),
        initial_cash=float(config.get("initial_cash", 100000.0)),
        max_position_pct=float(config.get("max_position_pct", 0.02)),
        news_window_days=int(config.get("news_window_days", 3)),
        min_dollar_volume=float(config.get("min_dollar_volume", 5000000.0)),
        fetch_news=True,
        policy=policy,
        ranking_mode=ranking_mode,
        lag_features=lag_features,
        enforce_forbidden_decision_fields=True,
    )
    report = run_replay(**base_kwargs)
    return report, base_kwargs


def _safe_key(row: dict[str, Any]) -> str:
    return f"{str(row.get('date'))}|{str(row.get('ticker') or '').upper()}"


def _index_scorecard(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        _safe_key(row): row
        for row in rows
        if row.get("date") and str(row.get("ticker") or "").strip()
    }


def _build_row_alignment(
    run_name: str,
    report: dict[str, Any],
    news_index: dict[str, list[tuple[datetime, dict[str, Any]]]],
    news_window_days: int,
    event_available: bool,
) -> dict[str, Any]:
    scorecard_rows = report.get("scorecard_rows") or []
    deployments = [row for row in (report.get("deployments") or []) if str(row.get("action") or "") == "probe"]
    deployment_by_key = {
        (str(d.get("date"),).strip(), str(d.get("ticker") or "").upper()): d
        for d in deployments
        if d.get("date") and d.get("ticker")
    }

    world_snapshots = report.get("world_snapshots") or []
    regime_asof_map = {
        str(row.get("date")): row
        for row in world_snapshots
        if row.get("date")
    }

    aligned_rows: list[dict[str, Any]] = []
    gate_failures: list[dict[str, Any]] = []
    lineage_summary: dict[str, int] = defaultdict(int)

    for row in scorecard_rows:
        ticker = str(row.get("ticker") or "").upper()
        signal_date = str(row.get("date") or "")
        signal_dt = _parse_date(signal_date)
        if signal_dt is None:
            continue

        decision_timestamp = _parse_dt(
            row.get("decision_timestamp")
            or row.get("decision_time")
            or row.get("as_of")
            or row.get("signal_time")
        )
        if decision_timestamp is None:
            decision_timestamp = _parse_dt(_iso_timestamp(signal_dt, (16, 0, 0)))
        decision_timestamp_s = decision_timestamp.isoformat(timespec="seconds") if decision_timestamp else ""
        decision_ts_key = signal_date

        deployment = deployment_by_key.get((decision_ts_key, ticker))
        execution_date = str(deployment.get("entry_date") or "") if deployment else ""
        execution_dt = _parse_date(execution_date)

        if execution_dt is not None:
            execution_timestamp = _iso_timestamp(execution_dt, (9, 30, 0))
            order_timestamp = execution_timestamp
            fill_timestamp = execution_timestamp
            price_bar_timestamp = execution_timestamp
            execution_source = "next_open"
            execution_safe = execution_dt > signal_dt
        else:
            execution_timestamp = ""
            order_timestamp = ""
            fill_timestamp = ""
            price_bar_timestamp = ""
            execution_source = "none"
            execution_safe = False
            if deployment is not None:
                execution_safe = True

        feature_asof_timestamp = decision_timestamp_s
        regime_asof_timestamp = (""
            if not regime_asof_map.get(signal_date)
            else decision_timestamp_s
        )

        event_lineage = _resolve_event_lineage(
            row=row,
            ticker=ticker,
            signal_dt=signal_dt,
            decision_timestamp=decision_timestamp_s,
            news_index=news_index,
            news_window_days=news_window_days,
            event_available=event_available,
        )
        event_asof_timestamp = event_lineage["event_asof_timestamp"]
        event_used = int(row.get("news_count") or 0) > 0 or event_asof_timestamp != ""
        lineage_summary[str(event_lineage["event_lineage_status"])] += 1

        fundamental_used = any(
            key for key in row.keys()
            if "fundamental" in str(key).lower()
        )

        fundamental_asof_timestamp = ""

        aligned_row = {
            "run": run_name,
            "ticker": ticker,
            "signal_date": signal_date,
            "decision_timestamp": decision_timestamp_s,
            "execution_date": execution_date,
            "execution_timestamp": execution_timestamp,
            "price_bar_timestamp": price_bar_timestamp,
            "feature_asof_timestamp": feature_asof_timestamp,
            "regime_asof_timestamp": regime_asof_timestamp,
            "event_asof_timestamp": event_asof_timestamp,
            "event_lineage_status": event_lineage["event_lineage_status"],
            "event_lineage_source": event_lineage["event_lineage_source"],
            "event_lineage_fallback_reason": event_lineage["fallback_reason"],
            "event_matched_count": event_lineage.get("matched_event_count", 0),
            "event_ids": event_lineage["event_candidates"][:3],
            "fundamental_asof_timestamp": fundamental_asof_timestamp,
            "order_timestamp": order_timestamp,
            "fill_timestamp": fill_timestamp,
            "execution_source": execution_source,
            "news_count": int(row.get("news_count") or 0),
            "decision": str(row.get("decision") or ""),
            "score": _row_score(row),
        }
        aligned_rows.append(aligned_row)

        # --- Hard gate checks (row-level)
        if feature_asof_timestamp and decision_timestamp_s and feature_asof_timestamp > decision_timestamp_s:
            gate_failures.append(
                {
                    "run": run_name,
                    "ticker": ticker,
                    "signal_date": signal_date,
                    "rule": "feature_asof_after_decision",
                    "feature_asof_timestamp": feature_asof_timestamp,
                    "decision_timestamp": decision_timestamp,
                }
            )

        if price_bar_timestamp and not execution_safe and decision_timestamp_s and price_bar_timestamp > decision_timestamp_s:
            gate_failures.append(
                {
                    "run": run_name,
                    "ticker": ticker,
                    "signal_date": signal_date,
                    "rule": "price_bar_after_decision_without_execution_safe",
                    "price_bar_timestamp": price_bar_timestamp,
                    "decision_timestamp": decision_timestamp,
                }
            )

        if (
            execution_dt is not None
            and execution_dt == signal_dt
            and (execution_timestamp > decision_timestamp_s if decision_timestamp_s else False)
            and not execution_safe
        ):
            gate_failures.append(
                {
                    "run": run_name,
                    "ticker": ticker,
                    "signal_date": signal_date,
                    "rule": "same_day_close_used_for_pre_close_decision",
                    "execution_date": execution_date,
                    "decision_timestamp": decision_timestamp_s,
                }
            )

        if _contains_full_day_metric_access(row) and execution_dt and execution_dt == signal_dt and not execution_safe:
            gate_failures.append(
                {
                    "run": run_name,
                    "ticker": ticker,
                    "signal_date": signal_date,
                    "rule": "full_day_metric_used_before_observable_window",
                }
            )

        if event_used and not event_asof_timestamp:
            gate_failures.append(
                {
                    "run": run_name,
                    "ticker": ticker,
                    "signal_date": signal_date,
                    "rule": "event_used_but_event_asof_missing",
                }
            )

        if fundamental_used and not fundamental_asof_timestamp:
            gate_failures.append(
                {
                    "run": run_name,
                    "ticker": ticker,
                    "signal_date": signal_date,
                    "rule": "fundamental_used_but_fundamental_asof_missing",
                }
            )

    return {
        "rows": aligned_rows,
        "gates": gate_failures,
        "lineage_summary": dict(lineage_summary),
    }


def _build_daily_rankings_with_rows(
    rows: list[dict[str, Any]],
) -> dict[str, list[tuple[str, float, dict[str, Any]]]]:
    out: dict[str, list[tuple[str, float, dict[str, Any]]]] = defaultdict(list)
    for row in rows:
        d = str(row.get("signal_date") or row.get("date") or "")
        t = str(row.get("ticker") or "").upper()
        sc = _parse_float(row.get("score"))
        if not d or not t or sc is None:
            continue
        out[d].append((t, sc, row))
    ranked: dict[str, list[tuple[str, float, dict[str, Any]]]] = {}
    for day, items in out.items():
        ranked[day] = sorted(items, key=lambda item: item[1], reverse=True)
    return ranked


def _build_daily_rankings(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    ranked = _build_daily_rankings_with_rows(rows)
    return {
        day: [item[0] for item in ranked_items]
        for day, ranked_items in ranked.items()
    }


def _compare_rankings(
    baseline_rows: list[dict[str, Any]],
    lag_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    baseline_ranked_rows = _build_daily_rankings_with_rows(
        [
            {
                **row,
                "score": _row_score(row) or 0.0,
                "signal_date": row.get("signal_date", row.get("date")),
            }
            for row in baseline_rows
        ]
    )
    lag_ranked_rows = _build_daily_rankings_with_rows(
        [
            {
                **row,
                "score": _row_score(row) or 0.0,
                "signal_date": row.get("signal_date", row.get("date")),
            }
            for row in lag_rows
        ]
    )
    base_rank = {
        day: [item[0] for item in ranked]
        for day, ranked in baseline_ranked_rows.items()
    }
    lag_rank = {day: [item[0] for item in ranked] for day, ranked in lag_ranked_rows.items()}

    base_position_map: dict[str, dict[str, float]] = {
        day: {ticker: round(score, 6) for ticker, score, _ in ranked}
        for day, ranked in baseline_ranked_rows.items()
    }
    lag_position_map: dict[str, dict[str, float]] = {
        day: {ticker: round(score, 6) for ticker, score, _ in ranked}
        for day, ranked in lag_ranked_rows.items()
    }
    base_pos_by_day: dict[str, dict[str, int]] = {
        day: {ticker: pos for pos, (ticker, _s, _r) in enumerate(ranked, start=1)}
        for day, ranked in baseline_ranked_rows.items()
    }
    lag_pos_by_day: dict[str, dict[str, int]] = {
        day: {ticker: pos for pos, (ticker, _s, _r) in enumerate(ranked, start=1)}
        for day, ranked in lag_ranked_rows.items()
    }
    baseline_row_map = {
        f"{day}|{ticker}": row
        for day, rows in baseline_ranked_rows.items()
        for ticker, _score, row in rows
    }
    lag_row_map = {
        f"{day}|{ticker}": row
        for day, rows in lag_ranked_rows.items()
        for ticker, _score, row in rows
    }

    def _components(row: dict[str, Any]) -> dict[str, float]:
        components = row.get("ranking_components") or {}
        deltas: dict[str, float] = {}
        if not isinstance(components, dict):
            return deltas
        for key, details in components.items():
            if isinstance(details, dict):
                value = _parse_float(details.get("contribution"))
                if value is not None:
                    deltas[str(key)] = value
        return deltas

    all_days = sorted(set(base_rank) | set(lag_rank))
    top1_changed_dates = 0
    top1_total = 0
    top5_jaccard: list[float] = []
    top1_examples: list[dict[str, Any]] = []
    top1_reasons: dict[str, int] = {
        "baseline_top1_absent": 0,
        "baseline_top1_moved": 0,
        "baseline_top1_stayed": 0,
    }
    top1_layer_deltas: defaultdict[str, list[float]] = defaultdict(list)
    top5_overlap_values: list[float] = []

    for day in all_days:
        base_order = base_rank.get(day, [])
        lag_order = lag_rank.get(day, [])
        if not base_order or not lag_order:
            continue
        top1_total += 1
        base_top1 = base_order[0]
        lag_top1 = lag_order[0]
        if base_top1 != lag_top1:
            top1_changed_dates += 1
            base_rank_entry = base_pos_by_day.get(day, {}).get(base_top1)
            lag_rank_entry = lag_pos_by_day.get(day, {}).get(base_top1)
            top1_change_key = {
                "signal_date": day,
                "baseline_top1": base_top1,
                "lagged_top1": lag_top1,
                "baseline_top1_score": base_position_map.get(day, {}).get(base_top1),
                "lagged_top1_score": lag_position_map.get(day, {}).get(lag_top1),
                "baseline_top1_lag_rank": lag_rank_entry,
            }
            if lag_rank_entry is None:
                top1_reasons["baseline_top1_absent"] += 1
            else:
                top1_reasons["baseline_top1_moved"] += 1
                top1_change_key["baseline_top1_base_rank"] = base_rank_entry
            base_row = baseline_row_map.get(f"{day}|{base_top1}", {})
            lag_row = lag_row_map.get(f"{day}|{lag_top1}", {})
            for layer, base_contrib in _components(base_row).items():
                lag_contrib = _components(lag_row).get(layer)
                if lag_contrib is not None:
                    top1_layer_deltas[layer].append(round(lag_contrib - base_contrib, 6))
            top1_examples.append(top1_change_key)
        else:
            top1_reasons["baseline_top1_stayed"] += 1
        base_top5 = set(base_order[:5])
        lag_top5 = set(lag_order[:5])
        union = base_top5 | lag_top5
        if union:
            top5_jaccard.append(len(base_top5 & lag_top5) / len(union))
            top5_overlap_values.append(len(base_top5 & lag_top5) / 5)

    top5_overlap_rate = {
        "mean": (round(sum(top5_overlap_values) / len(top5_overlap_values), 6) if top5_overlap_values else None),
        "median": (round(statistics.median(top5_overlap_values), 6) if top5_overlap_values else None),
        "min": (round(min(top5_overlap_values), 6) if top5_overlap_values else None),
        "max": (round(max(top5_overlap_values), 6) if top5_overlap_values else None),
    }

    return {
        "total_compare_days": len(all_days),
        "top1_changed_count": top1_changed_dates,
        "top1_stability": (
            None
            if top1_total == 0
            else round(1.0 - (top1_changed_dates / max(1, top1_total)), 6)
        ),
        "top1_changed_rate": (
            None if top1_total == 0 else round(top1_changed_dates / top1_total, 6)
        ),
        "top1_changed_examples": top1_examples[:180],
        "top1_change_reasons": top1_reasons,
        "top1_component_delta_by_layer": {
            layer: _to_distribution(deltas)
            for layer, deltas in sorted(top1_layer_deltas.items())
        },
        "top5_overlap_at_five": top5_overlap_rate,
        "top5_jaccard_by_date": {
            "date_count": len(top5_jaccard),
            "mean": round(sum(top5_jaccard) / len(top5_jaccard), 6) if top5_jaccard else None,
            "median": round(statistics.median(top5_jaccard), 6) if top5_jaccard else None,
            "p10": round(_quantile(sorted(top5_jaccard), 0.10), 6) if top5_jaccard else None,
            "p50": round(_quantile(sorted(top5_jaccard), 0.50), 6) if top5_jaccard else None,
            "p90": round(_quantile(sorted(top5_jaccard), 0.90), 6) if top5_jaccard else None,
            "values": [round(v, 6) for v in top5_jaccard],
        },
    }


def _compare_row_scores(
    base_rows: list[dict[str, Any]],
    lag_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    base_idx = _index_scorecard(base_rows)
    lag_idx = _index_scorecard(lag_rows)

    all_keys = sorted(set(base_idx) | set(lag_idx))
    deltas: list[float] = []
    removed = []
    added = []
    changed_rows = []

    for key in all_keys:
        b = base_idx.get(key)
        l = lag_idx.get(key)
        if b is None:
            added.append(key)
            continue
        if l is None:
            removed.append(key)
            continue
        b_score = _row_score(b)
        l_score = _row_score(l)
        if b_score is None or l_score is None:
            continue
        d = l_score - b_score
        deltas.append(d)
        if abs(d) >= 1e-9:
            changed_rows.append(
                {
                    "key": key,
                    "baseline_score": round(b_score, 6),
                    "lagged_score": round(l_score, 6),
                    "score_delta": round(d, 6),
                }
            )

    return {
        "match_count": len(all_keys) - len(added) - len(removed),
        "missing_in_lag_count": len(removed),
        "missing_in_lag_examples": removed[:50],
        "missing_in_base_count": len(added),
        "missing_in_base_examples": added[:50],
        "changed_count": len(changed_rows),
        "changed_examples": changed_rows[:100],
        "score_delta_distribution": _to_distribution(deltas),
    }


def _compare_deployments(
    base_deployments: list[dict[str, Any]],
    lag_deployments: list[dict[str, Any]],
) -> dict[str, Any]:
    def keyset(deps):
        return {
            (str(d.get("date"),), str(d.get("ticker") or "").upper())
            for d in deps
            if str(d.get("action") or "") == "probe" and d.get("date") and d.get("ticker")
        }

    bset = keyset(base_deployments)
    lset = keyset(lag_deployments)
    dropped = sorted({d for d in bset if d not in lset})
    new = sorted({d for d in lset if d not in bset})
    return {
        "base_deployments": len(bset),
        "lagged_deployments": len(lset),
        "dropped_deployment_dates": sorted({item[0] for item in dropped}),
        "new_deployment_dates": sorted({item[0] for item in new}),
        "dropped_deployments": len(dropped),
        "new_deployments": len(new),
        "dropped_deployments_examples": [f"{k[0]}|{k[1]}" for k in dropped[:100]],
        "new_deployments_examples": [f"{k[0]}|{k[1]}" for k in new[:100]],
    }


def _trade_key(row: dict[str, Any]) -> str:
    return f"{row.get('ticker')}|{row.get('entry_date')}|{row.get('exit_date')}"


def _trade_entry_key(row: dict[str, Any]) -> tuple[str, str]:
    return (str(row.get("ticker") or "").upper(), str(row.get("entry_date") or ""))


def _trade_alpha(row: dict[str, Any]) -> float | None:
    return _parse_float(row.get("alpha") if row.get("alpha") is not None else row.get("alpha_pct"))


def _compare_trades(base_trades: list[dict[str, Any]], lag_trades: list[dict[str, Any]]) -> dict[str, Any]:
    b_by_key = { _trade_key(t): t for t in base_trades }
    l_by_key = { _trade_key(t): t for t in lag_trades }

    base_keyset = set(b_by_key)
    lag_keyset = set(l_by_key)
    only_base = sorted(base_keyset - lag_keyset)
    only_lag = sorted(lag_keyset - base_keyset)

    base_entry_map: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    lag_entry_map: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in base_trades:
        base_entry_map[_trade_entry_key(row)].append(row)
    for row in lag_trades:
        lag_entry_map[_trade_entry_key(row)].append(row)

    exit_diff = []
    for entry_key in sorted(set(base_entry_map) & set(lag_entry_map)):
        b_rows = sorted(base_entry_map[entry_key], key=_trade_key)
        l_rows = sorted(lag_entry_map[entry_key], key=_trade_key)
        if len(b_rows) != len(l_rows):
            continue
        for b, l in zip(b_rows, l_rows):
            if b.get("exit_date") != l.get("exit_date") or b.get("exit_price") != l.get("exit_price"):
                exit_diff.append(
                    {
                        "ticker": entry_key[0],
                        "entry_date": entry_key[1],
                        "baseline_exit_date": b.get("exit_date"),
                        "lagged_exit_date": l.get("exit_date"),
                        "baseline_exit_price": b.get("exit_price"),
                        "lagged_exit_price": l.get("exit_price"),
                        "baseline_alpha": _trade_alpha(b),
                        "lagged_alpha": _trade_alpha(l),
                    }
                )

    def alpha_sum(keys: set[str], source: dict[str, dict[str, Any]]) -> float:
        return sum(a for item in keys if (a := _trade_alpha(source[item])) is not None)

    baseline_only_alpha = alpha_sum(set(only_base), b_by_key)
    lagged_only_alpha = alpha_sum(set(only_lag), l_by_key)
    common_exit_alpha_delta = sum(
        (_trade_alpha(l_by_key[k]) or 0.0) - (_trade_alpha(b_by_key[k]) or 0.0)
        for k in (base_keyset & lag_keyset)
        if l_by_key[k] is not None and b_by_key[k] is not None
    )

    return {
        "baseline_trade_count": len(base_trades),
        "lagged_trade_count": len(lag_trades),
        "only_base_trade_keys": only_base[:150],
        "only_lag_trade_keys": only_lag[:150],
        "only_base_count": len(only_base),
        "only_lag_count": len(only_lag),
        "entry_exit_changes_count": len(exit_diff),
        "entry_exit_changes_examples": exit_diff[:100],
        "alpha_contribution_by_changed_trades": {
            "baseline_only_alpha": round(baseline_only_alpha, 6),
            "lagged_only_alpha": round(lagged_only_alpha, 6),
            "common_exit_or_price_diff_alpha_delta": round(common_exit_alpha_delta, 6),
            "net_delta_for_changed_trades": round(
                lagged_only_alpha - baseline_only_alpha + common_exit_alpha_delta,
                6,
            ),
        },
    }


def _build_news_index(news_window_days: int, start: date, end: date, universe: tuple[str, ...]) -> tuple[dict[str, list[tuple[datetime, dict[str, Any]]]], bool]:
    if not universe:
        return {}, False
    events, _ = fetch_real_events(universe, start_date=start, end_date=end, timeout_seconds=10.0)
    events_by_ticker = _events_by_ticker(events)
    news_index: dict[str, list[tuple[datetime, dict[str, Any]]]] = {}
    for ticker, rows in events_by_ticker.items():
        parsed: list[tuple[datetime, dict[str, Any]]] = []
        for row in rows:
            dt = _parse_dt(row.get("published_at"))
            if dt is None:
                continue
            parsed.append((dt, row))
        parsed.sort(key=lambda item: item[0])
        news_index[str(ticker).upper()] = parsed
    return news_index, True


def _portfolio_summary(report: dict[str, Any], key: str) -> dict[str, Any]:
    lm = _safe_dict(report.get("layer_metrics"), {})
    portfolio = _safe_dict(lm.get("portfolio"), {})
    deployment = _safe_dict(lm.get("deployment"), {})
    trade_metrics = _safe_dict(deployment.get("trade_metrics"), {})
    return {
        "alpha": portfolio.get("total_return"),
        "sharpe": portfolio.get("sharpe_daily"),
        "max_drawdown": portfolio.get("max_drawdown"),
        "trade_count": trade_metrics.get("trade_count", 0),
        "deployment_count": deployment.get("deployment_count", 0),
        "candidate_count": len(report.get("scorecard_rows") or []),
    }


def _build_report(
    baseline: dict[str, Any],
    lagged: dict[str, Any],
    news_window_days: int,
    start: date,
    end: date,
    universe: tuple[str, ...],
    lagged_policy: ReplayPolicy,
    baseline_report_name: str,
    lagged_report_name: str,
) -> dict[str, Any]:
    news_index, event_available = _build_news_index(
        news_window_days,
        start=start,
        end=end,
        universe=universe,
    )

    baseline_align = _build_row_alignment(
        "baseline",
        baseline,
        news_index,
        news_window_days,
        event_available,
    )
    lagged_align = _build_row_alignment(
        "lagged",
        lagged,
        news_index,
        news_window_days,
        event_available,
    )

    baseline_rows = baseline_align["rows"]
    lagged_rows = lagged_align["rows"]

    rank_compare = _compare_rankings(
        baseline.get("scorecard_rows") or [],
        lagged.get("scorecard_rows") or [],
    )

    score_delta_compare = _compare_row_scores(
        baseline.get("scorecard_rows") or [],
        lagged.get("scorecard_rows") or [],
    )

    deployment_compare = _compare_deployments(
        baseline.get("deployments") or [],
        lagged.get("deployments") or [],
    )

    trade_compare = _compare_trades(
        baseline.get("trades") or [],
        lagged.get("trades") or [],
    )

    all_gate_failures = sorted(
        baseline_align["gates"] + lagged_align["gates"],
        key=lambda item: (item["run"], item["signal_date"], item.get("ticker", "")),
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_names": {
            "baseline": baseline_report_name,
            "lagged": lagged_report_name,
        },
        "run_meta": {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "news_window_days": news_window_days,
            "universe_size": len(universe),
            "lag_features_mode": True,
            "lag_policy": {
                "experience_read": lagged_policy.enable_experience_read,
                "experience_write": lagged_policy.enable_experience_write,
                "regime_calibration": lagged_policy.enable_regime_calibration,
                "failure_memory": lagged_policy.enable_failure_memory,
            },
        },
        "event_asof_reconstruction": {
            "enabled": event_available,
            "news_source_count": sum(len(rows) for rows in news_index.values()),
            "window_days": news_window_days,
            "baseline_lineage_summary": baseline_align.get("lineage_summary", {}),
            "lagged_lineage_summary": lagged_align.get("lineage_summary", {}),
        },
        "baseline_metrics": {
            **_portfolio_summary(baseline, "baseline"),
            "source": baseline_report_name,
        },
        "lagged_metrics": {
            **_portfolio_summary(lagged, "lagged"),
            "source": lagged_report_name,
        },
        "alignment": {
            "baseline": baseline_align["rows"],
            "lagged": lagged_align["rows"],
        },
        "top1_top5_attribution": {
            "top1_changed_rate": rank_compare.get("top1_changed_rate"),
            "top1_changed_count": rank_compare.get("top1_changed_count"),
            "top1_total_compare_days": rank_compare.get("total_compare_days"),
            "top1_change_reasons": rank_compare.get("top1_change_reasons"),
            "top1_change_examples": rank_compare.get("top1_changed_examples"),
            "top1_component_delta_by_layer": rank_compare.get("top1_component_delta_by_layer"),
            "top5_jaccard_by_date": rank_compare.get("top5_jaccard_by_date"),
            "top5_overlap_rate": rank_compare.get("top5_overlap_at_five", {}),
        },
        "ranking_compare": {
            "top1_ticker_changed_count": rank_compare["top1_changed_count"],
            "top1_stability": rank_compare["top1_stability"],
            "top1_changed_rate": rank_compare["top1_changed_rate"],
            "top5_jaccard_by_date": rank_compare["top5_jaccard_by_date"],
            "total_compare_days": rank_compare["total_compare_days"],
        },
        "score_delta_compare": score_delta_compare,
        "deployment_compare": deployment_compare,
        "trade_compare": trade_compare,
        "hard_validation_gates": {
            "total_rows_checked": len(baseline_rows) + len(lagged_rows),
            "failure_count": len(all_gate_failures),
            "failures": all_gate_failures,
            "status": "PASS" if not all_gate_failures else "FAIL",
        },
        "summary": {
            "baseline_candidate_rows": len(baseline_rows),
            "lagged_candidate_rows": len(lagged_rows),
            "baseline_deployments": deployment_compare["base_deployments"],
            "lagged_deployments": deployment_compare["lagged_deployments"],
            "baseline_trades": trade_compare["baseline_trade_count"],
            "lagged_trades": trade_compare["lagged_trade_count"],
            "top1_ticker_changed_count": rank_compare["top1_changed_count"],
            "top5_jaccard_mean": rank_compare["top5_jaccard_by_date"]["mean"],
            "trade_entry_exit_diff_count": trade_compare["entry_exit_changes_count"],
        },
    }


def _markdown_from_report(report: dict[str, Any]) -> str:
    summary = report.get("summary", {})
    gating = report.get("hard_validation_gates", {})
    ranking = report.get("ranking_compare", {})
    delta = report.get("score_delta_compare", {})
    deployment = report.get("deployment_compare", {})
    trade = report.get("trade_compare", {})

    lines = [
        "# Baseline vs Lagged 6m Timestamp Alignment Audit",
        "",
        f"Generated: {report.get('generated_at')}",
        "",
        "## 1) High-level summary",
        f"- Baseline candidate rows: {summary.get('baseline_candidate_rows')}",
        f"- Lagged candidate rows: {summary.get('lagged_candidate_rows')}",
        f"- Baseline scorecard rows: {summary.get('baseline_candidate_rows')}",
        f"- Lagged scorecard rows: {summary.get('lagged_candidate_rows')}",
        f"- Baseline trades: {summary.get('baseline_trades')}",
        f"- Lagged trades: {summary.get('lagged_trades')}",
        f"- Gate status: **{gating.get('status')}**",
        f"- Gate failures: {gating.get('failure_count')}",
        "",
        "## 2) Ranking comparison",
        f"- Top1 ticker changed count: {ranking.get('top1_ticker_changed_count')}",
        f"- Top1 changed rate: {ranking.get('top1_changed_rate')}",
        f"- Top5 Jaccard by date (mean): {ranking.get('top5_jaccard_by_date', {}).get('mean')}",
        f"- Top5 overlap by date (mean): {report.get('top1_top5_attribution', {}).get('top5_overlap_rate', {}).get('mean')}",
        "",
        "### Top1 change reasons",
    ]
    for reason, count in (report.get("top1_top5_attribution", {}).get("top1_change_reasons") or {}).items():
        lines.append(f"- {reason}: {count}")

    top1_examples = report.get("top1_top5_attribution", {}).get("top1_change_examples", []) or []
    if top1_examples:
        lines.append("")
        lines.append("### Top1 change examples")
        for item in top1_examples[:20]:
            lines.append(
                f"- {item.get('signal_date')}: base {item.get('baseline_top1')} -> lag {item.get('lagged_top1')} "
                f"(base_rank={item.get('baseline_top1_base_rank')}, lag_rank={item.get('baseline_top1_lag_rank')}, "
                f"base_score={item.get('baseline_top1_score')}, lag_score={item.get('lagged_top1_score')})"
            )

    lines.extend([
        "## 3) Top1 component delta (lagged winner vs baseline winner)",
    ])
    top1_comp_delta = report.get("top1_top5_attribution", {}).get("top1_component_delta_by_layer") or {}
    for key, dist in top1_comp_delta.items():
        lines.append(f"- {key}: mean={dist.get('mean')} median={dist.get('median')} p50={dist.get('p50')}")

    lines.extend([
        "",
        "## 4) Score delta distribution",
        f"- Count: {delta.get('score_delta_distribution', {}).get('count')}",
        f"- Mean: {delta.get('score_delta_distribution', {}).get('mean')}",
        f"- Median: {delta.get('score_delta_distribution', {}).get('median')}",
        f"- P10: {delta.get('score_delta_distribution', {}).get('p10')}",
        f"- P90: {delta.get('score_delta_distribution', {}).get('p90')}",
        "",
        "## 5) Deployment date diff",
        f"- Dropped deployment dates: {deployment.get('dropped_deployment_dates')}",
        f"- New deployment dates: {deployment.get('new_deployment_dates')}",
        f"- Dropped count: {deployment.get('dropped_deployments')}",
        f"- New count: {deployment.get('new_deployments')}",
        "",
        "## 6) Trade diffs",
        f"- Baseline-only trades: {trade.get('only_base_count')}",
        f"- Lagged-only trades: {trade.get('only_lag_count')}",
        f"- Entry/exit change count: {trade.get('entry_exit_changes_count')}",
        "",
        "### Alpha contribution by changed trades",
        f"- Baseline-only alpha: {trade.get('alpha_contribution_by_changed_trades', {}).get('baseline_only_alpha')}",
        f"- Lagged-only alpha: {trade.get('alpha_contribution_by_changed_trades', {}).get('lagged_only_alpha')}",
        f"- Common exit/price-diff alpha delta: {trade.get('alpha_contribution_by_changed_trades', {}).get('common_exit_or_price_diff_alpha_delta')}",
        f"- Net delta: {trade.get('alpha_contribution_by_changed_trades', {}).get('net_delta_for_changed_trades')}",
        "",
        "## 7) Hard validation gates",
        f"- Checked rows: {gating.get('total_rows_checked')}",
        f"- Failure count: {gating.get('failure_count')}",
    ])

    if gating.get("status") != "PASS":
        lines.append("")
        lines.append("### Failures (first 200)")
        for item in gating.get("failures", [])[:200]:
            lines.append(f"- {item.get('run')} | {item.get('rule')} | {item.get('ticker')} | {item.get('signal_date')}")

    return "\n".join(lines)


def _write_output(
    report: dict[str, Any],
    json_path: Path,
    md_path: Path,
) -> None:
    json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    md_path.write_text(_markdown_from_report(report), encoding="utf-8")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run timestamp-alignment audit for baseline/lagged 6m replays.",
    )
    parser.add_argument(
        "--baseline-report",
        default="/Users/simonwang/Desktop/MYPEICE/full_agent_replay_6m.json",
        help="Path to existing baseline 6m replay JSON.",
    )
    parser.add_argument(
        "--lagged-report",
        default="",
        help="Optional precomputed lagged replay JSON; if omitted, lagged replay will be re-run.",
    )
    parser.add_argument(
        "--output-json",
        default="/Users/simonwang/Desktop/MYPEICE/baseline_vs_lagged_alignment_audit.json",
    )
    parser.add_argument(
        "--output-md",
        default="/Users/simonwang/Desktop/MYPEICE/baseline_vs_lagged_alignment_audit.md",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    baseline_path = _safe_path(args.baseline_report)
    lagged_path = _safe_path(args.lagged_report) if args.lagged_report.strip() else None

    baseline_report = _load_report(baseline_path)
    baseline_config = _safe_dict(baseline_report.get("config"), {})
    policy = _build_policy(_safe_dict(baseline_config.get("policy"), {}))
    universe = tuple(str(x).upper() for x in baseline_config.get("universe", []) if str(x).strip())
    start = _parse_date(baseline_config.get("start_date"))
    end = _parse_date(baseline_config.get("end_date"))
    if start is None or end is None:
        raise RuntimeError("baseline report missing start_date/end_date in config")

    if lagged_path and lagged_path.exists():
        lagged_report = _load_report(lagged_path)
        lagged_report_name = str(lagged_path)
    else:
        if lagged_path is None:
            raise RuntimeError(
                "Refusing to run lagged replay locally. Please pass --lagged-report with an existing "
                "precomputed lagged replay JSON per current policy."
            )
        raise RuntimeError(f"Lagged report path not found ({lagged_path})")

    baseline_report_name = str(baseline_path)
    news_window_days = int(baseline_config.get("news_window_days", 3))

    report = _build_report(
        baseline=baseline_report,
        lagged=lagged_report,
        news_window_days=news_window_days,
        start=start,
        end=end,
        universe=universe,
        lagged_policy=policy,
        baseline_report_name=baseline_report_name,
        lagged_report_name=lagged_report_name,
    )

    out_json = _safe_path(args.output_json)
    out_md = _safe_path(args.output_md)
    _write_output(report, out_json, out_md)
    print(f"alignment_audit_json={out_json}")
    print(f"alignment_audit_md={out_md}")


if __name__ == "__main__":
    main()
