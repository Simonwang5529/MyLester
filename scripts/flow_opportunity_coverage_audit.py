#!/usr/bin/env python3
"""
Flow opportunity coverage audit.

This is a recall / coverage audit. It asks whether FIE detected realized
short-term opportunities in the existing historical replay artifact window.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import flow_state_funnel_audit as funnel


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_INPUT = REPO_ROOT / "flow_intelligence_historical_replay_signals.csv"
DEFAULT_JSON = REPO_ROOT / "flow_opportunity_coverage_audit_report.json"
DEFAULT_MD = REPO_ROOT / "flow_opportunity_coverage_audit_summary.md"
DEFAULT_MISSED_CSV = REPO_ROOT / "flow_opportunity_coverage_missed_events.csv"
WATCHLIST = ("NVDA", "AVGO", "AMD", "MRVL", "QQQ", "GOOGL", "META", "PLTR", "TSLA", "SMH", "XLK")
HORIZON_THRESHOLDS = {
    "1D": 0.02,
    "3D": 0.04,
    "5D": 0.05,
}
PRIMARY_HORIZONS = ("1D", "3D")
DIAGNOSTIC_HORIZONS = ("5D",)
SUCCESS_STATES = {"WATCH", "SETUP", "MOMENTUM_WATCH", "ENTRY_ALLOWED"}
FAIL_STATES = {"NO_TRADE", "EXTENDED_RISK"}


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
    timestamp = str(row.get("timestamp") or "")
    return timestamp[:10]


def _status(row: dict[str, Any]) -> str:
    value = str(row.get("status") or "NO_TRADE").upper()
    if value in SUCCESS_STATES | FAIL_STATES:
        return value
    return "NO_TRADE"


def _shadow_or_status(row: dict[str, Any]) -> str:
    return str(funnel.shadow_state(row) or _status(row)).upper()


def _final_score(row: dict[str, Any]) -> float | None:
    return funnel._raw_scores(row).get("final_flow_score")  # type: ignore[attr-defined]


def _raw_flow_score(row: dict[str, Any]) -> float | None:
    return funnel._raw_scores(row).get("raw_flow_score")  # type: ignore[attr-defined]


def _raw_structure_score(row: dict[str, Any]) -> float | None:
    return funnel._raw_scores(row).get("raw_structure_score")  # type: ignore[attr-defined]


def _raw_rs_score(row: dict[str, Any]) -> float | None:
    return funnel._raw_scores(row).get("raw_relative_strength_score")  # type: ignore[attr-defined]


def _raw_sector_score(row: dict[str, Any]) -> float | None:
    return funnel._raw_scores(row).get("raw_sector_score")  # type: ignore[attr-defined]


def _future_alpha(row: dict[str, Any], horizon: str) -> float | None:
    return _safe_float(row.get(f"future_{horizon.lower()}_alpha_vs_qqq"))


def _future_return(row: dict[str, Any], horizon: str) -> float | None:
    return _safe_float(row.get(f"future_{horizon.lower()}_return"))


def _future_spy_alpha(row: dict[str, Any], horizon: str) -> float | None:
    return _safe_float(row.get(f"future_{horizon.lower()}_alpha_vs_spy"))


def _is_realized_opportunity(row: dict[str, Any], horizon: str) -> bool:
    alpha = _future_alpha(row, horizon)
    threshold = HORIZON_THRESHOLDS[horizon]
    return alpha is not None and alpha >= threshold


def _detected(row: dict[str, Any]) -> bool:
    return _shadow_or_status(row) in SUCCESS_STATES


def _score_thresholds(row: dict[str, Any]) -> dict[str, bool]:
    raw_flow = _raw_flow_score(row)
    final_score = _final_score(row)
    return {
        "raw_flow_score_gte_60": raw_flow is not None and raw_flow >= 60.0,
        "raw_flow_score_gte_70": raw_flow is not None and raw_flow >= 70.0,
        "final_score_gte_60": final_score is not None and final_score >= 60.0,
        "final_score_gte_70": final_score is not None and final_score >= 70.0,
    }


def _top_counts(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts = Counter(str(row.get(key) or "unknown") for row in rows)
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _classify_miss(row: dict[str, Any]) -> str:
    missing = str(row.get("missing") or "").strip()
    if missing:
        return "missing_intraday_data"
    sector_etf = str(row.get("sector_etf") or "").strip().upper()
    sector_score = _raw_sector_score(row)
    if not sector_etf and sector_score is None:
        return "wrong_sector_mapping"
    category = funnel.rejection_category(row)
    if category == "risk_gate_blocked":
        return "risk_gate_blocked"
    raw_flow = _raw_flow_score(row)
    rs_score = _raw_rs_score(row)
    if raw_flow is None:
        return "missing_intraday_data"
    if raw_flow < 60.0:
        return "low_raw_flow"
    if rs_score is not None and rs_score < 55.0:
        return "low_RS_score"
    if sector_score is not None and sector_score < 45.0:
        return "low_sector_score"
    final_score = _final_score(row)
    vwap_distance = _safe_float(row.get("vwap_distance") or row.get("distance_from_vwap"))
    if final_score is not None and final_score < 55.0:
        return "below_watch_threshold"
    if vwap_distance is not None and vwap_distance >= 0.03:
        return "late_signal_after_move"
    if not sector_etf:
        return "wrong_sector_mapping"
    return "below_watch_threshold"


def _event_row(row: dict[str, Any], horizon: str) -> dict[str, Any]:
    score_thresholds = _score_thresholds(row)
    return {
        "date": _signal_day(row),
        "ticker": str(row.get("ticker") or "").upper(),
        "horizon": horizon,
        "future_return": _future_return(row, horizon),
        "future_alpha_vs_qqq": _future_alpha(row, horizon),
        "future_alpha_vs_spy": _future_spy_alpha(row, horizon),
        "future_1d_alpha_vs_QQQ": _future_alpha(row, "1D"),
        "future_3d_alpha_vs_QQQ": _future_alpha(row, "3D"),
        "future_5d_alpha_vs_QQQ": _future_alpha(row, "5D"),
        "future_1d_return": _future_return(row, "1D"),
        "future_3d_return": _future_return(row, "3D"),
        "future_5d_return": _future_return(row, "5D"),
        "FIE_final_status": _status(row),
        "detection_state": _shadow_or_status(row),
        "detected": _detected(row),
        "raw_flow_score": _raw_flow_score(row),
        "final_score": _final_score(row),
        "raw_structure_score": _raw_structure_score(row),
        "raw_relative_strength_score": _raw_rs_score(row),
        "raw_sector_score": _raw_sector_score(row),
        "risk_state": row.get("risk_state"),
        "risk_reason": row.get("risk_reasons"),
        "vwap_distance": _safe_float(row.get("vwap_distance") or row.get("distance_from_vwap")),
        "rvol": _safe_float(row.get("rvol")),
        "volume_acceleration": _safe_float(row.get("volume_acceleration_slope_5m")),
        "sector_etf": row.get("sector_etf"),
        **score_thresholds,
    }


def _recall_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    realized = len(events)
    detected = sum(1 for event in events if event["detected"])
    summary = {
        "realized_opportunity_count": realized,
        "detected_count": detected,
        "missed_count": realized - detected,
        "recall_rate": _round(detected / realized) if realized else None,
        "raw_flow_score_gte_60_detected_count": sum(1 for event in events if event["raw_flow_score_gte_60"]),
        "raw_flow_score_gte_70_detected_count": sum(1 for event in events if event["raw_flow_score_gte_70"]),
        "final_score_gte_60_detected_count": sum(1 for event in events if event["final_score_gte_60"]),
        "final_score_gte_70_detected_count": sum(1 for event in events if event["final_score_gte_70"]),
    }
    return summary


def _top_opportunities(events: list[dict[str, Any]], horizon: str, limit: int = 10) -> list[dict[str, Any]]:
    key = f"future_{horizon.lower()}_alpha_vs_QQQ"
    ordered = sorted(
        [event for event in events if event["horizon"] == horizon and event.get(key) is not None],
        key=lambda event: (
            -float(event.get(key) or 0.0),
            str(event.get("ticker") or ""),
            str(event.get("date") or ""),
        ),
    )
    return [
        {
            "date": event["date"],
            "ticker": event["ticker"],
            "alpha_vs_qqq": event[key],
            "return": event.get(f"future_{horizon.lower()}_return"),
            "status": event["FIE_final_status"],
            "detection_state": event["detection_state"],
            "detected": event["detected"],
        }
        for event in ordered[:limit]
    ]


def _unique_tickers(items: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        ticker = str(item.get("ticker") or "")
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        ordered.append(ticker)
    return ordered


def _mrvl_concentration(events: list[dict[str, Any]]) -> dict[str, Any]:
    primary = [event for event in events if event["horizon"] in PRIMARY_HORIZONS]
    by_ticker = Counter(event["ticker"] for event in primary)
    total_primary = sum(by_ticker.values())
    mrvl_share = (by_ticker.get("MRVL", 0) / total_primary) if total_primary else 0.0
    top_1d = _top_opportunities(events, "1D", limit=5)
    top_3d = _top_opportunities(events, "3D", limit=5)
    top_5d = _top_opportunities(events, "5D", limit=5)
    top_detected = sorted({event["ticker"] for event in primary if event["detected"]})
    top_realized_primary = sorted({event["ticker"] for event in top_1d + top_3d})
    is_dominant = mrvl_share >= 0.5 and top_realized_primary == ["MRVL"]
    return {
        "mrvl_primary_realized_count": by_ticker.get("MRVL", 0),
        "mrvl_primary_realized_share": _round(mrvl_share),
        "is_mrvl_dominant": is_dominant,
        "top_realized_tickers_by_1D_alpha": _unique_tickers(top_1d),
        "top_realized_tickers_by_3D_alpha": _unique_tickers(top_3d),
        "top_realized_tickers_by_5D_alpha": _unique_tickers(top_5d),
        "top_detected_tickers": top_detected,
    }


def _decision_rule(
    *,
    primary_events: list[dict[str, Any]],
    mrvl: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    realized = len(primary_events)
    detected = sum(1 for event in primary_events if event["detected"])
    recall = detected / realized if realized else 0.0
    if realized < 5:
        return (
            "FIE_COVERAGE_INSUFFICIENT_SAMPLE",
            {
                "case": "Case Caution: insufficient sample",
                "next_action": "extend replay window to 30-90 trading days before generalizing",
            },
        )
    if mrvl["is_mrvl_dominant"]:
        return (
            "FIE_MRVL_CONCENTRATION_JUSTIFIED",
            {
                "case": "Case C: MRVL was actually dominant",
                "next_action": "extend replay window to 30-90 trading days before generalizing",
            },
        )
    if recall >= 0.7:
        return (
            "FIE_RECALL_PASS_PRECISION_NEEDS_WORK",
            {
                "case": "Case A: high recall, low precision",
                "next_action": "improve entry timing and risk gate",
            },
        )
    return (
        "FIE_RECALL_FAIL_DETECTION_LAYER_BROKEN",
        {
            "case": "Case D: FIE missed actual winners",
            "next_action": "do not tune entry threshold; fix detection layer first",
        },
    )


def build_opportunity_coverage_report(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    normalized_rows = [row for row in rows if str(row.get("ticker") or "").upper() in WATCHLIST]
    events: list[dict[str, Any]] = []
    missed_rows: list[dict[str, Any]] = []
    for row in normalized_rows:
        for horizon in HORIZON_THRESHOLDS:
            if not _is_realized_opportunity(row, horizon):
                continue
            event = _event_row(row, horizon)
            events.append(event)
            if not event["detected"]:
                missed = dict(event)
                missed["miss_reason"] = _classify_miss(row)
                missed_rows.append(missed)

    recall_by_horizon = {
        horizon: _recall_summary([event for event in events if event["horizon"] == horizon])
        for horizon in HORIZON_THRESHOLDS
    }
    primary_events = [event for event in events if event["horizon"] in PRIMARY_HORIZONS]
    primary_recall = _recall_summary(primary_events)

    by_ticker: dict[str, dict[str, Any]] = {}
    for ticker in sorted({event["ticker"] for event in events}):
        ticker_events = [event for event in events if event["ticker"] == ticker]
        primary_ticker = [event for event in ticker_events if event["horizon"] in PRIMARY_HORIZONS]
        by_ticker[ticker] = {
            "realized_opportunity_count": len(ticker_events),
            "detected_count": sum(1 for event in ticker_events if event["detected"]),
            "missed_count": sum(1 for event in ticker_events if not event["detected"]),
            "primary_realized_count": len(primary_ticker),
            "primary_detected_count": sum(1 for event in primary_ticker if event["detected"]),
            "primary_missed_count": sum(1 for event in primary_ticker if not event["detected"]),
        }

    by_date: dict[str, dict[str, Any]] = {}
    for day in sorted({event["date"] for event in events}):
        day_events = [event for event in events if event["date"] == day]
        by_date[day] = _recall_summary(day_events)

    mrvl = _mrvl_concentration(events)
    verdict, decision = _decision_rule(primary_events=primary_events, mrvl=mrvl)
    miss_reason_counts = _top_counts(missed_rows, "miss_reason")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "objective": "Determine whether FIE detected realized short-term opportunities in the replay window.",
        "input_scope": {
            "source_csv": str(DEFAULT_INPUT.name),
            "watchlist": list(WATCHLIST),
            "row_count": len(rows),
            "watchlist_row_count": len(normalized_rows),
        },
        "validation_scope": {
            "objective": "FIE is a 1-3 trading day short-term opportunity radar.",
            "hard_gate_horizons": list(PRIMARY_HORIZONS),
            "diagnostic_horizons": list(DIAGNOSTIC_HORIZONS),
            "not_evaluated_as": [
                "10D hard gate",
                "20D hard gate",
                "long-horizon alpha factor",
                "cross-sectional 20D ranking factor",
            ],
        },
        "realized_opportunity_definition": {
            "1D_alpha_vs_QQQ_gte": HORIZON_THRESHOLDS["1D"],
            "3D_alpha_vs_QQQ_gte": HORIZON_THRESHOLDS["3D"],
            "5D_alpha_vs_QQQ_gte": HORIZON_THRESHOLDS["5D"],
        },
        "detection_rule": {
            "successful_states": sorted(SUCCESS_STATES),
            "failed_states": sorted(FAIL_STATES),
            "raw_score_thresholds": [60, 70],
            "final_score_thresholds": [60, 70],
        },
        "primary_recall": primary_recall,
        "recall_by_horizon": recall_by_horizon,
        "recall_by_ticker": by_ticker,
        "recall_by_date": by_date,
        "missed_opportunity_taxonomy": miss_reason_counts,
        "mrvl_concentration": mrvl,
        "top_realized_opportunities": {
            "1D": _top_opportunities(events, "1D"),
            "3D": _top_opportunities(events, "3D"),
            "5D": _top_opportunities(events, "5D"),
        },
        "decision_rule_assessment": decision,
        "verdict": verdict,
    }
    return report, missed_rows


def build_markdown(report: dict[str, Any]) -> str:
    validation_scope = report.get("validation_scope", {})
    primary = report.get("primary_recall", {})
    recall_by_horizon = report.get("recall_by_horizon", {})
    mrvl = report.get("mrvl_concentration", {})
    decision = report.get("decision_rule_assessment", {})
    lines = [
        "# Flow Opportunity Coverage Audit",
        "",
        f"- Verdict: `{report['verdict']}`",
        f"- Objective: {validation_scope.get('objective')}",
        f"- Hard-gate horizons: `{validation_scope.get('hard_gate_horizons')}`",
        f"- Diagnostic horizons: `{validation_scope.get('diagnostic_horizons')}`",
        f"- Not evaluated as: `{validation_scope.get('not_evaluated_as')}`",
        "",
        "## Primary Recall",
        f"- Realized opportunities: `{primary.get('realized_opportunity_count')}`",
        f"- Detected: `{primary.get('detected_count')}`",
        f"- Missed: `{primary.get('missed_count')}`",
        f"- Recall rate: `{primary.get('recall_rate')}`",
        "",
        "## Recall By Horizon",
    ]
    for horizon in ("1D", "3D", "5D"):
        summary = recall_by_horizon.get(horizon, {})
        lines.append(
            f"- {horizon}: realized `{summary['realized_opportunity_count']}`, detected `{summary['detected_count']}`, "
            f"missed `{summary['missed_count']}`, recall `{summary['recall_rate']}`"
        )
    lines.extend(
        [
            "",
            "## Missed Taxonomy",
            f"- Miss reasons: `{report.get('missed_opportunity_taxonomy', {})}`",
            "",
            "## MRVL Concentration",
            f"- MRVL dominant: `{mrvl.get('is_mrvl_dominant')}`",
            f"- Top realized 1D alpha tickers: `{mrvl.get('top_realized_tickers_by_1D_alpha')}`",
            f"- Top realized 3D alpha tickers: `{mrvl.get('top_realized_tickers_by_3D_alpha')}`",
            f"- Top realized 5D alpha tickers: `{mrvl.get('top_realized_tickers_by_5D_alpha')}`",
            f"- Top detected tickers: `{mrvl.get('top_detected_tickers')}`",
            "",
            "## Decision Rule",
            f"- Case: {decision.get('case')}",
            f"- Next action: {decision.get('next_action')}",
        ]
    )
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
    parser = argparse.ArgumentParser(description="Audit whether FIE detected realized short-term opportunities.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--missed-csv", type=Path, default=DEFAULT_MISSED_CSV)
    args = parser.parse_args()

    report, missed_rows = build_opportunity_coverage_report(_read_csv(args.input))
    args.out_json.write_text(json.dumps(report, indent=2) + "\n")
    args.out_md.write_text(build_markdown(report))
    _write_csv(args.missed_csv, missed_rows)
    print(
        json.dumps(
            {
                "verdict": report["verdict"],
                "primary_recall_rate": report["primary_recall"]["recall_rate"],
                "missed_opportunity_count": len(missed_rows),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
