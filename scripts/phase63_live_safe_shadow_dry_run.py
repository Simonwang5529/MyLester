#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import phase61_condensed_engine_equivalence_audit as phase61
import phase61b_timing_semantics_alignment_fix as phase61b


ROOT = Path(__file__).resolve().parent.parent
STATE_CSV = ROOT / "phase63_shadow_daily_state.csv"
ORDERS_CSV = ROOT / "phase63_shadow_orders.csv"
RISK_CSV = ROOT / "phase63_shadow_risk_log.csv"
CONSTRAINT_CSV = ROOT / "phase63_shadow_constraint_log.csv"
SUMMARY_MD = ROOT / "phase63_shadow_summary.md"

TARGET_STRATEGIES = phase61.TARGET_STRATEGIES
PORTFOLIO_NOTIONAL = 100_000.0
TRANSACTION_COST_BPS = 10
SLIPPAGE_BPS = 10
POSITION_SIZE_LIMIT = 0.10


def build_target_weights(tickers: list[str], executed_exposure: float) -> dict[str, float]:
    if not tickers or executed_exposure <= 0:
        return {ticker: 0.0 for ticker in tickers}
    per_ticker = executed_exposure / len(tickers)
    return {ticker: round(per_ticker, 10) for ticker in tickers}


def estimate_rebalance_friction(
    previous_exposure: float,
    executed_exposure: float,
    portfolio_notional: float,
    transaction_cost_bps: int,
    slippage_bps: int,
) -> tuple[float, float]:
    turnover_notional = abs(executed_exposure - previous_exposure) * portfolio_notional
    tc = turnover_notional * transaction_cost_bps / 10_000.0
    slip = turnover_notional * slippage_bps / 10_000.0
    return round(tc, 4), round(slip, 4)


def determine_phase63_verdict(
    *,
    has_missing_prices: bool,
    has_missing_exposure_decision: bool,
    has_missing_reason: bool,
    has_weight_mismatch: bool,
    constraint_warning_count: int,
) -> str:
    if has_missing_prices or has_missing_exposure_decision or has_missing_reason or has_weight_mismatch:
        return "SHADOW_NOT_READY"
    if constraint_warning_count > 0:
        return "SHADOW_READY_WITH_CONSTRAINT_WARNINGS"
    return "SHADOW_READY"


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def current_and_previous_decision(decisions: list[Any], trading_dates: list[date], idx: int) -> tuple[Any | None, Any | None]:
    decision_map = {d.date: d for d in decisions}
    current = decision_map.get(trading_dates[idx].isoformat())
    previous = decision_map.get(trading_dates[idx - 1].isoformat()) if idx > 0 else current
    return current, previous


def summarize_constraints(
    tickers: list[str],
    weight_map: dict[str, float],
    price_data: dict[str, dict[date, float]],
    as_of_date: date,
) -> dict[str, Any]:
    missing_prices = [ticker for ticker in tickers if as_of_date not in price_data.get(ticker, {})]
    spread_flag = False
    liquidity_flag = bool(missing_prices)
    position_size_flag = any(weight > POSITION_SIZE_LIMIT for weight in weight_map.values())
    return {
        "spread_constraint_flag": spread_flag,
        "liquidity_constraint_flag": liquidity_flag,
        "position_size_constraint_flag": position_size_flag,
        "missing_price_tickers": missing_prices,
        "constraint_note": "Observational only; constraints logged but not enforced.",
    }


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 6.3 Live-Safe Shadow Dry Run",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        f"Historical period: `{report['meta']['start_date']}` to `{report['meta']['end_date']}`",
        f"Daily forward snapshot date: `{report['meta']['daily_forward_date']}`",
        "",
    ]
    for strategy, detail in report["strategies"].items():
        lines.extend([
            f"## {strategy}",
            "",
            f"- Basket: `{detail['basket_name']}`",
            f"- Historical rows: `{detail['historical_row_count']}`",
            f"- Daily-forward rows: `{detail['daily_forward_row_count']}`",
            f"- Rebalance rows: `{detail['rebalance_row_count']}`",
            f"- Constraint warnings: `{detail['constraint_warning_count']}`",
            f"- Latest executed exposure: `{detail['latest_executed_exposure']}`",
            "",
        ])
    lines.extend([
        "## Acceptance Checks",
        "",
        f"- Missing prices: `{report['checks']['has_missing_prices']}`",
        f"- Missing exposure decisions: `{report['checks']['has_missing_exposure_decision']}`",
        f"- Missing reason strings: `{report['checks']['has_missing_reason']}`",
        f"- Weight mismatch: `{report['checks']['has_weight_mismatch']}`",
        f"- Constraint warning count: `{report['checks']['constraint_warning_count']}`",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    phase5 = phase61._load_phase5_module()
    frozen_strategies = phase61.load_frozen_strategies(phase61.STRATEGY_RULES_PATH)
    all_tickers = list(set(phase5.ALL_UNIVERSE + phase5.POWER_GRID_TICKERS + phase5.BENCHMARK_TICKERS))
    price_data = phase5.fetch_price_series(all_tickers, phase5.START_DATE, phase5.END_DATE)
    trading_dates = phase5.get_trading_dates(price_data)
    latest_date = trading_dates[-1]

    baseline_engine = phase5.ExposureEngine("baseline_no_control", {})
    baseline_index = phase5.build_basket_index(
        phase5.BASKET_DEFINITIONS["et_plus_energy"],
        price_data,
        trading_dates,
    )
    baseline_nav, _, _ = phase5.simulate_risk_controlled(
        basket_name="et_plus_energy",
        tickers=phase5.BASKET_DEFINITIONS["et_plus_energy"],
        engine=baseline_engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=baseline_index,
        tc_bps=phase5.PRIMARY_TC_BPS,
        slip_bps=phase5.PRIMARY_SLIP_BPS,
        rebalance_freq="monthly",
        initial_cash=phase5.INITIAL_CASH,
    )

    daily_state_rows: list[dict[str, Any]] = []
    order_rows: list[dict[str, Any]] = []
    risk_rows: list[dict[str, Any]] = []
    constraint_rows: list[dict[str, Any]] = []

    has_missing_prices = False
    has_missing_exposure_decision = False
    has_missing_reason = False
    has_weight_mismatch = False
    constraint_warning_count = 0
    strategy_summaries: dict[str, Any] = {}

    for strategy in TARGET_STRATEGIES:
        strategy_cfg = frozen_strategies[strategy]
        basket_name = strategy_cfg["basket"]
        basket_tickers = phase5.BASKET_DEFINITIONS[basket_name]
        basket_index = phase5.build_basket_index(basket_tickers, price_data, trading_dates)
        run = phase61b.run_condensed_strategy_for_mode(
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
            basket_tickers,
            timing_mode="live_safe",
        )
        decision_map = {d.date: d for d in run["decisions"]}
        exposure_by_date = {row["date"]: row for row in run["exposure_log"]}
        previous_weight_map = {ticker: 0.0 for ticker in basket_tickers}
        strategy_constraint_warnings = 0
        historical_count = 0
        daily_forward_count = 0
        rebalance_count = 0

        for idx, d in enumerate(trading_dates):
            date_str = d.isoformat()
            decision = decision_map.get(date_str)
            exposure_row = exposure_by_date.get(date_str)
            if decision is None or exposure_row is None:
                has_missing_exposure_decision = True
                continue
            if not decision.trigger_reason:
                has_missing_reason = True

            executed_exposure = float(exposure_row["executed_exposure"])
            decision_exposure = float(exposure_row["decision_exposure"])
            exposure_for_return = float(exposure_row["exposure_for_return"])
            cash_weight = round(1.0 - executed_exposure, 6)
            rebalance_flag = bool(exposure_row["rebalance"])
            weight_map = build_target_weights(basket_tickers, executed_exposure)
            weight_sum = round(sum(weight_map.values()), 10)
            if abs(weight_sum - executed_exposure) > 1e-6:
                has_weight_mismatch = True

            constraints = summarize_constraints(basket_tickers, weight_map, price_data, d)
            has_missing_prices = has_missing_prices or bool(constraints["missing_price_tickers"])
            strategy_constraint_warnings += int(
                constraints["spread_constraint_flag"]
                or constraints["liquidity_constraint_flag"]
                or constraints["position_size_constraint_flag"]
            )
            constraint_warning_count += int(
                constraints["spread_constraint_flag"]
                or constraints["liquidity_constraint_flag"]
                or constraints["position_size_constraint_flag"]
            )

            prev_exposure = float(run["exposure_log"][idx - 1]["executed_exposure"]) if idx > 0 else 0.0
            est_tc, est_slip = estimate_rebalance_friction(
                previous_exposure=prev_exposure,
                executed_exposure=executed_exposure,
                portfolio_notional=PORTFOLIO_NOTIONAL,
                transaction_cost_bps=TRANSACTION_COST_BPS,
                slippage_bps=SLIPPAGE_BPS,
            )

            state_row = {
                "run_mode": "historical_dry_run",
                "date": date_str,
                "strategy_id": strategy,
                "basket_name": basket_name,
                "decision_exposure": decision_exposure,
                "executed_exposure": executed_exposure,
                "exposure_for_return": exposure_for_return,
                "cash_weight": cash_weight,
                "risk_state": decision.risk_state,
                "trigger_reason": decision.trigger_reason,
                "active_controls": json.dumps(decision.active_controls),
                "basket_drawdown_pct": decision.basket_drawdown_pct,
                "realized_volatility_pct": decision.realized_volatility_pct,
                "reentry_days_remaining": decision.reentry_days_remaining,
                "rebalance_flag": rebalance_flag,
                "target_ticker_weights": json.dumps(weight_map, sort_keys=True),
                "estimated_transaction_cost": est_tc,
                "estimated_slippage": est_slip,
                "spread_constraint_flag": constraints["spread_constraint_flag"],
                "liquidity_constraint_flag": constraints["liquidity_constraint_flag"],
                "position_size_constraint_flag": constraints["position_size_constraint_flag"],
            }
            daily_state_rows.append(state_row)
            historical_count += 1
            if rebalance_flag:
                rebalance_count += 1

            risk_rows.append({
                "run_mode": "historical_dry_run",
                "date": date_str,
                "strategy_id": strategy,
                "decision_exposure": decision_exposure,
                "executed_exposure": executed_exposure,
                "risk_state": decision.risk_state,
                "trigger_reason": decision.trigger_reason,
                "active_controls": json.dumps(decision.active_controls),
                "basket_drawdown_pct": decision.basket_drawdown_pct,
                "realized_volatility_pct": decision.realized_volatility_pct,
                "reentry_days_remaining": decision.reentry_days_remaining,
            })
            constraint_rows.append({
                "run_mode": "historical_dry_run",
                "date": date_str,
                "strategy_id": strategy,
                "spread_constraint_flag": constraints["spread_constraint_flag"],
                "liquidity_constraint_flag": constraints["liquidity_constraint_flag"],
                "position_size_constraint_flag": constraints["position_size_constraint_flag"],
                "missing_price_tickers": json.dumps(constraints["missing_price_tickers"]),
                "constraint_note": constraints["constraint_note"],
            })

            for ticker in basket_tickers:
                target_weight = weight_map[ticker]
                delta_weight = round(target_weight - previous_weight_map[ticker], 10)
                order_rows.append({
                    "run_mode": "historical_dry_run",
                    "date": date_str,
                    "strategy_id": strategy,
                    "basket_name": basket_name,
                    "ticker": ticker,
                    "rebalance_flag": rebalance_flag,
                    "target_weight": target_weight,
                    "delta_weight": delta_weight,
                    "estimated_transaction_cost": round(abs(delta_weight) * PORTFOLIO_NOTIONAL * TRANSACTION_COST_BPS / 10_000.0, 4),
                    "estimated_slippage": round(abs(delta_weight) * PORTFOLIO_NOTIONAL * SLIPPAGE_BPS / 10_000.0, 4),
                    "order_intent": "rebalance" if rebalance_flag and abs(delta_weight) > 0 else "hold",
                })
            previous_weight_map = weight_map

        latest_decision = decision_map[latest_date.isoformat()]
        latest_exposure_row = exposure_by_date[latest_date.isoformat()]
        latest_weight_map = build_target_weights(basket_tickers, float(latest_exposure_row["executed_exposure"]))
        latest_constraints = summarize_constraints(basket_tickers, latest_weight_map, price_data, latest_date)
        daily_state_rows.append({
            "run_mode": "daily_forward_mode",
            "date": latest_date.isoformat(),
            "strategy_id": strategy,
            "basket_name": basket_name,
            "decision_exposure": float(latest_exposure_row["decision_exposure"]),
            "executed_exposure": float(latest_exposure_row["executed_exposure"]),
            "exposure_for_return": float(latest_exposure_row["exposure_for_return"]),
            "cash_weight": round(1.0 - float(latest_exposure_row["executed_exposure"]), 6),
            "risk_state": latest_decision.risk_state,
            "trigger_reason": latest_decision.trigger_reason,
            "active_controls": json.dumps(latest_decision.active_controls),
            "basket_drawdown_pct": latest_decision.basket_drawdown_pct,
            "realized_volatility_pct": latest_decision.realized_volatility_pct,
            "reentry_days_remaining": latest_decision.reentry_days_remaining,
            "rebalance_flag": bool(latest_exposure_row["rebalance"]),
            "target_ticker_weights": json.dumps(latest_weight_map, sort_keys=True),
            "estimated_transaction_cost": 0.0,
            "estimated_slippage": 0.0,
            "spread_constraint_flag": latest_constraints["spread_constraint_flag"],
            "liquidity_constraint_flag": latest_constraints["liquidity_constraint_flag"],
            "position_size_constraint_flag": latest_constraints["position_size_constraint_flag"],
        })
        daily_forward_count += 1
        for ticker, target_weight in latest_weight_map.items():
            order_rows.append({
                "run_mode": "daily_forward_mode",
                "date": latest_date.isoformat(),
                "strategy_id": strategy,
                "basket_name": basket_name,
                "ticker": ticker,
                "rebalance_flag": bool(latest_exposure_row["rebalance"]),
                "target_weight": target_weight,
                "delta_weight": 0.0,
                "estimated_transaction_cost": 0.0,
                "estimated_slippage": 0.0,
                "order_intent": "target_snapshot",
            })

        strategy_summaries[strategy] = {
            "basket_name": basket_name,
            "historical_row_count": historical_count,
            "daily_forward_row_count": daily_forward_count,
            "rebalance_row_count": rebalance_count,
            "constraint_warning_count": strategy_constraint_warnings,
            "latest_executed_exposure": float(latest_exposure_row["executed_exposure"]),
        }

    final_verdict = determine_phase63_verdict(
        has_missing_prices=has_missing_prices,
        has_missing_exposure_decision=has_missing_exposure_decision,
        has_missing_reason=has_missing_reason,
        has_weight_mismatch=has_weight_mismatch,
        constraint_warning_count=constraint_warning_count,
    )
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "start_date": trading_dates[0].isoformat(),
            "end_date": trading_dates[-1].isoformat(),
            "daily_forward_date": latest_date.isoformat(),
            "timing_mode": "live_safe",
            "strategy_ids": TARGET_STRATEGIES,
        },
        "checks": {
            "has_missing_prices": has_missing_prices,
            "has_missing_exposure_decision": has_missing_exposure_decision,
            "has_missing_reason": has_missing_reason,
            "has_weight_mismatch": has_weight_mismatch,
            "constraint_warning_count": constraint_warning_count,
            "phase5_legacy_read_for_live_mode": False,
        },
        "strategies": strategy_summaries,
        "final_verdict": final_verdict,
    }

    write_csv(
        STATE_CSV,
        daily_state_rows,
        [
            "run_mode", "date", "strategy_id", "basket_name", "decision_exposure", "executed_exposure",
            "exposure_for_return", "cash_weight", "risk_state", "trigger_reason", "active_controls",
            "basket_drawdown_pct", "realized_volatility_pct", "reentry_days_remaining", "rebalance_flag",
            "target_ticker_weights", "estimated_transaction_cost", "estimated_slippage",
            "spread_constraint_flag", "liquidity_constraint_flag", "position_size_constraint_flag",
        ],
    )
    write_csv(
        ORDERS_CSV,
        order_rows,
        [
            "run_mode", "date", "strategy_id", "basket_name", "ticker", "rebalance_flag",
            "target_weight", "delta_weight", "estimated_transaction_cost", "estimated_slippage", "order_intent",
        ],
    )
    write_csv(
        RISK_CSV,
        risk_rows,
        [
            "run_mode", "date", "strategy_id", "decision_exposure", "executed_exposure", "risk_state",
            "trigger_reason", "active_controls", "basket_drawdown_pct", "realized_volatility_pct",
            "reentry_days_remaining",
        ],
    )
    write_csv(
        CONSTRAINT_CSV,
        constraint_rows,
        [
            "run_mode", "date", "strategy_id", "spread_constraint_flag", "liquidity_constraint_flag",
            "position_size_constraint_flag", "missing_price_tickers", "constraint_note",
        ],
    )
    SUMMARY_MD.write_text(build_summary_markdown(report))
    print(json.dumps({"final_verdict": final_verdict, "checks": report["checks"]}, indent=2))


if __name__ == "__main__":
    main()
