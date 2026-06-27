#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ORIGINAL_TRADES = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "original_phase12e_recompute_anchor_20260414_20260612"
    / "percent_sizing"
    / "phase12e_percent_trade_ledger.csv"
)
DEFAULT_DYNAMIC_SELECTOR_DIR = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_current_cluster_backfill_20260501_20260612"
    / "daily_selector_artifacts"
)
DEFAULT_DYNAMIC_REPORT = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "dynamic_vs_phase12e_percent_sizing"
    / "dynamic_vs_phase12e_percent_sizing_report.json"
)
DEFAULT_DYNAMIC_TRADES = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "dynamic_vs_phase12e_percent_sizing"
    / "dynamic_percent_sizing"
    / "phase12e_percent_trade_ledger.csv"
)
DEFAULT_OUT_DIR = ROOT / "runtime" / "shadow_live" / "dynamic_selector_coverage_audit"


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit dynamic selector coverage versus original Phase12E top3_15pct winners.")
    parser.add_argument("--original-trades", default=str(DEFAULT_ORIGINAL_TRADES))
    parser.add_argument("--dynamic-selector-dir", default=str(DEFAULT_DYNAMIC_SELECTOR_DIR))
    parser.add_argument("--dynamic-report", default=str(DEFAULT_DYNAMIC_REPORT))
    parser.add_argument("--dynamic-trades", default=str(DEFAULT_DYNAMIC_TRADES))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--model", default="top3_15pct")
    args = parser.parse_args()

    report = write_audit(
        original_trades_path=Path(args.original_trades),
        dynamic_selector_dir=Path(args.dynamic_selector_dir),
        dynamic_report_path=Path(args.dynamic_report),
        dynamic_trades_path=Path(args.dynamic_trades),
        out_dir=Path(args.out_dir),
        model=args.model,
    )
    print(json.dumps({"out_dir": str(Path(args.out_dir).resolve()), "verdict": report["verdict"]}, indent=2, sort_keys=True))
    return 0


def write_audit(
    *,
    original_trades_path: Path,
    dynamic_selector_dir: Path,
    dynamic_report_path: Path,
    dynamic_trades_path: Path,
    out_dir: Path,
    model: str,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    original_trades = [row for row in _read_csv(original_trades_path) if row.get("model") == model]
    dynamic_trades = [row for row in _read_csv(dynamic_trades_path) if row.get("model") == model]
    dynamic_payloads = _load_dynamic_payloads(dynamic_selector_dir)
    dynamic_report = _read_json(dynamic_report_path)

    original_rows = _original_trade_coverage_rows(original_trades, dynamic_payloads)
    dynamic_funnel_rows = _dynamic_funnel_rows(dynamic_payloads, dynamic_report, dynamic_trades)
    missed_winners = [
        row
        for row in original_rows
        if _float(row.get("net_return")) > 0 and row.get("dynamic_status") != "dynamic_selected"
    ]
    selected_losers = [
        row
        for row in original_rows
        if _float(row.get("net_return")) <= 0 and row.get("dynamic_status") == "dynamic_selected"
    ]
    report = {
        "artifact": "dynamic_selector_coverage_audit",
        "verdict": _verdict(original_rows, dynamic_report, dynamic_trades),
        "source": {
            "original_trades": str(original_trades_path),
            "dynamic_selector_dir": str(dynamic_selector_dir),
            "dynamic_report": str(dynamic_report_path),
            "dynamic_trades": str(dynamic_trades_path),
            "model": model,
        },
        "summary": _summary(original_rows, dynamic_report, dynamic_trades, dynamic_funnel_rows),
        "original_coverage_status_counts": dict(Counter(row["dynamic_status"] for row in original_rows)),
        "original_coverage_post_dynamic_start_counts": dict(
            Counter(row["dynamic_status"] for row in original_rows if row["dynamic_status"] != "outside_dynamic_artifact_window")
        ),
        "missed_positive_original_trades_top10": sorted(missed_winners, key=lambda row: _float(row.get("pnl")), reverse=True)[:10],
        "dynamic_selected_original_losers": selected_losers,
    }
    _write_csv(out_dir / "original_top3_15pct_dynamic_coverage.csv", original_rows)
    _write_csv(out_dir / "dynamic_selector_funnel_by_day.csv", dynamic_funnel_rows)
    (out_dir / "dynamic_selector_coverage_audit.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (out_dir / "dynamic_selector_coverage_audit.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _original_trade_coverage_rows(
    original_trades: list[dict[str, Any]], dynamic_payloads: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    first_dynamic_day = min(dynamic_payloads) if dynamic_payloads else ""
    output: list[dict[str, Any]] = []
    for trade in original_trades:
        day = str(trade.get("entry_date") or "")
        ticker = str(trade.get("ticker") or "").upper()
        payload = dynamic_payloads.get(day)
        dynamic_row = None
        if payload:
            dynamic_row = next((row for row in payload.get("rows") or [] if str(row.get("ticker") or "").upper() == ticker), None)
        if not payload:
            status = "outside_dynamic_artifact_window" if first_dynamic_day and day < first_dynamic_day else "no_dynamic_artifact_for_day"
        elif dynamic_row is None:
            status = "not_in_dynamic_pool"
        elif dynamic_row.get("daily_selected"):
            status = "dynamic_selected"
        else:
            status = "dynamic_seen_not_selected"
        output.append(
            {
                "entry_date": day,
                "ticker": ticker,
                "rank": trade.get("rank"),
                "pnl": trade.get("pnl"),
                "net_return": trade.get("net_return"),
                "forward_3d": trade.get("forward_3d"),
                "mae": trade.get("mae"),
                "mfe": trade.get("mfe"),
                "short_horizon_score": trade.get("short_horizon_score"),
                "risk_bucket": trade.get("risk_bucket"),
                "dynamic_status": status,
                "dynamic_rank": (dynamic_row or {}).get("rank"),
                "dynamic_score": (dynamic_row or {}).get("short_horizon_score"),
                "dynamic_daily_selected": (dynamic_row or {}).get("daily_selected"),
                "dynamic_signal_state": (dynamic_row or {}).get("signal_state"),
                "dynamic_mapping_rule": (dynamic_row or {}).get("mapping_rule"),
                "dynamic_block_reason": (dynamic_row or {}).get("initial_probe_block_reason")
                or (dynamic_row or {}).get("deployment_block_reason")
                or (dynamic_row or {}).get("mapping_block_reason"),
                "dynamic_liquidity_score": (dynamic_row or {}).get("liquidity_score"),
                "dynamic_universe_tier": (dynamic_row or {}).get("universe_tier"),
            }
        )
    return output


def _dynamic_funnel_rows(
    dynamic_payloads: dict[str, dict[str, Any]],
    dynamic_report: dict[str, Any],
    dynamic_trades: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    mapping = dynamic_report.get("dynamic_mapping") or {}
    selected_by_day = mapping.get("selected_by_day") or {}
    used_by_day = mapping.get("used_by_day") or {}
    trade_counts: Counter[str] = Counter(str(row.get("entry_date") or "") for row in dynamic_trades)
    rows: list[dict[str, Any]] = []
    for day, payload in sorted(dynamic_payloads.items()):
        candidates = payload.get("rows") or []
        selected = [row for row in candidates if row.get("daily_selected")]
        rows.append(
            {
                "date": day,
                "candidate_rows": len(candidates),
                "selected_rows": selected_by_day.get(day, len(selected)),
                "mapped_forward_label_rows": used_by_day.get(day, 0),
                "sizing_trade_rows": trade_counts.get(day, 0),
                "selected_tickers": ",".join(str(row.get("ticker") or "").upper() for row in selected),
                "mapped_missing_count": max(0, int(selected_by_day.get(day, len(selected))) - int(used_by_day.get(day, 0))),
            }
        )
    return rows


def _summary(
    original_rows: list[dict[str, Any]],
    dynamic_report: dict[str, Any],
    dynamic_trades: list[dict[str, Any]],
    dynamic_funnel_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    mapping = dynamic_report.get("dynamic_mapping") or {}
    post_start = [row for row in original_rows if row["dynamic_status"] != "outside_dynamic_artifact_window"]
    positive = [row for row in post_start if _float(row.get("net_return")) > 0]
    positive_selected = [row for row in positive if row["dynamic_status"] == "dynamic_selected"]
    return {
        "original_trade_count": len(original_rows),
        "original_post_dynamic_start_trade_count": len(post_start),
        "original_positive_post_dynamic_start_count": len(positive),
        "original_positive_selected_by_dynamic_count": len(positive_selected),
        "original_positive_selected_by_dynamic_rate": round(len(positive_selected) / len(positive), 6) if positive else None,
        "dynamic_selected_rows": mapping.get("selected_rows"),
        "dynamic_mapped_forward_label_rows": mapping.get("mapped_rows_with_forward_labels"),
        "dynamic_missing_forward_label_rows": mapping.get("missing_forward_label_rows"),
        "dynamic_sizing_trade_count": len(dynamic_trades),
        "dynamic_days": len(dynamic_funnel_rows),
        "dynamic_days_with_sizing_trades": sum(1 for row in dynamic_funnel_rows if int(row.get("sizing_trade_rows") or 0) > 0),
    }


def _verdict(
    original_rows: list[dict[str, Any]],
    dynamic_report: dict[str, Any],
    dynamic_trades: list[dict[str, Any]],
) -> str:
    mapping = dynamic_report.get("dynamic_mapping") or {}
    selected = int(mapping.get("selected_rows") or 0)
    mapped = int(mapping.get("mapped_rows_with_forward_labels") or 0)
    if selected and mapped / selected < 0.5:
        return "FAIL_COVERAGE_MAPPING_BOTTLENECK"
    if len(dynamic_trades) < 0.5 * len([row for row in original_rows if row["dynamic_status"] != "outside_dynamic_artifact_window"]):
        return "FAIL_UNDER_DEPLOYMENT"
    return "PASS_OR_PARTIAL"


def _load_dynamic_payloads(selector_dir: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(selector_dir.glob("daily_selector_*.json")):
        if path.name == "daily_selector_latest.json":
            continue
        payload = _read_json(path)
        day = str(payload.get("as_of") or _day_from_name(path.name))
        if day:
            out[day] = payload
    return out


def _read_csv(path: Path) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _day_from_name(name: str) -> str:
    for part in name.replace(".json", "").split("_"):
        if len(part) == 10 and part[4] == "-" and part[7] == "-":
            return part
    return ""


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    counts = report["original_coverage_status_counts"]
    post_counts = report["original_coverage_post_dynamic_start_counts"]
    return "\n".join(
        [
            "# Dynamic Selector Coverage Audit",
            "",
            f"Verdict: `{report['verdict']}`",
            "",
            "## Funnel",
            "",
            f"- Original top3_15pct trades: `{summary['original_trade_count']}`",
            f"- Original trades after dynamic starts: `{summary['original_post_dynamic_start_trade_count']}`",
            f"- Dynamic selected rows: `{summary['dynamic_selected_rows']}`",
            f"- Dynamic mapped forward-label rows: `{summary['dynamic_mapped_forward_label_rows']}`",
            f"- Dynamic 15pct sizing trades: `{summary['dynamic_sizing_trade_count']}`",
            f"- Dynamic days with sizing trades: `{summary['dynamic_days_with_sizing_trades']}` / `{summary['dynamic_days']}`",
            "",
            "## Original Coverage",
            "",
            f"- All original statuses: `{counts}`",
            f"- Post dynamic-start statuses: `{post_counts}`",
            f"- Positive original trades selected by dynamic: `{summary['original_positive_selected_by_dynamic_count']}` / `{summary['original_positive_post_dynamic_start_count']}`",
            "",
            "## Top Missed Positive Original Trades",
            "",
            "| date | ticker | pnl | return | dynamic_status | dynamic_rank | dynamic_score | reason |",
            "|---|---|---:|---:|---|---:|---:|---|",
            *[
                "| {entry_date} | {ticker} | {pnl} | {net_return} | {dynamic_status} | {dynamic_rank} | {dynamic_score} | {dynamic_block_reason} |".format(
                    **{key: row.get(key, "") for key in row}
                )
                for row in report["missed_positive_original_trades_top10"]
            ],
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
