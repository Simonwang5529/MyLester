#!/usr/bin/env python3
"""
Flow Intelligence Engine V1 audit ledger.

This script evaluates the actual Phase 1 Flow Intelligence Engine output, not
historical replay-stored capital_flow scores. Fresh FIE V1 snapshots are
append-only. Outcome evaluation is only performed after T+1/T+3/T+5 labels are
available from later daily prices.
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

REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_LEDGER = REPO_ROOT / "flow_intelligence_v1_signal_ledger.jsonl"
DEFAULT_REPORT_JSON = REPO_ROOT / "flow_intelligence_v1_audit_report.json"
DEFAULT_REPORT_MD = REPO_ROOT / "flow_intelligence_v1_audit_summary.md"
DEFAULT_BUCKET_CSV = REPO_ROOT / "flow_intelligence_v1_buckets.csv"
DEFAULT_PORTFOLIO_CSV = REPO_ROOT / "flow_intelligence_v1_topn_portfolios.csv"
DEFAULT_FAILURE_CSV = REPO_ROOT / "flow_intelligence_v1_failures.csv"
DEFAULT_TICKERS = ("NVDA", "AVGO", "AMD", "MRVL", "MSFT", "PLTR", "SMH")

HORIZONS = (1, 3, 5)
TOP_N = (1, 3, 5)
BUCKETS = ((0, 20), (20, 40), (40, 60), (60, 80), (80, 100))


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


def _sharpe(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return round(statistics.mean(values) / stdev * math.sqrt(252), 6)


def _max_drawdown(values: list[float]) -> float | None:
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


def _bucket_label(score: float) -> str:
    clipped = max(0.0, min(100.0, score))
    for lower, upper in BUCKETS:
        if lower <= clipped < upper or (upper == 100 and clipped <= 100):
            return f"{lower}-{upper}"
    return "unknown"


def _parse_day(value: str) -> date:
    return date.fromisoformat(str(value)[:10])


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open() as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")


def flatten_fie_opportunity(
    opportunity: dict[str, Any],
    *,
    snapshot_id: str,
    timestamp: str,
    as_of: str,
    run_phase: str,
) -> dict[str, Any]:
    flow = opportunity.get("flow") or {}
    rs = opportunity.get("relative_strength") or {}
    structure = opportunity.get("structure") or {}
    sector = opportunity.get("sector_rotation") or {}
    catalyst = opportunity.get("catalyst") or {}
    intraday = opportunity.get("phase1_intraday") or {}
    risk = opportunity.get("risk") or {}
    llm_input = opportunity.get("llm_explanation_input") or {}
    return {
        "snapshot_id": snapshot_id,
        "timestamp": timestamp,
        "as_of": as_of,
        "run_phase": run_phase,
        "engine": "flow_intelligence_v1",
        "ticker": opportunity.get("ticker"),
        "flow_score": _safe_float(opportunity.get("score")),
        "status": opportunity.get("status"),
        "raw_flow_score": _safe_float(llm_input.get("flow_score") or flow.get("flow_score")),
        "raw_structure_score": _safe_float(llm_input.get("structure_score") or structure.get("structure_score")),
        "raw_relative_strength_score": _safe_float(llm_input.get("relative_strength") or rs.get("relative_strength_score")),
        "raw_sector_score": _safe_float(llm_input.get("sector_strength") or sector.get("sector_strength")),
        "raw_catalyst_score": _safe_float(llm_input.get("catalyst_strength") or catalyst.get("catalyst_strength")),
        "flow_component_score": _safe_float(flow.get("flow_score")),
        "flow_status": flow.get("flow_status"),
        "rs_score": _safe_float(rs.get("relative_strength_score")),
        "rs_1d": _safe_float(rs.get("rs_1d")),
        "rs_5d": _safe_float(rs.get("rs_5d")),
        "rvol": _safe_float(flow.get("relative_volume") or intraday.get("rvol")),
        "vwap": _safe_float(structure.get("vwap")),
        "vwap_distance": _safe_float(flow.get("distance_from_vwap_pct") or structure.get("price_vs_vwap_pct")),
        "sector_strength": _safe_float(sector.get("sector_strength")),
        "sector_name": sector.get("sector_name"),
        "sector_etf": intraday.get("sector_etf"),
        "sector_strength_intraday": _safe_float(intraday.get("sector_etf_intraday_return")),
        "rs_spy": _safe_float(flow.get("rs_spy") or intraday.get("spy_intraday_return")),
        "rs_qqq": _safe_float(flow.get("rs_qqq") or intraday.get("qqq_intraday_return")),
        "rs_sector": _safe_float(flow.get("rs_sector")),
        "volume_acceleration_status": (flow.get("volume_acceleration") or {}).get("status"),
        "volume_acceleration_slope_5m": _safe_float((flow.get("volume_acceleration") or {}).get("slope_5m")),
        "risk_level": risk.get("risk_level"),
        "risk_state": risk.get("risk_level"),
        "risk_gate_decision": risk.get("recommended_action"),
        "risk_reasons": "|".join(str(item) for item in risk.get("reasons") or []),
        "frequency_min": intraday.get("frequency_min"),
        "bar_count": intraday.get("bar_count"),
        "data_frequency_min": flow.get("data_frequency_min"),
        "refresh_interval_seconds": flow.get("refresh_interval_seconds") or intraday.get("refresh_interval_seconds"),
        "latest_bar_time": intraday.get("latest_bar_time"),
        "missing": "|".join(str(item) for item in flow.get("missing") or []),
    }


def collect_fie_v1_signals(
    *,
    engine: Any,
    tickers: list[str],
    ledger_path: Path,
    as_of: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    result = engine.analyze_many(tickers, as_of=as_of, now=current)
    snapshot_id = f"fie-v1-{current.strftime('%Y%m%dT%H%M%SZ')}"
    timestamp = current.isoformat()
    rows = [
        flatten_fie_opportunity(
            opportunity,
            snapshot_id=snapshot_id,
            timestamp=timestamp,
            as_of=str(result.get("as_of") or as_of or current.date().isoformat()),
            run_phase=str(result.get("phase") or "phase1_1min_flow"),
        )
        for opportunity in result.get("opportunities", [])
    ]
    _append_jsonl(ledger_path, rows)
    return {
        "snapshot_id": snapshot_id,
        "timestamp": timestamp,
        "ledger_path": str(ledger_path),
        "count": len(rows),
        "statuses": dict(Counter(str(row.get("status")) for row in rows)),
        "phase": result.get("phase"),
        "data_frequency_min": result.get("data_frequency_min"),
        "production_logic_modified": False,
    }


def _price_rows(price_provider: Any, ticker: str, start: date, end: date) -> list[dict[str, Any]]:
    try:
        rows = price_provider.get_price_range(ticker, start.isoformat(), end.isoformat())
    except Exception:
        return []
    normalized = [row for row in rows if row.get("date") and row.get("close")]
    normalized.sort(key=lambda row: str(row.get("date")))
    return normalized


def _future_return(rows: list[dict[str, Any]], signal_day: date, horizon: int) -> float | None:
    eligible = [row for row in rows if _parse_day(str(row["date"])) <= signal_day]
    if not eligible:
        return None
    start_idx = len(eligible) - 1
    future_idx = start_idx + horizon
    if future_idx >= len(rows):
        return None
    start_close = _safe_float(rows[start_idx].get("close"))
    future_close = _safe_float(rows[future_idx].get("close"))
    if start_close in (None, 0) or future_close is None:
        return None
    return round(future_close / start_close - 1.0, 6)


def enrich_outcomes(
    rows: list[dict[str, Any]],
    *,
    price_provider: Any,
    today: date | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if not rows:
        return [], {}
    current = today or datetime.now(timezone.utc).date()
    start = min(_parse_day(str(row["as_of"])) for row in rows) - timedelta(days=3)
    end = current
    tickers = sorted({str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")})
    tickers.extend(["SPY", "QQQ"])
    price_cache: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}
    for ticker in sorted(set(tickers)):
        data = _price_rows(price_provider, ticker, start, end)
        if not data:
            errors[ticker] = "no_price_rows"
        price_cache[ticker] = data

    enriched: list[dict[str, Any]] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        signal_day = _parse_day(str(row["as_of"]))
        out = dict(row)
        for horizon in HORIZONS:
            ticker_ret = _future_return(price_cache.get(ticker, []), signal_day, horizon)
            spy_ret = _future_return(price_cache.get("SPY", []), signal_day, horizon)
            qqq_ret = _future_return(price_cache.get("QQQ", []), signal_day, horizon)
            out[f"future_{horizon}d_return"] = ticker_ret
            out[f"future_{horizon}d_alpha_vs_spy"] = (
                round(ticker_ret - spy_ret, 6) if ticker_ret is not None and spy_ret is not None else None
            )
            out[f"future_{horizon}d_alpha_vs_qqq"] = (
                round(ticker_ret - qqq_ret, 6) if ticker_ret is not None and qqq_ret is not None else None
            )
            out[f"spy_future_{horizon}d_return"] = spy_ret
            out[f"qqq_future_{horizon}d_return"] = qqq_ret
        out["label_state"] = "complete" if out.get("future_5d_alpha_vs_qqq") is not None else "pending"
        enriched.append(out)
    return enriched, errors


def _metric(values: list[float]) -> dict[str, Any]:
    return {
        "sample_size": len(values),
        "mean": _mean(values),
        "median": _median(values),
        "hit_rate": _hit_rate(values),
        "t_stat": _t_stat(values),
    }


def entry_allowed_event_study(rows: list[dict[str, Any]]) -> dict[str, Any]:
    event_rows = [row for row in rows if row.get("status") == "ENTRY_ALLOWED"]
    report: dict[str, Any] = {"event_count": len(event_rows)}
    for horizon in HORIZONS:
        returns = [float(row[f"future_{horizon}d_return"]) for row in event_rows if row.get(f"future_{horizon}d_return") is not None]
        report[f"t_plus_{horizon}_return"] = _metric(returns)
        for benchmark in ("spy", "qqq"):
            key = f"future_{horizon}d_alpha_vs_{benchmark}"
            alphas = [float(row[key]) for row in event_rows if row.get(key) is not None]
            report[f"t_plus_{horizon}_alpha_vs_{benchmark}"] = _metric(alphas)
    return report


def flow_bucket_analysis(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    csv_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for lower, upper in BUCKETS:
        label = f"{lower}-{upper}"
        bucket_rows = [
            row for row in rows
            if row.get("flow_score") is not None and _bucket_label(float(row["flow_score"])) == label
        ]
        out: dict[str, Any] = {"bucket": label, "sample_size": len(bucket_rows)}
        for horizon in HORIZONS:
            returns = [float(row[f"future_{horizon}d_return"]) for row in bucket_rows if row.get(f"future_{horizon}d_return") is not None]
            out[f"future_{horizon}d_mean_return"] = _mean(returns)
            out[f"future_{horizon}d_hit_rate"] = _hit_rate(returns)
        csv_rows.append(out)
        summary[label] = out
    return csv_rows, summary


def topn_portfolios(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[str(row.get("as_of"))].append(row)
    csv_rows: list[dict[str, Any]] = []
    values: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for day, day_rows in sorted(by_day.items()):
        ranked = sorted(
            [row for row in day_rows if row.get("flow_score") is not None],
            key=lambda row: (float(row["flow_score"]), str(row.get("ticker") or "")),
            reverse=True,
        )
        for n in TOP_N:
            selected = ranked[:n]
            if not selected:
                continue
            for horizon in HORIZONS:
                returns = [float(row[f"future_{horizon}d_return"]) for row in selected if row.get(f"future_{horizon}d_return") is not None]
                spy_alpha = [float(row[f"future_{horizon}d_alpha_vs_spy"]) for row in selected if row.get(f"future_{horizon}d_alpha_vs_spy") is not None]
                qqq_alpha = [float(row[f"future_{horizon}d_alpha_vs_qqq"]) for row in selected if row.get(f"future_{horizon}d_alpha_vs_qqq") is not None]
                if not returns:
                    continue
                key = f"top{n}_{horizon}d"
                values[key]["return"].append(statistics.mean(returns))
                if spy_alpha:
                    values[key]["alpha_vs_spy"].append(statistics.mean(spy_alpha))
                if qqq_alpha:
                    values[key]["alpha_vs_qqq"].append(statistics.mean(qqq_alpha))
                csv_rows.append(
                    {
                        "as_of": day,
                        "portfolio": f"top{n}",
                        "holding_days": horizon,
                        "tickers": ",".join(str(row.get("ticker") or "") for row in selected),
                        "mean_return": _mean(returns),
                        "mean_alpha_vs_spy": _mean(spy_alpha),
                        "mean_alpha_vs_qqq": _mean(qqq_alpha),
                    }
                )
    summary = {
        key: {
            "observations": len(items.get("return", [])),
            "mean_return": _mean(items.get("return", [])),
            "mean_alpha_vs_spy": _mean(items.get("alpha_vs_spy", [])),
            "mean_alpha_vs_qqq": _mean(items.get("alpha_vs_qqq", [])),
            "sharpe": _sharpe(items.get("return", [])),
            "hit_rate": _hit_rate(items.get("return", [])),
            "max_drawdown": _max_drawdown(items.get("return", [])),
        }
        for key, items in values.items()
    }
    return csv_rows, summary


def failure_taxonomy(row: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    vwap_distance = _safe_float(row.get("vwap_distance"))
    rvol = _safe_float(row.get("rvol"))
    sector_strength = _safe_float(row.get("sector_strength"))
    sector_intraday = _safe_float(row.get("sector_strength_intraday"))
    risk_reasons = str(row.get("risk_reasons") or "")
    status = str(row.get("volume_acceleration_status") or "")
    if vwap_distance is not None and vwap_distance > 0.035:
        reasons.append("extended/chase_setup")
    if "extended_vs_vwap" in risk_reasons:
        reasons.append("extended/chase_setup")
    if status in {"exhaustion", "decelerating"}:
        reasons.append("earnings_gap_exhaustion")
    if sector_strength is not None and sector_strength < 45:
        reasons.append("sector_deterioration")
    if sector_intraday is not None and sector_intraday < -0.01:
        reasons.append("sector_deterioration")
    if rvol is not None and rvol < 0.8:
        reasons.append("low_liquidity")
    if not reasons:
        reasons.append("false_breakout")
    return sorted(set(reasons))


def failure_analysis(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    candidates = [
        row for row in rows
        if (_safe_float(row.get("flow_score")) or 0.0) >= 80.0
        and row.get("future_5d_alpha_vs_qqq") is not None
    ]
    failures: list[dict[str, Any]] = []
    reason_counts: Counter[str] = Counter()
    for row in candidates:
        alpha = float(row["future_5d_alpha_vs_qqq"])
        if alpha >= 0:
            continue
        reasons = failure_taxonomy(row)
        reason_counts.update(reasons)
        failures.append(
            {
                "as_of": row.get("as_of"),
                "timestamp": row.get("timestamp"),
                "ticker": row.get("ticker"),
                "flow_score": row.get("flow_score"),
                "status": row.get("status"),
                "future_5d_alpha_vs_qqq": alpha,
                "failure_reasons": "|".join(reasons),
            }
        )
    alphas = [float(row["future_5d_alpha_vs_qqq"]) for row in candidates if row.get("future_5d_alpha_vs_qqq") is not None]
    return failures, {
        "candidate_count": len(candidates),
        "failure_count": len(failures),
        "success_rate": _hit_rate(alphas),
        "average_alpha": _mean(alphas),
        "failure_reasons": dict(reason_counts.most_common()),
    }


def build_verdict(report: dict[str, Any]) -> dict[str, Any]:
    completed = int(report["coverage"]["complete_5d_labels"])
    if completed < 30:
        return {
            "final_verdict": "FIE_V1_AUDIT_IN_PROGRESS_INSUFFICIENT_MATURE_LABELS",
            "proceed_to_recovery_level2_orderflow": False,
            "production_ranking_integration_allowed": False,
            "reason": "Actual FIE V1 snapshots need mature T+1/T+3/T+5 outcomes before predictive claims are supported.",
        }
    entry = report["entry_allowed_event_study"]
    topn = report["topn_portfolio_summary"]
    buckets = report["flow_bucket_summary"]
    entry_t5 = entry.get("t_plus_5_alpha_vs_qqq", {})
    top5_5d = topn.get("top5_5d", {})
    high = buckets.get("80-100", {})
    low = buckets.get("20-40", {})
    passed = (
        (_safe_float(entry_t5.get("mean")) or 0.0) > 0.0
        and (_safe_float(entry_t5.get("t_stat")) or 0.0) > 1.5
        and (_safe_float(top5_5d.get("mean_alpha_vs_qqq")) or 0.0) > 0.0
        and (_safe_float(high.get("future_5d_mean_return")) or 0.0)
        > (_safe_float(low.get("future_5d_mean_return")) or 0.0)
    )
    return {
        "final_verdict": "FIE_V1_SHORT_HORIZON_EDGE_CONFIRMED" if passed else "FIE_V1_SHORT_HORIZON_EDGE_NOT_PROVEN",
        "proceed_to_recovery_level2_orderflow": bool(passed),
        "production_ranking_integration_allowed": False,
        "reason": "Ranking integration requires a separate integration test even if opportunity discovery passes.",
    }


def build_report(
    *,
    ledger_rows: list[dict[str, Any]],
    enriched_rows: list[dict[str, Any]],
    price_errors: dict[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    complete_rows = [row for row in enriched_rows if row.get("future_5d_alpha_vs_qqq") is not None]
    bucket_rows, bucket_summary = flow_bucket_analysis(complete_rows)
    portfolio_rows, portfolio_summary = topn_portfolios(complete_rows)
    failure_rows, failure_summary = failure_analysis(complete_rows)
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "engine_under_test": "Flow Intelligence Engine V1 / phase1_1min_flow",
        "invalid_prior_proxy_results": [
            "flow_engine_validation_v2_report.json used replay-stored capital_flow scores and is not evidence for FIE V1."
        ],
        "data_boundary": {
            "source": "fresh FIE V1 snapshots in append-only ledger",
            "historical_capital_flow_scores_used": False,
            "production_logic_modified": False,
            "recovery_level2_orderflow_developed": False,
        },
        "coverage": {
            "ledger_rows": len(ledger_rows),
            "enriched_rows": len(enriched_rows),
            "complete_5d_labels": len(complete_rows),
            "pending_5d_labels": len(enriched_rows) - len(complete_rows),
            "entry_allowed_complete": sum(1 for row in complete_rows if row.get("status") == "ENTRY_ALLOWED"),
            "price_errors": price_errors,
        },
        "entry_allowed_event_study": entry_allowed_event_study(complete_rows),
        "flow_bucket_summary": bucket_summary,
        "topn_portfolio_summary": portfolio_summary,
        "failure_analysis_summary": failure_summary,
    }
    report["verdict"] = build_verdict(report)
    return report, bucket_rows, portfolio_rows, failure_rows


def build_markdown(report: dict[str, Any]) -> str:
    verdict = report["verdict"]
    coverage = report["coverage"]
    entry = report["entry_allowed_event_study"]
    lines = [
        "# Flow Intelligence Engine V1 Audit",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Proceed to Recovery/Level2/Order Flow: `{verdict['proceed_to_recovery_level2_orderflow']}`",
        f"- Production ranking integration allowed: `{verdict['production_ranking_integration_allowed']}`",
        f"- Reason: {verdict['reason']}",
        "",
        "## Correction",
        "- Prior Flow V2 proxy results used historical replay `capital_flow` scores.",
        "- They do not validate the actual 1min Flow Intelligence Engine V1.",
        "- This audit uses fresh FIE V1 snapshots only.",
        "",
        "## Coverage",
        f"- Ledger rows: `{coverage['ledger_rows']}`",
        f"- Complete 5D labels: `{coverage['complete_5d_labels']}`",
        f"- Pending 5D labels: `{coverage['pending_5d_labels']}`",
        f"- Complete ENTRY_ALLOWED events: `{coverage['entry_allowed_complete']}`",
        "",
        "## ENTRY_ALLOWED Event Study",
    ]
    for horizon in HORIZONS:
        ret = entry.get(f"t_plus_{horizon}_return", {})
        spy = entry.get(f"t_plus_{horizon}_alpha_vs_spy", {})
        qqq = entry.get(f"t_plus_{horizon}_alpha_vs_qqq", {})
        lines.append(
            f"- T+{horizon}: return mean `{ret.get('mean')}`, hit `{ret.get('hit_rate')}`; "
            f"SPY alpha mean `{spy.get('mean')}`, t `{spy.get('t_stat')}`; "
            f"QQQ alpha mean `{qqq.get('mean')}`, t `{qqq.get('t_stat')}`"
        )
    lines.extend(
        [
            "",
            "## Freeze",
            "- Recovery Engine: blocked until FIE V1 audit has mature positive evidence.",
            "- Level2 / Order Flow: blocked.",
            "- Production ranking integration: blocked and requires separate integration validation.",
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


def evaluate_ledger(
    *,
    ledger_path: Path,
    price_provider: Any,
    out_json: Path,
    out_md: Path,
    bucket_csv: Path,
    portfolio_csv: Path,
    failure_csv: Path,
    today: date | None = None,
) -> dict[str, Any]:
    ledger_rows = _load_jsonl(ledger_path)
    enriched_rows, price_errors = enrich_outcomes(ledger_rows, price_provider=price_provider, today=today)
    report, bucket_rows, portfolio_rows, failure_rows = build_report(
        ledger_rows=ledger_rows,
        enriched_rows=enriched_rows,
        price_errors=price_errors,
    )
    out_json.write_text(json.dumps(report, indent=2) + "\n")
    out_md.write_text(build_markdown(report))
    _write_csv(bucket_csv, bucket_rows)
    _write_csv(portfolio_csv, portfolio_rows)
    _write_csv(failure_csv, failure_rows)
    return report


def _default_engine() -> Any:
    from mypeice.api.main import flow_intelligence_engine

    return flow_intelligence_engine


def _default_price_provider() -> Any:
    from mypeice.agents.investment.prices import PriceService

    return PriceService(cache_ttl_seconds=300, history_timeout_seconds=12)


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect/evaluate actual Flow Intelligence Engine V1 signals.")
    parser.add_argument("--mode", choices=("collect", "evaluate", "collect-and-evaluate"), default="collect-and-evaluate")
    parser.add_argument("--tickers", default=",".join(DEFAULT_TICKERS))
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_REPORT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_REPORT_MD)
    parser.add_argument("--bucket-csv", type=Path, default=DEFAULT_BUCKET_CSV)
    parser.add_argument("--portfolio-csv", type=Path, default=DEFAULT_PORTFOLIO_CSV)
    parser.add_argument("--failure-csv", type=Path, default=DEFAULT_FAILURE_CSV)
    args = parser.parse_args()

    output: dict[str, Any] = {}
    if args.mode in {"collect", "collect-and-evaluate"}:
        output["collect"] = collect_fie_v1_signals(
            engine=_default_engine(),
            tickers=[ticker.strip().upper() for ticker in args.tickers.split(",") if ticker.strip()],
            ledger_path=args.ledger,
            as_of=args.as_of,
        )
    if args.mode in {"evaluate", "collect-and-evaluate"}:
        output["evaluate"] = evaluate_ledger(
            ledger_path=args.ledger,
            price_provider=_default_price_provider(),
            out_json=args.out_json,
            out_md=args.out_md,
            bucket_csv=args.bucket_csv,
            portfolio_csv=args.portfolio_csv,
            failure_csv=args.failure_csv,
        )["verdict"]
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
