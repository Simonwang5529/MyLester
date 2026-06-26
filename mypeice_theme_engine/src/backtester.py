from __future__ import annotations
from datetime import date, timedelta
from typing import Any

from risk_engine import DailyRiskDecision


def apply_costs(price: float, tc_bps: int, slip_bps: int, is_buy: bool) -> float:
    drag = (tc_bps + slip_bps) / 10_000.0
    return price * (1 + drag) if is_buy else price * (1 - drag)


def simulate_basket(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    decisions: list[DailyRiskDecision],
    tc_bps: int = 10,
    slip_bps: int = 10,
    rebalance_freq: str = "monthly",
    initial_cash: float = 100_000.0,
    timing_mode: str = "live_safe",
    strategy_id: str = "",
) -> tuple[list[tuple[date, float]], list[dict], list[dict]]:
    """
    Portfolio simulation with t-1 signal / t+1 execution.
    decisions[i] is the signal computed on day i, executed on day i+1.
    Returns: (nav_curve, trades, exposure_log)
    """
    if timing_mode not in {"phase5_legacy", "live_safe"}:
        raise ValueError(f"Unsupported timing_mode: {timing_mode}")

    decision_map = {d.date: d for d in decisions}

    cash = initial_cash
    positions: dict[str, float] = {}  # ticker → shares
    nav_curve: list[tuple[date, float]] = []
    trades: list[dict] = []
    exposure_log: list[dict] = []

    def _get_price(ticker: str, d: date) -> float | None:
        for delta in range(4):
            p = price_data.get(ticker, {}).get(d - timedelta(days=delta))
            if p is not None:
                return p
        return None

    def _nav(d: date) -> float:
        val = cash
        for t, sh in positions.items():
            p = _get_price(t, d)
            if p is not None and sh > 0:
                val += sh * p
        return val

    def _is_rebalance(i: int) -> bool:
        if i == 0:
            return True
        if rebalance_freq == "weekly":
            return (
                trading_dates[i].isocalendar()[1]
                != trading_dates[i - 1].isocalendar()[1]
            )
        return (
            trading_dates[i].year * 100 + trading_dates[i].month
            != trading_dates[i - 1].year * 100 + trading_dates[i - 1].month
        )

    def _liquidate(d: date) -> None:
        nonlocal cash
        for ticker, shares in list(positions.items()):
            if shares <= 0:
                continue
            p = _get_price(ticker, d)
            if p is not None:
                eff = apply_costs(p, tc_bps, slip_bps, is_buy=False)
                proceeds = shares * eff
                cash += proceeds
                trades.append({
                    "date": d.isoformat(),
                    "ticker": ticker,
                    "action": "sell",
                    "shares": shares,
                    "price": p,
                    "proceeds": proceeds,
                })
        positions.clear()

    for i, d in enumerate(trading_dates):
        current_decision = decision_map.get(d.isoformat())
        previous_decision = decision_map.get(trading_dates[i - 1].isoformat()) if i > 0 else current_decision

        if timing_mode == "phase5_legacy":
            executed_decision = current_decision
        else:
            executed_decision = previous_decision

        decision_exposure = current_decision.target_exposure if current_decision is not None else 1.0
        executed_exposure = executed_decision.target_exposure if executed_decision is not None else 1.0
        exposure_for_return = executed_exposure
        reason = executed_decision.trigger_reason if executed_decision is not None else "no_signal"
        risk_state = executed_decision.risk_state if executed_decision is not None else "UNKNOWN"
        rebalance = _is_rebalance(i)

        if rebalance:
            _liquidate(d)
            valid_tickers = [t for t in tickers if _get_price(t, d) is not None]
            target_invest = cash * executed_exposure

            if valid_tickers and target_invest > 0:
                per_ticker = target_invest / len(valid_tickers)
                for ticker in valid_tickers:
                    p = _get_price(ticker, d)
                    eff = apply_costs(p, tc_bps, slip_bps, is_buy=True)
                    shares = per_ticker / eff
                    cost = shares * eff
                    positions[ticker] = positions.get(ticker, 0.0) + shares
                    cash -= cost
                    trades.append({
                        "date": d.isoformat(),
                        "ticker": ticker,
                        "action": "buy",
                        "shares": shares,
                        "price": p,
                        "cost": cost,
                    })

        cur_nav = _nav(d)
        nav_curve.append((d, cur_nav))
        exposure_log.append({
            "date": d.isoformat(),
            "strategy_id": strategy_id,
            "decision_exposure": round(decision_exposure, 4),
            "executed_exposure": round(executed_exposure, 4),
            "exposure_for_return": round(exposure_for_return, 4),
            "exposure": round(exposure_for_return, 4),
            "timing_mode": timing_mode,
            "reason": reason,
            "risk_state": risk_state,
            "rebalance": rebalance,
        })

    return nav_curve, trades, exposure_log
