"""Buy-set policy race harness — TDD.

The race compares daily buy-set policies (equal-weight hold, old selector top-N,
pure AI-Infra actionable_now) over a fixed eligible pool on one shared
split-adjusted close panel, so the execution convention is identical across arms.
"""
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.shadow_live.buyset_race import (
    actionable_now_buyset,
    cohort_basket_return,
    curve_metrics,
    daily_momentum_composite,
    daily_selector_buyset,
    race_buyset,
    run_buyset_race,
    run_daily_buyset_nav,
    selector_topn_buyset,
    verdict_three_value,
)
from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import (
    compute_equal_weight_buy_hold,
)


def _ohlc(rows: list[tuple[str, float, float]]) -> list[dict[str, Any]]:
    """rows of (date, open, close)."""
    return [{"date": d, "open": str(o), "close": str(c)} for d, o, c in rows]


def _panel() -> dict[str, list[dict[str, str]]]:
    return {
        "AAA": [
            {"date": "2026-05-01", "close": "100"},
            {"date": "2026-05-04", "close": "110"},
            {"date": "2026-05-05", "close": "121"},
        ],
        "BBB": [
            {"date": "2026-05-01", "close": "50"},
            {"date": "2026-05-04", "close": "45"},
            {"date": "2026-05-05", "close": "60"},
        ],
    }


def test_equal_weight_hold_arm_reproduces_buy_hold_engine() -> None:
    """Arm 1 (own the eligible pool, do nothing) must reproduce the trusted
    buy-hold engine exactly — the correctness oracle for the price spine."""
    panel = _panel()
    report = race_buyset(
        panel=panel,
        eligible_tickers=["AAA", "BBB"],
        start_date="2026-05-01",
        arms=("equal_weight_hold",),
    )
    expected = compute_equal_weight_buy_hold(
        panel=panel, tickers=["AAA", "BBB"], start_date="2026-05-01"
    )
    arm = report["arms"]["equal_weight_hold"]["metrics"]
    assert arm["total_return"] == expected["metrics"]["total_return"]
    assert arm["max_drawdown"] == expected["metrics"]["max_drawdown"]


def test_single_cohort_holding_period_return_enters_next_open_exits_close() -> None:
    """One buy-set on a decision day: enter at the next trading day's OPEN,
    hold 5 trading days, exit at that day's CLOSE, equal-weight the basket.

    AAA: open@05-04=100 -> close@05-08=120 = +20%
    BBB: open@05-04=200 -> close@05-08=180 = -10%
    equal-weight basket = +5% -> total_return 0.05
    """
    days = ["2026-05-04", "2026-05-05", "2026-05-06", "2026-05-07", "2026-05-08"]
    aaa_opens = [100, 101, 102, 103, 104]
    aaa_closes = [101, 102, 103, 104, 120]
    bbb_opens = [200, 199, 198, 197, 196]
    bbb_closes = [199, 198, 197, 196, 180]
    panel = {
        "AAA": _ohlc([("2026-05-01", 99, 99)] + list(zip(days, aaa_opens, aaa_closes))),
        "BBB": _ohlc([("2026-05-01", 199, 199)] + list(zip(days, bbb_opens, bbb_closes))),
    }
    assert cohort_basket_return(
        panel=panel,
        tickers=["AAA", "BBB"],
        decision_date="2026-05-01",
        holding_days=5,
    ) == 0.05


def test_laddered_nav_deploys_one_slice_per_decision_day() -> None:
    """A single isolated cohort only deploys 1/holding_days of capital — the
    rest sits in cash. holding_days=2, basket +10% on half capital -> +5% NAV.
    This is what makes a sparse arm show up as low participation, not free alpha.
    """
    panel = {
        "AAA": _ohlc([
            ("2026-05-01", 99, 99),
            ("2026-05-04", 100, 105),  # entry open 100
            ("2026-05-05", 106, 110),  # exit close 110 -> +10%
        ]),
    }
    nav = run_daily_buyset_nav(
        panel=panel,
        buyset_by_date={"2026-05-01": ["AAA"]},
        holding_days=2,
        initial_capital=1000.0,
    )
    m = nav["metrics"]
    assert m["total_return"] == 0.05
    assert m["capital_utilization_rate"] == 0.5
    assert m["avg_active_cohorts"] == 1.0
    assert m["empty_days"] == 0
    assert "avg_gross_exposure" in m


def test_laddered_nav_caps_capital_at_one_x_with_overlap() -> None:
    """Two cohorts overlapping must never deploy more than 1x capital
    (no implicit leverage / double-counting)."""
    panel = {
        "AAA": _ohlc([
            ("2026-05-01", 99, 99),
            ("2026-05-04", 100, 100),
            ("2026-05-05", 100, 100),
            ("2026-05-06", 100, 100),
        ]),
        "BBB": _ohlc([
            ("2026-05-01", 49, 49),
            ("2026-05-04", 50, 50),
            ("2026-05-05", 50, 50),
            ("2026-05-06", 50, 50),
        ]),
    }
    nav = run_daily_buyset_nav(
        panel=panel,
        buyset_by_date={"2026-05-01": ["AAA"], "2026-05-04": ["BBB"]},
        holding_days=2,
        initial_capital=1000.0,
    )
    # flat prices -> NAV stays 1000, never exceeds it despite 2 overlapping cohorts
    assert nav["metrics"]["total_return"] == 0.0
    assert nav["metrics"]["peak_gross_exposure"] <= 1000.0 + 1e-6
    assert nav["metrics"]["empty_days"] == 0


def test_selector_topn_buyset_takes_selected_names_ordered_by_rank() -> None:
    """Arm 2 buy-set = the names the old selector actually picked
    (daily_selected), ordered by selector_rank, capped at N. Non-selected
    names are excluded even if present in the artifact."""
    rows = [
        {"ticker": "AAA", "daily_selected": True, "selector_rank": 2},
        {"ticker": "BBB", "daily_selected": False, "selector_rank": 1},
        {"ticker": "CCC", "daily_selected": True, "selector_rank": 4},
        {"ticker": "DDD", "daily_selected": True, "selector_rank": 1},
        {"ticker": "EEE", "daily_selected": True, "selector_rank": 3},
    ]
    assert selector_topn_buyset(rows, n=3) == ["DDD", "AAA", "EEE"]


def test_actionable_now_buyset_keeps_only_actionable_router_queue() -> None:
    """Arm 3 buy-set = names the AI-Infra router puts in actionable_now.
    All other router states (do_not_chase, watch, no_current_edge) are excluded.
    """
    rows = [
        {"ticker": "AAA"},
        {"ticker": "BBB"},
        {"ticker": "CCC"},
        {"ticker": "DDD"},
    ]
    fake_queue = {
        "AAA": "actionable_now",
        "BBB": "extended_do_not_chase",
        "CCC": "actionable_now",
        "DDD": "no_current_edge",
    }

    def fake_classifier(row, *, market_regime=None, **kwargs):
        # PIT guard: extraction must NOT inject the static setup_maturity file
        assert "setup_maturity" not in kwargs or kwargs["setup_maturity"] in (None, {})
        ticker = str(row["ticker"]).upper()
        return {"ticker": ticker, "router_queue": fake_queue[ticker]}

    buyset = actionable_now_buyset(rows, market_regime="risk_on", classifier=fake_classifier)
    assert buyset == ["AAA", "CCC"]


def test_curve_metrics_uniform_formulas() -> None:
    """All arms must be scored by one identical metric formula for fairness."""
    values = [100.0, 110.0, 99.0, 121.0]
    m = curve_metrics(values, initial_capital=100.0)
    assert m["total_return"] == 0.21
    assert m["max_drawdown"] == round(99.0 / 110.0 - 1.0, 10)
    assert m["n_days"] == 4
    assert m["sharpe"] is not None


def test_verdict_underpowered_when_sample_too_small() -> None:
    diffs = [0.05, 0.04, 0.06]  # strong but n=3
    assert verdict_three_value(diffs, min_n=30)["verdict"] == "underpowered"


def test_verdict_powered_win_and_no_edge_are_symmetric() -> None:
    # consistent positive edge with realistic noise -> powered_win
    win = [0.02 + (0.002 if i % 2 else -0.002) for i in range(40)]
    assert verdict_three_value(win, min_n=30)["verdict"] == "powered_win"
    # zero-centred -> no powered conclusion either way
    flat = [0.02, -0.02] * 20
    assert verdict_three_value(flat, min_n=30)["verdict"] == "powered_no_edge"
    # consistent negative edge -> powered_loss (symmetric)
    loss = [-0.02 + (0.002 if i % 2 else -0.002) for i in range(40)]
    assert verdict_three_value(loss, min_n=30)["verdict"] == "powered_loss"


def test_run_buyset_race_orchestrates_arms_eligible_and_verdict() -> None:
    """End-to-end smoke: only paper_trade_eligible & non-watch names enter; all
    three arms and the symmetric verdict are produced."""
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06",
            "2026-05-07", "2026-05-08", "2026-05-11"]
    panel = {
        t: _ohlc([(d, 100 + i, 101 + i) for i, d in enumerate(days)])
        for t in ("AAA", "BBB", "CCC")
    }
    universe_rows = [
        {"ticker": "AAA", "paper_trade_eligible": True, "watch_only": False},
        {"ticker": "BBB", "paper_trade_eligible": True, "watch_only": False},
        {"ticker": "CCC", "paper_trade_eligible": False, "watch_only": True},  # excluded
    ]
    selector_rows_by_date = {
        "2026-05-01": [
            {"ticker": "AAA", "daily_selected": True, "selector_rank": 1},
            {"ticker": "CCC", "daily_selected": True, "selector_rank": 2},
        ],
    }
    report = run_buyset_race(
        panel=panel,
        selector_rows_by_date=selector_rows_by_date,
        universe_rows=universe_rows,
        holding_days=3,
        top_n=3,
        min_n=30,
    )
    assert report["eligible_count"] == 2  # CCC excluded
    assert set(report["arms"]) == {"equal_weight_hold", "old_selector_topn", "ai_infra_actionable"}
    # CCC was selected but is not eligible -> arm never buys it
    assert "verdict_vs_full_pool" in report["arms"]["old_selector_topn"]
    assert report["arms"]["old_selector_topn"]["verdict_vs_full_pool"]["verdict"] == "underpowered"


def test_daily_momentum_composite_is_pit_and_higher_for_stronger_trend() -> None:
    """Daily light selector score uses only closes up to as_of (PIT) and ranks a
    stronger multi-horizon up-trend above a flat name."""
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14,
                                         15, 18, 19, 20, 21, 22, 25, 26, 27, 28, 29)]
    strong = _ohlc([(d, 100 + 2 * i, 100 + 2 * i) for i, d in enumerate(days)])
    flat = _ohlc([(d, 100, 100) for d in days])
    panel = {"STRONG": strong, "FLAT": flat}
    calendar = days
    as_of = "2026-05-28"  # decision day; uses closes up to here only
    s_strong = daily_momentum_composite(panel, "STRONG", as_of, calendar=calendar)
    s_flat = daily_momentum_composite(panel, "FLAT", as_of, calendar=calendar)
    assert s_flat == 0.0
    assert s_strong > s_flat


def test_daily_selector_buyset_takes_top_n_by_composite_within_eligible() -> None:
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14,
                                         15, 18, 19, 20, 21, 22, 25, 26, 27, 28, 29)]

    def ramp(slope: float) -> list[dict[str, Any]]:
        return _ohlc([(d, 100 + slope * i, 100 + slope * i) for i, d in enumerate(days)])

    panel = {"AAA": ramp(3.0), "BBB": ramp(1.0), "CCC": ramp(2.0), "DDD": ramp(0.0)}
    buyset = daily_selector_buyset(
        panel, "2026-05-28", eligible=["AAA", "BBB", "CCC", "DDD"], n=2, calendar=days
    )
    assert buyset == ["AAA", "CCC"]
