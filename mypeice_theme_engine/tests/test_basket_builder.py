from datetime import date
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from basket_builder import (
    build_equal_weight_basket_returns,
    build_basket_index,
    validate_price_coverage,
)


def _make_price_data(tickers: list[str], dates: list[date], base: float = 100.0) -> dict:
    """All tickers move identically: +1% each day."""
    result = {}
    for t in tickers:
        result[t] = {}
        p = base
        for d in dates:
            result[t][d] = p
            p *= 1.01
    return result


DATES = [date(2024, 1, d) for d in range(1, 6)]  # Jan 1-5


def test_equal_weight_returns_two_tickers():
    # Ticker A: +2% each day, Ticker B: +0% each day → avg +1%
    price_data = {
        "A": {d: 100.0 * (1.02 ** i) for i, d in enumerate(DATES)},
        "B": {d: 100.0 for d in DATES},
    }
    rets = build_equal_weight_basket_returns(["A", "B"], price_data, DATES)
    # First date has no return
    assert date(2024, 1, 1) not in rets
    # Each subsequent day: avg of +2% and 0% = +1%
    for d in DATES[1:]:
        assert abs(rets[d] - 0.01) < 1e-9


def test_basket_index_compounds_correctly():
    rets = {
        date(2024, 1, 2): 0.10,   # +10%
        date(2024, 1, 3): -0.05,  # -5%
    }
    dates = [date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)]
    idx = build_basket_index(rets, dates, base=100.0)
    assert abs(idx[date(2024, 1, 1)] - 100.0) < 1e-9
    assert abs(idx[date(2024, 1, 2)] - 110.0) < 1e-9
    assert abs(idx[date(2024, 1, 3)] - 104.5) < 1e-9


def test_validate_price_coverage_missing_ticker():
    price_data = {"A": {date(2024, 1, 1): 100.0}}
    warnings = validate_price_coverage(["A", "B"], price_data, [date(2024, 1, 1)])
    assert any("MISSING" in w and "B" in w for w in warnings)


def test_validate_price_coverage_clean():
    price_data = {"A": {date(2024, 1, 1): 100.0}}
    warnings = validate_price_coverage(["A"], price_data, [date(2024, 1, 1)])
    assert warnings == []
