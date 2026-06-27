from __future__ import annotations
from datetime import date
from pathlib import Path

try:
    import yaml
except ImportError:
    raise RuntimeError("PyYAML required: pip install pyyaml")


def load_basket_definitions(config_path: Path) -> dict[str, list[str]]:
    with open(config_path) as f:
        config = yaml.safe_load(f)
    return {
        name: basket["tickers"]
        for name, basket in config["baskets"].items()
    }


def validate_price_coverage(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
) -> list[str]:
    warnings: list[str] = []
    for ticker in tickers:
        if ticker not in price_data:
            warnings.append(f"MISSING: {ticker}")
        else:
            available = set(price_data[ticker].keys())
            missing = sum(1 for d in trading_dates if d not in available)
            if missing > 0:
                warnings.append(
                    f"PARTIAL: {ticker} missing {missing}/{len(trading_dates)} dates"
                )
    return warnings


def build_equal_weight_basket_returns(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
) -> dict[date, float]:
    """Equal-weight daily returns. First date is skipped (no prior day)."""
    basket_returns: dict[date, float] = {}
    for i in range(1, len(trading_dates)):
        prev_d = trading_dates[i - 1]
        curr_d = trading_dates[i]
        daily: list[float] = []
        for ticker in tickers:
            prices = price_data.get(ticker, {})
            p0 = prices.get(prev_d)
            p1 = prices.get(curr_d)
            if p0 is not None and p1 is not None and p0 > 0:
                daily.append((p1 - p0) / p0)
        if daily:
            basket_returns[curr_d] = sum(daily) / len(daily)
    return basket_returns


def build_basket_index(
    basket_returns: dict[date, float],
    trading_dates: list[date],
    base: float = 100.0,
) -> dict[date, float]:
    """Cumulative price index. First date receives base value."""
    index: dict[date, float] = {}
    value = base
    for d in trading_dates:
        if d in basket_returns:
            value *= (1.0 + basket_returns[d])
        index[d] = value
    return index
