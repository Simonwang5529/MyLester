from datetime import date, timedelta
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from risk_engine import DailyRiskDecision
from backtester import simulate_basket, apply_costs


def _decisions(dates: list[date], exposure: float = 1.0) -> list[DailyRiskDecision]:
    return [
        DailyRiskDecision(
            date=d.isoformat(),
            target_exposure=exposure,
            risk_state="FULL",
            trigger_reason="test",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=20.0,
            reentry_days_remaining=0,
        )
        for d in dates
    ]


def _flat_price_data(tickers: list[str], dates: list[date], price: float = 100.0) -> dict:
    return {t: {d: price for d in dates} for t in tickers}


START = date(2024, 1, 2)
DATES = [START + timedelta(days=i) for i in range(30)]
TICKERS = ["A", "B"]


def test_full_exposure_invests_all_cash():
    """With exposure=1.0, all cash should be deployed into tickers."""
    price_data = _flat_price_data(TICKERS, DATES)
    decisions = _decisions(DATES, exposure=1.0)
    nav_curve, trades, exposure_log = simulate_basket(
        tickers=TICKERS,
        price_data=price_data,
        trading_dates=DATES,
        decisions=decisions,
        tc_bps=0,
        slip_bps=0,
        initial_cash=10_000.0,
    )
    assert len(nav_curve) == len(DATES)
    # With flat prices and no costs, NAV should stay near 10_000
    final_nav = nav_curve[-1][1]
    assert abs(final_nav - 10_000.0) < 1.0


def test_zero_exposure_holds_cash():
    """With exposure=0.0, no positions are taken, NAV equals initial cash."""
    price_data = _flat_price_data(TICKERS, DATES)
    decisions = _decisions(DATES, exposure=0.0)
    nav_curve, trades, exposure_log = simulate_basket(
        tickers=TICKERS,
        price_data=price_data,
        trading_dates=DATES,
        decisions=decisions,
        tc_bps=0,
        slip_bps=0,
        initial_cash=10_000.0,
    )
    final_nav = nav_curve[-1][1]
    assert abs(final_nav - 10_000.0) < 0.01
    buy_trades = [t for t in trades if t["action"] == "buy"]
    assert len(buy_trades) == 0


def test_apply_costs_buy():
    eff = apply_costs(100.0, tc_bps=10, slip_bps=10, is_buy=True)
    assert abs(eff - 100.20) < 1e-9  # 20 bps drag


def test_apply_costs_sell():
    eff = apply_costs(100.0, tc_bps=10, slip_bps=10, is_buy=False)
    assert abs(eff - 99.80) < 1e-9


def test_monthly_rebalance_fires_on_first_day_of_month():
    """Rebalance flag should appear on first trading day of each month."""
    dates = [date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 29), date(2024, 3, 1)]
    price_data = _flat_price_data(TICKERS, dates)
    decisions = _decisions(dates, exposure=1.0)
    _, _, exposure_log = simulate_basket(
        tickers=TICKERS,
        price_data=price_data,
        trading_dates=dates,
        decisions=decisions,
        tc_bps=0,
        slip_bps=0,
    )
    rebalance_dates = {e["date"] for e in exposure_log if e.get("rebalance")}
    assert "2024-01-31" in rebalance_dates  # first date always rebalances
    assert "2024-02-01" in rebalance_dates
    assert "2024-03-01" in rebalance_dates


def test_phase5_legacy_executes_current_day_decision_on_rebalance():
    dates = [date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2)]
    price_data = _flat_price_data(TICKERS, dates)
    decisions = [
        DailyRiskDecision(
            date=dates[0].isoformat(),
            target_exposure=0.0,
            risk_state="CASH",
            trigger_reason="cash",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=0.0,
            reentry_days_remaining=0,
        ),
        DailyRiskDecision(
            date=dates[1].isoformat(),
            target_exposure=1.0,
            risk_state="FULL",
            trigger_reason="full",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=0.0,
            reentry_days_remaining=0,
        ),
        DailyRiskDecision(
            date=dates[2].isoformat(),
            target_exposure=1.0,
            risk_state="FULL",
            trigger_reason="full",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=0.0,
            reentry_days_remaining=0,
        ),
    ]
    _, trades, exposure_log = simulate_basket(
        tickers=TICKERS,
        price_data=price_data,
        trading_dates=dates,
        decisions=decisions,
        tc_bps=0,
        slip_bps=0,
        timing_mode="phase5_legacy",
    )
    feb1 = next(row for row in exposure_log if row["date"] == "2024-02-01")
    feb1_buys = [t for t in trades if t["action"] == "buy" and t["date"] == "2024-02-01"]

    assert feb1["decision_exposure"] == 1.0
    assert feb1["executed_exposure"] == 1.0
    assert feb1["exposure_for_return"] == 1.0
    assert feb1["timing_mode"] == "phase5_legacy"
    assert len(feb1_buys) == len(TICKERS)


def test_live_safe_logs_today_decision_but_executes_previous_day_signal():
    dates = [date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2)]
    price_data = _flat_price_data(TICKERS, dates)
    decisions = [
        DailyRiskDecision(
            date=dates[0].isoformat(),
            target_exposure=0.0,
            risk_state="CASH",
            trigger_reason="cash",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=0.0,
            reentry_days_remaining=0,
        ),
        DailyRiskDecision(
            date=dates[1].isoformat(),
            target_exposure=1.0,
            risk_state="FULL",
            trigger_reason="full",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=0.0,
            reentry_days_remaining=0,
        ),
        DailyRiskDecision(
            date=dates[2].isoformat(),
            target_exposure=1.0,
            risk_state="FULL",
            trigger_reason="full",
            active_controls=[],
            basket_drawdown_pct=0.0,
            realized_volatility_pct=0.0,
            reentry_days_remaining=0,
        ),
    ]
    _, trades, exposure_log = simulate_basket(
        tickers=TICKERS,
        price_data=price_data,
        trading_dates=dates,
        decisions=decisions,
        tc_bps=0,
        slip_bps=0,
        timing_mode="live_safe",
    )
    feb1 = next(row for row in exposure_log if row["date"] == "2024-02-01")
    feb1_buys = [t for t in trades if t["action"] == "buy" and t["date"] == "2024-02-01"]

    assert feb1["decision_exposure"] == 1.0
    assert feb1["executed_exposure"] == 0.0
    assert feb1["exposure_for_return"] == 0.0
    assert feb1["timing_mode"] == "live_safe"
    assert feb1["reason"] == "cash"
    assert len(feb1_buys) == 0
