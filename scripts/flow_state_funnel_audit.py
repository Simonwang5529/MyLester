#!/usr/bin/env python3
"""
Flow State Funnel Audit.

Diagnostic-only audit for state-generation failure. It does not run alpha
validation and does not modify Flow Intelligence Engine production logic.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = REPO_ROOT / "flow_intelligence_historical_replay_signals.csv"
DEFAULT_JSON = REPO_ROOT / "flow_state_funnel_audit_report.json"
DEFAULT_MD = REPO_ROOT / "flow_state_funnel_audit_summary.md"
DEFAULT_REJECTIONS_CSV = REPO_ROOT / "flow_state_funnel_high_flow_rejections.csv"

STATUSES = ("WATCH", "SETUP", "ENTRY_ALLOWED", "EXTENDED_RISK", "NO_TRADE")


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_float(row: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = _safe_float(row.get(key))
        if value is not None:
            return value
    return None


def _norm_status(value: Any) -> str:
    status = str(value or "NO_TRADE").upper()
    return status if status in STATUSES else "NO_TRADE"


def _raw_scores(row: dict[str, Any]) -> dict[str, float | None]:
    return {
        "raw_flow_score": _first_float(row, ("raw_flow_score", "flow_component_score", "flow_score")),
        "raw_structure_score": _first_float(row, ("raw_structure_score", "structure_score")),
        "raw_relative_strength_score": _first_float(row, ("raw_relative_strength_score", "rs_score")),
        "raw_sector_score": _first_float(row, ("raw_sector_score", "sector_strength")),
        "raw_catalyst_score": _first_float(row, ("raw_catalyst_score", "catalyst_score")),
        "final_flow_score": _first_float(row, ("flow_score", "final_flow_score")),
    }


def rejection_category(row: dict[str, Any]) -> str:
    scores = _raw_scores(row)
    status = _norm_status(row.get("status"))
    risk_state = str(row.get("risk_state") or "").upper()
    risk_gate = str(row.get("risk_gate_decision") or "").upper()
    risk_reasons = str(row.get("risk_reasons") or "")
    final_score = scores["final_flow_score"] or 0.0
    structure = scores["raw_structure_score"]
    rs = scores["raw_relative_strength_score"]
    sector = scores["raw_sector_score"]
    catalyst = scores["raw_catalyst_score"]

    if status == "EXTENDED_RISK" or risk_state == "HIGH" or risk_gate in {"WAIT", "REDUCE"}:
        return "risk_gate_blocked"
    if "extended_vs_vwap" in risk_reasons:
        return "risk_gate_blocked"
    if final_score < 55:
        return "weighted_score_below_watch_threshold"
    if final_score < 68:
        return "weighted_score_below_setup_threshold"
    if final_score < 78:
        if structure is not None and structure < 55:
            return "structure_score_below_entry_threshold"
        if rs is not None and rs < 55:
            return "relative_strength_below_entry_threshold"
        if sector is not None and sector < 45:
            return "sector_score_below_entry_threshold"
        if catalyst is not None and catalyst < 50:
            return "catalyst_score_below_neutral"
        return "weighted_score_below_entry_threshold"
    if risk_gate and risk_gate != "ENTER":
        return "risk_gate_not_enter"
    return "status_mapping_not_entry_allowed"


def rejection_reason(row: dict[str, Any]) -> str:
    category = rejection_category(row)
    risk_reasons = str(row.get("risk_reasons") or "")
    if category == "risk_gate_blocked" and risk_reasons:
        return risk_reasons
    return category


def shadow_state(row: dict[str, Any]) -> str:
    scores = _raw_scores(row)
    status = _norm_status(row.get("status"))
    raw_flow = scores["raw_flow_score"] or 0.0
    final_score = scores["final_flow_score"] or 0.0
    if status == "ENTRY_ALLOWED":
        return "ENTRY_ALLOWED"
    if raw_flow > 70.0 and final_score >= 68.0:
        return "MOMENTUM_WATCH"
    return status


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def _score_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    keys = (
        "raw_flow_score",
        "raw_structure_score",
        "raw_relative_strength_score",
        "raw_sector_score",
        "raw_catalyst_score",
        "final_flow_score",
    )
    out: dict[str, Any] = {}
    for key in keys:
        values = [_raw_scores(row).get(key) for row in rows]
        clean = [float(value) for value in values if value is not None]
        out[f"{key}_mean"] = _mean(clean)
        out[f"{key}_min"] = round(min(clean), 6) if clean else None
        out[f"{key}_max"] = round(max(clean), 6) if clean else None
    return out


def build_flow_state_funnel_report(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    counts = {"UNIVERSE": len(rows), **{status: 0 for status in STATUSES}}
    by_status: dict[str, list[dict[str, Any]]] = {status: [] for status in STATUSES}
    for row in rows:
        status = _norm_status(row.get("status"))
        counts[status] += 1
        by_status[status].append(row)

    high_flow_rows = [
        row for row in rows
        if (_raw_scores(row).get("raw_flow_score") or 0.0) > 70.0
        and _norm_status(row.get("status")) != "ENTRY_ALLOWED"
    ]
    rejection_rows: list[dict[str, Any]] = []
    categories: Counter[str] = Counter()
    risk_reason_counts: Counter[str] = Counter()
    shadow_counts: Counter[str] = Counter(shadow_state(row) for row in rows)
    calibration = _calibration_audit(rows)
    for row in high_flow_rows:
        scores = _raw_scores(row)
        category = rejection_category(row)
        reason = rejection_reason(row)
        categories[category] += 1
        for part in str(row.get("risk_reasons") or "").split("|"):
            if part:
                risk_reason_counts[part] += 1
        rejection_rows.append(
            {
                "timestamp": row.get("timestamp"),
                "ticker": row.get("ticker"),
                "status": _norm_status(row.get("status")),
                "rejection_category": category,
                "shadow_state": shadow_state(row),
                "rejection_reason": reason,
                "risk_reason": row.get("risk_reasons"),
                "risk_gate_decision": row.get("risk_gate_decision"),
                "risk_state": row.get("risk_state"),
                "raw_flow_score": scores["raw_flow_score"],
                "final_flow_score": scores["final_flow_score"],
                "raw_structure_score": scores["raw_structure_score"],
                "raw_relative_strength_score": scores["raw_relative_strength_score"],
                "raw_sector_score": scores["raw_sector_score"],
                "raw_catalyst_score": scores["raw_catalyst_score"],
                "vwap_distance": _first_float(row, ("vwap_distance", "distance_from_vwap")),
                "rs_score": scores["raw_relative_strength_score"],
                "rvol": _first_float(row, ("rvol", "relative_volume")),
                "sector_strength": scores["raw_sector_score"],
            }
        )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "objective": "Identify where FIE V1 signals are removed before ENTRY_ALLOWED.",
        "alpha_validation_paused": True,
        "counts": counts,
        "status_score_summary": {
            status: {"count": len(status_rows), **_score_summary(status_rows)}
            for status, status_rows in by_status.items()
        },
        "high_flow_rejections": {
            "definition": "raw Flow Score > 70 and Final Status != ENTRY_ALLOWED",
            "count": len(high_flow_rows),
        },
        "top_rejection_categories": dict(categories.most_common()),
        "top_risk_reasons": dict(risk_reason_counts.most_common()),
        "shadow_state_counts": dict(shadow_counts.most_common()),
        "calibration_audit": calibration,
    }
    return report, rejection_rows


def _calibration_audit(rows: list[dict[str, Any]]) -> dict[str, Any]:
    near_entry = []
    risk_blocked_high_score = []
    high_flow_risk_enter = []
    for row in rows:
        scores = _raw_scores(row)
        raw_flow = scores["raw_flow_score"] or 0.0
        final_score = scores["final_flow_score"] or 0.0
        status = _norm_status(row.get("status"))
        risk_gate = str(row.get("risk_gate_decision") or "").upper()
        risk_state = str(row.get("risk_state") or "").upper()
        risk_reasons = str(row.get("risk_reasons") or "")
        if status == "SETUP" and raw_flow > 70.0 and 73.0 <= final_score < 78.0 and risk_gate in {"", "ENTER"}:
            near_entry.append(row)
        if raw_flow > 70.0 and final_score >= 78.0 and (risk_gate in {"WAIT", "REDUCE"} or risk_state == "HIGH" or "extended_vs_vwap" in risk_reasons):
            risk_blocked_high_score.append(row)
        if raw_flow > 70.0 and risk_gate in {"", "ENTER"}:
            high_flow_risk_enter.append(row)
    return {
        "near_entry_setup_count": len(near_entry),
        "risk_blocked_high_score_count": len(risk_blocked_high_score),
        "high_flow_risk_enter_count": len(high_flow_risk_enter),
        "near_entry_final_score_mean": _mean([_raw_scores(row)["final_flow_score"] for row in near_entry if _raw_scores(row)["final_flow_score"] is not None]),
        "risk_blocked_vwap_distance_mean": _mean([
            _first_float(row, ("vwap_distance", "distance_from_vwap"))
            for row in risk_blocked_high_score
            if _first_float(row, ("vwap_distance", "distance_from_vwap")) is not None
        ]),
    }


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


def build_markdown(report: dict[str, Any]) -> str:
    counts = report["counts"]
    lines = [
        "# Flow State Funnel Audit",
        "",
        "- Alpha validation is paused until ENTRY_ALLOWED population is non-zero and state funnel is understood.",
        "",
        "## Funnel Counts",
        f"- Universe: `{counts.get('UNIVERSE')}`",
        f"- WATCH: `{counts.get('WATCH')}`",
        f"- SETUP: `{counts.get('SETUP')}`",
        f"- ENTRY_ALLOWED: `{counts.get('ENTRY_ALLOWED')}`",
        f"- EXTENDED_RISK: `{counts.get('EXTENDED_RISK')}`",
        f"- NO_TRADE: `{counts.get('NO_TRADE')}`",
        "",
        "## High Flow Rejections",
        f"- Definition: `{report['high_flow_rejections']['definition']}`",
        f"- Count: `{report['high_flow_rejections']['count']}`",
        f"- Top rejection categories: `{report['top_rejection_categories']}`",
        f"- Top risk reasons: `{report['top_risk_reasons']}`",
        "",
        "## Status Score Summary",
    ]
    for status, summary in report["status_score_summary"].items():
        lines.append(
            f"- {status}: count `{summary['count']}`, raw_flow_mean `{summary.get('raw_flow_score_mean')}`, "
            f"structure_mean `{summary.get('raw_structure_score_mean')}`, rs_mean `{summary.get('raw_relative_strength_score_mean')}`, "
            f"sector_mean `{summary.get('raw_sector_score_mean')}`, catalyst_mean `{summary.get('raw_catalyst_score_mean')}`, "
            f"final_score_mean `{summary.get('final_flow_score_mean')}`"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Flow State Funnel Audit.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--rejections-csv", type=Path, default=DEFAULT_REJECTIONS_CSV)
    args = parser.parse_args()
    rows = _read_csv(args.input)
    report, rejection_rows = build_flow_state_funnel_report(rows)
    args.out_json.write_text(json.dumps(report, indent=2) + "\n")
    args.out_md.write_text(build_markdown(report))
    _write_csv(args.rejections_csv, rejection_rows)
    print(json.dumps({
        "universe": report["counts"]["UNIVERSE"],
        "entry_allowed": report["counts"]["ENTRY_ALLOWED"],
        "high_flow_rejections": report["high_flow_rejections"]["count"],
        "top_rejection_categories": report["top_rejection_categories"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
