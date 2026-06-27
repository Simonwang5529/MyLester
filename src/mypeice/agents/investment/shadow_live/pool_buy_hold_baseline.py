"""Equal-weight buy-hold baseline for a fixed strategic pool.

North-star benchmark for the AI Infra Opportunity Monitor: the naive "own the
declared pool" experience that any timing/risk overlay must be measured against.

This is a *conditional* benchmark on today's declared pool, not an unbiased
historical alpha claim. It uses split-adjusted close (price-return, dividends
ignored) and a true buy-hold basket: equal dollar at t0, shares fixed, weights
drift, no rebalance.
"""

from __future__ import annotations

import math
import statistics
from typing import Any


def _close_on(series: list[dict[str, Any]], day: str) -> float | None:
    for row in series:
        if str(row.get("date"))[:10] == day:
            try:
                return float(row.get("close"))
            except (TypeError, ValueError):
                return None
    return None


def compute_equal_weight_buy_hold(
    *,
    panel: dict[str, list[dict[str, Any]]],
    tickers: list[str],
    start_date: str,
    end_date: str | None = None,
    initial_capital: float = 1_000_000.0,
) -> dict[str, Any]:
    included: list[str] = []
    excluded: list[str] = []
    start_close: dict[str, float] = {}
    for ticker in tickers:
        close = _close_on(panel.get(ticker) or [], start_date)
        if close is None or close <= 0.0:
            excluded.append(ticker)
        else:
            included.append(ticker)
            start_close[ticker] = close

    # union of trading days across included tickers, within [start_date, end_date]
    day_set: set[str] = set()
    for ticker in included:
        for row in panel.get(ticker) or []:
            day = str(row.get("date"))[:10]
            if day < start_date:
                continue
            if end_date is not None and day > end_date:
                continue
            day_set.add(day)
    days = sorted(day_set)

    alloc = initial_capital / len(included) if included else 0.0
    shares = {ticker: alloc / start_close[ticker] for ticker in included}

    last_close: dict[str, float] = dict(start_close)
    equity_curve: list[dict[str, Any]] = []
    for day in days:
        value = 0.0
        for ticker in included:
            close = _close_on(panel.get(ticker) or [], day)
            if close is not None and close > 0.0:
                last_close[ticker] = close
            value += shares[ticker] * last_close[ticker]
        equity_curve.append({"date": day, "value": round(value, 6)})

    values = [point["value"] for point in equity_curve]
    return {
        "included_tickers": included,
        "excluded_tickers": excluded,
        "equity_curve": equity_curve,
        "metrics": _metrics(values, initial_capital),
    }


def _worst_kd(values: list[float], k: int) -> float | None:
    worst = None
    for t in range(k, len(values)):
        if values[t - k] <= 0.0:
            continue
        change = values[t] / values[t - k] - 1.0
        worst = change if worst is None else min(worst, change)
    return worst


def _metrics(values: list[float], initial_capital: float) -> dict[str, Any]:
    if not values:
        return {"total_return": None, "n_days": 0, "exposure_days": 0}

    total_return = round(values[-1] / initial_capital - 1.0, 10) if initial_capital else None

    daily = [
        values[i] / values[i - 1] - 1.0
        for i in range(1, len(values))
        if values[i - 1] > 0.0
    ]

    peak = values[0]
    max_drawdown = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0.0:
            max_drawdown = min(max_drawdown, value / peak - 1.0)

    return_over_maxdd = (
        round(total_return / abs(max_drawdown), 10)
        if total_return is not None and max_drawdown < 0.0
        else None
    )
    annualized_vol = (
        round(statistics.stdev(daily) * math.sqrt(252), 10) if len(daily) >= 2 else None
    )

    return {
        "total_return": total_return,
        "max_drawdown": round(max_drawdown, 10),
        "return_over_maxdd": return_over_maxdd,
        "annualized_vol": annualized_vol,
        "worst_1d": round(min(daily), 10) if daily else None,
        "worst_5d": _worst_kd(values, 5),
        "n_days": len(values),
        "exposure_days": len(values),
    }
