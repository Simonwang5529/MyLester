#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Phase13 artifact replay entry-level attribution.")
    parser.add_argument("--base", required=True, help="Base phase13_artifact_shadow_replay_report.json")
    parser.add_argument("--base-label", default="base")
    parser.add_argument("--compare", action="append", default=[], help="label=path to comparison report. Repeatable.")
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    comparisons = [_parse_label_path(item) for item in args.compare]
    report = build_attribution_report(
        base_label=args.base_label,
        base_path=Path(args.base),
        comparisons=comparisons,
    )
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "phase13_entry_attribution.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output_dir / "phase13_entry_attribution.md").write_text(render_markdown(report), encoding="utf-8")
    print(json.dumps(_compact(report), indent=2, sort_keys=True))


def build_attribution_report(
    *,
    base_label: str,
    base_path: Path,
    comparisons: list[tuple[str, Path]],
) -> dict[str, Any]:
    reports = {base_label: _load_report(base_path)}
    for label, path in comparisons:
        reports[label] = _load_report(path)

    variants = {
        label: _variant_summary(label, report)
        for label, report in reports.items()
    }
    base_entries = variants[base_label]["entries"]
    base_by_key = {_entry_key(row): row for row in base_entries}

    comparison_rows = []
    for label, variant in variants.items():
        if label == base_label:
            continue
        entries = variant["entries"]
        by_key = {_entry_key(row): row for row in entries}
        removed = [base_by_key[key] for key in sorted(set(base_by_key) - set(by_key))]
        added = [by_key[key] for key in sorted(set(by_key) - set(base_by_key))]
        common = [by_key[key] for key in sorted(set(by_key) & set(base_by_key))]
        comparison_rows.append(
            {
                "label": label,
                "base_label": base_label,
                "same_entry_count": len(common),
                "removed_entry_count": len(removed),
                "added_entry_count": len(added),
                "removed_realized_pnl": _sum_realized(removed),
                "added_realized_pnl": _sum_realized(added),
                "net_realized_delta_from_entry_diff": round(_sum_realized(added) - _sum_realized(removed), 6),
                "removed_entries": removed,
                "added_entries": added,
                "ticker_count_delta": _ticker_count_delta(base_entries, entries),
                "trace_top3_change": _trace_top3_change(reports[base_label], reports[label]),
                "metric_delta": _metric_delta(reports[base_label], reports[label]),
            }
        )

    return {
        "source_contract": "phase13_entry_attribution_v1",
        "base_label": base_label,
        "variants": variants,
        "comparisons": comparison_rows,
    }


def _parse_label_path(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise ValueError("--compare must be label=path")
    label, path = value.split("=", 1)
    label = label.strip()
    if not label:
        raise ValueError("--compare label cannot be empty")
    return label, Path(path)


def _load_report(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _variant_summary(label: str, report: dict[str, Any]) -> dict[str, Any]:
    entries = _entry_attribution_rows(report)
    metrics = report.get("metrics") or {}
    return {
        "label": label,
        "source_contract": report.get("source_contract"),
        "entry_priority_mode": report.get("entry_priority_mode"),
        "momentum_52w_execution_mode": (report.get("momentum_52w_challenger") or {}).get("execution_mode"),
        "entry_count": len(entries),
        "closed_entry_count": sum(1 for row in entries if int(row.get("sold_qty") or 0) > 0),
        "open_entry_count": sum(1 for row in entries if int(row.get("open_qty") or 0) > 0),
        "entry_realized_pnl": _sum_realized(entries),
        "portfolio_total_return": metrics.get("portfolio_total_return"),
        "portfolio_final_equity": metrics.get("portfolio_final_equity"),
        "portfolio_max_drawdown": metrics.get("portfolio_max_drawdown"),
        "win_rate": metrics.get("win_rate"),
        "profit_factor": metrics.get("profit_factor"),
        "trades_by_ticker": report.get("trades_by_ticker") or {},
        "entries": entries,
    }


def _entry_attribution_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    trace_by_entry = _trace_candidate_by_entry(report)
    sells_by_entry: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in report.get("trades") or []:
        if trade.get("side") == "SELL":
            sells_by_entry[str(trade.get("matched_entry_trade_id") or "")].append(trade)

    rows = []
    for trade in report.get("trades") or []:
        if trade.get("side") != "BUY":
            continue
        trade_id = str(trade.get("paper_trade_id") or "")
        sells = sells_by_entry.get(trade_id, [])
        sold_qty = sum(_safe_int(item.get("quantity")) for item in sells)
        qty = _safe_int(trade.get("quantity"))
        trace = trace_by_entry.get((str(trade.get("timestamp") or ""), str(trade.get("ticker") or "").upper()), {})
        row = {
            "ticker": str(trade.get("ticker") or "").upper(),
            "timestamp": trade.get("timestamp"),
            "quantity": qty,
            "sold_qty": sold_qty,
            "open_qty": qty - sold_qty,
            "simulated_fill_price": _safe_float(trade.get("simulated_fill_price") or trade.get("entry_price")),
            "entry_price": _safe_float(trade.get("entry_price")),
            "paper_trade_id": trade_id,
            "realized_pnl": round(sum(_safe_float(item.get("realized_pnl")) for item in sells), 6),
            "sell_count": len(sells),
            "exit_reasons": sorted({str(item.get("exit_trigger") or item.get("exit_reason") or "") for item in sells if item.get("exit_trigger") or item.get("exit_reason")}),
            "entry_priority_score": trade.get("entry_priority_score"),
            "entry_priority_rank": trace.get("entry_priority_rank"),
            "entry_priority_base_score": trace.get("entry_priority_base_score"),
            "entry_priority_momentum_52w_adjustment": trace.get("entry_priority_momentum_52w_adjustment"),
            "entry_priority_mode": trace.get("entry_priority_mode") or trade.get("entry_priority_mode"),
            "momentum_52w_signal": trace.get("momentum_52w_signal") or trade.get("momentum_52w_signal"),
            "momentum_52w_price_to_52w_high": trace.get("momentum_52w_price_to_52w_high") or trade.get("momentum_52w_price_to_52w_high"),
            "momentum_52w_rs_6m_skip_1m": trace.get("momentum_52w_rs_6m_skip_1m") or trade.get("momentum_52w_rs_6m_skip_1m"),
            "momentum_52w_industry_boost": trace.get("momentum_52w_industry_boost") or trade.get("momentum_52w_industry_boost"),
        }
        rows.append(row)
    return rows


def _trace_candidate_by_entry(report: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for trace in report.get("entry_priority_trace") or []:
        timestamp = str(trace.get("run_timestamp") or "")
        for row in trace.get("candidates") or []:
            out[(timestamp, str(row.get("ticker") or "").upper())] = row
    return out


def _entry_key(row: dict[str, Any]) -> tuple[str, str, int]:
    return (str(row.get("timestamp") or ""), str(row.get("ticker") or ""), _safe_int(row.get("quantity")))


def _sum_realized(rows: list[dict[str, Any]]) -> float:
    return round(sum(_safe_float(row.get("realized_pnl")) for row in rows), 6)


def _ticker_count_delta(base_entries: list[dict[str, Any]], entries: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    base_counts: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for row in base_entries:
        base_counts[str(row.get("ticker") or "")] += 1
    for row in entries:
        counts[str(row.get("ticker") or "")] += 1
    out = {}
    for ticker in sorted(set(base_counts) | set(counts)):
        before = base_counts.get(ticker, 0)
        after = counts.get(ticker, 0)
        if before != after:
            out[ticker] = {"base": before, "compare": after, "delta": after - before}
    return out


def _trace_top3_change(base: dict[str, Any], compare: dict[str, Any]) -> dict[str, Any]:
    base_trace = {
        (str(row.get("as_of") or ""), str(row.get("run_timestamp") or "")): row
        for row in base.get("entry_priority_trace") or []
    }
    changed = []
    compared = 0
    for row in compare.get("entry_priority_trace") or []:
        key = (str(row.get("as_of") or ""), str(row.get("run_timestamp") or ""))
        old = base_trace.get(key)
        if old is None:
            continue
        compared += 1
        old_top = [str(item.get("ticker") or "") for item in (old.get("candidates") or [])[:3]]
        new_top = [str(item.get("ticker") or "") for item in (row.get("candidates") or [])[:3]]
        if old_top != new_top:
            changed.append({"as_of": key[0], "run_timestamp": key[1], "base_top3": old_top, "compare_top3": new_top})
    return {
        "compared_trace_count": compared,
        "changed_top3_count": len(changed),
        "changed_top3_sample": changed[:25],
    }


def _metric_delta(base: dict[str, Any], compare: dict[str, Any]) -> dict[str, Any]:
    keys = ("portfolio_total_return", "portfolio_final_equity", "portfolio_max_drawdown", "win_rate", "profit_factor")
    base_metrics = base.get("metrics") or {}
    compare_metrics = compare.get("metrics") or {}
    out = {}
    for key in keys:
        before = base_metrics.get(key)
        after = compare_metrics.get(key)
        out[key] = {
            "base": before,
            "compare": after,
            "delta": None if before is None or after is None else round(_safe_float(after) - _safe_float(before), 6),
        }
    return out


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase13 Entry Attribution",
        "",
        f"- base: `{report['base_label']}`",
        "",
        "## Variants",
        "",
        "| variant | entry_mode | m52_mode | entries | realized_pnl | total_return | max_dd | win_rate | profit_factor |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, row in report["variants"].items():
        lines.append(
            f"| {label} | {row.get('entry_priority_mode')} | {row.get('momentum_52w_execution_mode')} "
            f"| {row['entry_count']} | {row['entry_realized_pnl']:.2f} | {_fmt(row.get('portfolio_total_return'))} "
            f"| {_fmt(row.get('portfolio_max_drawdown'))} | {_fmt(row.get('win_rate'))} | {_fmt(row.get('profit_factor'))} |"
        )
    for comp in report["comparisons"]:
        lines += [
            "",
            f"## {comp['base_label']} -> {comp['label']}",
            "",
            f"- same entries: `{comp['same_entry_count']}`",
            f"- removed entries: `{comp['removed_entry_count']}` / realized `{comp['removed_realized_pnl']:.2f}`",
            f"- added entries: `{comp['added_entry_count']}` / realized `{comp['added_realized_pnl']:.2f}`",
            f"- net realized delta from entry diff: `{comp['net_realized_delta_from_entry_diff']:.2f}`",
            f"- top3 changed: `{comp['trace_top3_change']['changed_top3_count']}` / `{comp['trace_top3_change']['compared_trace_count']}`",
            "",
            "### Removed Entries",
            "",
            "| timestamp | ticker | qty | realized_pnl | m52 | adj |",
            "|---|---|---:|---:|---|---:|",
        ]
        for row in comp["removed_entries"]:
            lines.append(_entry_md_row(row))
        lines += ["", "### Added Entries", "", "| timestamp | ticker | qty | realized_pnl | m52 | adj |", "|---|---|---:|---:|---|---:|"]
        for row in comp["added_entries"]:
            lines.append(_entry_md_row(row))
    lines.append("")
    return "\n".join(lines)


def _entry_md_row(row: dict[str, Any]) -> str:
    return (
        f"| {row.get('timestamp')} | {row.get('ticker')} | {row.get('quantity')} "
        f"| {_safe_float(row.get('realized_pnl')):.2f} | {row.get('momentum_52w_signal')} "
        f"| {_fmt(row.get('entry_priority_momentum_52w_adjustment'))} |"
    )


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _compact(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "base_label": report["base_label"],
        "variants": {
            label: {
                key: value
                for key, value in row.items()
                if key != "entries"
            }
            for label, row in report["variants"].items()
        },
        "comparisons": [
            {
                key: value
                for key, value in row.items()
                if key not in {"removed_entries", "added_entries"}
            }
            for row in report["comparisons"]
        ],
    }


def _safe_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


if __name__ == "__main__":
    main()
