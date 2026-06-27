import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from paper_trading_engine import (
    PaperTradingSession,
    compute_basket_return,
    compute_target_weights,
    estimate_tc_drag_bps,
    run_paper_day,
)


TICKERS = ["NVDA", "AMD"]
STRATEGY_RULES = {
    "vol_target": 0.20,
    "vol_window": 40,
    "trend_filter": "basket_gt_50ma",
    "on_fail_exposure": 0.00,
    "dd_reduce_threshold": -0.08,
    "dd_exit_threshold": -0.12,
    "dd_reduce_exposure": 0.50,
    "dd_exit_exposure": 0.00,
    "dd_reentry_days": 10,
    "dd_reentry_exposure": 0.75,
}
CONFIG = {
    "tc_bps": 10,
    "slip_bps": 10,
    "exposure_jump_threshold_pp": 0.25,
}


def _bm_prices(val: float = 100.0) -> dict[str, float]:
    return {"QQQ": val, "SPY": val, "SMH": val, "XLK": val}


def test_compute_basket_return_equal_weight():
    today = {"NVDA": 110.0, "AMD": 110.0}
    prev = {"NVDA": 100.0, "AMD": 100.0}
    ret = compute_basket_return(TICKERS, today, prev)
    assert ret is not None
    assert abs(ret - 0.10) < 1e-9


def test_compute_basket_return_partial_tickers():
    today = {"NVDA": 110.0}
    prev = {"NVDA": 100.0, "AMD": 100.0}
    ret = compute_basket_return(TICKERS, today, prev)
    assert ret is None


def test_compute_basket_return_mixed():
    today = {"NVDA": 120.0, "AMD": 100.0}
    prev = {"NVDA": 100.0, "AMD": 100.0}
    ret = compute_basket_return(TICKERS, today, prev)
    assert ret is not None
    assert abs(ret - 0.10) < 1e-9


def test_compute_target_weights_sum_to_exposure():
    tickers = ["A", "B", "C", "D"]
    prices = {"A": 10.0, "B": 20.0, "C": 30.0, "D": 40.0}
    weights = compute_target_weights(tickers, 0.80, prices)
    assert abs(sum(weights.values()) - 0.80) < 1e-9
    assert len(weights) == 4


def test_compute_target_weights_zero_exposure():
    tickers = ["A", "B"]
    prices = {"A": 10.0, "B": 20.0}
    weights = compute_target_weights(tickers, 0.0, prices)
    assert all(w == 0.0 for w in weights.values())


def test_estimate_tc_drag_no_change():
    drag = estimate_tc_drag_bps(0.75, 0.75, tc_bps=10, slip_bps=10)
    assert drag == 0.0


def test_estimate_tc_drag_full_exit():
    drag = estimate_tc_drag_bps(1.0, 0.0, tc_bps=10, slip_bps=10)
    assert drag == 20.0


def test_paper_session_day0_initializes():
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    today = date(2026, 6, 9)
    ticker_prices = {"NVDA": 100.0, "AMD": 80.0}
    bm_prices = _bm_prices(100.0)

    state, orders, pnl, events, session = run_paper_day(
        today=today,
        ticker_prices=ticker_prices,
        benchmark_prices=bm_prices,
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="hybrid__vol20_basket50ma_dd10",
        config=CONFIG,
    )
    assert state.trading_day_index == 0
    assert abs(pnl.paper_nav - 10_000.0) < 1.0
    assert pnl.daily_hit is False
    assert len(orders) == len(TICKERS)
    assert abs(pnl.qqq_nav - 100.0) < 1e-6
    assert session.trading_day_index == 1
    assert events == []


def test_paper_session_day1_updates_nav():
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    d0 = date(2026, 6, 9)
    p0 = {"NVDA": 100.0, "AMD": 80.0}
    _, _, _, _, session = run_paper_day(
        today=d0,
        ticker_prices=p0,
        benchmark_prices=_bm_prices(100.0),
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="s",
        config=CONFIG,
    )
    d1 = date(2026, 6, 10)
    p1 = {"NVDA": 110.0, "AMD": 88.0}
    state, _, pnl, _, session = run_paper_day(
        today=d1,
        ticker_prices=p1,
        benchmark_prices=_bm_prices(110.0),
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="s",
        config=CONFIG,
    )
    assert pnl.paper_daily_return_pct != 0.0 or state.target_exposure == 0.0
    assert pnl.paper_nav > 0
    assert state.trading_day_index == 1
    assert session.trading_day_index == 2


def test_blocked_day_maintains_previous_exposure():
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    d0 = date(2026, 6, 9)
    _, _, _, _, session = run_paper_day(
        today=d0,
        ticker_prices={"NVDA": 100.0, "AMD": 80.0},
        benchmark_prices=_bm_prices(100.0),
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="s",
        config=CONFIG,
    )
    prev_exposure = session.previous_signal_exposure
    d1 = date(2026, 6, 10)
    state, orders, _, events, session = run_paper_day(
        today=d1,
        ticker_prices={"NVDA": 110.0},
        benchmark_prices=_bm_prices(110.0),
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="s",
        config=CONFIG,
    )
    assert state.orders_blocked is True
    assert session.previous_signal_exposure == prev_exposure
    assert all(o.shadow_action == "BLOCKED" for o in orders)
    assert any(e.event_type == "MISSING_PRICE" for e in events)


def test_drawdown_warning_emitted_when_nav_falls():
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    session.paper_nav = 8_900.0
    session.paper_peak_nav = 10_000.0

    d0 = date(2026, 6, 9)
    state, _, _, events, _ = run_paper_day(
        today=d0,
        ticker_prices={"NVDA": 100.0, "AMD": 80.0},
        benchmark_prices=_bm_prices(100.0),
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="s",
        config=CONFIG,
    )
    assert state.drawdown_level in (
        "WARNING",
        "PAPER_RISK_REVIEW",
        "PAPER_STOP_CONDITION",
    )
    assert any("DRAWDOWN" in e.event_type for e in events)
