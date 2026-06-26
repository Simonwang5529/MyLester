from datetime import date
from unittest.mock import patch, MagicMock
import pandas as pd
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from data_loader import get_trading_dates, fetch_price_series


def test_get_trading_dates_filters_to_range():
    price_data = {
        "NVDA": {
            date(2024, 1, 1): 100.0,
            date(2024, 1, 2): 101.0,
            date(2024, 1, 3): 102.0,
        }
    }
    result = get_trading_dates(price_data, date(2024, 1, 2), date(2024, 1, 3))
    assert result == [date(2024, 1, 2), date(2024, 1, 3)]


def test_get_trading_dates_returns_sorted():
    price_data = {
        "A": {date(2024, 1, 3): 1.0, date(2024, 1, 1): 1.0},
        "B": {date(2024, 1, 2): 1.0},
    }
    result = get_trading_dates(price_data, date(2024, 1, 1), date(2024, 1, 3))
    assert result == [date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)]


def test_get_trading_dates_deduplicates_across_tickers():
    price_data = {
        "A": {date(2024, 1, 1): 1.0, date(2024, 1, 2): 1.0},
        "B": {date(2024, 1, 1): 1.0, date(2024, 1, 2): 1.0},
    }
    result = get_trading_dates(price_data, date(2024, 1, 1), date(2024, 1, 2))
    assert result == [date(2024, 1, 1), date(2024, 1, 2)]


def test_fetch_price_series_applies_warmup_window():
    """Verify yfinance is called with warmup window before start date."""
    import numpy as np
    from datetime import timedelta

    start = date(2024, 6, 1)
    end = date(2024, 6, 30)

    # Build a minimal DataFrame yfinance would return
    idx = pd.date_range("2024-01-01", "2024-06-30", freq="B")
    prices = pd.DataFrame({"NVDA": np.ones(len(idx)) * 100.0}, index=idx)
    prices.columns = pd.MultiIndex.from_tuples([("Close", "NVDA")])

    with patch("yfinance.download", return_value=prices) as mock_dl:
        fetch_price_series(["NVDA"], start, end, warmup_days=180)
        call_kwargs = mock_dl.call_args
        called_start = call_kwargs[1]["start"] if call_kwargs[1] else call_kwargs[0][1]
        # Should start 180 days before start date
        expected_warmup_start = (start - timedelta(days=180)).isoformat()
        assert called_start == expected_warmup_start
