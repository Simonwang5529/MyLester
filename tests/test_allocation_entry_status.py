"""Tests for 5-tier entry_status, risk-sized buy plans, and backward compat."""
from __future__ import annotations

import pytest
from mypeice.agents.investment.allocation import AllocationService


def _make_portfolio(ticker: str, value: float, total: float) -> dict:
    positions = []
    if value > 0:
        positions.append(
            {"ticker": ticker, "current_value": value, "current_price": 100.0}
        )
    return {"positions": positions, "total_value": total}


def _get_row(result: dict, ticker: str) -> dict:
    for row in result["allocation_rows"]:
        if row["ticker"] == ticker.upper():
            return row
    raise KeyError(ticker)


def _get_buy_row(result: dict, ticker: str) -> dict:
    for row in result["buy_plan"]:
        if row["ticker"] == ticker.upper():
            return row
    raise KeyError(ticker)


# ── test 1 ────────────────────────────────────────────────────────────────────
def test_buy_now_when_underweight():
    """gap > threshold, ticker not in blocked → entry_status='buy_now'."""
    svc = AllocationService()
    portfolio = _make_portfolio("AAPL", 0.0, 10_000.0)
    result = svc.recommend_allocation(
        portfolio,
        cash_available=5_000.0,
        target_weights={"AAPL": 1.0},
        optimize_targets=False,
    )
    row = _get_row(result, "AAPL")
    assert row["entry_status"] == "buy_now"


# ── test 2 ────────────────────────────────────────────────────────────────────
def test_buy_pullback_when_overextended():
    """same gap, ticker in overextended_tickers → entry_status='buy_pullback'."""
    svc = AllocationService()
    portfolio = _make_portfolio("AAPL", 0.0, 10_000.0)
    result = svc.recommend_allocation(
        portfolio,
        cash_available=5_000.0,
        target_weights={"AAPL": 1.0},
        optimize_targets=False,
        overextended_tickers={"AAPL"},
    )
    row = _get_row(result, "AAPL")
    assert row["entry_status"] == "buy_pullback"


# ── test 3 ────────────────────────────────────────────────────────────────────
def test_avoid_when_blocked():
    """ticker in blocked → entry_status='avoid'."""
    svc = AllocationService()
    portfolio = _make_portfolio("AAPL", 0.0, 10_000.0)
    result = svc.recommend_allocation(
        portfolio,
        cash_available=5_000.0,
        target_weights={"AAPL": 1.0},
        optimize_targets=False,
        blocked_buy_tickers={"AAPL"},
    )
    row = _get_row(result, "AAPL")
    assert row["entry_status"] == "avoid"


# ── test 4 ────────────────────────────────────────────────────────────────────
def test_hold_existing_when_at_weight():
    """gap within tolerance, owned.

    When weight <= max_position_pct → hold_existing.
    When weight > max_position_pct (single-stock 100%) → avoid_adding (over-cap).
    """
    svc = AllocationService()
    # Single stock at 100% weight exceeds the default max_position_pct (10%)
    # → expect the new avoid_adding / hold_or_trim status
    portfolio = _make_portfolio("AAPL", 10_000.0, 10_000.0)
    result = svc.recommend_allocation(
        portfolio,
        cash_available=0.0,
        target_weights={"AAPL": 1.0},
        optimize_targets=False,
    )
    row = _get_row(result, "AAPL")
    # 100% in one position always exceeds max_position_pct cap → avoid_adding
    assert row["entry_status"] == "avoid_adding"
    assert row["action"] == "hold_or_trim"

    # Verify hold_existing is returned when position is within the cap.
    # Give AAPL only 5% weight (well under the 10% default cap).
    portfolio2 = {
        "total_value": 10_000.0,
        "positions": [
            {"ticker": "AAPL", "current_value": 500.0, "current_price": 150.0},
            {"ticker": "MSFT", "current_value": 9_500.0, "current_price": 400.0},
        ],
    }
    result2 = svc.recommend_allocation(
        portfolio2,
        cash_available=0.0,
        target_weights={"AAPL": 0.05, "MSFT": 0.95},
        optimize_targets=False,
    )
    row2 = _get_row(result2, "AAPL")
    assert row2["entry_status"] == "hold_existing"


# ── test 5 ────────────────────────────────────────────────────────────────────
def test_watch_only_when_not_owned():
    """gap within tolerance, not owned → entry_status='watch_only'."""
    svc = AllocationService()
    # Give two tickers; make TSLA's gap tiny by giving it nearly the right weight
    # total_value=10_000, investable=10_000 (no cash)
    # AAPL target 0.99, TSLA target 0.01 → TSLA target_value=100, gap=100
    # threshold = max(100, 10000*0.015) = max(100,150) = 150 → gap 100 < 150 → not buy
    portfolio = {"positions": [], "total_value": 10_000.0}
    result = svc.recommend_allocation(
        portfolio,
        cash_available=0.0,
        target_weights={"AAPL": 0.99, "TSLA": 0.01},
        optimize_targets=False,
    )
    row = _get_row(result, "TSLA")
    assert row["entry_status"] == "watch_only"


# ── test 6 ────────────────────────────────────────────────────────────────────
def test_risk_sized_plan_used_when_provided():
    """When risk_sized_plans has entry, buy_plan row uses position_size_dollars and stop fields."""
    svc = AllocationService()
    portfolio = _make_portfolio("AAPL", 0.0, 10_000.0)
    exit_plan = {
        "position_size_dollars": 2500.0,
        "stop_price": 95.0,
        "stop_basis": "atr",
        "stop_distance_pct": 0.05,
        "risk_per_share": 5.0,
        "max_loss_dollars": 125.0,
        "take_profit_1": 112.0,
        "take_profit_2": 125.0,
        "max_holding_days": 15,
    }
    result = svc.recommend_allocation(
        portfolio,
        cash_available=5_000.0,
        target_weights={"AAPL": 1.0},
        optimize_targets=False,
        risk_sized_plans={"AAPL": exit_plan},
    )
    buy_row = _get_buy_row(result, "AAPL")
    assert buy_row["amount"] == 2500.0
    assert buy_row["plan_type"] == "risk_sized"
    assert buy_row["stop_price"] == 95.0
    assert buy_row["stop_basis"] == "atr"
    assert buy_row["stop_distance_pct"] == 0.05
    assert buy_row["risk_per_share"] == 5.0
    assert buy_row["max_loss_dollars"] == 125.0
    assert buy_row["take_profit_1"] == 112.0
    assert buy_row["take_profit_2"] == 125.0
    assert buy_row["max_holding_days"] == 15


def test_recommendation_uses_entry_status_not_legacy_action() -> None:
    svc = AllocationService()
    portfolio = _make_portfolio("AAPL", 0.0, 10_000.0)

    result = svc.recommend_allocation(
        portfolio,
        cash_available=5_000.0,
        target_weights={"AAPL": 1.0},
        optimize_targets=False,
    )

    assert _get_row(result, "AAPL")["action"] == "buy"
    assert _get_row(result, "AAPL")["entry_status"] == "buy_now"
    assert "Prioritize AAPL" in result["recommendation"]


# ── test 7 ────────────────────────────────────────────────────────────────────
def test_action_backward_compat_values():
    """action field keeps old-style values; entry_status has new 5-tier values."""
    svc = AllocationService()
    portfolio = {
        "positions": [
            {"ticker": "AAPL", "current_value": 3_000.0, "current_price": 150.0},
        ],
        "total_value": 10_000.0,
    }
    result = svc.recommend_allocation(
        portfolio,
        cash_available=2_000.0,
        target_weights={"AAPL": 0.5, "TSLA": 0.3, "MSFT": 0.2},
        optimize_targets=False,
        blocked_buy_tickers={"TSLA"},
        overextended_tickers={"MSFT"},
    )
    old_action_values = {"buy", "blocked_ai", "hold", "overweight", "hold_or_trim"}
    new_status_values = {
        "buy_now", "buy_pullback", "avoid",
        "hold_existing", "watch_only", "avoid_adding",
    }
    for row in result["allocation_rows"]:
        assert row["action"] in old_action_values, (
            f"{row['ticker']}: unexpected action={row['action']}"
        )
        assert row["entry_status"] in new_status_values, (
            f"{row['ticker']}: unexpected entry_status={row['entry_status']}"
        )
    # Blocked ticker gets action=blocked_ai, entry_status=avoid
    tsla = next(r for r in result["allocation_rows"] if r["ticker"] == "TSLA")
    assert tsla["action"] == "blocked_ai"
    assert tsla["entry_status"] == "avoid"
    # Overextended ticker gets action=buy, entry_status=buy_pullback
    msft = next(r for r in result["allocation_rows"] if r["ticker"] == "MSFT")
    assert msft["action"] == "buy"
    assert msft["entry_status"] == "buy_pullback"
