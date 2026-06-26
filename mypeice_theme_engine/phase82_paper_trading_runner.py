#!/usr/bin/env python3
"""
Phase 8.2 paper trading runner.

Runs one paper-only day for hybrid__vol20_basket50ma_dd10, appends CSV outputs,
and regenerates weekly/monthly review markdown. Live trading stays disabled.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

import yaml

from paper_trading_engine import PaperTradingSession, run_paper_day
from paper_trading_reports import (
    compute_graduation_verdict,
    generate_monthly_review,
    generate_weekly_review,
)
from paper_trading_state import (
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
    read_csv_rows,
    write_csv,
)


BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config" / "phase82_paper_trading_config.yaml"
STRATEGY_RULES_PATH = BASE_DIR / "config" / "strategy_rules.yaml"
BASKET_PATH = BASE_DIR / "config" / "basket_definitions.yaml"


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open() as handle:
        return yaml.safe_load(handle)


def load_strategy_rules(strategy_name: str) -> dict[str, Any]:
    with STRATEGY_RULES_PATH.open() as handle:
        data = yaml.safe_load(handle)
    return data["strategies"][strategy_name]


def load_basket_tickers(basket_name: str) -> list[str]:
    with BASKET_PATH.open() as handle:
        data = yaml.safe_load(handle)
    return list(data["baskets"][basket_name]["tickers"])


def fetch_prices(
    tickers: list[str],
    benchmarks: list[str],
    start_date: date,
    target_date: date,
    warmup_days: int = 180,
) -> tuple[dict[str, dict[date, float]], dict[str, dict[date, float]]]:
    from data_loader import fetch_price_series

    all_prices = fetch_price_series(
        tickers + benchmarks,
        start=start_date,
        end=target_date,
        warmup_days=warmup_days,
    )
    ticker_prices = {ticker: all_prices.get(ticker, {}) for ticker in tickers}
    benchmark_prices = {ticker: all_prices.get(ticker, {}) for ticker in benchmarks}
    return ticker_prices, benchmark_prices


def engine_config_from_config(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "tc_bps": config["transaction_costs"]["tc_bps"],
        "slip_bps": config["transaction_costs"]["slip_bps"],
        "exposure_jump_threshold_pp": config["risk_controls"][
            "exposure_jump_threshold_pp"
        ],
        "weight_sum_tolerance": config["risk_controls"]["weight_sum_tolerance"],
    }


def _row_dates(path: Path) -> list[date]:
    return [
        date.fromisoformat(row.date)
        for row in read_csv_rows(path, DailyPaperStateRow)
        if row.date
    ]


def rebuild_session_from_csv(
    state_path: Path,
    config: dict[str, Any],
    tickers: list[str],
    benchmarks: list[str],
    strategy_rules: dict[str, Any],
    all_ticker_prices: dict[str, dict[date, float]],
    all_benchmark_prices: dict[str, dict[date, float]],
) -> PaperTradingSession:
    session = PaperTradingSession.new(
        initial_paper_nav=float(config["paper_portfolio"]["initial_notional"])
    )
    strategy_name = config["primary_strategy"]["name"]
    engine_config = engine_config_from_config(config)

    for current_date in _row_dates(state_path):
        ticker_prices = {
            ticker: all_ticker_prices.get(ticker, {})[current_date]
            for ticker in tickers
            if current_date in all_ticker_prices.get(ticker, {})
        }
        benchmark_prices = {
            benchmark: all_benchmark_prices.get(benchmark, {})[current_date]
            for benchmark in benchmarks
            if current_date in all_benchmark_prices.get(benchmark, {})
        }
        if not ticker_prices:
            continue
        _, _, _, _, session = run_paper_day(
            today=current_date,
            ticker_prices=ticker_prices,
            benchmark_prices=benchmark_prices,
            session=session,
            tickers=tickers,
            strategy_rules=strategy_rules,
            strategy_name=strategy_name,
            config=engine_config,
        )
    return session


def _prices_for_day(
    price_data: dict[str, dict[date, float]], tickers: list[str], target_date: date
) -> dict[str, float]:
    return {
        ticker: price_data.get(ticker, {})[target_date]
        for ticker in tickers
        if target_date in price_data.get(ticker, {})
    }


def _write_reports(
    config: dict[str, Any],
    target_date: date,
    state_path: Path,
    pnl_path: Path,
    risk_path: Path,
) -> str:
    all_state = read_csv_rows(state_path, DailyPaperStateRow)
    all_pnl = read_csv_rows(pnl_path, DailyPaperPnLRow)
    all_risk = read_csv_rows(risk_path, RiskEventRow)

    week_start = target_date - timedelta(days=target_date.weekday())
    week_end = week_start + timedelta(days=4)
    weekly_review = generate_weekly_review(
        all_state, all_pnl, all_risk, week_start, week_end
    )
    monthly_review = generate_monthly_review(
        all_state, all_pnl, all_risk, target_date.replace(day=1)
    )

    weekly_path = BASE_DIR / config["outputs"]["weekly_review"]
    monthly_path = BASE_DIR / config["outputs"]["monthly_review"]
    weekly_path.parent.mkdir(parents=True, exist_ok=True)
    weekly_path.write_text(weekly_review)
    monthly_path.write_text(monthly_review)
    return compute_graduation_verdict(all_state, all_pnl, all_risk)


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 8.2 paper trading runner")
    parser.add_argument(
        "--date",
        default=date.today().isoformat(),
        help="Trading date as YYYY-MM-DD; default is today.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Compute outputs without writing files."
    )
    args = parser.parse_args()
    target_date = date.fromisoformat(args.date)

    config = load_config()
    if config.get("live_trading_enabled", False):
        raise RuntimeError("live_trading_enabled must remain false for Phase 8.2")
    if config.get("broker_connection") not in (None, "none", "NONE"):
        raise RuntimeError("broker_connection must remain none for Phase 8.2")

    strategy_name = config["primary_strategy"]["name"]
    strategy_rules = load_strategy_rules(strategy_name)
    tickers = load_basket_tickers(config["basket"])
    benchmarks = list(config["benchmarks"])
    state_path = BASE_DIR / config["outputs"]["daily_paper_state"]
    order_path = BASE_DIR / config["outputs"]["daily_paper_orders"]
    pnl_path = BASE_DIR / config["outputs"]["daily_paper_pnl"]
    risk_path = BASE_DIR / config["outputs"]["risk_event_log"]

    historical_dates = _row_dates(state_path)
    start_date = min(historical_dates) if historical_dates else target_date
    warmup_days = int(config.get("data", {}).get("warmup_days", 180))
    all_ticker_prices, all_benchmark_prices = fetch_prices(
        tickers, benchmarks, start_date, target_date, warmup_days=warmup_days
    )
    session = rebuild_session_from_csv(
        state_path,
        config,
        tickers,
        benchmarks,
        strategy_rules,
        all_ticker_prices,
        all_benchmark_prices,
    )

    today_ticker_prices = _prices_for_day(all_ticker_prices, tickers, target_date)
    today_benchmark_prices = _prices_for_day(
        all_benchmark_prices, benchmarks, target_date
    )
    state_row, order_rows, pnl_row, risk_events, _ = run_paper_day(
        today=target_date,
        ticker_prices=today_ticker_prices,
        benchmark_prices=today_benchmark_prices,
        session=session,
        tickers=tickers,
        strategy_rules=strategy_rules,
        strategy_name=strategy_name,
        config=engine_config_from_config(config),
    )

    print(
        "[Phase 8.2] "
        f"{target_date.isoformat()} | LIVE TRADING: DISABLED | "
        f"risk_state={state_row.risk_state} | exposure={state_row.target_exposure:.2f} | "
        f"blocked={state_row.orders_blocked}"
    )
    print(
        f"paper_nav={pnl_row.paper_nav:.2f} | "
        f"daily_return={pnl_row.paper_daily_return_pct:.3f}% | "
        f"drawdown={state_row.paper_drawdown_pct:.2f}%"
    )
    if risk_events:
        print("risk_events=" + ",".join(event.event_type for event in risk_events))

    if args.dry_run:
        print("[dry-run] No files written.")
        return

    write_csv([state_row], state_path)
    write_csv(order_rows, order_path)
    write_csv([pnl_row], pnl_path)
    if risk_events:
        write_csv(risk_events, risk_path)
    else:
        write_csv([], risk_path)

    verdict = _write_reports(config, target_date, state_path, pnl_path, risk_path)
    print(f"graduation_verdict={verdict}")
    print(f"wrote={state_path.name},{order_path.name},{pnl_path.name}")


if __name__ == "__main__":
    main()
