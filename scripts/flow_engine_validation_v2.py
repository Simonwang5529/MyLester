#!/usr/bin/env python3
"""
Flow Engine Validation V2.

Audit-only scope:
- test short-horizon opportunity discovery behavior
- do not use 20D IC as the primary success metric
- do not modify production ranking, recovery, Level2, or order-flow logic
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import flow_engine_audit as v1_audit
import phase8_execution_path_audit as phase8
import run_production_workflow_replay as replay


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_PANEL_CACHE = REPO_ROOT / "tmp" / "flow_engine_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "flow_engine_validation_v2_report.json"
DEFAULT_MD = REPO_ROOT / "flow_engine_validation_v2_summary.md"
DEFAULT_BUCKET_CSV = REPO_ROOT / "flow_engine_v2_buckets.csv"
DEFAULT_PORTFOLIO_CSV = REPO_ROOT / "flow_engine_v2_top5_portfolio.csv"
DEFAULT_FAILURE_CSV = REPO_ROOT / "flow_engine_v2_failures.csv"

HORIZONS = (1, 2, 3, 5)
BUCKETS = ((0, 20), (20, 40), (40, 60), (60, 80), (80, 100))
ENTRY_ALLOWED_FLOW_GATES = {"probe_allowed", "scale_allowed", "entry_allowed"}


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0.0) / len(values), 6) if values else None


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _flow_score(row: dict[str, Any]) -> float | None:
    flow = row.get("capital_flow") or {}
    active = row.get("active_factor_values") or {}
    return _safe_float(flow.get("score") or active.get("capital_flow_score"))


def _score(row: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = _safe_float(row.get(key))
        if value is not None:
            return value
    return None


def _is_entry_allowed(row: dict[str, Any]) -> bool:
    return str(row.get("flow_gate") or "").lower() in ENTRY_ALLOWED_FLOW_GATES


def _bucket_label(score: float) -> str:
    clipped = max(0.0, min(100.0, score))
    for lower, upper in BUCKETS:
        if lower <= clipped < upper or (upper == 100 and clipped <= 100):
            return f"{lower}-{upper}"
    return "unknown"


def _summarize_values(values: list[float]) -> dict[str, Any]:
    return {
        "sample_size": len(values),
        "success_rate": _hit_rate(values),
        "average_alpha": _mean(values),
        "median_alpha": _median(values),
        "t_stat": _t_stat(values),
    }


def _date_range(rows: list[dict[str, Any]]) -> tuple[date, date]:
    days = [date.fromisoformat(str(row["date"])[:10]) for row in rows if row.get("date")]
    if not days:
        raise ValueError("no dated rows in flow panel")
    return min(days) - timedelta(days=10), max(days) + timedelta(days=15)


def _price_symbols(rows: list[dict[str, Any]]) -> tuple[str, ...]:
    tickers = {str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")}
    tickers.update({"SPY", "QQQ"})
    return tuple(sorted(tickers))


def _forward_return(price_series: dict[str, list[Any]], symbol: str, day: date, horizon: int) -> float | None:
    return replay._future_return(price_series.get(symbol.upper(), []), day, horizon)


def enrich_short_horizon_labels(
    rows: list[dict[str, Any]],
    price_series: dict[str, list[Any]],
) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker or not row.get("date"):
            continue
        day = date.fromisoformat(str(row["date"])[:10])
        out = dict(row)
        for horizon in HORIZONS:
            ticker_return = _forward_return(price_series, ticker, day, horizon)
            spy_return = _forward_return(price_series, "SPY", day, horizon)
            qqq_return = _forward_return(price_series, "QQQ", day, horizon)
            out[f"future_{horizon}d_return_v2"] = ticker_return
            out[f"spy_future_{horizon}d_return_v2"] = spy_return
            out[f"qqq_future_{horizon}d_return_v2"] = qqq_return
            out[f"future_{horizon}d_alpha_vs_spy"] = (
                round(ticker_return - spy_return, 6)
                if ticker_return is not None and spy_return is not None
                else None
            )
            out[f"future_{horizon}d_alpha_vs_qqq"] = (
                round(ticker_return - qqq_return, 6)
                if ticker_return is not None and qqq_return is not None
                else None
            )
        enriched.append(out)
    return enriched


def compute_entry_allowed_event_study(rows: list[dict[str, Any]]) -> dict[str, Any]:
    event_rows = [row for row in rows if _is_entry_allowed(row)]
    baseline = rows
    report: dict[str, Any] = {
        "definition": {
            "event": "ENTRY_ALLOWED",
            "flow_gate_values": sorted(ENTRY_ALLOWED_FLOW_GATES),
        },
        "event_count": len(event_rows),
    }
    for horizon in HORIZONS:
        for benchmark in ("spy", "qqq"):
            key = f"future_{horizon}d_alpha_vs_{benchmark}"
            event_alpha = [float(row[key]) for row in event_rows if row.get(key) is not None]
            base_alpha = [float(row[key]) for row in baseline if row.get(key) is not None]
            summary = _summarize_values(event_alpha)
            base_mean = _mean(base_alpha)
            summary["baseline_average_alpha"] = base_mean
            summary["event_minus_baseline_alpha"] = (
                round(summary["average_alpha"] - base_mean, 6)
                if summary["average_alpha"] is not None and base_mean is not None
                else None
            )
            report[f"t_plus_{horizon}_alpha_vs_{benchmark}"] = summary
    return report


def compute_flow_buckets(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    csv_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for lower, upper in BUCKETS:
        label = f"{lower}-{upper}"
        bucket_rows = [
            row for row in rows
            if _flow_score(row) is not None and _bucket_label(float(_flow_score(row) or 0.0)) == label
        ]
        out: dict[str, Any] = {"flow_bucket": label, "count": len(bucket_rows)}
        for horizon in (1, 3, 5):
            returns = [
                float(row[f"future_{horizon}d_return_v2"])
                for row in bucket_rows
                if row.get(f"future_{horizon}d_return_v2") is not None
            ]
            qqq_alpha = [
                float(row[f"future_{horizon}d_alpha_vs_qqq"])
                for row in bucket_rows
                if row.get(f"future_{horizon}d_alpha_vs_qqq") is not None
            ]
            out[f"future_{horizon}d_return"] = _mean(returns)
            out[f"future_{horizon}d_return_success_rate"] = _hit_rate(returns)
            out[f"future_{horizon}d_alpha_vs_qqq"] = _mean(qqq_alpha)
            out[f"future_{horizon}d_alpha_vs_qqq_success_rate"] = _hit_rate(qqq_alpha)
        csv_rows.append(out)
        summary[label] = out
    return csv_rows, summary


def _daily_top(rows: list[dict[str, Any]], score_keys: tuple[str, ...], n: int) -> list[dict[str, Any]]:
    usable = [(row, _score(row, score_keys)) for row in rows]
    usable = [(row, score) for row, score in usable if score is not None]
    usable.sort(key=lambda item: (float(item[1]), str(item[0].get("ticker") or "")), reverse=True)
    return [row for row, _score_value in usable[:n]]


def _daily_top_flow(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    usable = [(row, _flow_score(row)) for row in rows]
    usable = [(row, score) for row, score in usable if score is not None]
    usable.sort(key=lambda item: (float(item[1]), str(item[0].get("ticker") or "")), reverse=True)
    return [row for row, _score_value in usable[:n]]


def compute_top5_portfolio(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    csv_rows: list[dict[str, Any]] = []
    grouped: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for day, day_rows in sorted(by_date.items()):
        portfolios = {
            "flow_top5": _daily_top_flow(day_rows, 5),
            "current_alpha_engine_top5": _daily_top(
                day_rows,
                ("final_ranking_score", "ranking_score", "score", "active_ranking_score"),
                5,
            ),
        }
        for portfolio_name, selected in portfolios.items():
            if not selected:
                continue
            returns = [
                float(row["future_3d_return_v2"])
                for row in selected
                if row.get("future_3d_return_v2") is not None
            ]
            spy_alpha = [
                float(row["future_3d_alpha_vs_spy"])
                for row in selected
                if row.get("future_3d_alpha_vs_spy") is not None
            ]
            qqq_alpha = [
                float(row["future_3d_alpha_vs_qqq"])
                for row in selected
                if row.get("future_3d_alpha_vs_qqq") is not None
            ]
            if not returns:
                continue
            grouped[portfolio_name]["return"].append(statistics.mean(returns))
            if spy_alpha:
                grouped[portfolio_name]["alpha_vs_spy"].append(statistics.mean(spy_alpha))
            if qqq_alpha:
                grouped[portfolio_name]["alpha_vs_qqq"].append(statistics.mean(qqq_alpha))
            csv_rows.append(
                {
                    "date": day,
                    "portfolio": portfolio_name,
                    "selected_tickers": ",".join(str(row.get("ticker") or "") for row in selected),
                    "hold_days": 3,
                    "mean_flow_score": _mean([float(_flow_score(row) or 0.0) for row in selected if _flow_score(row) is not None]),
                    "future_3d_return": _mean(returns),
                    "alpha_vs_spy": _mean(spy_alpha),
                    "alpha_vs_qqq": _mean(qqq_alpha),
                }
            )
        benchmark_probe = day_rows[0] if day_rows else {}
        for benchmark in ("spy", "qqq"):
            value = _safe_float(benchmark_probe.get(f"{benchmark}_future_3d_return_v2"))
            if value is not None:
                grouped[benchmark.upper()]["return"].append(value)
                csv_rows.append(
                    {
                        "date": day,
                        "portfolio": benchmark.upper(),
                        "selected_tickers": benchmark.upper(),
                        "hold_days": 3,
                        "future_3d_return": value,
                    }
                )
    summary: dict[str, Any] = {}
    for name, values in grouped.items():
        summary[name] = {
            "observations": len(values.get("return", [])),
            "mean_return": _mean(values.get("return", [])),
            "median_return": _median(values.get("return", [])),
            "success_rate": _hit_rate(values.get("return", [])),
            "mean_alpha_vs_spy": _mean(values.get("alpha_vs_spy", [])),
            "mean_alpha_vs_qqq": _mean(values.get("alpha_vs_qqq", [])),
            "alpha_vs_spy_success_rate": _hit_rate(values.get("alpha_vs_spy", [])),
            "alpha_vs_qqq_success_rate": _hit_rate(values.get("alpha_vs_qqq", [])),
        }
    flow = summary.get("flow_top5", {})
    current = summary.get("current_alpha_engine_top5", {})
    summary["comparison"] = {
        "flow_minus_current_alpha_engine_return": _diff(flow.get("mean_return"), current.get("mean_return")),
        "flow_minus_current_alpha_engine_alpha_vs_spy": _diff(flow.get("mean_alpha_vs_spy"), current.get("mean_alpha_vs_spy")),
        "flow_minus_current_alpha_engine_alpha_vs_qqq": _diff(flow.get("mean_alpha_vs_qqq"), current.get("mean_alpha_vs_qqq")),
    }
    return csv_rows, summary


def _diff(left: Any, right: Any) -> float | None:
    lnum = _safe_float(left)
    rnum = _safe_float(right)
    return round(lnum - rnum, 6) if lnum is not None and rnum is not None else None


def _failure_reasons(row: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    extension_score = _safe_float(row.get("extension_score"))
    beta_qqq = _safe_float(row.get("beta_to_qqq"))
    components = (row.get("capital_flow") or {}).get("components") or {}
    rel_volume = _safe_float(components.get("relative_volume") or components.get("volume_confirmation"))
    accumulation = _safe_float(components.get("accumulation_distribution"))
    sector_rotation = _safe_float(components.get("sector_rotation") or components.get("theme_rotation"))
    rel_strength = _safe_float(components.get("relative_strength"))
    entry_state = str(row.get("entry_state") or "").upper()
    flow_gate = str(row.get("flow_gate") or "").lower()
    risk_gate = str(row.get("risk_gate_state") or "").lower()
    chasing_bucket = str(row.get("chasing_penalty_bucket") or "").lower()

    if extension_score is not None and extension_score >= 70:
        reasons.append("overextended_price")
    if chasing_bucket in {"high", "very_high", "parabolic", "extended"}:
        reasons.append("chasing_penalty")
    if beta_qqq is not None and beta_qqq >= 1.7:
        reasons.append("high_beta_reversal")
    if accumulation is not None and accumulation < 55:
        reasons.append("weak_accumulation_distribution")
    if rel_volume is not None and rel_volume < 55:
        reasons.append("weak_volume_confirmation")
    if sector_rotation is not None and sector_rotation >= 70 and (rel_strength or 0.0) < 55:
        reasons.append("sector_rotation_without_stock_rs")
    if entry_state == "INVALID" or flow_gate not in ENTRY_ALLOWED_FLOW_GATES:
        reasons.append("not_actually_entry_allowed")
    if "risk_off" in risk_gate:
        reasons.append("risk_off_regime")
    if not reasons:
        reasons.append("unclassified_short_horizon_reversal")
    return reasons


def compute_failure_audit(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    reason_counts: Counter[str] = Counter()
    candidates = [
        row for row in rows
        if (_flow_score(row) or 0.0) >= 80.0 and row.get("future_5d_alpha_vs_qqq") is not None
    ]
    for row in candidates:
        alpha = float(row["future_5d_alpha_vs_qqq"])
        if alpha >= 0:
            continue
        reasons = _failure_reasons(row)
        reason_counts.update(reasons)
        failures.append(
            {
                "date": row.get("date"),
                "ticker": row.get("ticker"),
                "flow_score": _flow_score(row),
                "flow_gate": row.get("flow_gate"),
                "entry_state": row.get("entry_state"),
                "grade": row.get("grade"),
                "sector": row.get("sector"),
                "industry": row.get("industry"),
                "future_5d_alpha_vs_qqq": alpha,
                "future_5d_alpha_vs_spy": row.get("future_5d_alpha_vs_spy"),
                "failure_reasons": "|".join(reasons),
            }
        )
    alphas = [float(row["future_5d_alpha_vs_qqq"]) for row in candidates if row.get("future_5d_alpha_vs_qqq") is not None]
    summary = {
        "definition": "flow_score >= 80 and future_5d_alpha_vs_qqq < 0",
        "candidate_count": len(candidates),
        "failure_count": len(failures),
        "success_count": len(candidates) - len(failures),
        "success_rate": _hit_rate(alphas),
        "average_alpha": _mean(alphas),
        "opportunity_precision": _hit_rate(alphas),
        "failure_reasons": dict(reason_counts.most_common()),
    }
    return failures, summary


def build_verdict(report: dict[str, Any]) -> dict[str, Any]:
    event = report["entry_allowed_event_study"]
    portfolio = report["top5_portfolio_summary"]
    buckets = report["flow_bucket_summary"]
    failure = report["failure_audit_summary"]

    entry_t3_spy = event.get("t_plus_3_alpha_vs_spy", {})
    entry_t3_qqq = event.get("t_plus_3_alpha_vs_qqq", {})
    entry_t5_spy = event.get("t_plus_5_alpha_vs_spy", {})
    entry_t5_qqq = event.get("t_plus_5_alpha_vs_qqq", {})
    flow_top5 = portfolio.get("flow_top5", {})
    comparison = portfolio.get("comparison", {})
    top_bucket = buckets.get("80-100", {})
    mid_bucket = buckets.get("40-60", {})

    entry_event_pass = (
        (_safe_float(entry_t3_spy.get("average_alpha")) or 0.0) > 0.0
        and (_safe_float(entry_t3_qqq.get("average_alpha")) or 0.0) > 0.0
        and (_safe_float(entry_t5_spy.get("average_alpha")) or 0.0) > 0.0
        and (_safe_float(entry_t5_qqq.get("average_alpha")) or 0.0) > 0.0
        and (_safe_float(entry_t5_qqq.get("success_rate")) or 0.0) >= 0.50
    )
    bucket_pass = (
        (_safe_float(top_bucket.get("future_3d_alpha_vs_qqq")) or 0.0)
        > (_safe_float(mid_bucket.get("future_3d_alpha_vs_qqq")) or 0.0)
        and (_safe_float(top_bucket.get("future_5d_alpha_vs_qqq")) or 0.0) > 0.0
    )
    portfolio_pass = (
        (_safe_float(flow_top5.get("mean_alpha_vs_spy")) or 0.0) > 0.0
        and (_safe_float(flow_top5.get("mean_alpha_vs_qqq")) or 0.0) > 0.0
    )
    improves_current_alpha_engine = (
        (_safe_float(comparison.get("flow_minus_current_alpha_engine_alpha_vs_qqq")) or 0.0) > 0.0
    )
    precision_pass = (_safe_float(failure.get("opportunity_precision")) or 0.0) >= 0.50

    flags = {
        "entry_allowed_event_pass": entry_event_pass,
        "flow_bucket_pass": bucket_pass,
        "top5_portfolio_benchmark_pass": portfolio_pass,
        "beats_current_alpha_engine_on_3d_qqq_alpha": improves_current_alpha_engine,
        "flow_ge_80_precision_pass": precision_pass,
    }
    short_term_edge = entry_event_pass and bucket_pass and portfolio_pass and precision_pass
    return {
        "final_answer": (
            "FLOW_ENGINE_IMPROVES_SHORT_TERM_OPPORTUNITY_DISCOVERY"
            if short_term_edge
            else "FLOW_ENGINE_SHORT_TERM_EDGE_NOT_PROVEN"
        ),
        "does_flow_engine_improve_short_term_opportunity_discovery": bool(short_term_edge),
        "note": (
            "The current-alpha-engine comparison is reported separately; Flow can pass benchmark opportunity discovery "
            "without yet beating the full alpha engine."
        ),
        "flags": flags,
        "blocked_modules_until_independent_edge": ["Recovery Engine", "Level2", "Order Flow"]
        if not short_term_edge
        else [],
    }


def build_summary_markdown(report: dict[str, Any]) -> str:
    verdict = report["verdict"]
    event = report["entry_allowed_event_study"]
    portfolio = report["top5_portfolio_summary"]
    failure = report["failure_audit_summary"]
    buckets = report["flow_bucket_summary"]
    lines = [
        "# Flow Engine Validation V2",
        "",
        f"- Final answer: `{verdict['final_answer']}`",
        f"- Improves short-term opportunity discovery: `{verdict['does_flow_engine_improve_short_term_opportunity_discovery']}`",
        "- Primary objective: short-horizon opportunity discovery, not long-term ranking-factor IC.",
        "- Production logic modified: `False`",
        "",
        "## Methodology",
        "- Data source: existing `tmp/flow_engine_candidate_panel.json` built from `full_agent_replay_24m.json`.",
        "- Forward label: signal-date close to T+n trading-day close.",
        "- ENTRY_ALLOWED definition: `flow_gate in {probe_allowed, scale_allowed, entry_allowed}`.",
        "- Top-N test: daily rebalance, Top 5 by Flow Score, 3 trading-day hold.",
        "- Current Alpha Engine comparator: same daily candidate panel, Top 5 by `final_ranking_score` / existing ranking score fields.",
        "",
        "## ENTRY_ALLOWED Event Study",
    ]
    for horizon in HORIZONS:
        spy = event.get(f"t_plus_{horizon}_alpha_vs_spy", {})
        qqq = event.get(f"t_plus_{horizon}_alpha_vs_qqq", {})
        lines.append(
            f"- T+{horizon}: SPY alpha avg `{spy.get('average_alpha')}`, success `{spy.get('success_rate')}`; "
            f"QQQ alpha avg `{qqq.get('average_alpha')}`, success `{qqq.get('success_rate')}`"
        )
    lines.extend(
        [
            "",
            "## Flow Buckets",
        ]
    )
    for label in [f"{lo}-{hi}" for lo, hi in BUCKETS]:
        row = buckets.get(label, {})
        lines.append(
            f"- {label}: 1D return `{row.get('future_1d_return')}`, "
            f"3D return `{row.get('future_3d_return')}`, 5D return `{row.get('future_5d_return')}`, "
            f"5D QQQ alpha `{row.get('future_5d_alpha_vs_qqq')}`"
        )
    lines.extend(
        [
            "",
            "## Top 5 Portfolio",
            f"- Flow Top5 3D return: `{portfolio.get('flow_top5', {}).get('mean_return')}`",
            f"- Flow Top5 3D alpha vs SPY: `{portfolio.get('flow_top5', {}).get('mean_alpha_vs_spy')}`",
            f"- Flow Top5 3D alpha vs QQQ: `{portfolio.get('flow_top5', {}).get('mean_alpha_vs_qqq')}`",
            f"- Current Alpha Engine Top5 3D alpha vs QQQ: `{portfolio.get('current_alpha_engine_top5', {}).get('mean_alpha_vs_qqq')}`",
            f"- Flow minus Current Alpha Engine 3D QQQ alpha: `{portfolio.get('comparison', {}).get('flow_minus_current_alpha_engine_alpha_vs_qqq')}`",
            "",
            "## Failure Audit",
            f"- Flow Score >= 80 sample: `{failure.get('candidate_count')}`",
            f"- Success rate / opportunity precision: `{failure.get('opportunity_precision')}`",
            f"- Average 5D alpha vs QQQ: `{failure.get('average_alpha')}`",
            f"- Failure count: `{failure.get('failure_count')}`",
            f"- Failure reasons: `{failure.get('failure_reasons')}`",
            "",
            "## Gate Flags",
        ]
    )
    for key, value in verdict["flags"].items():
        lines.append(f"- {key}: `{value}`")
    lines.extend(
        [
            "",
            "## Interpretation",
            "- V2 intentionally does not promote Flow Engine into Recovery, Level2, or Order Flow work.",
            "- A positive short-term discovery result means Flow is useful as an opportunity filter; it does not prove it is a long-term ranking factor.",
            "- If Flow fails to beat the full Current Alpha Engine, that limits standalone replacement claims even when benchmark-relative opportunity precision is positive.",
        ]
    )
    return "\n".join(lines) + "\n"


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run_validation_v2(
    *,
    raw_replay: Path,
    panel_cache: Path,
    out_json: Path,
    out_md: Path,
    bucket_csv: Path,
    portfolio_csv: Path,
    failure_csv: Path,
    price_series: dict[str, list[Any]] | None = None,
) -> dict[str, Any]:
    dataset = v1_audit.load_flow_panel(raw_replay, panel_cache)
    raw_rows = [row for row in dataset["rows"] if _flow_score(row) is not None]
    if price_series is None:
        start_date, end_date = _date_range(raw_rows)
        symbols = _price_symbols(raw_rows)
        price_series, price_errors = phase8._fetch_price_series(
            symbols=symbols,
            start_date=start_date,
            end_date=phase8.clamp_fetch_end(end_date),
        )
    else:
        price_errors = {}
    rows = enrich_short_horizon_labels(raw_rows, price_series)
    usable_rows = [
        row for row in rows
        if row.get("future_1d_alpha_vs_spy") is not None
        and row.get("future_1d_alpha_vs_qqq") is not None
    ]
    bucket_rows, bucket_summary = compute_flow_buckets(usable_rows)
    portfolio_rows, portfolio_summary = compute_top5_portfolio(usable_rows)
    failure_rows, failure_summary = compute_failure_audit(usable_rows)
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "objective": "Determine whether Flow Engine is a short-horizon opportunity discovery system.",
        "primary_success_metric": "short_horizon_event_bucket_portfolio_precision_not_20d_ic",
        "data_boundary": {
            "raw_replay": str(raw_replay),
            "panel_cache": str(panel_cache),
            "production_logic_modified": False,
            "new_feature_development": False,
            "forward_label": "signal_date_close_to_t_plus_n_trading_day_close",
            "current_alpha_engine_comparator": "same panel top5 by existing ranking score fields",
        },
        "coverage": {
            **dataset.get("coverage", {}),
            "raw_flow_rows": len(raw_rows),
            "usable_short_horizon_rows": len(usable_rows),
            "price_errors": price_errors,
        },
        "entry_allowed_event_study": compute_entry_allowed_event_study(usable_rows),
        "flow_bucket_summary": bucket_summary,
        "top5_portfolio_summary": portfolio_summary,
        "failure_audit_summary": failure_summary,
    }
    report["verdict"] = build_verdict(report)
    out_json.write_text(json.dumps(report, indent=2) + "\n")
    out_md.write_text(build_summary_markdown(report))
    _write_csv(bucket_csv, bucket_rows)
    _write_csv(portfolio_csv, portfolio_rows)
    _write_csv(failure_csv, failure_rows)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Flow Engine Validation V2.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--panel-cache", type=Path, default=DEFAULT_PANEL_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--bucket-csv", type=Path, default=DEFAULT_BUCKET_CSV)
    parser.add_argument("--portfolio-csv", type=Path, default=DEFAULT_PORTFOLIO_CSV)
    parser.add_argument("--failure-csv", type=Path, default=DEFAULT_FAILURE_CSV)
    args = parser.parse_args()
    report = run_validation_v2(
        raw_replay=args.raw_replay,
        panel_cache=args.panel_cache,
        out_json=args.out_json,
        out_md=args.out_md,
        bucket_csv=args.bucket_csv,
        portfolio_csv=args.portfolio_csv,
        failure_csv=args.failure_csv,
    )
    print(
        json.dumps(
            {
                "final_answer": report["verdict"]["final_answer"],
                "improves_short_term_opportunity_discovery": report["verdict"][
                    "does_flow_engine_improve_short_term_opportunity_discovery"
                ],
                "usable_short_horizon_rows": report["coverage"]["usable_short_horizon_rows"],
                "entry_allowed_events": report["entry_allowed_event_study"]["event_count"],
                "flow_ge_80_precision": report["failure_audit_summary"]["opportunity_precision"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
