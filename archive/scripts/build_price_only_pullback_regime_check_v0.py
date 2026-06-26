#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.shadow_live.price_only_pullback_regime_check import (  # noqa: E402
    build_historical_setup_snapshots,
    build_pullback_regime_report,
    render_pullback_regime_markdown,
)
from mypeice.agents.investment.shadow_live.price_only_regime_overlay import (  # noqa: E402
    build_moving_average_regime,
)


DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "price_only_pullback_regime_check_v0"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build price-only pullback/regime consistency check.")
    parser.add_argument("--panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--start-date", default="2024-01-02")
    parser.add_argument("--end-date", default=date.today().isoformat())
    parser.add_argument("--lookback-days", type=int, default=420)
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--benchmark-panel", default=None, help="Optional CSV with date,close columns for QQQ.")
    parser.add_argument("--regime-lookback-days", type=int, default=200)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            if not ticker or not day:
                continue
            out = {"date": day}
            for key in ("open", "high", "low", "close", "volume"):
                out[key] = _float_or_none(row.get(key))
            panel[ticker].append(out)
    return {
        ticker: sorted(rows, key=lambda row: str(row.get("date") or ""))
        for ticker, rows in panel.items()
    }


def _load_universe(path: Path) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [
        str(row.get("ticker") or "").upper()
        for row in payload.get("universe") or []
        if row.get("ticker")
    ]


def _load_benchmark_rows(args: argparse.Namespace) -> tuple[list[dict[str, Any]], str]:
    if args.benchmark_panel:
        path = Path(args.benchmark_panel).expanduser().resolve()
        rows: list[dict[str, Any]] = []
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                day = str(row.get("date") or "")[:10]
                close = _float_or_none(row.get("close"))
                if day and close is not None and args.start_date <= day <= args.end_date:
                    rows.append({"date": day, "close": close})
        return rows, _relative(path)

    service = PriceService(history_timeout_seconds=15.0)
    rows = service.get_price_range(args.benchmark, args.start_date, args.end_date)
    return rows, f"PriceService.get_price_range({args.benchmark},{args.start_date},{args.end_date})"


def _as_of_dates(panel: dict[str, list[dict[str, Any]]], start_date: str, end_date: str) -> list[str]:
    return sorted({
        str(row.get("date") or "")[:10]
        for rows in panel.values()
        for row in rows
        if start_date <= str(row.get("date") or "")[:10] <= end_date
    })


def _relative(path: Path) -> str:
    resolved = path.expanduser().resolve()
    return str(resolved.relative_to(_ROOT) if resolved.is_relative_to(_ROOT) else resolved)


def _float_or_none(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def main() -> None:
    args = _parse_args()
    panel_path = Path(args.panel).expanduser().resolve()
    universe_path = Path(args.universe).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()

    panel = _load_panel(panel_path)
    tickers = [ticker for ticker in _load_universe(universe_path) if ticker in panel]
    benchmark_rows, benchmark_source = _load_benchmark_rows(args)
    as_of_dates = _as_of_dates(panel, args.start_date, args.end_date)
    regime = build_moving_average_regime(
        benchmark_rows,
        lookback_days=args.regime_lookback_days,
    )
    snapshots = build_historical_setup_snapshots(
        panel=panel,
        tickers=tickers,
        benchmark_rows=benchmark_rows,
        as_of_dates=as_of_dates,
        lookback_days=args.lookback_days,
        benchmark=args.benchmark,
    )
    report = build_pullback_regime_report(
        setup_snapshots=snapshots,
        regime=regime,
        setup_source=f"recomputed_from:{_relative(panel_path)}",
        regime_source=benchmark_source,
    )
    report["config"] = {
        "benchmark": args.benchmark,
        "setup_lookback_days": args.lookback_days,
        "regime_lookback_days": args.regime_lookback_days,
        "history_contract": "structural_stage_and_setup_maturity_recomputed_per_as_of_no_latest_artifact_backfill",
    }
    report["sources"] = {
        "panel": _relative(panel_path),
        "universe": _relative(universe_path),
        "benchmark": benchmark_source,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "price_only_pullback_regime_check.json").write_text(
        json.dumps(report, indent=1),
        encoding="utf-8",
    )
    (output_dir / "price_only_pullback_regime_check.md").write_text(
        render_pullback_regime_markdown(report),
        encoding="utf-8",
    )
    print(json.dumps({
        "output_dir": str(output_dir),
        "window": report["window"],
        "coverage": report["coverage"],
        "regime_summary": report["regime_summary"],
    }, indent=1))


if __name__ == "__main__":
    main()
