from __future__ import annotations

import pandas as pd

from scripts.audit_exit_engine_attribution import audit_exit_trade, summarize_by_trigger


def test_audit_exit_trade_marks_positive_hold_delta_as_exit_hurt() -> None:
    trade = {
        "ticker": "AAA",
        "side": "SELL",
        "timestamp": "2026-06-02T15:00:00Z",
        "entry_timestamp": "2026-06-01T14:00:00Z",
        "entry_fill_price": 100.0,
        "simulated_fill_price": 95.0,
        "quantity": 10,
        "realized_pnl": -50.0,
        "exit_trigger": "hard_stop",
        "exit_decision": "sell",
    }
    history = pd.DataFrame(
        [
            {"close": 100.0, "high": 101.0, "low": 99.0},
            {"close": 95.0, "high": 96.0, "low": 94.0},
            {"close": 110.0, "high": 111.0, "low": 108.0},
        ],
        index=[
            pd.Timestamp("2026-06-01T14:00:00Z"),
            pd.Timestamp("2026-06-02T15:00:00Z"),
            pd.Timestamp("2026-06-03T20:00:00Z"),
        ],
    )

    row = audit_exit_trade(trade, history)

    assert row is not None
    assert row["hold_1d_pnl"] == 100.0
    assert row["hold_1d_delta_vs_actual"] == 150.0


def test_summarize_by_trigger_keeps_exit_rules_separate() -> None:
    rows = [
        {"exit_trigger": "hard_stop", "actual_realized_pnl": -50, "actual_realized_return": -0.05, "hold_3d_delta_vs_actual": 10},
        {"exit_trigger": "time_stop", "actual_realized_pnl": 20, "actual_realized_return": 0.02, "hold_3d_delta_vs_actual": -5},
    ]

    summary = summarize_by_trigger(rows)

    by_trigger = {row["exit_trigger"]: row for row in summary}
    assert by_trigger["hard_stop"]["actual_realized_pnl"] == -50
    assert by_trigger["hard_stop"]["hold_3d_exit_hurt_count"] == 1
    assert by_trigger["time_stop"]["actual_realized_pnl"] == 20
    assert by_trigger["time_stop"]["hold_3d_exit_helped_count"] == 1
