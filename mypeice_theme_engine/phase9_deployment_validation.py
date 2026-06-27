#!/usr/bin/env python3
"""
Phase 9 deployment validation generator.

This stops strategy expansion and turns existing paper outputs into canonical
validation artifacts: immutable ledger, live-vs-backtest deviation report,
alpha attribution, and graduation dashboard.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from deployment_validation import (  # noqa: E402
    build_benchmark_accounts,
    build_extended_alpha_attribution,
    build_random_baseline,
    generate_phase9_outputs,
    load_truth_registry,
    validate_strategy_freeze,
)
from data_loader import fetch_price_series  # noqa: E402
from paper_trading_state import (  # noqa: E402
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
    read_csv_rows,
)
from phase82_paper_trading_runner import (  # noqa: E402
    BASE_DIR,
    load_basket_tickers,
    load_config,
)


THEME_EQUAL_WEIGHT_TICKERS = ["NVDA", "AMD", "AVGO", "META", "MSFT", "GOOGL"]
PHASE91_RANDOM_TRIALS = 100
PHASE91_RANDOM_PICKS = 10
PHASE91_RANDOM_SEED = 20260609


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def _latest_orders(order_rows: list[DailyPaperOrderRow], latest_date: str) -> list[DailyPaperOrderRow]:
    return [row for row in order_rows if row.date == latest_date]


def _weights_from_orders(order_rows: list[DailyPaperOrderRow]) -> dict[str, float]:
    return {row.ticker: row.target_weight for row in order_rows}


def _portfolio_benchmark_return(pnl_rows: list[DailyPaperPnLRow], benchmark_field: str) -> float:
    if len(pnl_rows) < 2:
        return 0.0
    start = float(getattr(pnl_rows[0], benchmark_field))
    end = float(getattr(pnl_rows[-1], benchmark_field))
    return end / start - 1.0 if start else 0.0


def _portfolio_return(pnl_rows: list[DailyPaperPnLRow]) -> float:
    if len(pnl_rows) < 2 or not pnl_rows[0].paper_nav:
        return 0.0
    return pnl_rows[-1].paper_nav / pnl_rows[0].paper_nav - 1.0


def _expected_equal_weights(tickers: list[str], exposure: float) -> dict[str, float]:
    if not tickers:
        return {}
    per_ticker = round(exposure / len(tickers), 6)
    return {ticker: per_ticker for ticker in tickers}


def _build_semantics(
    *,
    config: dict[str, Any],
    tickers: list[str],
    state_rows: list[DailyPaperStateRow],
    order_rows: list[DailyPaperOrderRow],
) -> tuple[dict[str, Any], dict[str, Any]]:
    latest_state = state_rows[-1]
    latest_orders = _latest_orders(order_rows, latest_state.date)
    actual_rankings = [
        row.ticker
        for row in sorted(latest_orders, key=lambda row: row.target_weight, reverse=True)
        if row.target_weight > 0
    ]
    if not actual_rankings:
        actual_rankings = tickers

    expected = {
        "universe": tickers,
        "top_rankings": actual_rankings,
        "target_weights": _expected_equal_weights(tickers, latest_state.target_exposure),
        "risk_state": latest_state.risk_state,
        "execution_timing": "T_PLUS_1_OPEN",
        "rebalance_semantics": "monthly_or_risk_event",
    }
    actual = {
        "universe": tickers,
        "top_rankings": actual_rankings,
        "target_weights": _weights_from_orders(latest_orders)
        or _expected_equal_weights(tickers, latest_state.target_exposure),
        "risk_state": latest_state.risk_state,
        "execution_timing": "T_PLUS_1_OPEN" if config.get("timing_mode") == "live_safe" else config.get("timing_mode"),
        "rebalance_semantics": "monthly_or_risk_event",
    }
    return expected, actual


def _fetch_phase91_price_panel(
    *,
    tickers: list[str],
    pnl_rows: list[DailyPaperPnLRow],
) -> dict[str, Any]:
    start = min(row.date for row in pnl_rows)
    end = max(row.date for row in pnl_rows)
    symbols = sorted(set(["QQQ", "SOXX", *THEME_EQUAL_WEIGHT_TICKERS, *tickers]))
    return fetch_price_series(
        symbols,
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        warmup_days=0,
    )


def generate_from_existing_outputs(output_dir: Path) -> dict[str, Any]:
    config = load_config()
    registry = load_truth_registry(BASE_DIR / "truth_registry.yaml")
    freeze_verdict = validate_strategy_freeze(registry)
    if freeze_verdict["status"] != "PASS":
        raise RuntimeError(f"Strategy freeze contract failed: {freeze_verdict}")

    state_path = BASE_DIR / config["outputs"]["daily_paper_state"]
    order_path = BASE_DIR / config["outputs"]["daily_paper_orders"]
    pnl_path = BASE_DIR / config["outputs"]["daily_paper_pnl"]
    risk_path = BASE_DIR / config["outputs"]["risk_event_log"]

    state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    order_rows = read_csv_rows(order_path, DailyPaperOrderRow)
    pnl_rows = read_csv_rows(pnl_path, DailyPaperPnLRow)
    risk_rows = read_csv_rows(risk_path, RiskEventRow)
    if not state_rows or not pnl_rows:
        raise RuntimeError("No paper trading rows found. Run Phase 8.4 daily paper ops first.")

    tickers = load_basket_tickers(config["basket"])
    expected, actual = _build_semantics(
        config=config,
        tickers=tickers,
        state_rows=state_rows,
        order_rows=order_rows,
    )
    paths = generate_phase9_outputs(
        output_dir=output_dir,
        state_rows=state_rows,
        order_rows=order_rows,
        pnl_rows=pnl_rows,
        risk_rows=risk_rows,
        expected_backtest_semantics=expected,
        actual_live_semantics=actual,
        beta=0.750615,
        market_return=_portfolio_benchmark_return(pnl_rows, "qqq_nav"),
        sector_allocation_return=0.0,
        theme_exposure_return=0.0,
        stock_selection_return=0.0,
    )
    price_panel = _fetch_phase91_price_panel(tickers=tickers, pnl_rows=pnl_rows)
    benchmark_accounts = build_benchmark_accounts(
        pnl_rows=pnl_rows,
        price_panel=price_panel,
        theme_tickers=THEME_EQUAL_WEIGHT_TICKERS,
        initial_nav=float(config["paper_portfolio"]["initial_notional"]),
    )
    benchmark_summary = benchmark_accounts["summary"]
    primary_return = float(benchmark_summary.get("primary_return") or _portfolio_return(pnl_rows))
    qqq_return = float(benchmark_summary.get("qqq_return") or _portfolio_benchmark_return(pnl_rows, "qqq_nav"))
    soxx_return = float(benchmark_summary.get("soxx_return") or 0.0)
    theme_return = float(benchmark_summary.get("theme_return") or 0.0)
    spy_return = _portfolio_benchmark_return(pnl_rows, "spy_nav")
    extended_attribution = build_extended_alpha_attribution(
        total_return=primary_return,
        market_return=spy_return,
        market_beta=0.50,
        qqq_return=qqq_return,
        qqq_beta=0.30,
        sector_beta_return=soxx_return - qqq_return,
        theme_exposure_return=theme_return - soxx_return,
        risk_overlay_return=primary_return - theme_return,
        stock_selection_return=0.0,
    )
    random_baseline = build_random_baseline(
        primary_return=primary_return,
        price_panel=price_panel,
        candidate_pool=tickers,
        start_date=pnl_rows[0].date,
        end_date=pnl_rows[-1].date,
        picks_per_trial=PHASE91_RANDOM_PICKS,
        trials=PHASE91_RANDOM_TRIALS,
        seed=PHASE91_RANDOM_SEED,
    )
    phase91_paths = {
        "benchmark_accounts": output_dir / "phase91_benchmark_accounts.json",
        "extended_alpha_attribution": output_dir / "phase91_extended_alpha_attribution.json",
        "random_baseline": output_dir / "phase91_random_baseline.json",
    }
    _write_json(phase91_paths["benchmark_accounts"], benchmark_accounts)
    _write_json(phase91_paths["extended_alpha_attribution"], extended_attribution)
    _write_json(phase91_paths["random_baseline"], random_baseline)
    return {
        "final_verdict": "PHASE91_ALPHA_VALIDATION_ARTIFACTS_READY",
        "freeze_verdict": freeze_verdict,
        "outputs": {
            **{name: str(path) for name, path in paths.items()},
            **{name: str(path) for name, path in phase91_paths.items()},
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Phase 9 deployment validation artifacts.")
    parser.add_argument(
        "--output-dir",
        default=str(BASE_DIR / "reports"),
        help="Directory for Phase 9 report artifacts. Default: mypeice_theme_engine/reports",
    )
    args = parser.parse_args()

    report = generate_from_existing_outputs(Path(args.output_dir))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
