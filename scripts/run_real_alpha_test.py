#!/usr/bin/env python3
"""Run a real yfinance-backed alpha validation for gem momentum signals."""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

from mypeice.agents.investment.alpha_backtest import SimConfig
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.real_alpha_test import (
    DEFAULT_ALPHA_UNIVERSE,
    RealAlphaConfig,
    run_real_alpha_report,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate price-momentum gem signals using real yfinance history."
    )
    parser.add_argument("--start-date", default="2023-01-01")
    parser.add_argument("--end-date", default="2026-05-31")
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument(
        "--frequency",
        choices=("daily", "weekly", "monthly"),
        default="weekly",
        help="How often to sample possible signal dates.",
    )
    parser.add_argument("--one-month-threshold", type=float, default=0.12)
    parser.add_argument("--three-month-threshold", type=float, default=0.20)
    parser.add_argument("--breakdown-threshold", type=float, default=-0.15)
    parser.add_argument("--min-price", type=float, default=2.0)
    parser.add_argument("--min-dollar-volume", type=float, default=5_000_000.0)
    parser.add_argument(
        "--validation-mode",
        choices=("baseline", "conservative"),
        default="baseline",
        help=(
            "baseline keeps the original signal set; conservative disables "
            "breakdowns, raises liquidity requirements, halves position size, "
            "and applies stricter cost/regime constraints."
        ),
    )
    parser.add_argument(
        "--universe",
        default=",".join(DEFAULT_ALPHA_UNIVERSE),
        help="Comma-separated ticker list.",
    )
    parser.add_argument(
        "--json-out",
        default="",
        help="Optional path to write the full JSON report.",
    )
    args = parser.parse_args()

    universe = tuple(
        dict.fromkeys(t.strip().upper() for t in args.universe.split(",") if t.strip())
    )
    min_dollar_volume = args.min_dollar_volume
    include_breakdowns = True
    portfolio_config = None
    if args.validation_mode == "conservative":
        min_dollar_volume = max(min_dollar_volume, 50_000_000.0)
        include_breakdowns = False
        portfolio_config = SimConfig(
            label="conservative_validation",
            max_position_pct=0.10,
            stop_loss_pct=0.10,
            slippage_bps=30,
            spread_bps=30,
            use_tier_costs=True,
            regime_filter_pct=0.0,
            vol_sizing=True,
        )

    config = RealAlphaConfig(
        start_date=date.fromisoformat(args.start_date),
        end_date=date.fromisoformat(args.end_date),
        universe=universe,
        benchmark=args.benchmark.upper(),
        frequency=args.frequency,
        one_month_threshold=args.one_month_threshold,
        three_month_threshold=args.three_month_threshold,
        breakdown_threshold=args.breakdown_threshold,
        min_price=args.min_price,
        min_dollar_volume=min_dollar_volume,
        include_breakdown_signals=include_breakdowns,
    )
    report = run_real_alpha_report(
        PriceService(cache_ttl_seconds=300),
        config,
        portfolio_config=portfolio_config,
    )

    print("\nREAL PRICE ALPHA TEST")
    print("=" * 72)
    print(
        f"Period: {args.start_date} -> {args.end_date} | "
        f"frequency={args.frequency} | benchmark={args.benchmark.upper()} | "
        f"mode={args.validation_mode}"
    )
    print(f"Universe: {len(universe)} tickers | rows: {report['dataset']['total_rows']}")

    print("\nSignal ranking (20D alpha vs benchmark)")
    print(_table(
        report["signal_ranking"],
        [
            "event_type",
            "n",
            "mean_alpha",
            "p_value",
            "ci_95_low",
            "ci_95_high",
            "alpha_win_rate",
        ],
        pct_cols={"mean_alpha", "ci_95_low", "ci_95_high", "alpha_win_rate"},
    ))

    print("\nWalk-forward windows")
    print(_table(
        report["walk_forward"],
        [
            "test_start",
            "test_end",
            "train_n",
            "test_n",
            "train_alpha_20d",
            "test_alpha_20d",
            "degradation",
        ],
        pct_cols={"train_alpha_20d", "test_alpha_20d", "degradation"},
    ))

    portfolio = report["portfolio"]
    print("\nAlpha-lab simulation")
    print(
        f"start=${portfolio['starting_capital']:,.0f} "
        f"end=${portfolio['ending_capital']:,.2f} "
        f"return={portfolio['total_return'] * 100:+.2f}% "
        f"trades={portfolio['trade_count']} "
        f"win_rate={portfolio['win_rate'] * 100:.1f}% "
        f"max_dd={portfolio['max_drawdown'] * 100:.1f}%"
    )

    diagnostics = report.get("stability_diagnostics", {})
    if diagnostics:
        flagged = [
            row for row in diagnostics.get("by_event_type", [])
            if row.get("flag") == "train_good_test_bad"
        ]
        print("\nStability diagnostics")
        if flagged:
            print(_table(
                flagged,
                [
                    "group",
                    "train_n",
                    "train_alpha",
                    "test_n",
                    "test_alpha",
                    "train_to_test_delta",
                    "flag",
                ],
                pct_cols={"train_alpha", "test_alpha", "train_to_test_delta"},
            ))
        else:
            print("(no train-good/test-bad event-type groups)")

        worst = diagnostics.get("worst_test_tickers", [])[:5]
        if worst:
            print("\nWorst test tickers")
            print(_table(
                worst,
                ["ticker", "n", "mean_alpha_20d", "positive_alpha_pct"],
                pct_cols={"mean_alpha_20d", "positive_alpha_pct"},
            ))

    print("\nData leakage checks")
    for check in report["data_leakage_checks"]:
        print(f"- {check}")

    errors = report["real_alpha_meta"]["fetch_errors"]
    if errors:
        print("\nFetch errors")
        for ticker, error in errors.items():
            print(f"- {ticker}: {error}")

    if args.json_out:
        out = Path(args.json_out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"\nFull report written: {out}")


def _table(
    rows: list[dict[str, Any]],
    columns: list[str],
    pct_cols: set[str] | None = None,
) -> str:
    pct_cols = pct_cols or set()
    if not rows:
        return "(no rows)"
    rendered = [
        [_format_cell(_cell_value(row, col), col in pct_cols) for col in columns]
        for row in rows
    ]
    widths = [
        max(len(str(col)), *(len(row[i]) for row in rendered))
        for i, col in enumerate(columns)
    ]
    header = " | ".join(str(col).ljust(widths[i]) for i, col in enumerate(columns))
    sep = "-+-".join("-" * w for w in widths)
    body = "\n".join(
        " | ".join(row[i].ljust(widths[i]) for i in range(len(columns)))
        for row in rendered
    )
    return f"{header}\n{sep}\n{body}"


def _format_cell(value: Any, as_pct: bool) -> str:
    if value is None:
        return "-"
    if as_pct and isinstance(value, int | float):
        return f"{value * 100:+.2f}%"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _cell_value(row: dict[str, Any], col: str) -> Any:
    if col == "train_n":
        return row.get("train", {}).get("n") if "train" in row else row.get("train_n")
    if col == "test_n":
        return row.get("test", {}).get("n") if "test" in row else row.get("test_n")
    if col == "train_alpha":
        return row.get("train", {}).get("mean_alpha_20d")
    if col == "test_alpha":
        return row.get("test", {}).get("mean_alpha_20d")
    return row.get(col)


if __name__ == "__main__":
    main()
