from __future__ import annotations
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

# ---------------------------------------------------------------------------
# Architecture constraint: forbidden inputs to risk engine
# ---------------------------------------------------------------------------
# FORBIDDEN: strategy_pnl, cumulative_return, portfolio_nav,
#            realized_strategy_performance
# ALLOWED:   basket_returns, basket_index, basket_drawdown,
#            realized_volatility, moving_averages, benchmark_prices
# ---------------------------------------------------------------------------


@dataclass
class DailyRiskDecision:
    date: str
    target_exposure: float       # The actionable signal. Use this, not risk_state.
    risk_state: str              # Human label only: FULL / REDUCED / CASH / REENTRY
    trigger_reason: str
    active_controls: list[str]
    basket_drawdown_pct: float   # From basket index peak — NOT portfolio peak
    realized_volatility_pct: float
    reentry_days_remaining: int


def annualized_vol_from_daily(daily_returns: list[float]) -> float:
    n = len(daily_returns)
    if n < 2:
        return 0.0
    mean = sum(daily_returns) / n
    variance = sum((r - mean) ** 2 for r in daily_returns) / (n - 1)
    return math.sqrt(variance * 252)


def rolling_mean(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def peak_to_date_drawdown(index_values: list[float]) -> float:
    """Drawdown from peak as fraction. e.g. -0.15 means -15%."""
    if not index_values:
        return 0.0
    peak = max(index_values)
    current = index_values[-1]
    if peak <= 0:
        return 0.0
    return (current - peak) / peak


def compute_daily_risk_decisions(
    trading_dates: list[date],
    basket_returns: dict[date, float],
    basket_index: dict[date, float],
    rules: dict[str, Any],
    benchmark_prices: dict[str, dict[date, float]] | None = None,
) -> list[DailyRiskDecision]:
    """
    Compute DailyRiskDecision for each trading date.

    ALLOWED inputs: basket_returns, basket_index, basket_drawdown,
                    realized_volatility, moving_averages, benchmark_prices
    FORBIDDEN inputs: strategy_pnl, cumulative_return, portfolio_nav,
                      realized_strategy_performance
    """
    decisions: list[DailyRiskDecision] = []
    days_since_dd_trigger = 0

    for i, d in enumerate(trading_dates):
        # Build rolling histories up to and including today
        basket_price_list = [
            basket_index[trading_dates[j]]
            for j in range(i + 1)
            if trading_dates[j] in basket_index
        ]
        basket_ret_list = [
            basket_returns[trading_dates[j]]
            for j in range(1, i + 1)
            if trading_dates[j] in basket_returns
        ]

        exposure = 1.0
        reasons: list[str] = []
        active_controls: list[str] = []

        # --- 1. Volatility targeting ---
        if "vol_target" in rules:
            vol_window = rules.get("vol_window", 20)
            vol_target = rules["vol_target"]
            if len(basket_ret_list) >= vol_window:
                realized = annualized_vol_from_daily(basket_ret_list[-vol_window:])
                if realized > 0:
                    vol_exp = min(1.0, vol_target / realized)
                    if vol_exp < exposure:
                        exposure = vol_exp
                        reasons.append(
                            f"vol_target:{vol_target:.0%} real:{realized:.1%} exp:{vol_exp:.2f}"
                        )
                        active_controls.append("vol_target")

        # --- 2. Trend/MA filter ---
        if "trend_filter" in rules:
            signal = rules["trend_filter"]
            on_fail = rules.get("on_fail_exposure", 0.0)
            triggered = False

            if signal == "basket_gt_20ma":
                ma = rolling_mean(basket_price_list, 20)
                if ma is not None and basket_price_list[-1] < ma:
                    triggered = True
                    reasons.append(f"basket<20MA({ma:.1f})")
            elif signal == "basket_gt_50ma":
                ma = rolling_mean(basket_price_list, 50)
                if ma is not None and basket_price_list[-1] < ma:
                    triggered = True
                    reasons.append(f"basket<50MA({ma:.1f})")
            elif signal == "qqq_gt_50ma" and benchmark_prices and "QQQ" in benchmark_prices:
                qqq = [
                    benchmark_prices["QQQ"][trading_dates[j]]
                    for j in range(i + 1)
                    if trading_dates[j] in benchmark_prices["QQQ"]
                ]
                ma = rolling_mean(qqq, 50)
                if ma is not None and qqq[-1] < ma:
                    triggered = True
                    reasons.append(f"QQQ<50MA({ma:.1f})")
            elif signal == "spy_gt_50ma" and benchmark_prices and "SPY" in benchmark_prices:
                spy = [
                    benchmark_prices["SPY"][trading_dates[j]]
                    for j in range(i + 1)
                    if trading_dates[j] in benchmark_prices["SPY"]
                ]
                ma = rolling_mean(spy, 50)
                if ma is not None and spy[-1] < ma:
                    triggered = True
                    reasons.append(f"SPY<50MA({ma:.1f})")

            if triggered and on_fail < exposure:
                exposure = on_fail
                active_controls.append("MA_filter")

        # --- 3. Drawdown control (basket index, not portfolio NAV) ---
        basket_dd = peak_to_date_drawdown(basket_price_list) if basket_price_list else 0.0

        if "dd_reduce_threshold" in rules:
            dd_reduce = rules["dd_reduce_threshold"]    # e.g. -0.12
            dd_exit = rules.get("dd_exit_threshold", -0.20)
            reduce_to = rules.get("dd_reduce_exposure", 0.50)
            exit_to = rules.get("dd_exit_exposure", 0.0)
            reentry_days = rules.get("dd_reentry_days", 10)
            reentry_exp = rules.get("dd_reentry_exposure", 0.75)

            # Track days at or below exit threshold (mirrors Phase 5 sim loop exactly)
            if basket_dd <= dd_exit:
                days_since_dd_trigger += 1
            else:
                days_since_dd_trigger = 0

            if basket_dd <= dd_exit:
                new_exp = exit_to
                if new_exp < exposure:
                    exposure = new_exp
                    reasons.append(f"dd_exit:{basket_dd:.1%}")
                    active_controls.append("drawdown_state")
            elif basket_dd <= dd_reduce:
                if reduce_to < exposure:
                    exposure = reduce_to
                    reasons.append(f"dd_reduce:{basket_dd:.1%}")
                    active_controls.append("drawdown_state")

            # Reentry: fires while days_since_trigger >= reentry_days and exposure would be 0
            if days_since_dd_trigger > 0:
                if days_since_dd_trigger >= reentry_days and exposure == 0.0:
                    exposure = reentry_exp
                    reasons.append(f"dd_reentry after {days_since_dd_trigger}d")
                    active_controls.append("reentry_state")

        exposure = max(0.0, min(1.0, exposure))

        # Derive human-readable state label
        if exposure == 0.0:
            risk_state = "CASH"
        elif "reentry_state" in active_controls:
            risk_state = "REENTRY"
        elif exposure < 0.90:
            risk_state = "REDUCED"
        else:
            risk_state = "FULL"

        realized_vol = 0.0
        if "vol_target" in rules:
            vol_window = rules.get("vol_window", 20)
            if len(basket_ret_list) >= vol_window:
                realized_vol = annualized_vol_from_daily(basket_ret_list[-vol_window:])

        decisions.append(DailyRiskDecision(
            date=d.isoformat(),
            target_exposure=round(exposure, 6),
            risk_state=risk_state,
            trigger_reason="; ".join(reasons) or "full_exposure",
            active_controls=active_controls,
            basket_drawdown_pct=round(basket_dd * 100, 2),
            realized_volatility_pct=round(realized_vol * 100, 2),
            reentry_days_remaining=max(
                0,
                rules.get("dd_reentry_days", 10) - days_since_dd_trigger
            ) if "dd_reentry_days" in rules else 0,
        ))

    return decisions
