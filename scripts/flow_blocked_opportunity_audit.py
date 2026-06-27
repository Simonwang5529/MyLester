#!/usr/bin/env python3
"""
Flow blocked-opportunity audit.

This pauses ENTRY_ALLOWED validation and asks whether SETUP and shadow
MOMENTUM_WATCH events were already profitable if entered immediately.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import flow_state_funnel_audit as funnel


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_INPUT = REPO_ROOT / "flow_intelligence_historical_replay_signals.csv"
DEFAULT_JSON = REPO_ROOT / "flow_blocked_opportunity_audit_report.json"
DEFAULT_MD = REPO_ROOT / "flow_blocked_opportunity_audit_summary.md"
DEFAULT_EVENTS_CSV = REPO_ROOT / "flow_blocked_opportunity_events.csv"
HORIZONS = (1, 3, 5)
EVENTS = ("SETUP", "MOMENTUM_WATCH")


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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
    return round(statistics.mean(values) / (stdev / (len(values) ** 0.5)), 6)


def _metric(values: list[float]) -> dict[str, Any]:
    return {
        "sample_size": len(values),
        "mean": _mean(values),
        "median": _median(values),
        "hit_rate": _hit_rate(values),
        "profitable_if_entered_rate": _hit_rate(values),
        "t_stat": _t_stat(values),
    }


def _event_name(row: dict[str, Any]) -> str | None:
    if str(row.get("status") or "").upper() == "SETUP":
        return "SETUP"
    shadow = funnel.shadow_state(row)
    if shadow == "MOMENTUM_WATCH":
        return "MOMENTUM_WATCH"
    return None


def _summarize_event(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"event_count": len(rows)}
    for horizon in HORIZONS:
        for field in ("return", "alpha_vs_spy", "alpha_vs_qqq"):
            key = f"future_{horizon}d_{field}"
            values = [_safe_float(row.get(key)) for row in rows]
            clean = [float(value) for value in values if value is not None]
            out[key] = _metric(clean)
    out["risk_reason_counts"] = _counts(row.get("risk_reasons") for row in rows)
    out["status_counts"] = _counts(row.get("status") for row in rows)
    return out


def _counts(values: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        text = str(value or "unknown")
        for part in text.split("|"):
            if part:
                counts[part] = counts.get(part, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def build_blocked_opportunity_report(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    grouped = {event: [] for event in EVENTS}
    event_rows: list[dict[str, Any]] = []
    for row in rows:
        event = _event_name(row)
        if event is None:
            continue
        enriched = dict(row)
        enriched["event"] = event
        enriched["shadow_state"] = funnel.shadow_state(row)
        grouped[event].append(enriched)
        event_rows.append(enriched)

    event_report = {event: _summarize_event(grouped[event]) for event in EVENTS}
    setup_1d = event_report["SETUP"]["future_1d_alpha_vs_qqq"]
    mw_1d = event_report["MOMENTUM_WATCH"]["future_1d_alpha_vs_qqq"]
    setup_3d = event_report["SETUP"]["future_3d_alpha_vs_qqq"]
    mw_3d = event_report["MOMENTUM_WATCH"]["future_3d_alpha_vs_qqq"]
    has_positive_pre_gate = any(
        (metric.get("mean") or 0.0) > 0.0 and (metric.get("profitable_if_entered_rate") or 0.0) >= 0.5
        for metric in (setup_1d, setup_3d, mw_1d, mw_3d)
    )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "objective": "Determine whether Flow detects opportunities before Risk Gate blocks them.",
        "entry_allowed_required": False,
        "events": event_report,
        "answer": {
            "flow_detects_pre_gate_opportunities": bool(has_positive_pre_gate),
            "basis": "positive mean alpha and >=50% profitable-if-entered rate in SETUP or MOMENTUM_WATCH 1D/3D windows",
        },
    }
    return report, event_rows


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
    lines = [
        "# Flow Blocked Opportunity Audit",
        "",
        f"- Objective: {report['objective']}",
        f"- Entry allowed required: `{report['entry_allowed_required']}`",
        f"- Flow detects pre-gate opportunities: `{report['answer']['flow_detects_pre_gate_opportunities']}`",
        "",
        "## Events",
    ]
    for event in EVENTS:
        item = report["events"][event]
        lines.append(f"- {event}: count `{item['event_count']}`")
        for horizon in HORIZONS:
            ret = item[f"future_{horizon}d_return"]
            spy = item[f"future_{horizon}d_alpha_vs_spy"]
            qqq = item[f"future_{horizon}d_alpha_vs_qqq"]
            lines.append(
                f"  - T+{horizon}: return mean `{ret['mean']}`, profitable `{ret['profitable_if_entered_rate']}`; "
                f"SPY alpha mean `{spy['mean']}`, hit `{spy['hit_rate']}`; "
                f"QQQ alpha mean `{qqq['mean']}`, hit `{qqq['hit_rate']}`"
            )
        lines.append(f"  - Risk reasons: `{item['risk_reason_counts']}`")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit SETUP and MOMENTUM_WATCH blocked opportunities.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--events-csv", type=Path, default=DEFAULT_EVENTS_CSV)
    args = parser.parse_args()
    report, event_rows = build_blocked_opportunity_report(_read_csv(args.input))
    args.out_json.write_text(json.dumps(report, indent=2) + "\n")
    args.out_md.write_text(build_markdown(report))
    _write_csv(args.events_csv, event_rows)
    print(json.dumps({
        "flow_detects_pre_gate_opportunities": report["answer"]["flow_detects_pre_gate_opportunities"],
        "setup_count": report["events"]["SETUP"]["event_count"],
        "momentum_watch_count": report["events"]["MOMENTUM_WATCH"]["event_count"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
