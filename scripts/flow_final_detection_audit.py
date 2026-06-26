#!/usr/bin/env python3
"""
Final Flow Engine detection audit.

This validates Flow as a short-term opportunity discovery layer, not as a
standalone trading strategy.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import flow_state_funnel_audit as funnel
from mypeice.agents.investment.prices import PriceService


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_INPUT = REPO_ROOT / "flow_intelligence_historical_replay_signals.csv"
DEFAULT_JSON = REPO_ROOT / "flow_final_detection_audit_report.json"
DEFAULT_MD = REPO_ROOT / "flow_final_detection_audit_summary.md"
DEFAULT_MISSED_CSV = REPO_ROOT / "flow_final_detection_missed_events.csv"
DEFAULT_DETECTED_CSV = REPO_ROOT / "flow_final_detection_detected_events.csv"
WATCHLIST = ("NVDA", "AVGO", "AMD", "MRVL", "QQQ", "GOOGL", "META", "PLTR", "TSLA", "SMH", "XLK")
DETECTION_STATES = {"WATCH", "SETUP", "MOMENTUM_WATCH", "ENTRY_ALLOWED"}
PASS_VERDICT = "FIE_FLOW_DETECTION_PASS"
PARTIAL_VERDICT = "FIE_FLOW_DETECTION_PARTIAL_NEEDS_CALIBRATION"
FAIL_VERDICT = "FIE_FLOW_DETECTION_FAIL"
SAMPLE_LIMITED_VERDICT = "FIE_FLOW_DETECTION_SAMPLE_LIMITED"


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def _signal_day(row: dict[str, Any]) -> str:
    as_of = str(row.get("as_of") or "").strip()
    if as_of:
        return as_of[:10]
    return str(row.get("timestamp") or "")[:10]


def _parse_day(value: str) -> date:
    return date.fromisoformat(value[:10])


def _status(row: dict[str, Any]) -> str:
    status = str(row.get("status") or "NO_TRADE").upper()
    if status in {"WATCH", "SETUP", "ENTRY_ALLOWED", "EXTENDED_RISK", "NO_TRADE"}:
        return status
    return "NO_TRADE"


def _shadow_status(row: dict[str, Any]) -> str:
    return str(funnel.shadow_state(row) or _status(row)).upper()


def _raw_scores(row: dict[str, Any]) -> dict[str, float | None]:
    return funnel._raw_scores(row)  # type: ignore[attr-defined]


def _daily_detection_status(rows: list[dict[str, Any]]) -> tuple[bool, str, str]:
    saw_state = False
    saw_score = False
    detection_state = "NO_TRADE"
    for row in rows:
        shadow = _shadow_status(row)
        if shadow in DETECTION_STATES:
            saw_state = True
            detection_state = shadow
            break
    if not saw_state:
        for row in rows:
            scores = _raw_scores(row)
            raw_flow = scores.get("raw_flow_score")
            final_score = scores.get("final_flow_score")
            if (raw_flow is not None and raw_flow >= 60.0) or (final_score is not None and final_score >= 60.0):
                saw_score = True
                detection_state = shadow = _shadow_status(row)
                break
    if saw_state:
        return True, "state", detection_state
    if saw_score:
        return True, "score", detection_state
    return False, "none", "NO_TRADE"


def _best_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return max(
        rows,
        key=lambda row: (
            1 if _shadow_status(row) in DETECTION_STATES else 0,
            1 if ((_raw_scores(row).get("raw_flow_score") or 0.0) >= 60.0 or (_raw_scores(row).get("final_flow_score") or 0.0) >= 60.0) else 0,
            float(_raw_scores(row).get("raw_flow_score") or -1e9),
            float(_raw_scores(row).get("final_flow_score") or -1e9),
        ),
    )


def aggregate_daily_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if ticker not in WATCHLIST:
            continue
        grouped[(_signal_day(row), ticker)].append(row)

    daily_rows: list[dict[str, Any]] = []
    for (day, ticker), day_rows in sorted(grouped.items()):
        detected, detection_method, detection_state = _daily_detection_status(day_rows)
        best = _best_row(day_rows)
        scores = _raw_scores(best)
        future_1d_alpha = _safe_float(best.get("future_1d_alpha_vs_qqq"))
        future_3d_alpha = _safe_float(best.get("future_3d_alpha_vs_qqq"))
        daily_rows.append(
            {
                "date": day,
                "ticker": ticker,
                "row_count": len(day_rows),
                "detected_today": detected,
                "detection_method_today": detection_method,
                "detection_state_today": detection_state,
                "FIE_status": _status(best),
                "raw_flow_score": scores.get("raw_flow_score"),
                "final_flow_score": scores.get("final_flow_score"),
                "raw_structure_score": scores.get("raw_structure_score"),
                "raw_relative_strength_score": scores.get("raw_relative_strength_score"),
                "raw_sector_score": scores.get("raw_sector_score"),
                "risk_state": best.get("risk_state"),
                "risk_reason": best.get("risk_reasons"),
                "vwap_distance": _safe_float(best.get("vwap_distance") or best.get("distance_from_vwap")),
                "rvol": _safe_float(best.get("rvol")),
                "volume_acceleration": _safe_float(best.get("volume_acceleration_slope_5m")),
                "sector_etf": best.get("sector_etf"),
                "missing": str(best.get("missing") or ""),
                "future_1d_return": _safe_float(best.get("future_1d_return")),
                "future_1d_alpha_vs_QQQ": future_1d_alpha,
                "future_1d_alpha_vs_SPY": _safe_float(best.get("future_1d_alpha_vs_spy")),
                "future_3d_return": _safe_float(best.get("future_3d_return")),
                "future_3d_alpha_vs_QQQ": future_3d_alpha,
                "future_3d_alpha_vs_SPY": _safe_float(best.get("future_3d_alpha_vs_spy")),
                "realized_1d": future_1d_alpha is not None and future_1d_alpha >= 0.02,
                "realized_3d": future_3d_alpha is not None and future_3d_alpha >= 0.04,
            }
        )
    return daily_rows


def _price_cache(daily_rows: list[dict[str, Any]], price_service: Any | None) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    if price_service is None or not daily_rows:
        return {}, {}
    tickers = sorted({str(row["ticker"]) for row in daily_rows} | {"QQQ", "SPY"})
    dates = sorted({_parse_day(str(row["date"])) for row in daily_rows})
    start = dates[0] - timedelta(days=5)
    runtime_today = datetime.now(timezone.utc).date()
    if dates[-1] > runtime_today:
        reason = (
            f"Replay window ends on {dates[-1].isoformat()}, "
            f"which is after runtime date {runtime_today.isoformat()}; "
            "skip live price fetch for MFE/MAE."
        )
        return {}, {ticker: reason for ticker in tickers}
    end = min(dates[-1] + timedelta(days=5), runtime_today)
    out: dict[str, list[dict[str, Any]]] = {}
    failures: dict[str, str] = {}
    for ticker in tickers:
        try:
            out[ticker] = price_service.get_price_range(ticker, start.isoformat(), end.isoformat())
        except Exception as exc:
            failures[ticker] = f"{type(exc).__name__}: {exc}"
    return out, failures


def _mfe_mae_for_day(price_rows: list[dict[str, Any]], signal_day: str, horizon: int) -> tuple[float | None, float | None]:
    if not price_rows:
        return None, None
    ordered = sorted(price_rows, key=lambda row: str(row.get("date") or ""))
    dates = [str(row.get("date") or "") for row in ordered]
    if signal_day not in dates:
        return None, None
    idx = dates.index(signal_day)
    if idx >= len(ordered) - 1:
        return None, None
    start_close = _safe_float(ordered[idx].get("close"))
    if start_close in (None, 0.0):
        return None, None
    window = ordered[idx + 1: idx + 1 + horizon]
    if not window:
        return None, None
    highs = [_safe_float(row.get("high")) for row in window]
    lows = [_safe_float(row.get("low")) for row in window]
    valid_highs = [float(value) for value in highs if value is not None]
    valid_lows = [float(value) for value in lows if value is not None]
    mfe = max(valid_highs) / start_close - 1.0 if valid_highs else None
    mae = min(valid_lows) / start_close - 1.0 if valid_lows else None
    return _round(mfe), _round(mae)


def enrich_mfe_mae(daily_rows: list[dict[str, Any]], price_service: Any | None) -> tuple[list[dict[str, Any]], dict[str, str]]:
    cache, failures = _price_cache(daily_rows, price_service)
    enriched: list[dict[str, Any]] = []
    for row in daily_rows:
        copied = dict(row)
        prices = cache.get(str(row["ticker"]), [])
        one_mfe, _one_mae = _mfe_mae_for_day(prices, str(row["date"]), 1)
        three_mfe, three_mae = _mfe_mae_for_day(prices, str(row["date"]), 3)
        copied["future_1d_MFE"] = one_mfe
        copied["future_3d_MFE"] = three_mfe
        copied["future_3d_MAE"] = three_mae
        enriched.append(copied)
    return enriched, failures


def _trading_index_map(daily_rows: list[dict[str, Any]]) -> dict[str, int]:
    unique_dates = sorted({str(row["date"]) for row in daily_rows})
    return {day: idx for idx, day in enumerate(unique_dates)}


def _detection_history(daily_rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in sorted(daily_rows, key=lambda item: (str(item["ticker"]), str(item["date"]))):
        by_ticker[str(row["ticker"])].append(row)
    return by_ticker


def _find_detection(record: dict[str, Any], history: list[dict[str, Any]], day_index: dict[str, int]) -> tuple[bool, str, str | None, int | None]:
    current_idx = day_index[str(record["date"])]
    prior = [row for row in history if day_index[str(row["date"])] <= current_idx and row["detected_today"]]
    if prior:
        first = prior[0]
        lead = current_idx - day_index[str(first["date"])]
        if lead == 0:
            bucket = "same_day"
        elif lead == 1:
            bucket = "1_day_before"
        else:
            bucket = "2_days_before"
        return True, bucket, str(first["detection_method_today"]), lead
    later = [row for row in history if day_index[str(row["date"])] > current_idx and row["detected_today"]]
    if later:
        return False, "late_signal", None, None
    return False, "no_detection", None, None


def _realized_union(row: dict[str, Any]) -> bool:
    return bool(row.get("realized_1d") or row.get("realized_3d"))


def _classify_miss(record: dict[str, Any], history: list[dict[str, Any]], day_index: dict[str, int]) -> str:
    if str(record.get("missing") or "").strip():
        return "missing_intraday_data"
    sector_etf = str(record.get("sector_etf") or "").strip().upper()
    if not sector_etf:
        return "wrong_sector_mapping"
    detected_late, bucket, _method, _lead = _find_detection(record, history, day_index)
    if not detected_late and bucket == "late_signal":
        return "late_signal"
    raw_flow = _safe_float(record.get("raw_flow_score"))
    structure = _safe_float(record.get("raw_structure_score"))
    rs_score = _safe_float(record.get("raw_relative_strength_score"))
    sector_score = _safe_float(record.get("raw_sector_score"))
    status = str(record.get("FIE_status") or "NO_TRADE").upper()
    risk_state = str(record.get("risk_state") or "").upper()
    risk_reason = str(record.get("risk_reason") or "")
    if status == "NO_TRADE" and raw_flow is not None and raw_flow < 60.0 and (risk_state == "HIGH" or "extended" in risk_reason or "below_vwap" in risk_reason):
        return "risk_gate_only"
    if raw_flow is not None and raw_flow < 60.0:
        if rs_score is not None and rs_score < 55.0:
            return "low_relative_strength_score"
        if sector_score is not None and sector_score < 45.0:
            return "low_sector_score"
        if structure is not None and structure < 55.0:
            return "low_structure_score"
        return "low_raw_flow"
    if rs_score is not None and rs_score < 55.0:
        return "low_relative_strength_score"
    if sector_score is not None and sector_score < 45.0:
        return "low_sector_score"
    if structure is not None and structure < 55.0:
        return "low_structure_score"
    return "low_raw_flow"


def _recall_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(events)
    detected = sum(1 for event in events if event["detected"])
    return {
        "realized_opportunity_count": total,
        "detected_count": detected,
        "missed_count": total - detected,
        "recall_rate": _round(detected / total) if total else None,
    }


def _top_coverage(realized_union: list[dict[str, Any]], metric: str) -> dict[str, Any]:
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in realized_union:
        if row.get(metric) is None:
            continue
        by_day[str(row["date"])].append(row)
    out: dict[str, Any] = {}
    for n in (1, 3, 5):
        selected: list[dict[str, Any]] = []
        for day in sorted(by_day):
            ordered = sorted(
                by_day[day],
                key=lambda row: (-float(row.get(metric) or 0.0), str(row["ticker"])),
            )
            selected.extend(ordered[:n])
        total = len(selected)
        detected = sum(1 for row in selected if row["detected"])
        out[f"top{n}"] = {
            "actual_opportunity_count": total,
            "detected_count": detected,
            "coverage_rate": _round(detected / total) if total else None,
        }
    return out


def build_flow_final_detection_report(
    rows: list[dict[str, Any]],
    *,
    price_service: Any | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    daily_rows = aggregate_daily_rows(rows)
    daily_rows, price_failures = enrich_mfe_mae(daily_rows, price_service)
    day_index = _trading_index_map(daily_rows)
    history_by_ticker = _detection_history(daily_rows)

    realized_union_rows: list[dict[str, Any]] = []
    missed_rows: list[dict[str, Any]] = []
    detected_rows: list[dict[str, Any]] = []

    recall_1d_source: list[dict[str, Any]] = []
    recall_3d_source: list[dict[str, Any]] = []

    for row in daily_rows:
        ticker_history = history_by_ticker[str(row["ticker"])]
        detected, lead_time_bucket, detection_method, lead_time_days = _find_detection(row, ticker_history, day_index)

        if row["realized_1d"]:
            recall_1d_source.append({"detected": detected, "ticker": row["ticker"], "date": row["date"]})
        if row["realized_3d"]:
            recall_3d_source.append({"detected": detected, "ticker": row["ticker"], "date": row["date"]})

        if not _realized_union(row):
            continue

        event = {
            "date": row["date"],
            "ticker": row["ticker"],
            "detected": detected,
            "detection_method": detection_method,
            "lead_time_bucket": lead_time_bucket,
            "lead_time_trading_days": lead_time_days,
            "future_1d_alpha_vs_QQQ": row.get("future_1d_alpha_vs_QQQ"),
            "future_3d_alpha_vs_QQQ": row.get("future_3d_alpha_vs_QQQ"),
            "future_3d_MFE": row.get("future_3d_MFE"),
            "future_3d_MAE": row.get("future_3d_MAE"),
            "future_1d_MFE": row.get("future_1d_MFE"),
            "FIE_status": row.get("FIE_status"),
            "raw_flow_score": row.get("raw_flow_score"),
            "final_flow_score": row.get("final_flow_score"),
            "raw_structure_score": row.get("raw_structure_score"),
            "raw_relative_strength_score": row.get("raw_relative_strength_score"),
            "raw_sector_score": row.get("raw_sector_score"),
            "risk_state": row.get("risk_state"),
            "risk_reason": row.get("risk_reason"),
            "vwap_distance": row.get("vwap_distance"),
            "rvol": row.get("rvol"),
            "volume_acceleration": row.get("volume_acceleration"),
            "sector_etf": row.get("sector_etf"),
        }
        realized_union_rows.append(event)
        if detected:
            detected_rows.append(event)
        else:
            missed = dict(event)
            missed["miss_reason"] = _classify_miss(row, ticker_history, day_index)
            missed_rows.append(missed)

    recall_by_horizon = {
        "1D": _recall_summary(recall_1d_source),
        "3D": _recall_summary(recall_3d_source),
    }

    by_ticker: dict[str, dict[str, Any]] = {}
    for ticker in sorted({str(row["ticker"]) for row in realized_union_rows}):
        ticker_rows = [row for row in realized_union_rows if row["ticker"] == ticker]
        by_ticker[ticker] = _recall_summary(ticker_rows)

    by_date: dict[str, dict[str, Any]] = {}
    for day in sorted({str(row["date"]) for row in realized_union_rows}):
        day_rows = [row for row in realized_union_rows if row["date"] == day]
        by_date[day] = _recall_summary(day_rows)

    same_day = sum(1 for row in detected_rows if row["lead_time_bucket"] == "same_day")
    one_day_before = sum(1 for row in detected_rows if row["lead_time_bucket"] == "1_day_before")
    two_days_before = sum(1 for row in detected_rows if row["lead_time_bucket"] == "2_days_before")
    same_or_earlier_rate = _round(len(detected_rows) / len(realized_union_rows)) if realized_union_rows else None

    top_coverage = {
        "future_3d_alpha_vs_qqq": _top_coverage(realized_union_rows, "future_3d_alpha_vs_QQQ"),
        "future_1d_alpha_vs_qqq": _top_coverage(realized_union_rows, "future_1d_alpha_vs_QQQ"),
        "future_3d_mfe": _top_coverage(realized_union_rows, "future_3d_MFE"),
    }

    miss_counts = Counter(str(row.get("miss_reason") or "unknown") for row in missed_rows)
    miss_total = len(missed_rows)
    systematic_concentration = (
        miss_counts.get("low_relative_strength_score", 0)
        + miss_counts.get("low_sector_score", 0)
        + miss_counts.get("missing_intraday_data", 0)
        + miss_counts.get("wrong_sector_mapping", 0)
    ) / miss_total if miss_total else 0.0
    top3_coverage = top_coverage["future_3d_alpha_vs_qqq"]["top3"]["coverage_rate"]
    recall_3d = recall_by_horizon["3D"]["recall_rate"]
    top3_fail_no_trade_low_flow = False
    top3_selected = []
    for day in sorted({row["date"] for row in realized_union_rows}):
        ordered = sorted(
            [row for row in realized_union_rows if row["date"] == day and row.get("future_3d_alpha_vs_QQQ") is not None],
            key=lambda row: (-float(row.get("future_3d_alpha_vs_QQQ") or 0.0), str(row["ticker"])),
        )
        top3_selected.extend(ordered[:3])
    if top3_selected:
        bad = sum(1 for row in top3_selected if str(row.get("FIE_status") or "").upper() == "NO_TRADE" and (_safe_float(row.get("raw_flow_score")) or 0.0) < 60.0)
        top3_fail_no_trade_low_flow = bad / len(top3_selected) > 0.5

    trading_days = len(day_index)
    sample_limited = trading_days < 30
    if sample_limited:
        verdict = SAMPLE_LIMITED_VERDICT
        decision = {"result": "sample_limited", "next_action": "extend replay window to 30-90 trading days before final pass/fail"}
    elif (
        (recall_3d is not None and recall_3d < 0.5)
        or top3_fail_no_trade_low_flow
        or systematic_concentration >= 0.5
    ):
        verdict = FAIL_VERDICT
        decision = {"result": "fail", "next_action": "fix detection layer before adding downstream modules"}
    elif (
        (recall_3d is not None and recall_3d >= 0.7)
        and (top3_coverage is not None and top3_coverage >= 0.7)
        and systematic_concentration < 0.5
    ):
        verdict = PASS_VERDICT
        decision = {"result": "pass", "next_action": "proceed to the next Opportunity Engine module"}
    else:
        verdict = PARTIAL_VERDICT
        decision = {"result": "partial", "next_action": "calibrate detection layer before expanding module scope"}

    dates = sorted(day_index)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "objective": "Determine whether Flow Engine detected real short-term market opportunities.",
        "primary_universe": list(WATCHLIST),
        "window": {
            "start_date": dates[0] if dates else None,
            "end_date": dates[-1] if dates else None,
            "trading_day_count": trading_days,
        },
        "sample_limited": sample_limited,
        "ground_truth_definition": {
            "primary_horizon": "3D",
            "secondary_horizon": "1D",
            "realized_opportunity_rule": "future_3d_alpha_vs_QQQ >= 4% or future_1d_alpha_vs_QQQ >= 2%",
            "no_10d_20d_hard_gate": True,
        },
        "detection_definition": {
            "state_detection": sorted(DETECTION_STATES),
            "score_detection": {
                "raw_flow_score_gte": 60,
                "final_flow_score_gte": 60,
            },
            "entry_allowed_not_required": True,
        },
        "recall_by_horizon": recall_by_horizon,
        "recall_by_ticker": by_ticker,
        "recall_by_date": by_date,
        "lead_time": {
            "same_day_detected_count": same_day,
            "one_day_before_detected_count": one_day_before,
            "two_days_before_detected_count": two_days_before,
            "same_day_or_earlier_detection_rate": same_or_earlier_rate,
        },
        "top_opportunity_coverage": top_coverage,
        "missed_opportunity_taxonomy": dict(sorted(miss_counts.items(), key=lambda item: (-item[1], item[0]))),
        "primary_metrics": {
            "primary_3d_recall_rate": recall_3d,
            "top3_realized_opportunity_coverage_rate": top3_coverage,
            "same_day_or_earlier_detection_rate": same_or_earlier_rate,
        },
        "data_coverage": {
            "price_fetch_failures": price_failures,
        },
        "decision": decision,
        "verdict": verdict,
    }
    return report, missed_rows, detected_rows


def build_markdown(report: dict[str, Any]) -> str:
    window = report.get("window", {})
    primary = report.get("primary_metrics", {})
    recall = report.get("recall_by_horizon", {})
    lines = [
        "# Flow Final Detection Audit",
        "",
        f"- Verdict: `{report.get('verdict')}`",
        f"- Sample limited: `{report.get('sample_limited')}`",
        f"- Window: `{window.get('start_date')}` -> `{window.get('end_date')}` over `{window.get('trading_day_count')}` trading days",
        f"- Primary 3D recall: `{primary.get('primary_3d_recall_rate')}`",
        f"- Top3 realized opportunity coverage: `{primary.get('top3_realized_opportunity_coverage_rate')}`",
        f"- Same-day or earlier detection rate: `{primary.get('same_day_or_earlier_detection_rate')}`",
        "",
        "## Recall",
        f"- 1D: `{recall.get('1D')}`",
        f"- 3D: `{recall.get('3D')}`",
        "",
        "## Missed Taxonomy",
        f"- Miss reasons: `{report.get('missed_opportunity_taxonomy')}`",
        "",
        "## Decision",
        f"- Result: `{(report.get('decision') or {}).get('result')}`",
        f"- Next action: {(report.get('decision') or {}).get('next_action')}",
    ]
    return "\n".join(lines) + "\n"


def _read_csv(path: Path) -> list[dict[str, Any]]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Final Flow detection audit.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--missed-csv", type=Path, default=DEFAULT_MISSED_CSV)
    parser.add_argument("--detected-csv", type=Path, default=DEFAULT_DETECTED_CSV)
    args = parser.parse_args()

    price_service = PriceService(cache_ttl_seconds=300, history_timeout_seconds=12)
    report, missed_rows, detected_rows = build_flow_final_detection_report(
        _read_csv(args.input),
        price_service=price_service,
    )
    args.out_json.write_text(json.dumps(report, indent=2) + "\n")
    args.out_md.write_text(build_markdown(report))
    _write_csv(args.missed_csv, missed_rows)
    _write_csv(args.detected_csv, detected_rows)
    print(
        json.dumps(
            {
                "verdict": report["verdict"],
                "primary_3d_recall_rate": report["primary_metrics"]["primary_3d_recall_rate"],
                "top3_coverage_rate": report["primary_metrics"]["top3_realized_opportunity_coverage_rate"],
                "sample_limited": report["sample_limited"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
