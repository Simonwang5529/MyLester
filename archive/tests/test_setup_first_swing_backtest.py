"""Setup-first Lester swing backtest — observation-only TDD."""
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.shadow_live.setup_first_swing_backtest import (
    classify_price_setup,
    run_setup_first_swing_backtest,
    setup_first_buyset,
)


def _ohlc(rows: list[tuple[str, float, float]]) -> list[dict[str, Any]]:
    """rows of (date, open, close)."""
    return [{"date": d, "open": str(o), "close": str(c)} for d, o, c in rows]


def test_setup_first_buyset_prioritizes_setup_family_before_score() -> None:
    """The proposed method is setup-first: score is only a tie-breaker within
    the same setup family, not the global steering wheel."""
    candidates = [
        {
            "ticker": "EXT",
            "setup_family": "extended_momentum_risk",
            "setup_score": 0.99,
        },
        {
            "ticker": "PULL_LOW",
            "setup_family": "stage2_pullback",
            "setup_score": 0.10,
        },
        {
            "ticker": "PULL_HIGH",
            "setup_family": "stage2_pullback",
            "setup_score": 0.40,
        },
        {
            "ticker": "BRK",
            "setup_family": "momentum_breakout",
            "setup_score": 0.30,
        },
    ]
    buyset = setup_first_buyset(candidates, n=3)
    assert buyset == ["PULL_HIGH", "PULL_LOW", "BRK"]


def test_price_setup_classification_is_point_in_time_daily_only() -> None:
    """A pullback candidate should be recognized from prices up to the decision
    day, without using future closes."""
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15)]
    # Strong advance, then a shallow pullback from the latest high while still
    # above the medium-term average.
    closes = [100, 104, 108, 112, 116, 120, 118, 116, 115, 114, 113]
    panel = {"AAA": _ohlc([(d, c, c) for d, c in zip(days, closes)])}
    state = classify_price_setup(panel, "AAA", "2026-05-15", calendar=days)
    assert state["setup_family"] == "stage2_pullback"
    assert state["setup_score"] > 0
    assert state["as_of"] == "2026-05-15"


def test_run_setup_first_swing_backtest_reports_evidence_grade_and_limits() -> None:
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 18)]

    def series(base: float, pattern: list[float]) -> list[dict[str, Any]]:
        values = [base + p for p in pattern]
        return _ohlc([(d, v, v) for d, v in zip(days, values)])

    panel = {
        "AAA": series(100, [0, 4, 8, 12, 16, 20, 18, 16, 15, 14, 13, 16]),
        "BBB": series(80, [0, 1, 2, 3, 4, 5, 4, 3, 3, 2, 2, 3]),
        "CCC": series(50, [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
    }
    universe_rows = [
        {"ticker": "AAA", "paper_trade_eligible": True, "watch_only": False},
        {"ticker": "BBB", "paper_trade_eligible": True, "watch_only": False},
        {"ticker": "CCC", "paper_trade_eligible": True, "watch_only": False},
    ]
    report = run_setup_first_swing_backtest(
        panel=panel,
        universe_rows=universe_rows,
        decision_dates=days[:-3],
        holding_days_grid=(3,),
        top_n=2,
        min_n=30,
    )
    assert report["contract"] == "setup_first_swing_backtest_v0"
    assert report["evidence_grade"] == "same_pool_price_setup_policy_backtest_not_full_lester_promotion"
    assert "not_full_lester_promotion" in report["honest_limits"]
    assert report["arms"] == ["equal_weight_hold", "daily_momentum_topn", "setup_first_topn"]
    holding = report["by_holding_days"]["holding_3d"]
    assert set(holding) >= {"equal_weight_hold", "daily_momentum_topn", "setup_first_topn"}
    assert (
        holding["setup_first_topn"]["verdict_vs_full_pool"]["verdict"]
        == "overlapping_window_not_independent"
    )
    assert holding["setup_first_topn"]["verdict_vs_full_pool"]["raw_effective_n"] > 0
    assert "raw_iid_verdict_vs_full_pool" in holding["setup_first_topn"]
    assert holding["setup_first_topn"]["setup_family_counts"]["stage2_pullback"] > 0


def test_non_overlapping_setup_first_keeps_iid_verdict() -> None:
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 18)]
    panel = {
        "AAA": _ohlc([(d, 100 + i, 100 + i) for i, d in enumerate(days)]),
        "BBB": _ohlc([(d, 80, 80) for d in days]),
    }
    universe_rows = [
        {"ticker": "AAA", "paper_trade_eligible": True, "watch_only": False},
        {"ticker": "BBB", "paper_trade_eligible": True, "watch_only": False},
    ]
    report = run_setup_first_swing_backtest(
        panel=panel,
        universe_rows=universe_rows,
        decision_dates=days[:-3],
        holding_days_grid=(3,),
        top_n=1,
        min_n=30,
        frequency="non_overlapping",
    )
    verdict = report["by_holding_days"]["holding_3d"]["setup_first_topn"][
        "verdict_vs_full_pool"
    ]
    assert verdict["verdict"] == "underpowered"
    assert "raw_iid_verdict_vs_full_pool" not in report["by_holding_days"]["holding_3d"][
        "setup_first_topn"
    ]


def test_true_weekly_overlapping_holding_is_not_reported_as_powered() -> None:
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 18, 19, 20)]
    panel = {
        "AAA": _ohlc([(d, 100 + i, 100 + i) for i, d in enumerate(days)]),
        "BBB": _ohlc([(d, 80, 80) for d in days]),
    }
    universe_rows = [
        {"ticker": "AAA", "paper_trade_eligible": True, "watch_only": False},
        {"ticker": "BBB", "paper_trade_eligible": True, "watch_only": False},
    ]
    report = run_setup_first_swing_backtest(
        panel=panel,
        universe_rows=universe_rows,
        decision_dates=days[:-6],
        holding_days_grid=(6,),
        top_n=1,
        min_n=30,
        frequency="weekly",
    )
    block = report["by_holding_days"]["holding_6d"]
    assert block["schedule"]["stride_trading_days"] == 5
    verdict = block["setup_first_topn"]["verdict_vs_full_pool"]
    assert verdict["verdict"] == "overlapping_window_not_independent"
    assert verdict["holding_days"] == 6
    assert "raw_iid_verdict_vs_full_pool" in block["setup_first_topn"]
