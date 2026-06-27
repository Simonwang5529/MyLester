import math
from datetime import date
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from risk_engine import (
    DailyRiskDecision,
    annualized_vol_from_daily,
    rolling_mean,
    peak_to_date_drawdown,
    compute_daily_risk_decisions,
)


def test_annualized_vol_constant_returns():
    # Constant daily return → near-zero vol (IEEE 754 may produce tiny epsilon)
    returns = [0.01] * 30
    assert annualized_vol_from_daily(returns) < 1e-12


def test_annualized_vol_known_value():
    # daily std = 0.01, annualized = 0.01 * sqrt(252)
    import statistics
    returns = [0.01 if i % 2 == 0 else -0.01 for i in range(40)]
    expected = statistics.stdev(returns) * math.sqrt(252)
    result = annualized_vol_from_daily(returns)
    assert abs(result - expected) < 1e-9


def test_rolling_mean_insufficient_data():
    assert rolling_mean([1.0, 2.0], window=5) is None


def test_rolling_mean_last_n():
    prices = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert rolling_mean(prices, window=3) == 4.0  # mean of [3, 4, 5]


def test_peak_to_date_drawdown_no_loss():
    prices = [100.0, 105.0, 110.0]
    assert peak_to_date_drawdown(prices) == 0.0


def test_peak_to_date_drawdown_value():
    prices = [100.0, 120.0, 90.0]
    # peak=120, current=90 → (90-120)/120 = -0.25
    assert abs(peak_to_date_drawdown(prices) - (-0.25)) < 1e-9


def test_daily_risk_decision_is_dataclass():
    d = DailyRiskDecision(
        date="2024-01-01",
        target_exposure=0.75,
        risk_state="REDUCED",
        trigger_reason="vol_target:30%",
        active_controls=["vol_target"],
        basket_drawdown_pct=-5.0,
        realized_volatility_pct=42.0,
        reentry_days_remaining=0,
    )
    assert d.target_exposure == 0.75
    assert d.risk_state == "REDUCED"


def _make_flat_basket(n_days: int, base: float = 100.0):
    from datetime import timedelta
    start = date(2024, 1, 1)
    all_dates = [start + timedelta(days=i) for i in range(n_days)]
    returns = {all_dates[i]: 0.0 for i in range(1, n_days)}
    index = {d: base for d in all_dates}
    return all_dates, returns, index


def test_vol_targeting_reduces_exposure_high_vol():
    """With very high realized vol, exposure should drop below 1.0."""
    from datetime import timedelta
    start = date(2024, 1, 1)
    n = 60
    all_dates = [start + timedelta(days=i) for i in range(n)]
    returns = {all_dates[i]: 0.05 if i % 2 == 0 else -0.05 for i in range(1, n)}
    index = {}
    val = 100.0
    for i, d in enumerate(all_dates):
        if d in returns:
            val *= (1 + returns[d])
        index[d] = val

    rules = {"vol_target": 0.30, "vol_window": 20}
    decisions = compute_daily_risk_decisions(all_dates, returns, index, rules)

    # After 20+ days, exposure should be < 1.0 due to high vol
    late_decisions = [dec for dec in decisions if dec.date >= "2024-01-25"]
    assert any(dec.target_exposure < 1.0 for dec in late_decisions)


def test_full_exposure_low_vol():
    """With very low volatility, vol targeting should keep exposure at 1.0."""
    from datetime import timedelta
    start = date(2024, 1, 1)
    n = 60
    all_dates = [start + timedelta(days=i) for i in range(n)]
    returns = {all_dates[i]: 0.0001 for i in range(1, n)}  # near-zero vol
    index = {}
    val = 100.0
    for i, d in enumerate(all_dates):
        if d in returns:
            val *= (1 + returns[d])
        index[d] = val

    rules = {"vol_target": 0.30, "vol_window": 20}
    decisions = compute_daily_risk_decisions(all_dates, returns, index, rules)
    late = [dec for dec in decisions if dec.date >= "2024-01-25"]
    assert all(dec.target_exposure == 1.0 for dec in late)


# --- DD state machine tests (Task 5 in plan, included here) ---

def _make_drawdown_scenario(crash_pct: float = -0.25, n_pre: int = 30, n_crash: int = 20):
    from datetime import timedelta
    start = date(2024, 1, 1)
    all_dates = []
    returns = {}
    index = {}
    val = 100.0
    for i in range(n_pre + n_crash + 1):
        d = start + timedelta(days=i)
        all_dates.append(d)
        if i == n_pre:
            r = crash_pct
        else:
            r = 0.001
        if i > 0:
            returns[d] = r
            val *= (1 + r)
        index[d] = val
    return all_dates, returns, index


def test_dd_exit_triggers_cash():
    """Basket drops 22% → exposure must go to 0 (exit threshold -0.20)."""
    all_dates, returns, index = _make_drawdown_scenario(crash_pct=-0.22, n_pre=30)
    rules = {
        "dd_reduce_threshold": -0.12,
        "dd_exit_threshold": -0.20,
        "dd_reduce_exposure": 0.50,
        "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10,
        "dd_reentry_exposure": 1.0,
    }
    decisions = compute_daily_risk_decisions(all_dates, returns, index, rules)
    post_crash = [dec for dec in decisions if dec.basket_drawdown_pct < -19]
    assert any(dec.target_exposure == 0.0 for dec in post_crash)


def test_dd_reduce_triggers_half_exposure():
    """Basket drops 14% → exposure drops to 0.50 (reduce threshold -0.12)."""
    all_dates, returns, index = _make_drawdown_scenario(crash_pct=-0.14, n_pre=30)
    rules = {
        "dd_reduce_threshold": -0.12,
        "dd_exit_threshold": -0.20,
        "dd_reduce_exposure": 0.50,
        "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10,
        "dd_reentry_exposure": 1.0,
    }
    decisions = compute_daily_risk_decisions(all_dates, returns, index, rules)
    post_crash = [dec for dec in decisions if dec.basket_drawdown_pct < -12]
    assert any(dec.target_exposure == 0.50 for dec in post_crash)


def test_reentry_fires_after_reentry_days():
    """After dd_exit, reentry fires when days_since_trigger >= reentry_days."""
    all_dates, returns, index = _make_drawdown_scenario(
        crash_pct=-0.22, n_pre=30, n_crash=15
    )
    rules = {
        "dd_reduce_threshold": -0.12,
        "dd_exit_threshold": -0.20,
        "dd_reduce_exposure": 0.50,
        "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10,
        "dd_reentry_exposure": 1.0,
    }
    decisions = compute_daily_risk_decisions(all_dates, returns, index, rules)
    reentry_decisions = [dec for dec in decisions if "reentry_state" in dec.active_controls]
    assert len(reentry_decisions) > 0


def test_basket_drawdown_uses_basket_index_not_portfolio():
    """basket_drawdown_pct must come from basket_index peak, not any other source."""
    from datetime import timedelta
    start = date(2024, 1, 1)
    all_dates = [start + timedelta(days=i) for i in range(10)]
    returns = {}
    index = {}
    val = 100.0
    for i, d in enumerate(all_dates):
        if i == 5:
            returns[d] = 0.10
            val = 110.0
        elif i == 6:
            returns[d] = -0.20
            val = 88.0
        elif i > 0:
            returns[d] = 0.0
        index[d] = val

    rules = {}
    decisions = compute_daily_risk_decisions(all_dates, returns, index, rules)
    last = decisions[-1]
    assert last.basket_drawdown_pct < 0
