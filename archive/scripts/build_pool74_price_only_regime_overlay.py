#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.shadow_live.price_only_regime_overlay import (  # noqa: E402
    apply_price_only_cash_overlay,
    build_moving_average_regime,
    render_price_only_regime_overlay_markdown,
)


DEFAULT_BUY_HOLD = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "pool74_buy_hold_baseline"
    / "pool74_buy_hold_baseline.json"
)
DEFAULT_OUTPUT_DIR = (
    _ROOT / "runtime" / "lester_engine_backtests" / "pool74_price_only_regime_overlay"
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build price-only QQQ moving-average cash overlay.")
    parser.add_argument("--buy-hold", default=str(DEFAULT_BUY_HOLD))
    parser.add_argument("--index-ticker", default="QQQ")
    parser.add_argument("--index-panel", default=None, help="Optional CSV with date,close columns.")
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--lookback-days", type=int, default=200)
    parser.add_argument("--risk-on-exposure", type=float, default=1.0)
    parser.add_argument("--risk-off-exposure", type=float, default=0.0)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def _load_index_rows(args: argparse.Namespace, start_date: str, end_date: str) -> tuple[list[dict[str, Any]], str]:
    if args.index_panel:
        path = Path(args.index_panel).expanduser().resolve()
        rows: list[dict[str, Any]] = []
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                day = str(row.get("date") or "")[:10]
                close = row.get("close")
                if day and close not in (None, "") and start_date <= day <= end_date:
                    rows.append({"date": day, "close": close})
        return rows, _relative(path)

    service = PriceService(history_timeout_seconds=15.0)
    rows = service.get_price_range(args.index_ticker, start_date, end_date)
    return rows, f"PriceService.get_price_range({args.index_ticker},{start_date},{end_date})"


def _window_from_buy_hold(buy_hold: dict[str, Any], args: argparse.Namespace) -> tuple[str, str]:
    dates = sorted({
        str(row.get("date") or "")[:10]
        for row in buy_hold.get("equity_curve") or []
        if row.get("date")
    })
    if not dates:
        raise ValueError("Buy-hold equity curve has no dates.")
    start_date = args.start_date or dates[0]
    end_date = args.end_date or dates[-1]
    return start_date, end_date


def _relative(path: Path) -> str:
    resolved = path.expanduser().resolve()
    return str(resolved.relative_to(_ROOT) if resolved.is_relative_to(_ROOT) else resolved)


def main() -> None:
    args = _parse_args()
    buy_hold_path = Path(args.buy_hold).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    buy_hold = json.loads(buy_hold_path.read_text(encoding="utf-8"))
    start_date, end_date = _window_from_buy_hold(buy_hold, args)
    index_rows, regime_source = _load_index_rows(args, start_date, end_date)
    regime = build_moving_average_regime(
        index_rows,
        lookback_days=args.lookback_days,
        risk_on_exposure=args.risk_on_exposure,
        risk_off_exposure=args.risk_off_exposure,
    )
    report = apply_price_only_cash_overlay(
        buy_hold=buy_hold,
        regime=regime,
        buy_hold_source=_relative(buy_hold_path),
        regime_source=regime_source,
    )
    report["regime_config"] = {
        "index_ticker": args.index_ticker,
        "lookback_days": args.lookback_days,
        "risk_on_exposure": args.risk_on_exposure,
        "risk_off_exposure": args.risk_off_exposure,
        "signal_timing": "prior_day_signal_applied_to_next_close_to_close_return",
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "qqq_moving_average_regime.json").write_text(json.dumps(regime, indent=1), encoding="utf-8")
    (output_dir / "pool74_price_only_regime_overlay.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (output_dir / "pool74_price_only_regime_overlay.md").write_text(
        render_price_only_regime_overlay_markdown(report),
        encoding="utf-8",
    )
    print(json.dumps({
        "output_dir": str(output_dir),
        "window": report["window"],
        "deltas": report["deltas"]["overlay_minus_buy_hold"],
    }, indent=1))


if __name__ == "__main__":
    main()
