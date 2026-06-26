# mypeice_theme_engine/tests/test_phase8_historical_regime_expansion.py
from __future__ import annotations
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from datetime import date, timedelta

# These imports will fail until the script exists — that's expected.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'scripts'))
from phase8_historical_regime_expansion import (
    audit_ticker_availability,
    build_strict_basket,
    build_availability_aware_returns,
    classify_regime_for_date,
    compute_regime_metrics,
    detect_failure_modes,
    determine_final_verdict,
)


def _price_data_with_gaps():
    """A has data from day 0, B has data from day 10, C has data from day 5."""
    start = date(2022, 1, 3)
    prices = {}
    for offset, ticker in enumerate(["A", "B", "C"]):
        delay = [0, 10, 5][offset]
        prices[ticker] = {
            start + timedelta(days=i): 100.0 + i
            for i in range(delay, 30)
        }
    return prices, start


def test_audit_ticker_availability_detects_gaps():
    prices, window_start = _price_data_with_gaps()
    trading_dates = sorted({d for td in prices.values() for d in td})
    result = audit_ticker_availability(["A", "B", "C"], prices, window_start, trading_dates)
    assert result["A"]["has_data_from_start"] is True
    assert result["B"]["has_data_from_start"] is False
    assert result["C"]["has_data_from_start"] is False
    assert date.fromisoformat(result["B"]["first_available_date"]) > window_start
    assert date.fromisoformat(result["C"]["first_available_date"]) > window_start


def test_build_strict_basket_excludes_late_tickers():
    prices, window_start = _price_data_with_gaps()
    trading_dates = sorted({d for td in prices.values() for d in td})
    included, excluded = build_strict_basket(["A", "B", "C"], prices, window_start, trading_dates)
    assert "A" in included
    assert "B" not in included
    assert "C" not in included
    assert len(excluded) == 2


def test_build_strict_basket_all_tickers_available():
    start = date(2022, 1, 3)
    prices = {t: {start + timedelta(days=i): 100.0 for i in range(20)} for t in ["X", "Y"]}
    trading_dates = sorted({d for td in prices.values() for d in td})
    included, excluded = build_strict_basket(["X", "Y"], prices, start, trading_dates)
    assert set(included) == {"X", "Y"}
    assert excluded == []


def test_availability_aware_returns_redistributes_weight():
    """Before ticker B is available, its weight should spread to A only."""
    prices, window_start = _price_data_with_gaps()
    trading_dates = sorted({d for td in prices.values() for d in td})
    returns, weight_log = build_availability_aware_returns(
        ["A", "B", "C"], prices, window_start, trading_dates
    )
    # Early dates: only A is available, so weight_log should show 1 ticker
    early_logs = [row for row in weight_log if row["date"] < (window_start + timedelta(days=5)).isoformat()]
    for row in early_logs:
        assert row["active_tickers"] == 1
    # Late dates: all 3 available
    late_logs = [row for row in weight_log if row["date"] >= (window_start + timedelta(days=10)).isoformat()]
    assert late_logs, "Expected late_logs to be non-empty for dates >= day 10"
    assert late_logs[-1]["active_tickers"] == 3


def test_classify_regime_bull():
    """When benchmark is above its 200-day MA and rising, regime = bull."""
    start = date(2020, 1, 2)
    # Strongly trending up prices
    bench = {start + timedelta(days=i): 100.0 * (1.001 ** i) for i in range(300)}
    trading_dates = sorted(bench.keys())
    result = classify_regime_for_date(bench, trading_dates, trading_dates[-1])
    assert result == "bull"


def test_classify_regime_bear():
    """When benchmark is well below its 200-day MA, regime = bear."""
    start = date(2020, 1, 2)
    # Price that trends up then collapses
    prices = []
    for i in range(300):
        if i < 200:
            prices.append(100.0 + i * 0.5)
        else:
            prices.append(prices[-1] * 0.985)
    bench = {start + timedelta(days=i): p for i, p in enumerate(prices)}
    trading_dates = sorted(bench.keys())
    result = classify_regime_for_date(bench, trading_dates, trading_dates[-1])
    assert result == "bear"


def test_compute_regime_metrics_structure():
    start = date(2022, 1, 3)
    nav = [(start + timedelta(days=i), 100_000.0 * (1 + 0.001 * i)) for i in range(60)]
    regime_map = {
        (start + timedelta(days=i)).isoformat(): ("bull" if i < 20 else ("bear" if i < 40 else "sideways"))
        for i in range(60)
    }
    result = compute_regime_metrics(nav, regime_map)
    assert "bull" in result
    assert "bear" in result
    assert "sideways" in result
    for r in result.values():
        assert "return" in r
        assert "max_drawdown" in r
        assert "exposure_ratio" in r


def test_detect_failure_modes_cross_cycle_fail():
    window_metrics = [
        {"window_label": "2018-2026", "basket_mode": "strict_fixed_basket", "strategy": "S1", "annualized_return": -0.05, "calmar": -0.1},
        {"window_label": "2019-2026", "basket_mode": "strict_fixed_basket", "strategy": "S1", "annualized_return": 0.10, "calmar": 0.5},
    ]
    flags = detect_failure_modes(
        window_metrics=window_metrics,
        stress_metrics=[],
        availability_audit={},
        regime_metrics={},
    )
    codes = [f["code"] for f in flags]
    assert "CROSS_CYCLE_FAIL" in codes


def test_determine_final_verdict_confirmed():
    result = determine_final_verdict(
        failure_codes=[],
        window_metrics=[
            {"annualized_return": 0.15, "calmar": 1.2, "max_drawdown": -0.10, "window_label": w}
            for w in ["2018-2026", "2019-2026", "2020-2026", "2021-2026", "2022-2026", "2024-2026"]
        ],
        stress_metrics=[{"max_drawdown": -0.18, "static_max_drawdown": -0.35}],
    )
    assert result == "CROSS_CYCLE_THEME_ENGINE_CONFIRMED"


def test_determine_final_verdict_regime_artifact():
    result = determine_final_verdict(
        failure_codes=["CROSS_CYCLE_FAIL", "2022_FAIL"],
        window_metrics=[
            {"annualized_return": 0.30, "calmar": 2.0, "max_drawdown": -0.08, "window_label": "2024-2026"},
            {"annualized_return": -0.03, "calmar": -0.2, "max_drawdown": -0.45, "window_label": "2018-2026"},
            {"annualized_return": -0.05, "calmar": -0.3, "max_drawdown": -0.50, "window_label": "2019-2026"},
        ],
        stress_metrics=[{"max_drawdown": -0.42, "static_max_drawdown": -0.38}],
    )
    assert result == "THEME_ENGINE_IS_2024_2026_REGIME_ARTIFACT"
