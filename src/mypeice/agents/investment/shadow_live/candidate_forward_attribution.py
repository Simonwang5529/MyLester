from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_HORIZONS = (1, 3, 5, 10)
DEFAULT_OUTPUT_NAME = "phase13_candidate_forward_attribution.json"


def build_candidate_forward_attribution(
    *,
    report_paths: list[Path],
    price_panel_path: Path,
    output_dir: Path | None = None,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    benchmark: str = "QQQ",
) -> dict[str, Any]:
    prices = _load_daily_panel(price_panel_path)
    benchmark = benchmark.upper()
    candidate_rows = _candidate_rows(report_paths)
    observations = [
        row
        for row in (
            _price_candidate(row, prices=prices, benchmark=benchmark, horizons=horizons)
            for row in candidate_rows
        )
        if row is not None
    ]
    report = {
        "available": bool(observations),
        "source_contract": "phase13_candidate_forward_attribution_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "price_panel_path": str(price_panel_path),
        "benchmark": benchmark,
        "horizons": list(horizons),
        "report_paths": [str(path) for path in report_paths],
        "candidate_count": len(candidate_rows),
        "priced_candidate_count": len(observations),
        "coverage_rate": _ratio(len(observations), len(candidate_rows)),
        "selected_vs_rejected": _selected_vs_rejected(observations, horizons=horizons),
        "bucket_tables": {
            "momentum_52w_signal": _bucket_table(observations, key="momentum_52w_signal", horizons=horizons),
            "momentum_52w_adjustment": _adjustment_bucket_table(observations, horizons=horizons),
            "gate_outcome": _bucket_table(observations, key="gate_outcome", horizons=horizons),
            "block_reason": _bucket_table(observations, key="block_reason", horizons=horizons),
            "chosen": _bucket_table(observations, key="chosen_bucket", horizons=horizons),
        },
        "top_forward_rows": _top_rows(observations, horizons=horizons, limit=12),
        "interpretation": _interpretation(observations, horizons=horizons),
        "limitations": [
            "Outcome-only attribution: candidate returns are measured after the snapshot and are not used by the selector.",
            "Entry proxy is next trading-session open and exit proxy is forward daily close from the local daily panel.",
            "This is candidate-level evidence, not broker execution and not live-order logic.",
        ],
    }
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / DEFAULT_OUTPUT_NAME).write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        (output_dir / "phase13_candidate_forward_attribution.md").write_text(render_candidate_forward_markdown(report), encoding="utf-8")
    return report


def read_candidate_forward_attribution(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {
            "available": False,
            "message": "Phase13 candidate forward-attribution artifact has not been generated yet.",
            "expected_path": str(path),
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "available": False,
            "message": "Phase13 candidate forward-attribution artifact is not valid JSON.",
            "expected_path": str(path),
        }
    if not isinstance(payload, dict):
        return {
            "available": False,
            "message": "Phase13 candidate forward-attribution artifact has an unexpected shape.",
            "expected_path": str(path),
        }
    return payload


def render_candidate_forward_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase13 Candidate Forward Attribution",
        "",
        f"- available: `{report.get('available')}`",
        f"- candidate_count: `{report.get('candidate_count')}`",
        f"- priced_candidate_count: `{report.get('priced_candidate_count')}`",
        f"- coverage_rate: `{report.get('coverage_rate')}`",
        f"- benchmark: `{report.get('benchmark')}`",
        f"- interpretation: `{report.get('interpretation')}`",
        "",
        "## Selected vs Rejected",
        "",
        "| horizon | chosen avg | rejected avg | spread | chosen n | rejected n |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for horizon, row in (report.get("selected_vs_rejected") or {}).items():
        lines.append(
            f"| {horizon} | {_fmt(row.get('chosen_avg_return'))} | {_fmt(row.get('rejected_avg_return'))} "
            f"| {_fmt(row.get('chosen_minus_rejected_avg_return'))} | {row.get('chosen_count')} | {row.get('rejected_count')} |"
        )
    for table_name, rows in (report.get("bucket_tables") or {}).items():
        lines.extend(["", f"## {table_name}", "", "| bucket | count | avg 3d | avg 5d | avg alpha 5d | win 5d |", "|---|---:|---:|---:|---:|---:|"])
        for row in rows:
            lines.append(
                f"| {row.get('bucket')} | {row.get('count')} | {_fmt(row.get('avg_return_3d'))} "
                f"| {_fmt(row.get('avg_return_5d'))} | {_fmt(row.get('avg_alpha_5d'))} | {_fmt(row.get('win_rate_5d'))} |"
            )
    lines.append("")
    return "\n".join(lines)


def _load_daily_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    prices: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            date_value = str(row.get("date") or "")
            if not ticker or not date_value:
                continue
            open_price = _float_or_none(row.get("open"))
            close_price = _float_or_none(row.get("close"))
            if open_price is None or close_price is None or open_price <= 0 or close_price <= 0:
                continue
            prices[ticker].append({"date": date_value, "open": open_price, "close": close_price})
    for rows in prices.values():
        rows.sort(key=lambda row: str(row["date"]))
    return dict(prices)


def _candidate_rows(report_paths: list[Path]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in report_paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        report_label = path.parent.name
        for trace in payload.get("entry_priority_trace") or []:
            if not isinstance(trace, dict):
                continue
            as_of = str(trace.get("as_of") or "")[:10]
            run_timestamp = str(trace.get("run_timestamp") or "")
            for candidate in trace.get("candidates") or []:
                if not isinstance(candidate, dict):
                    continue
                ticker = str(candidate.get("ticker") or "").upper()
                if not ticker or not as_of:
                    continue
                clean = dict(candidate)
                clean["ticker"] = ticker
                clean["as_of"] = as_of
                clean["run_timestamp"] = run_timestamp
                clean["report_label"] = report_label
                clean["chosen_bucket"] = "chosen" if bool(candidate.get("chosen")) else "not_chosen"
                rows.append(clean)
    return rows


def _price_candidate(
    row: dict[str, Any],
    *,
    prices: dict[str, list[dict[str, Any]]],
    benchmark: str,
    horizons: tuple[int, ...],
) -> dict[str, Any] | None:
    ticker_rows = prices.get(str(row.get("ticker") or "").upper()) or []
    benchmark_rows = prices.get(benchmark) or []
    ticker_entry_index = _first_after(ticker_rows, str(row.get("as_of") or ""))
    benchmark_entry_index = _first_after(benchmark_rows, str(row.get("as_of") or ""))
    if ticker_entry_index is None:
        return None
    entry = ticker_rows[ticker_entry_index]
    priced = dict(row)
    priced["entry_proxy_date"] = entry["date"]
    priced["entry_proxy_price"] = entry["open"]
    for horizon in horizons:
        exit_index = ticker_entry_index + max(0, int(horizon) - 1)
        if exit_index < len(ticker_rows):
            exit_row = ticker_rows[exit_index]
            ret = _return(entry["open"], exit_row["close"])
            priced[f"forward_return_{horizon}d"] = ret
            priced[f"forward_exit_date_{horizon}d"] = exit_row["date"]
        if benchmark_entry_index is not None:
            bench_exit_index = benchmark_entry_index + max(0, int(horizon) - 1)
            if bench_exit_index < len(benchmark_rows):
                bench_entry = benchmark_rows[benchmark_entry_index]
                bench_exit = benchmark_rows[bench_exit_index]
                bench_ret = _return(bench_entry["open"], bench_exit["close"])
                priced[f"benchmark_return_{horizon}d"] = bench_ret
                if priced.get(f"forward_return_{horizon}d") is not None:
                    priced[f"forward_alpha_{horizon}d"] = round(float(priced[f"forward_return_{horizon}d"]) - bench_ret, 6)
    return priced


def _first_after(rows: list[dict[str, Any]], as_of: str) -> int | None:
    for idx, row in enumerate(rows):
        if str(row.get("date") or "") > as_of:
            return idx
    return None


def _selected_vs_rejected(rows: list[dict[str, Any]], *, horizons: tuple[int, ...]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for horizon in horizons:
        key = f"forward_return_{horizon}d"
        chosen = [_float_or_none(row.get(key)) for row in rows if bool(row.get("chosen"))]
        rejected = [_float_or_none(row.get(key)) for row in rows if not bool(row.get("chosen"))]
        chosen_vals = [v for v in chosen if v is not None]
        rejected_vals = [v for v in rejected if v is not None]
        chosen_avg = _avg(chosen_vals)
        rejected_avg = _avg(rejected_vals)
        out[f"{horizon}d"] = {
            "chosen_count": len(chosen_vals),
            "rejected_count": len(rejected_vals),
            "chosen_avg_return": chosen_avg,
            "rejected_avg_return": rejected_avg,
            "chosen_minus_rejected_avg_return": None if chosen_avg is None or rejected_avg is None else round(chosen_avg - rejected_avg, 6),
            "chosen_win_rate": _win_rate(chosen_vals),
            "rejected_win_rate": _win_rate(rejected_vals),
        }
    return out


def _bucket_table(rows: list[dict[str, Any]], *, key: str, horizons: tuple[int, ...]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        bucket = str(row.get(key) if row.get(key) not in (None, "") else "none")
        groups[bucket].append(row)
    return [_summarize_group(bucket, group, horizons=horizons) for bucket, group in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))]


def _adjustment_bucket_table(rows: list[dict[str, Any]], *, horizons: tuple[int, ...]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        adj = _float_or_none(row.get("entry_priority_momentum_52w_adjustment"))
        if adj is None or adj == 0:
            bucket = "neutral_0"
        elif adj > 0:
            bucket = "boost_positive"
        else:
            bucket = "penalty_negative"
        groups[bucket].append(row)
    return [_summarize_group(bucket, group, horizons=horizons) for bucket, group in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))]


def _summarize_group(bucket: str, rows: list[dict[str, Any]], *, horizons: tuple[int, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {"bucket": bucket, "count": len(rows), "chosen_count": sum(1 for row in rows if bool(row.get("chosen")))}
    for horizon in horizons:
        returns = [_float_or_none(row.get(f"forward_return_{horizon}d")) for row in rows]
        alphas = [_float_or_none(row.get(f"forward_alpha_{horizon}d")) for row in rows]
        values = [value for value in returns if value is not None]
        alpha_values = [value for value in alphas if value is not None]
        out[f"avg_return_{horizon}d"] = _avg(values)
        out[f"median_return_{horizon}d"] = _median(values)
        out[f"win_rate_{horizon}d"] = _win_rate(values)
        out[f"avg_alpha_{horizon}d"] = _avg(alpha_values)
    return out


def _top_rows(rows: list[dict[str, Any]], *, horizons: tuple[int, ...], limit: int) -> list[dict[str, Any]]:
    horizon = 5 if 5 in horizons else horizons[0]
    key = f"forward_return_{horizon}d"
    ranked = sorted((row for row in rows if _float_or_none(row.get(key)) is not None), key=lambda row: float(row[key]), reverse=True)
    keep = []
    for row in ranked[:limit]:
        keep.append({
            "ticker": row.get("ticker"),
            "as_of": row.get("as_of"),
            "chosen": bool(row.get("chosen")),
            "gate_outcome": row.get("gate_outcome"),
            "block_reason": row.get("block_reason"),
            "momentum_52w_signal": row.get("momentum_52w_signal"),
            "entry_priority_rank": row.get("entry_priority_rank"),
            key: row.get(key),
            f"forward_alpha_{horizon}d": row.get(f"forward_alpha_{horizon}d"),
        })
    return keep


def _interpretation(rows: list[dict[str, Any]], *, horizons: tuple[int, ...]) -> str:
    selected = _selected_vs_rejected(rows, horizons=horizons)
    target = selected.get("5d") or selected.get(f"{horizons[0]}d") or {}
    spread = _float_or_none(target.get("chosen_minus_rejected_avg_return"))
    if spread is None:
        return "insufficient priced candidate coverage"
    if spread > 0.005:
        return "chosen candidates outperformed rejected candidates on the primary forward horizon"
    if spread < -0.005:
        return "chosen candidates underperformed rejected candidates on the primary forward horizon"
    return "chosen and rejected candidates were broadly similar on the primary forward horizon"


def _return(start: float, end: float) -> float:
    return round((float(end) / float(start)) - 1.0, 6)


def _ratio(num: int, den: int) -> float | None:
    return None if den <= 0 else round(num / den, 6)


def _avg(values: list[float]) -> float | None:
    return None if not values else round(sum(values) / len(values), 6)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    mid = len(sorted_values) // 2
    if len(sorted_values) % 2:
        return round(sorted_values[mid], 6)
    return round((sorted_values[mid - 1] + sorted_values[mid]) / 2, 6)


def _win_rate(values: list[float]) -> float | None:
    return None if not values else round(sum(1 for value in values if value > 0) / len(values), 6)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)
