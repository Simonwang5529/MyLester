#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import phase61_condensed_engine_equivalence_audit as phase61
import phase63_live_safe_shadow_dry_run as phase63


ROOT = Path(__file__).resolve().parent.parent
STATE_CSV = ROOT / "phase64_shadow_monitoring_daily_state.csv"
ORDERS_CSV = ROOT / "phase64_shadow_monitoring_orders.csv"
RISK_CSV = ROOT / "phase64_shadow_monitoring_risk_log.csv"
CONSTRAINT_CSV = ROOT / "phase64_shadow_monitoring_constraint_log.csv"
SUMMARY_MD = ROOT / "phase64_shadow_monitoring_summary.md"

TIMING_MODE = "live_safe"
TARGET_STRATEGIES = [
    "hybrid__full_v2_aggressive",
    "hybrid__vol20_basket50ma_dd10",
]
PORTFOLIO_NOTIONAL = 100_000.0
TRANSACTION_COST_BPS = 10
SLIPPAGE_BPS = 10
POSITION_SIZE_LIMIT = 0.10
STALE_PRICE_DAYS = 3


STATE_FIELDS = [
    "run_id", "run_mode", "date", "strategy_id", "basket_name", "timing_mode",
    "decision_exposure", "executed_exposure", "exposure_for_return", "cash_weight",
    "risk_state", "trigger_reason", "active_controls", "basket_drawdown_pct",
    "realized_volatility_pct", "reentry_days_remaining", "rebalance_flag",
    "target_ticker_weights", "target_weight_sum", "target_weight_sum_check",
    "reason_string_check", "missing_price_flag", "stale_price_flag",
    "exposure_jump_flag", "risk_state_flip_flag", "spread_constraint_flag",
    "liquidity_constraint_flag", "position_size_constraint_flag", "daily_verdict",
    "estimated_transaction_cost", "estimated_slippage",
]
ORDER_FIELDS = [
    "run_id", "run_mode", "date", "strategy_id", "basket_name", "timing_mode",
    "ticker", "rebalance_flag", "target_weight", "delta_weight",
    "estimated_transaction_cost", "estimated_slippage", "order_intent",
]
RISK_FIELDS = [
    "run_id", "run_mode", "date", "strategy_id", "timing_mode",
    "decision_exposure", "executed_exposure", "risk_state", "previous_risk_state",
    "trigger_reason", "active_controls", "basket_drawdown_pct",
    "realized_volatility_pct", "reentry_days_remaining", "exposure_jump_flag",
    "risk_state_flip_flag", "reason_string_check", "daily_verdict",
]
CONSTRAINT_FIELDS = [
    "run_id", "run_mode", "date", "strategy_id", "timing_mode",
    "spread_constraint_flag", "liquidity_constraint_flag",
    "position_size_constraint_flag", "missing_price_flag", "stale_price_flag",
    "missing_price_tickers", "stale_price_tickers", "constraint_note",
]


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def get_trading_dates(price_data: dict[str, dict[date, float]], start: date, end: date) -> list[date]:
    ref = price_data.get("QQQ") or price_data.get("SPY") or {}
    return sorted(d for d in ref if start <= d <= end)


def append_rolling_csv(
    path: Path,
    rows: list[dict[str, Any]],
    fieldnames: list[str],
    *,
    dedupe_keys: list[str],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: list[dict[str, Any]] = []
    if path.exists():
        with path.open(newline="") as handle:
            existing = list(csv.DictReader(handle))

    def key(row: dict[str, Any]) -> tuple[str, ...]:
        return tuple(str(row.get(k, "")) for k in dedupe_keys)

    merged = {key(row): row for row in existing}
    for row in rows:
        merged[key(row)] = {field: row.get(field, "") for field in fieldnames}

    ordered = sorted(
        merged.values(),
        key=lambda row: (
            str(row.get("date", "")),
            str(row.get("strategy_id", "")),
            str(row.get("ticker", "")),
        ),
    )
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(ordered)


def determine_daily_verdict(
    *,
    missing_price_flag: bool,
    stale_price_flag: bool,
    exposure_jump_flag: bool,
    risk_state_flip_flag: bool,
    target_weight_sum_check: bool,
    reason_string_check: bool,
    constraint_warning: bool,
) -> str:
    if missing_price_flag or stale_price_flag or not target_weight_sum_check or not reason_string_check:
        return "SHADOW_BLOCKED"
    if exposure_jump_flag or risk_state_flip_flag or constraint_warning:
        return "SHADOW_OK_WITH_WARNINGS"
    return "SHADOW_OK"


def determine_final_30_day_verdict(checks: dict[str, Any]) -> str:
    unstable = (
        checks.get("missing_exposure_decisions", 0) > 0
        or checks.get("unexplained_exposure_changes", 0) > 0
        or checks.get("target_weight_sum_failures", 0) > 0
        or bool(checks.get("repeated_missing_or_stale_price_failures", False))
        or checks.get("daily_verdict_missing", 0) > 0
    )
    if unstable:
        return "SHADOW_UNSTABLE_REQUIRES_FIX"
    if checks.get("constraint_warnings", 0) > 0:
        return "SHADOW_STABLE_WITH_CONSTRAINT_WARNINGS"
    return "SHADOW_STABLE"


def latest_price_date(price_data: dict[str, dict[date, float]], ticker: str, as_of_date: date) -> date | None:
    dates = [d for d in price_data.get(ticker, {}) if d <= as_of_date]
    return max(dates) if dates else None


def summarize_constraints(
    tickers: list[str],
    weight_map: dict[str, float],
    price_data: dict[str, dict[date, float]],
    as_of_date: date,
) -> dict[str, Any]:
    missing: list[str] = []
    stale: list[str] = []
    for ticker in tickers:
        price_date = latest_price_date(price_data, ticker, as_of_date)
        if price_date is None:
            missing.append(ticker)
            continue
        if price_date != as_of_date and (as_of_date - price_date).days > STALE_PRICE_DAYS:
            stale.append(ticker)
    return {
        "spread_constraint_flag": False,
        "liquidity_constraint_flag": bool(missing or stale),
        "position_size_constraint_flag": any(weight > POSITION_SIZE_LIMIT for weight in weight_map.values()),
        "missing_price_tickers": missing,
        "stale_price_tickers": stale,
        "constraint_note": "Shadow-only monitor; constraints logged but no live orders are placed.",
    }


def target_weight_sum_check(weight_map: dict[str, float], executed_exposure: float) -> tuple[float, bool]:
    weight_sum = round(sum(weight_map.values()), 10)
    return weight_sum, abs(weight_sum - executed_exposure) <= 1e-6


def reason_string_check(reason: str | None) -> bool:
    normalized = (reason or "").strip()
    return bool(normalized) and normalized not in {"no_signal", "UNKNOWN"}


def compute_daily_return(nav_curve: list[tuple[date, float]], idx: int) -> float:
    if idx <= 0:
        return 0.0
    prev = nav_curve[idx - 1][1]
    curr = nav_curve[idx][1]
    if prev <= 0:
        return 0.0
    return curr / prev - 1.0


def build_weekly_summary(
    strategy_rows: list[dict[str, Any]],
    nav_curve: list[tuple[date, float]],
    selected_dates: list[date],
) -> dict[str, Any]:
    recent_dates = selected_dates[-5:]
    recent_date_set = {d.isoformat() for d in recent_dates}
    recent_rows = [row for row in strategy_rows if row["date"] in recent_date_set]
    nav_by_date = {d.isoformat(): value for d, value in nav_curve}
    daily_returns = []
    for d in recent_dates:
        idx = next((i for i, item in enumerate(nav_curve) if item[0] == d), None)
        if idx is not None:
            daily_returns.append((d.isoformat(), compute_daily_return(nav_curve, idx)))

    realized_return = 0.0
    if recent_dates:
        first_nav = nav_by_date.get(recent_dates[0].isoformat())
        last_nav = nav_by_date.get(recent_dates[-1].isoformat())
        if first_nav and last_nav:
            realized_return = last_nav / first_nav - 1.0

    worst = min(daily_returns, key=lambda item: item[1], default=("", 0.0))
    best = max(daily_returns, key=lambda item: item[1], default=("", 0.0))
    cost_drag = sum(
        float(row["estimated_transaction_cost"]) + float(row["estimated_slippage"])
        for row in recent_rows
    ) / PORTFOLIO_NOTIONAL
    return {
        "average_exposure": round(
            sum(float(row["executed_exposure"]) for row in recent_rows) / len(recent_rows), 6
        ) if recent_rows else None,
        "number_of_exposure_jumps": sum(str(row["exposure_jump_flag"]) == "True" for row in recent_rows),
        "number_of_risk_state_flips": sum(str(row["risk_state_flip_flag"]) == "True" for row in recent_rows),
        "number_of_constraint_warnings": sum(
            str(row.get("spread_constraint_flag")) == "True"
            or str(row.get("liquidity_constraint_flag")) == "True"
            or str(row.get("position_size_constraint_flag")) == "True"
            for row in recent_rows
        ),
        "realized_shadow_return": round(realized_return, 6),
        "estimated_cost_drag": round(cost_drag, 6),
        "worst_day": {"date": worst[0], "return": round(worst[1], 6)},
        "best_day": {"date": best[0], "return": round(best[1], 6)},
        "notes": "Weekly view uses the latest five monitored trading days.",
    }


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 6.4 Forward Shadow Monitoring",
        "",
        f"Daily verdict: `{report['daily_verdict']}`",
        f"Final 30-day verdict: `{report['final_30_day_verdict']}`",
        "",
        "## Scope",
        "",
        f"- Timing mode: `{report['meta']['timing_mode']}`",
        f"- Latest monitored date: `{report['meta']['latest_date']}`",
        f"- Monitor days: `{report['meta']['monitor_days']}`",
        f"- Strategies: `{', '.join(report['meta']['strategy_ids'])}`",
        f"- Live orders placed: `False`",
        f"- Phase5 legacy execution baseline used: `False`",
        "",
        "## 30-Day Acceptance Checks",
        "",
    ]
    for key, value in report["acceptance_checks"].items():
        lines.append(f"- {key}: `{value}`")
    lines.append("")
    lines.append("## Weekly Summary")
    lines.append("")
    for strategy, summary in report["weekly_summary"].items():
        lines.extend([
            f"### {strategy}",
            "",
            f"- average_exposure: `{summary['average_exposure']}`",
            f"- number_of_exposure_jumps: `{summary['number_of_exposure_jumps']}`",
            f"- number_of_risk_state_flips: `{summary['number_of_risk_state_flips']}`",
            f"- number_of_constraint_warnings: `{summary['number_of_constraint_warnings']}`",
            f"- realized_shadow_return: `{summary['realized_shadow_return']}`",
            f"- estimated_cost_drag: `{summary['estimated_cost_drag']}`",
            f"- worst_day: `{summary['worst_day']}`",
            f"- best_day: `{summary['best_day']}`",
            f"- notes: {summary['notes']}",
            "",
        ])
    return "\n".join(lines)


def build_monitor_rows(
    *,
    run_id: str,
    phase5: Any,
    frozen_strategies: dict[str, dict[str, Any]],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    monitor_days: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    selected_dates = trading_dates[-monitor_days:]
    state_rows: list[dict[str, Any]] = []
    order_rows: list[dict[str, Any]] = []
    risk_rows: list[dict[str, Any]] = []
    constraint_rows: list[dict[str, Any]] = []
    weekly_summary: dict[str, Any] = {}

    for strategy in TARGET_STRATEGIES:
        strategy_cfg = frozen_strategies[strategy]
        basket_name = strategy_cfg["basket"]
        basket_tickers = phase5.BASKET_DEFINITIONS[basket_name]
        basket_index = phase5.build_basket_index(basket_tickers, price_data, trading_dates)
        basket_returns = phase61.build_basket_returns_from_index(basket_index, trading_dates)
        rules = {
            key: value
            for key, value in strategy_cfg.items()
            if key not in {"phase", "basket", "rebalance_freq"}
        }
        decisions = phase61.compute_daily_risk_decisions(
            trading_dates=trading_dates,
            basket_returns=basket_returns,
            basket_index=basket_index,
            rules=rules,
        )
        nav_curve, _, exposure_log = phase61.simulate_basket(
            tickers=basket_tickers,
            price_data=price_data,
            trading_dates=trading_dates,
            decisions=decisions,
            tc_bps=TRANSACTION_COST_BPS,
            slip_bps=SLIPPAGE_BPS,
            rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
            initial_cash=PORTFOLIO_NOTIONAL,
            timing_mode=TIMING_MODE,
            strategy_id=strategy,
        )
        decision_map = {d.date: d for d in decisions}
        exposure_by_date = {row["date"]: row for row in exposure_log}
        previous_weights = {ticker: 0.0 for ticker in basket_tickers}

        for idx, d in enumerate(trading_dates):
            date_str = d.isoformat()
            exposure_row = exposure_by_date.get(date_str)
            if exposure_row is None:
                continue
            executed_exposure = float(exposure_row["executed_exposure"])
            if d not in selected_dates:
                previous_weights = phase63.build_target_weights(basket_tickers, executed_exposure)
                continue

            decision = decision_map.get(date_str)
            previous_exposure = float(exposure_log[idx - 1]["executed_exposure"]) if idx > 0 else 0.0
            previous_risk_state = str(exposure_log[idx - 1]["risk_state"]) if idx > 0 else str(exposure_row["risk_state"])
            target_weights = phase63.build_target_weights(basket_tickers, executed_exposure)
            weight_sum, weight_ok = target_weight_sum_check(target_weights, executed_exposure)
            reason = decision.trigger_reason if decision is not None else str(exposure_row.get("reason", "no_signal"))
            reason_ok = reason_string_check(reason)
            constraints = summarize_constraints(basket_tickers, target_weights, price_data, d)
            missing_price_flag = bool(constraints["missing_price_tickers"])
            stale_price_flag = bool(constraints["stale_price_tickers"])
            exposure_jump_flag = abs(executed_exposure - previous_exposure) > 0.25
            risk_state_flip_flag = str(exposure_row["risk_state"]) != previous_risk_state
            constraint_warning = bool(
                constraints["spread_constraint_flag"]
                or constraints["liquidity_constraint_flag"]
                or constraints["position_size_constraint_flag"]
            )
            daily_verdict = determine_daily_verdict(
                missing_price_flag=missing_price_flag,
                stale_price_flag=stale_price_flag,
                exposure_jump_flag=exposure_jump_flag,
                risk_state_flip_flag=risk_state_flip_flag,
                target_weight_sum_check=weight_ok,
                reason_string_check=reason_ok,
                constraint_warning=constraint_warning,
            )
            est_tc, est_slip = phase63.estimate_rebalance_friction(
                previous_exposure=previous_exposure,
                executed_exposure=executed_exposure,
                portfolio_notional=PORTFOLIO_NOTIONAL,
                transaction_cost_bps=TRANSACTION_COST_BPS,
                slippage_bps=SLIPPAGE_BPS,
            )
            state_row = {
                "run_id": run_id,
                "run_mode": "daily_shadow_monitor",
                "date": date_str,
                "strategy_id": strategy,
                "basket_name": basket_name,
                "timing_mode": TIMING_MODE,
                "decision_exposure": float(exposure_row["decision_exposure"]),
                "executed_exposure": executed_exposure,
                "exposure_for_return": float(exposure_row["exposure_for_return"]),
                "cash_weight": round(1.0 - executed_exposure, 6),
                "risk_state": str(exposure_row["risk_state"]),
                "trigger_reason": reason,
                "active_controls": json.dumps(decision.active_controls if decision is not None else []),
                "basket_drawdown_pct": decision.basket_drawdown_pct if decision is not None else "",
                "realized_volatility_pct": decision.realized_volatility_pct if decision is not None else "",
                "reentry_days_remaining": decision.reentry_days_remaining if decision is not None else "",
                "rebalance_flag": bool(exposure_row["rebalance"]),
                "target_ticker_weights": json.dumps(target_weights, sort_keys=True),
                "target_weight_sum": weight_sum,
                "target_weight_sum_check": weight_ok,
                "reason_string_check": reason_ok,
                "missing_price_flag": missing_price_flag,
                "stale_price_flag": stale_price_flag,
                "exposure_jump_flag": exposure_jump_flag,
                "risk_state_flip_flag": risk_state_flip_flag,
                "spread_constraint_flag": constraints["spread_constraint_flag"],
                "liquidity_constraint_flag": constraints["liquidity_constraint_flag"],
                "position_size_constraint_flag": constraints["position_size_constraint_flag"],
                "daily_verdict": daily_verdict,
                "estimated_transaction_cost": est_tc,
                "estimated_slippage": est_slip,
            }
            state_rows.append(state_row)
            risk_rows.append({
                "run_id": run_id,
                "run_mode": "daily_shadow_monitor",
                "date": date_str,
                "strategy_id": strategy,
                "timing_mode": TIMING_MODE,
                "decision_exposure": state_row["decision_exposure"],
                "executed_exposure": executed_exposure,
                "risk_state": state_row["risk_state"],
                "previous_risk_state": previous_risk_state,
                "trigger_reason": reason,
                "active_controls": state_row["active_controls"],
                "basket_drawdown_pct": state_row["basket_drawdown_pct"],
                "realized_volatility_pct": state_row["realized_volatility_pct"],
                "reentry_days_remaining": state_row["reentry_days_remaining"],
                "exposure_jump_flag": exposure_jump_flag,
                "risk_state_flip_flag": risk_state_flip_flag,
                "reason_string_check": reason_ok,
                "daily_verdict": daily_verdict,
            })
            constraint_rows.append({
                "run_id": run_id,
                "run_mode": "daily_shadow_monitor",
                "date": date_str,
                "strategy_id": strategy,
                "timing_mode": TIMING_MODE,
                "spread_constraint_flag": constraints["spread_constraint_flag"],
                "liquidity_constraint_flag": constraints["liquidity_constraint_flag"],
                "position_size_constraint_flag": constraints["position_size_constraint_flag"],
                "missing_price_flag": missing_price_flag,
                "stale_price_flag": stale_price_flag,
                "missing_price_tickers": json.dumps(constraints["missing_price_tickers"]),
                "stale_price_tickers": json.dumps(constraints["stale_price_tickers"]),
                "constraint_note": constraints["constraint_note"],
            })
            for ticker in basket_tickers:
                target_weight = target_weights[ticker]
                delta_weight = round(target_weight - previous_weights.get(ticker, 0.0), 10)
                order_rows.append({
                    "run_id": run_id,
                    "run_mode": "daily_shadow_monitor",
                    "date": date_str,
                    "strategy_id": strategy,
                    "basket_name": basket_name,
                    "timing_mode": TIMING_MODE,
                    "ticker": ticker,
                    "rebalance_flag": bool(exposure_row["rebalance"]),
                    "target_weight": target_weight,
                    "delta_weight": delta_weight,
                    "estimated_transaction_cost": round(abs(delta_weight) * PORTFOLIO_NOTIONAL * TRANSACTION_COST_BPS / 10_000.0, 4),
                    "estimated_slippage": round(abs(delta_weight) * PORTFOLIO_NOTIONAL * SLIPPAGE_BPS / 10_000.0, 4),
                    "order_intent": "shadow_rebalance" if bool(exposure_row["rebalance"]) and abs(delta_weight) > 0 else "shadow_hold",
                })
            previous_weights = target_weights

        strategy_state_rows = [row for row in state_rows if row["strategy_id"] == strategy]
        weekly_summary[strategy] = build_weekly_summary(strategy_state_rows, nav_curve, selected_dates)

    latest_date = selected_dates[-1].isoformat()
    latest_rows = [row for row in state_rows if row["date"] == latest_date]
    acceptance_checks = {
        "missing_exposure_decisions": sum(row["executed_exposure"] == "" for row in state_rows),
        "unexplained_exposure_changes": sum(row["exposure_jump_flag"] and not row["reason_string_check"] for row in state_rows),
        "target_weight_sum_failures": sum(not row["target_weight_sum_check"] for row in state_rows),
        "repeated_missing_or_stale_price_failures": sum(
            row["missing_price_flag"] or row["stale_price_flag"] for row in state_rows
        ) >= 2,
        "constraint_warnings": sum(
            row["spread_constraint_flag"] or row["liquidity_constraint_flag"] or row["position_size_constraint_flag"]
            for row in constraint_rows
        ),
        "daily_verdict_missing": sum(not row["daily_verdict"] for row in state_rows),
    }
    daily_verdict = "SHADOW_OK"
    if any(row["daily_verdict"] == "SHADOW_BLOCKED" for row in latest_rows):
        daily_verdict = "SHADOW_BLOCKED"
    elif any(row["daily_verdict"] == "SHADOW_OK_WITH_WARNINGS" for row in latest_rows):
        daily_verdict = "SHADOW_OK_WITH_WARNINGS"
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "run_id": run_id,
            "start_date": trading_dates[0].isoformat(),
            "end_date": trading_dates[-1].isoformat(),
            "latest_date": latest_date,
            "monitor_days": len(selected_dates),
            "timing_mode": TIMING_MODE,
            "strategy_ids": TARGET_STRATEGIES,
        },
        "daily_verdict": daily_verdict,
        "acceptance_checks": acceptance_checks,
        "weekly_summary": weekly_summary,
        "final_30_day_verdict": determine_final_30_day_verdict(acceptance_checks),
    }
    return state_rows, order_rows, risk_rows, constraint_rows, report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase 6.4 forward shadow monitoring")
    parser.add_argument("--start-date", type=parse_date, default=None)
    parser.add_argument("--end-date", type=parse_date, default=date.today())
    parser.add_argument("--monitor-days", type=int, default=30)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    phase5 = phase61._load_phase5_module()
    start = args.start_date or phase5.START_DATE
    end = args.end_date
    frozen_strategies = phase61.load_frozen_strategies(phase61.STRATEGY_RULES_PATH)
    frozen_available = [strategy for strategy in TARGET_STRATEGIES if strategy in frozen_strategies]
    if frozen_available != TARGET_STRATEGIES:
        raise RuntimeError(f"Frozen strategy registry mismatch: {frozen_available}")

    all_tickers = list(set(phase5.ALL_UNIVERSE + phase5.POWER_GRID_TICKERS + phase5.BENCHMARK_TICKERS))
    price_data = phase5.fetch_price_series(all_tickers, start, end)
    trading_dates = get_trading_dates(price_data, start, end)
    if not trading_dates:
        raise RuntimeError("No trading dates available for Phase 6.4 monitor")

    run_id = datetime.now().strftime("%Y%m%dT%H%M%S")
    state_rows, order_rows, risk_rows, constraint_rows, report = build_monitor_rows(
        run_id=run_id,
        phase5=phase5,
        frozen_strategies=frozen_strategies,
        price_data=price_data,
        trading_dates=trading_dates,
        monitor_days=args.monitor_days,
    )
    append_rolling_csv(STATE_CSV, state_rows, STATE_FIELDS, dedupe_keys=["date", "strategy_id"])
    append_rolling_csv(ORDERS_CSV, order_rows, ORDER_FIELDS, dedupe_keys=["date", "strategy_id", "ticker"])
    append_rolling_csv(RISK_CSV, risk_rows, RISK_FIELDS, dedupe_keys=["date", "strategy_id"])
    append_rolling_csv(CONSTRAINT_CSV, constraint_rows, CONSTRAINT_FIELDS, dedupe_keys=["date", "strategy_id"])
    SUMMARY_MD.write_text(build_summary_markdown(report))
    print(json.dumps({
        "daily_verdict": report["daily_verdict"],
        "final_30_day_verdict": report["final_30_day_verdict"],
        "latest_date": report["meta"]["latest_date"],
        "timing_mode": TIMING_MODE,
        "strategy_ids": TARGET_STRATEGIES,
    }, indent=2))


if __name__ == "__main__":
    main()
