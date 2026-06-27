from __future__ import annotations

from datetime import date

from mypeice.agents.investment.shadow_live.forward_outcome_tracker import (
    ForwardOutcomeState,
    compute_forward_outcomes,
)


def _trade() -> dict:
    return {
        "signal_ledger_id": "sig-1",
        "paper_trade_id": "trade-1",
        "ticker": "AAA",
        "entry_date": "2026-06-10",
        "simulated_fill_price": 100.0,
        "paper_trade_created": True,
    }


def test_outcomes_remain_pending_until_horizons_mature() -> None:
    rows = compute_forward_outcomes(
        [_trade()],
        {"AAA": [{"date": "2026-06-10", "low": 99, "high": 101, "close": 100.5}]},
        as_of=date(2026, 6, 10),
    )

    row = rows[0]
    assert row["signal_ledger_id"] == "sig-1"
    assert row["paper_trade_id"] == "trade-1"
    assert row["forward_1d_state"] == ForwardOutcomeState.PENDING_HORIZON_NOT_MATURED.value
    assert row["forward_3d_state"] == ForwardOutcomeState.PENDING_HORIZON_NOT_MATURED.value
    assert row["forward_1d_return"] is None
    assert row["forward_3d_return"] is None


def test_missing_price_history_does_not_become_zero_return() -> None:
    rows = compute_forward_outcomes(
        [_trade()],
        {"AAA": [{"date": "2026-06-10", "low": 99, "high": 101, "close": 100.5}]},
        as_of=date(2026, 6, 15),
    )

    row = rows[0]
    assert row["forward_1d_state"] == ForwardOutcomeState.MISSING_PRICE_HISTORY.value
    assert row["forward_3d_state"] == ForwardOutcomeState.MISSING_PRICE_HISTORY.value
    assert row["forward_1d_return"] is None
    assert row["forward_3d_return"] is None


def test_realized_outcomes_include_1d_3d_mae_and_mfe() -> None:
    rows = compute_forward_outcomes(
        [_trade()],
        {
            "AAA": [
                {"date": "2026-06-10", "low": 99, "high": 101, "close": 100.0},
                {"date": "2026-06-11", "low": 98, "high": 104, "close": 103.0},
                {"date": "2026-06-12", "low": 96, "high": 105, "close": 101.0},
                {"date": "2026-06-15", "low": 97, "high": 106, "close": 105.0},
            ]
        },
        as_of=date(2026, 6, 15),
    )

    row = rows[0]
    assert row["forward_1d_state"] == ForwardOutcomeState.REALIZED.value
    assert row["forward_3d_state"] == ForwardOutcomeState.REALIZED.value
    assert row["forward_1d_return"] == 0.03
    assert row["forward_3d_return"] == 0.05
    assert row["mae_3d"] == -0.04
    assert row["mfe_3d"] == 0.06


def test_blocked_signals_do_not_create_fake_outcomes() -> None:
    blocked = _trade()
    blocked["paper_trade_created"] = False
    blocked["blocked_reason"] = "stale_quote"

    rows = compute_forward_outcomes(
        [blocked],
        {"AAA": []},
        as_of=date(2026, 6, 15),
    )

    row = rows[0]
    assert row["forward_1d_state"] == ForwardOutcomeState.BLOCKED_NO_FILL.value
    assert row["forward_3d_state"] == ForwardOutcomeState.BLOCKED_NO_FILL.value
    assert row["forward_1d_return"] is None
    assert row["forward_3d_return"] is None
