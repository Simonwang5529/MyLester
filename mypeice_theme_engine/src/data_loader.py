from __future__ import annotations
import math
from datetime import date, timedelta


def fetch_price_series(
    tickers: list[str],
    start: date,
    end: date,
    warmup_days: int = 180,  # calendar days; 180 ≈ 128 trading days (needed for 50d MA + 40d vol window)
) -> dict[str, dict[date, float]]:
    """
    Fetch adjusted close prices via yfinance.
    Includes warmup_days of history before start for vol/MA calculations.
    Only module that touches yfinance.
    """
    try:
        import yfinance as yf
    except ImportError:
        raise RuntimeError("yfinance required: pip install yfinance")

    all_tickers = list(set(tickers))
    warmup_start = start - timedelta(days=warmup_days)
    result: dict[str, dict[date, float]] = {}

    data = yf.download(
        all_tickers,
        start=warmup_start.isoformat(),
        end=(end + timedelta(days=1)).isoformat(),
        auto_adjust=True,
        progress=False,
    )
    if data.empty:
        raise RuntimeError("yfinance returned empty data")

    closes = data["Close"] if "Close" in data.columns else data
    for ticker in all_tickers:
        if ticker in closes.columns:
            s = closes[ticker].dropna()
            result[ticker] = {
                d.date(): float(p)
                for d, p in s.items()
                if p is not None and not math.isnan(float(p))
            }
        elif len(all_tickers) == 1:
            s = closes.dropna()
            result[ticker] = {
                d.date(): float(p)
                for d, p in s.items()
                if p is not None and not math.isnan(float(p))
            }
    return result


def get_trading_dates(
    price_data: dict[str, dict[date, float]],
    start: date,
    end: date,
) -> list[date]:
    """Union of all dates across all tickers, filtered to [start, end]."""
    all_dates: set[date] = set()
    for ticker_prices in price_data.values():
        all_dates.update(ticker_prices.keys())
    return sorted(d for d in all_dates if start <= d <= end)
