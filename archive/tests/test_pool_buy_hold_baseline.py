import math
import statistics

import pytest

from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import (
    compute_equal_weight_buy_hold,
)


def _panel():
    return {
        # doubles over the window: +100%
        "A": [
            {"date": "2024-01-02", "close": 10.0},
            {"date": "2024-01-03", "close": 20.0},
        ],
        # halves over the window: -50%
        "B": [
            {"date": "2024-01-02", "close": 10.0},
            {"date": "2024-01-03", "close": 5.0},
        ],
    }


def test_equal_weight_buy_hold_total_return():
    # $1,000,000 split equally: 500k into A (doubles -> 1.0M), 500k into B (halves -> 250k)
    # end value 1.25M => +25%
    result = compute_equal_weight_buy_hold(
        panel=_panel(),
        tickers=["A", "B"],
        start_date="2024-01-02",
        initial_capital=1_000_000.0,
    )
    assert result["included_tickers"] == ["A", "B"]
    assert result["metrics"]["total_return"] == 0.25
    curve = result["equity_curve"]
    assert curve[0]["value"] == 1_000_000.0
    assert curve[-1]["value"] == 1_250_000.0


def test_ticker_without_start_date_price_is_excluded():
    panel = _panel()
    # C only has data starting the second day -> cannot be bought at t0
    panel["C"] = [{"date": "2024-01-03", "close": 100.0}]
    result = compute_equal_weight_buy_hold(
        panel=panel,
        tickers=["A", "B", "C"],
        start_date="2024-01-02",
    )
    assert result["included_tickers"] == ["A", "B"]
    assert result["excluded_tickers"] == ["C"]


def _single_ticker_curve(closes):
    panel = {
        "A": [
            {"date": f"2024-01-{i + 2:02d}", "close": float(c)}
            for i, c in enumerate(closes)
        ]
    }
    return compute_equal_weight_buy_hold(
        panel=panel, tickers=["A"], start_date="2024-01-02"
    )


def test_risk_metrics_on_known_curve():
    # normalized equity 1.0 -> 1.2 -> 0.9 (closes 100,120,90)
    m = _single_ticker_curve([100.0, 120.0, 90.0])["metrics"]
    assert m["total_return"] == pytest.approx(-0.10)
    assert m["max_drawdown"] == pytest.approx(-0.25)  # peak 1.2 -> trough 0.9
    assert m["worst_1d"] == pytest.approx(-0.25)  # day3: 0.9/1.2-1
    assert m["return_over_maxdd"] == pytest.approx(-0.10 / 0.25)
    assert m["n_days"] == 3
    assert m["exposure_days"] == 3
    daily = [0.20, -0.25]
    expected_vol = statistics.stdev(daily) * math.sqrt(252)
    assert m["annualized_vol"] == pytest.approx(expected_vol)


def test_worst_5d_rolling():
    # 6 points; worst 5-trading-day change = value[5]/value[0]-1
    closes = [100.0, 110.0, 120.0, 80.0, 70.0, 60.0]
    m = _single_ticker_curve(closes)["metrics"]
    assert m["worst_5d"] == pytest.approx(60.0 / 100.0 - 1.0)
