"""Build the pool equal-weight buy-hold baseline artifact.

North-star benchmark for the AI Infra Opportunity Monitor: what "own the
declared pool and do nothing" produces. Any Lester timing/risk overlay is
measured AGAINST this, not as a market-alpha claim.

Conditional benchmark on today's declared pool (current_universe.json), using
split-adjusted close (price-return, dividends ignored). Not unbiased historical
alpha.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import (
    compute_equal_weight_buy_hold,
)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "pool74_buy_hold_baseline"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--start-date", default="2024-01-02")
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--tier", default=None, help="filter universe_tier (e.g. CORE)")
    parser.add_argument("--initial-capital", type=float, default=1_000_000.0)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def _load_universe(path: Path, tier: str | None) -> list[str]:
    payload = json.loads(path.read_text())
    rows = payload.get("universe") or []
    tickers: list[str] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if tier and str(row.get("universe_tier") or "").upper() != tier.upper():
            continue
        tickers.append(ticker)
    return tickers


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            close = row.get("close")
            day = str(row.get("date") or "")[:10]
            if not ticker or not day or close in (None, ""):
                continue
            panel[ticker].append({"date": day, "close": close})
    for rows in panel.values():
        rows.sort(key=lambda r: r["date"])
    return dict(panel)


def _write_md(path: Path, result: dict[str, Any], meta: dict[str, Any]) -> None:
    m = result["metrics"]
    lines = [
        "# Pool Equal-Weight Buy-Hold Baseline",
        "",
        "**Role:** north-star benchmark — the naive 'own the declared pool' experience that any timing/risk overlay must beat on risk-adjusted terms.",
        "",
        "**Honest limits:** conditional benchmark on TODAY's declared pool (survivorship/lookahead present); split-adjusted close, price-return only (dividends ignored); NOT an unbiased historical alpha claim.",
        "",
        f"- window: `{meta['start_date']}` -> `{meta['end_date'] or result['equity_curve'][-1]['date']}`",
        f"- tier filter: `{meta['tier'] or 'all'}`",
        f"- included tickers: `{len(result['included_tickers'])}`",
        f"- excluded (no price at start): `{result['excluded_tickers']}`",
        "",
        "| metric | value |",
        "|---|---:|",
        f"| total_return | {m.get('total_return')} |",
        f"| max_drawdown | {m.get('max_drawdown')} |",
        f"| return_over_maxdd | {m.get('return_over_maxdd')} |",
        f"| annualized_vol | {m.get('annualized_vol')} |",
        f"| worst_1d | {m.get('worst_1d')} |",
        f"| worst_5d | {m.get('worst_5d')} |",
        f"| n_days / exposure_days | {m.get('n_days')} |",
    ]
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    args = _parse_args()
    tickers = _load_universe(Path(args.universe), args.tier)
    panel = _load_panel(Path(args.panel))
    result = compute_equal_weight_buy_hold(
        panel=panel,
        tickers=tickers,
        start_date=args.start_date,
        end_date=args.end_date,
        initial_capital=args.initial_capital,
    )
    meta = {"start_date": args.start_date, "end_date": args.end_date, "tier": args.tier}
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "pool74_buy_hold_baseline.json").write_text(
        json.dumps({"meta": meta, **result}, indent=1)
    )
    _write_md(output_dir / "pool74_buy_hold_baseline.md", result, meta)
    print(json.dumps({"output_dir": str(output_dir), "metrics": result["metrics"],
                      "included": len(result["included_tickers"]),
                      "excluded": result["excluded_tickers"]}, indent=1))


if __name__ == "__main__":
    main()
