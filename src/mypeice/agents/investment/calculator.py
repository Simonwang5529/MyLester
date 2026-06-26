from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from mypeice.agents.investment.constants import SEC_FEE_RATE


class HistoricalPriceProvider(Protocol):
    def get_current_price(self, ticker: str) -> dict[str, Any]: ...

    def get_historical_price(self, ticker: str, requested_date: str) -> dict[str, Any]: ...


def calculate_trade_pnl(
    ticker: str,
    buy_price: float,
    sell_price: float,
    shares: float,
    holding_days: int,
) -> dict[str, Any]:
    _require_non_negative("buy_price", buy_price)
    _require_non_negative("sell_price", sell_price)
    _require_positive("shares", shares)
    if holding_days < 0:
        raise ValueError("holding_days must be non-negative.")

    gross_pnl = (sell_price - buy_price) * shares
    sale_value = sell_price * shares
    sec_fee = sale_value * SEC_FEE_RATE
    net_pnl = gross_pnl - sec_fee
    cost_basis = buy_price * shares
    return_pct = (net_pnl / cost_basis * 100) if cost_basis else 0.0
    annualized_return = None
    if holding_days > 0 and cost_basis > 0 and sale_value - sec_fee > 0:
        annualized_return = ((sale_value - sec_fee) / cost_basis) ** (365 / holding_days) - 1

    return {
        "ticker": ticker.upper(),
        "gross_pnl": round(gross_pnl, 2),
        "sec_fee": round(sec_fee, 4),
        "net_pnl": round(net_pnl, 2),
        "return_pct": round(return_pct, 2),
        "annualized_return_pct": None
        if annualized_return is None
        else round(annualized_return * 100, 2),
    }


def calculate_hypothetical(
    ticker: str,
    buy_date: str,
    amount_usd: float,
    price_provider: HistoricalPriceProvider,
) -> dict[str, Any]:
    _require_positive("amount_usd", amount_usd)
    historical = price_provider.get_historical_price(ticker, buy_date)
    current = price_provider.get_current_price(ticker)
    buy_price = float(historical["price"])
    current_price = float(current["price"])
    if buy_price <= 0:
        raise ValueError("Historical buy price must be positive.")

    shares_bought = amount_usd / buy_price
    current_value = shares_bought * current_price
    pnl = current_value - amount_usd
    return_pct = pnl / amount_usd * 100
    actual_date = datetime.fromisoformat(historical["actual_trading_date"]).date()
    today = datetime.now(timezone.utc).date()
    days_held = max(0, (today - actual_date).days)
    annualized_return = None
    if days_held > 0 and current_value > 0:
        annualized_return = (current_value / amount_usd) ** (365 / days_held) - 1

    return {
        "ticker": ticker.upper(),
        "requested_buy_date": buy_date,
        "actual_buy_date": historical["actual_trading_date"],
        "buy_price": round(buy_price, 4),
        "current_price": round(current_price, 4),
        "amount_invested": round(amount_usd, 2),
        "shares_bought": round(shares_bought, 6),
        "current_value": round(current_value, 2),
        "pnl": round(pnl, 2),
        "return_pct": round(return_pct, 2),
        "annualized_return_pct": None
        if annualized_return is None
        else round(annualized_return * 100, 2),
        "days_held": days_held,
    }


def project_future_value(
    initial: float,
    monthly_contribution: float,
    annual_return: float,
    years: int,
) -> dict[str, Any]:
    _require_non_negative("initial", initial)
    _require_non_negative("monthly_contribution", monthly_contribution)
    if years <= 0:
        raise ValueError("years must be positive.")

    def run_scenario(rate: float) -> list[dict[str, Any]]:
        value = initial
        rows: list[dict[str, Any]] = []
        monthly_rate = (1 + rate) ** (1 / 12) - 1
        for year in range(1, years + 1):
            for _ in range(12):
                value = value * (1 + monthly_rate) + monthly_contribution
            invested = initial + monthly_contribution * 12 * year
            rows.append(
                {
                    "year": year,
                    "value": round(value, 2),
                    "total_invested": round(invested, 2),
                    "total_gain": round(value - invested, 2),
                }
            )
        return rows

    base = run_scenario(annual_return)
    conservative = run_scenario(max(-0.5, annual_return - 0.1))
    optimistic = run_scenario(annual_return + 0.1)
    return {
        "initial": round(initial, 2),
        "monthly_contribution": round(monthly_contribution, 2),
        "annual_return_pct": round(annual_return * 100, 2),
        "years": years,
        "year_by_year_values": base,
        "final_value": base[-1]["value"],
        "total_invested": base[-1]["total_invested"],
        "total_gain": base[-1]["total_gain"],
        "scenarios": {
            "conservative": conservative[-1],
            "base": base[-1],
            "optimistic": optimistic[-1],
        },
    }


def project_to_goal(
    current_value: float,
    target_value: float = 200000,
    years_remaining: int = 10,
    monthly_contribution: float = 500,
    assumed_annual_return: float = 0.12,
) -> dict[str, Any]:
    _require_non_negative("current_value", current_value)
    _require_positive("target_value", target_value)
    _require_non_negative("monthly_contribution", monthly_contribution)
    if years_remaining <= 0:
        raise ValueError("years_remaining must be positive.")

    projection = project_future_value(
        initial=current_value,
        monthly_contribution=monthly_contribution,
        annual_return=assumed_annual_return,
        years=years_remaining,
    )
    required_return = _solve_required_annual_return(
        current_value=current_value,
        monthly_contribution=monthly_contribution,
        target_value=target_value,
        years=years_remaining,
    )
    final_value = float(projection["final_value"])
    gap = final_value - target_value
    return {
        "current_value": round(current_value, 2),
        "target_value": round(target_value, 2),
        "years_remaining": years_remaining,
        "monthly_contribution": round(monthly_contribution, 2),
        "assumed_annual_return_pct": round(assumed_annual_return * 100, 2),
        "projected_final_value": round(final_value, 2),
        "projected_gap": round(gap, 2),
        "on_track": final_value >= target_value,
        "required_annual_return_pct": round(required_return * 100, 2),
        "projection": projection,
    }


def _solve_required_annual_return(
    *,
    current_value: float,
    monthly_contribution: float,
    target_value: float,
    years: int,
) -> float:
    low = -0.95
    high = 2.0
    for _ in range(80):
        mid = (low + high) / 2
        final = _future_value(current_value, monthly_contribution, mid, years)
        if final >= target_value:
            high = mid
        else:
            low = mid
    return high


def _future_value(
    initial: float,
    monthly_contribution: float,
    annual_return: float,
    years: int,
) -> float:
    value = initial
    monthly_rate = (1 + annual_return) ** (1 / 12) - 1
    for _ in range(years * 12):
        value = value * (1 + monthly_rate) + monthly_contribution
    return value


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive.")


def _require_non_negative(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"{name} must be non-negative.")
