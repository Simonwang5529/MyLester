#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ORIGINAL_TRADES = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "original_phase12e_recompute_20260501_20260612"
    / "percent_sizing"
    / "phase12e_percent_trade_ledger.csv"
)
DEFAULT_DYNAMIC_TRADES = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "top15_candidate_window_vs_phase12e_percent_sizing"
    / "dynamic_percent_sizing"
    / "phase12e_percent_trade_ledger.csv"
)
DEFAULT_SELECTOR_DIR = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_top15_candidate_window_backfill_20260501_20260612"
    / "daily_selector_artifacts"
)
DEFAULT_OUT_DIR = ROOT / "runtime" / "shadow_live" / "top15_candidate_window_attribution"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Attribute original Phase12E top3_15pct differences through top15+3D candidate supply and execution eligibility."
    )
    parser.add_argument("--original-trades", default=str(DEFAULT_ORIGINAL_TRADES))
    parser.add_argument("--dynamic-trades", default=str(DEFAULT_DYNAMIC_TRADES))
    parser.add_argument("--selector-dir", default=str(DEFAULT_SELECTOR_DIR))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--model", default="top3_15pct")
    args = parser.parse_args()

    report = write_attribution(
        original_trades_path=Path(args.original_trades),
        dynamic_trades_path=Path(args.dynamic_trades),
        selector_dir=Path(args.selector_dir),
        out_dir=Path(args.out_dir),
        model=args.model,
    )
    print(
        json.dumps(
            {
                "out_dir": str(Path(args.out_dir).resolve()),
                "verdict": report["verdict"],
                "summary": report["summary"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def write_attribution(
    *,
    original_trades_path: Path,
    dynamic_trades_path: Path,
    selector_dir: Path,
    out_dir: Path,
    model: str = "top3_15pct",
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    original_trades = [row for row in _read_csv(original_trades_path) if row.get("model") == model]
    dynamic_trades = [row for row in _read_csv(dynamic_trades_path) if row.get("model") == model]
    selector_rows = _load_selector_rows(selector_dir)
    dynamic_by_key = {(row.get("entry_date"), str(row.get("ticker") or "").upper()): row for row in dynamic_trades}
    original_by_key = {(row.get("entry_date"), str(row.get("ticker") or "").upper()) for row in original_trades}

    first_selector_day = min(selector_rows) if selector_rows else ""
    attribution_rows = [
        _attribute_original_trade(
            trade,
            selector_rows=selector_rows,
            dynamic_by_key=dynamic_by_key,
            first_selector_day=first_selector_day,
        )
        for trade in original_trades
    ]
    dynamic_added = [
        _dynamic_added_row(row)
        for row in dynamic_trades
        if (row.get("entry_date"), str(row.get("ticker") or "").upper()) not in original_by_key
    ]

    report = {
        "artifact": "top15_candidate_window_attribution",
        "verdict": _verdict(attribution_rows, dynamic_added),
        "source": {
            "original_trades": str(original_trades_path),
            "dynamic_trades": str(dynamic_trades_path),
            "selector_dir": str(selector_dir),
            "model": model,
        },
        "summary": _summary(attribution_rows, dynamic_added),
        "status_counts": dict(Counter(row["attribution_status"] for row in attribution_rows)),
        "missed_positive_original_trades": [
            row
            for row in sorted(attribution_rows, key=lambda item: _num(item.get("pnl")), reverse=True)
            if _num(row.get("net_return")) > 0 and row["attribution_status"] != "traded_by_dynamic"
        ],
        "dynamic_added_trades": sorted(dynamic_added, key=lambda row: _num(row.get("pnl")), reverse=True),
        "original_trade_attribution": attribution_rows,
    }
    _write_csv(out_dir / "original_trade_attribution.csv", attribution_rows)
    _write_csv(out_dir / "dynamic_added_trades.csv", dynamic_added)
    (out_dir / "top15_candidate_window_attribution.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (out_dir / "top15_candidate_window_attribution.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _attribute_original_trade(
    trade: dict[str, Any],
    *,
    selector_rows: dict[str, dict[str, dict[str, Any]]],
    dynamic_by_key: dict[tuple[Any, str], dict[str, Any]],
    first_selector_day: str,
) -> dict[str, Any]:
    day = str(trade.get("entry_date") or "")
    ticker = str(trade.get("ticker") or "").upper()
    selector_row = selector_rows.get(day, {}).get(ticker)
    dynamic_trade = dynamic_by_key.get((day, ticker))
    if dynamic_trade:
        status = "traded_by_dynamic"
    elif not selector_row:
        status = "outside_selector_window" if first_selector_day and day < first_selector_day else "not_in_selector_pool"
    elif not bool(selector_row.get("daily_selected")):
        status = "not_active_candidate"
    elif not _execution_eligible(selector_row):
        status = "active_but_not_execution_eligible"
    else:
        status = "execution_eligible_not_in_dynamic_trade_basket"
    return {
        "entry_date": day,
        "ticker": ticker,
        "pnl": trade.get("pnl"),
        "net_return": trade.get("net_return"),
        "rank": trade.get("rank"),
        "short_horizon_score": trade.get("short_horizon_score"),
        "attribution_status": status,
        "dynamic_rank": (selector_row or {}).get("rank"),
        "dynamic_daily_selected": (selector_row or {}).get("daily_selected"),
        "dynamic_signal_state": (selector_row or {}).get("signal_state"),
        "dynamic_initial_probe_eligible": (selector_row or {}).get("initial_probe_eligible"),
        "dynamic_block_reason": (selector_row or {}).get("initial_probe_block_reason")
        or (selector_row or {}).get("mapping_block_reason")
        or (selector_row or {}).get("deployment_block_reason"),
        "dynamic_trade_pnl": (dynamic_trade or {}).get("pnl"),
        "dynamic_trade_net_return": (dynamic_trade or {}).get("net_return"),
    }


def _dynamic_added_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "entry_date": row.get("entry_date"),
        "ticker": str(row.get("ticker") or "").upper(),
        "pnl": row.get("pnl"),
        "net_return": row.get("net_return"),
        "rank": row.get("rank"),
        "short_horizon_score": row.get("short_horizon_score"),
    }


def _summary(attribution_rows: list[dict[str, Any]], dynamic_added: list[dict[str, Any]]) -> dict[str, Any]:
    post_window = [row for row in attribution_rows if row["attribution_status"] != "outside_selector_window"]
    positive = [row for row in post_window if _num(row.get("net_return")) > 0]
    missed_positive = [row for row in positive if row["attribution_status"] != "traded_by_dynamic"]
    return {
        "original_trade_count": len(attribution_rows),
        "original_post_selector_window_count": len(post_window),
        "original_positive_count": len(positive),
        "original_positive_traded_by_dynamic_count": sum(1 for row in positive if row["attribution_status"] == "traded_by_dynamic"),
        "original_positive_traded_by_dynamic_rate": _ratio(
            sum(1 for row in positive if row["attribution_status"] == "traded_by_dynamic"),
            len(positive),
        ),
        "missed_positive_original_pnl": _round(sum(_num(row.get("pnl")) for row in missed_positive)),
        "dynamic_added_count": len(dynamic_added),
        "dynamic_added_pnl": _round(sum(_num(row.get("pnl")) for row in dynamic_added)),
        "matched_original_pnl": _round(sum(_num(row.get("dynamic_trade_pnl")) for row in attribution_rows if row["attribution_status"] == "traded_by_dynamic")),
    }


def _verdict(attribution_rows: list[dict[str, Any]], dynamic_added: list[dict[str, Any]]) -> str:
    summary = _summary(attribution_rows, dynamic_added)
    rate = summary["original_positive_traded_by_dynamic_rate"] or 0.0
    if rate >= 0.5 and _num(summary["dynamic_added_pnl"]) > _num(summary["missed_positive_original_pnl"]):
        return "PASS_WITH_COVERAGE_WARNING"
    if rate >= 0.5:
        return "PARTIAL_PASS_COVERAGE_GAP"
    return "WARNING_RECALL_STILL_LOW"


def _load_selector_rows(selector_dir: Path) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for path in sorted(selector_dir.glob("daily_selector_*.json")):
        if path.name == "daily_selector_latest.json":
            continue
        payload = _read_json(path)
        day = str(payload.get("as_of") or _day_from_name(path.name))
        if not day:
            continue
        out[day] = {str(row.get("ticker") or "").upper(): row for row in payload.get("rows") or [] if row.get("ticker")}
    return out


def _execution_eligible(row: dict[str, Any]) -> bool:
    if bool(row.get("initial_probe_eligible")):
        return True
    if str(row.get("execution_tier") or "").lower() == "initial_probe":
        return True
    return str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Top15 Candidate Window Attribution",
        "",
        f"Verdict: `{report['verdict']}`",
        "",
        "## Summary",
        "",
        f"- Original trades: `{summary['original_trade_count']}`",
        f"- Original post-selector-window trades: `{summary['original_post_selector_window_count']}`",
        f"- Original positive traded by dynamic: `{summary['original_positive_traded_by_dynamic_count']}` / `{summary['original_positive_count']}`",
        f"- Missed positive original PnL: `{summary['missed_positive_original_pnl']}`",
        f"- Dynamic added trades: `{summary['dynamic_added_count']}`",
        f"- Dynamic added PnL: `{summary['dynamic_added_pnl']}`",
        f"- Matched original PnL: `{summary['matched_original_pnl']}`",
        "",
        "## Status Counts",
        "",
    ]
    for status, count in sorted(report["status_counts"].items()):
        lines.append(f"- `{status}`: `{count}`")
    lines.extend(["", "## Top Missed Positive Original Trades", "", "| date | ticker | pnl | return | status | dynamic rank | reason |", "|---|---|---:|---:|---|---:|---|"])
    for row in report["missed_positive_original_trades"][:12]:
        lines.append(
            f"| {row.get('entry_date')} | {row.get('ticker')} | {row.get('pnl')} | {row.get('net_return')} | "
            f"{row.get('attribution_status')} | {row.get('dynamic_rank')} | {row.get('dynamic_block_reason')} |"
        )
    lines.extend(["", "## Top Dynamic Added Trades", "", "| date | ticker | pnl | return | rank |", "|---|---|---:|---:|---:|"])
    for row in report["dynamic_added_trades"][:12]:
        lines.append(f"| {row.get('entry_date')} | {row.get('ticker')} | {row.get('pnl')} | {row.get('net_return')} | {row.get('rank')} |")
    return "\n".join(lines) + "\n"


def _read_csv(path: Path) -> list[dict[str, Any]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _day_from_name(name: str) -> str:
    return name.removeprefix("daily_selector_").removesuffix(".json")


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _round(value: float) -> float:
    return round(value, 6)


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


if __name__ == "__main__":
    raise SystemExit(main())
