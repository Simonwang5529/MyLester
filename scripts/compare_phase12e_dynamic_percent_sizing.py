#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_SCRIPTS = _ROOT / "scripts"
for path in (str(_SRC), str(_SCRIPTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from phase9_drawdown_attribution import build_phase9_replay_rows  # noqa: E402
from phase12e_percent_sizing_replay import (  # noqa: E402
    build_phase12e_percent_sizing_replay,
    write_phase12e_percent_sizing_outputs,
)


DEFAULT_REPLAY = _ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "full_agent_replay_2018_2026.json"
DEFAULT_DYNAMIC_SELECTOR_DIR = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_current_cluster_backfill_20260501_20260612"
    / "daily_selector_artifacts"
)
DEFAULT_OUT = _ROOT / "runtime" / "shadow_live" / "dynamic_vs_phase12e_percent_sizing"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare Phase12E 3D percent-sizing benchmark with dynamic selector supply on the same forward labels."
    )
    parser.add_argument("--replay-report", default=str(DEFAULT_REPLAY))
    parser.add_argument("--dynamic-selector-dir", default=str(DEFAULT_DYNAMIC_SELECTOR_DIR))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT))
    parser.add_argument("--start-date", default="2026-05-01")
    parser.add_argument("--end-date", default="2026-06-12")
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--initial-capital", type=float, default=50_000.0)
    parser.add_argument("--min-periods", type=int, default=1)
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument(
        "--include-watch-selected",
        action="store_true",
        help="Map every daily_selected selector-supply row into percent sizing, including WATCH rows.",
    )
    args = parser.parse_args()

    report = write_dynamic_vs_phase12e_outputs(
        replay_report=Path(args.replay_report),
        dynamic_selector_dir=Path(args.dynamic_selector_dir),
        out_dir=Path(args.out_dir),
        start_date=args.start_date,
        end_date=args.end_date,
        benchmark=args.benchmark,
        initial_capital=args.initial_capital,
        min_periods=args.min_periods,
        price_fetch=not args.no_price_fetch,
        execution_eligible_only=not args.include_watch_selected,
    )
    print(json.dumps({"output": str(Path(args.out_dir).resolve()), "summary": report["summary"]}, indent=2, sort_keys=True))
    return 0


def write_dynamic_vs_phase12e_outputs(
    *,
    replay_report: Path,
    dynamic_selector_dir: Path,
    out_dir: Path,
    start_date: str,
    end_date: str,
    benchmark: str = "QQQ",
    initial_capital: float = 50_000.0,
    min_periods: int = 1,
    price_fetch: bool = True,
    execution_eligible_only: bool = True,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    replay = load_json(replay_report)
    price_provider = PriceService(history_timeout_seconds=12.0) if price_fetch else None
    rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=benchmark)

    baseline = build_phase12e_percent_sizing_replay(
        rows,
        initial_capital=initial_capital,
        start_date=start_date,
        end_date=end_date,
        min_periods=min_periods,
    )
    dynamic_rows, mapping = dynamic_selected_rows_from_replay(
        rows,
        selector_dir=dynamic_selector_dir,
        start_date=start_date,
        end_date=end_date,
        execution_eligible_only=execution_eligible_only,
    )
    dynamic_dir = out_dir / "dynamic_percent_sizing"
    dynamic = write_phase12e_percent_sizing_outputs(
        dynamic_rows,
        out_dir=dynamic_dir,
        initial_capital=initial_capital,
        start_date=start_date,
        end_date=end_date,
        min_periods=min_periods,
    )
    report = {
        "artifact": "dynamic_vs_phase12e_percent_sizing",
        "source_contract": {
            "benchmark_lane": "daily/3D selector + 3D forward/protocol stop percent sizing",
            "dynamic_lane": "dynamic daily selector supply mapped onto the same PIT replay forward_3d/mae labels",
            "sizing_and_stop": "phase12e_percent_sizing_replay",
            "replay_report": str(replay_report),
            "dynamic_selector_dir": str(dynamic_selector_dir),
            "no_live_orders": True,
            "price_fetch": price_fetch,
            "execution_eligible_only": execution_eligible_only,
        },
        "requested_window": {"start_date": start_date, "end_date": end_date},
        "baseline_phase12e": lane_summary(baseline),
        "dynamic_selector": lane_summary(dynamic),
        "dynamic_mapping": mapping,
        "summary": comparison_summary(baseline, dynamic),
    }
    (out_dir / "dynamic_vs_phase12e_percent_sizing_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (out_dir / "dynamic_vs_phase12e_percent_sizing_summary.md").write_text(markdown(report), encoding="utf-8")
    return report


def dynamic_selected_rows_from_replay(
    rows: list[dict[str, Any]],
    *,
    selector_dir: Path,
    start_date: str,
    end_date: str,
    execution_eligible_only: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    row_by_day_ticker = {
        (str(row.get("date") or row.get("as_of") or ""), str(row.get("ticker") or "").upper()): row
        for row in rows
        if row.get("ticker")
    }
    selected: list[dict[str, Any]] = []
    selected_count = 0
    missing_count = 0
    missing_examples: list[dict[str, str]] = []
    selected_by_day: dict[str, int] = {}
    used_by_day: dict[str, int] = {}
    execution_eligible_count = 0
    filtered_watch_count = 0

    for path in sorted(selector_dir.glob("daily_selector_*.json")):
        if path.name == "daily_selector_latest.json":
            continue
        payload = _read_json(path)
        day = str(payload.get("as_of") or _day_from_name(path.name))
        if not day or day < start_date or day > end_date:
            continue
        day_selected = [
            row
            for row in payload.get("rows") or []
            if isinstance(row, dict) and row.get("daily_selected") and row.get("ticker")
        ]
        selected_by_day[day] = len(day_selected)
        for selector_row in day_selected:
            ticker = str(selector_row.get("ticker") or "").upper()
            selected_count += 1
            execution_eligible = _selector_row_execution_eligible(selector_row)
            if execution_eligible:
                execution_eligible_count += 1
            elif execution_eligible_only:
                filtered_watch_count += 1
                continue
            source = row_by_day_ticker.get((day, ticker))
            if not source or source.get("forward_3d") is None or source.get("mae") is None:
                missing_count += 1
                if len(missing_examples) < 20:
                    missing_examples.append({"date": day, "ticker": ticker})
                continue
            cloned = dict(source)
            cloned["short_horizon_state"] = selector_row.get("short_horizon_state") or source.get("short_horizon_state")
            cloned["short_horizon_score"] = selector_row.get("short_horizon_score") or source.get("short_horizon_score")
            cloned["final_rank"] = selector_row.get("rank") or selector_row.get("selector_rank") or source.get("final_rank")
            cloned["dynamic_selector_source"] = str(path)
            selected.append(cloned)
            used_by_day[day] = used_by_day.get(day, 0) + 1

    return selected, {
        "selector_artifact_dir": str(selector_dir),
        "selected_rows": selected_count,
        "execution_eligible_rows": execution_eligible_count,
        "filtered_watch_rows": filtered_watch_count,
        "mapped_rows_with_forward_labels": len(selected),
        "missing_forward_label_rows": missing_count,
        "missing_examples": missing_examples,
        "selected_by_day": selected_by_day,
        "used_by_day": used_by_day,
    }


def _selector_row_execution_eligible(row: dict[str, Any]) -> bool:
    if bool(row.get("initial_probe_eligible")):
        return True
    if str(row.get("execution_tier") or "").lower() == "initial_probe":
        return True
    return str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def lane_summary(report: dict[str, Any], model: str = "top3_2pct") -> dict[str, Any]:
    metrics = (report.get("percent_model_comparison") or {}).get(model) or {}
    return {
        "model": model,
        "effective_window": report.get("effective_window"),
        "actionable_row_count": report.get("actionable_row_count"),
        "period_count": report.get("period_count"),
        "topn": report.get("topn"),
        "holding_period_days": report.get("holding_period_days"),
        "metrics": metrics,
    }


def comparison_summary(baseline: dict[str, Any], dynamic: dict[str, Any], model: str = "top3_2pct") -> dict[str, Any]:
    base = ((baseline.get("percent_model_comparison") or {}).get(model) or {})
    dyn = ((dynamic.get("percent_model_comparison") or {}).get(model) or {})
    return {
        "model": model,
        "dynamic_minus_phase12e_total_return": _round(_num(dyn.get("total_return")) - _num(base.get("total_return"))),
        "dynamic_minus_phase12e_CAGR": _round(_num(dyn.get("CAGR")) - _num(base.get("CAGR"))),
        "dynamic_minus_phase12e_profit_factor": _round(_num(dyn.get("profit_factor")) - _num(base.get("profit_factor"))),
        "dynamic_minus_phase12e_max_drawdown": _round(_num(dyn.get("max_drawdown")) - _num(base.get("max_drawdown"))),
    }


def markdown(report: dict[str, Any]) -> str:
    base = report["baseline_phase12e"]["metrics"]
    dyn = report["dynamic_selector"]["metrics"]
    summary = report["summary"]
    mapping = report["dynamic_mapping"]
    return "\n".join(
        [
            "# Dynamic vs Phase12E Percent Sizing",
            "",
            f"Window: `{report['requested_window']['start_date']}` to `{report['requested_window']['end_date']}`",
            f"Model: `{summary['model']}`",
            "",
            "| Lane | Total Return | CAGR | Max DD | Profit Factor | Trades | Periods |",
            "|---|---:|---:|---:|---:|---:|---:|",
            _row("daily/3D Phase12E", base, report["baseline_phase12e"]),
            _row("dynamic selector", dyn, report["dynamic_selector"]),
            "",
            "## Delta",
            "",
            f"- Dynamic minus Phase12E total return: `{summary['dynamic_minus_phase12e_total_return']}`",
            f"- Dynamic minus Phase12E CAGR: `{summary['dynamic_minus_phase12e_CAGR']}`",
            f"- Dynamic minus Phase12E profit factor: `{summary['dynamic_minus_phase12e_profit_factor']}`",
            f"- Dynamic minus Phase12E max drawdown: `{summary['dynamic_minus_phase12e_max_drawdown']}`",
            "",
            "## Dynamic Mapping",
            "",
            f"- Selected rows: `{mapping['selected_rows']}`",
            f"- Execution-eligible rows: `{mapping.get('execution_eligible_rows')}`",
            f"- Filtered WATCH rows: `{mapping.get('filtered_watch_rows')}`",
            f"- Mapped rows with forward labels: `{mapping['mapped_rows_with_forward_labels']}`",
            f"- Missing forward-label rows: `{mapping['missing_forward_label_rows']}`",
            "",
            "This is an audit-only comparison. It reuses the same 3D forward/protocol-stop percent-sizing path and changes only selector supply.",
        ]
    )


def _row(label: str, metrics: dict[str, Any], lane: dict[str, Any]) -> str:
    return (
        f"| {label} | {_pct(metrics.get('total_return'))} | {_pct(metrics.get('CAGR'))} | "
        f"{_pct(metrics.get('max_drawdown'))} | {_fmt(metrics.get('profit_factor'))} | "
        f"{metrics.get('trade_count')} | {lane.get('period_count')} |"
    )


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _day_from_name(name: str) -> str:
    parts = name.replace(".json", "").split("_")
    return next((part for part in parts if len(part) == 10 and part[4] == "-" and part[7] == "-"), "")


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _round(value: float) -> float:
    return round(value, 6)


def _pct(value: Any) -> str:
    return f"{_num(value) * 100:.2f}%"


def _fmt(value: Any) -> str:
    return "" if value is None else f"{_num(value):.6f}"


if __name__ == "__main__":
    raise SystemExit(main())
