"""Tests for phase13_selection_attribution — pure candidate-day dataset with outcome labels.

TDD: tests written before the module exists. Run order: all tests in this file
must pass after implementation; the pre-existing test suite may have up to 7
unrelated failures that are not our concern.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Step 1 — outcome label coverage (7 cases)
# ---------------------------------------------------------------------------

def test_outcome_labels_cover_selected_and_rejected_groups():
    """All 7 outcome buckets must be reachable via outcome_label_for_candidate."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        outcome_label_for_candidate,
    )

    # --- BOUGHT candidates ---

    # 1. hard_stop_loser: exit_trigger=="hard_stop" and realized_pnl < 0
    buy_hard_stop = {"realized_pnl": -500.0, "realized_return": -0.05}
    sell_hard_stop = {"exit_trigger": "hard_stop", "realized_pnl": -500.0, "realized_return": -0.05}
    buy_hard_stop["linked_sell"] = sell_hard_stop
    label = outcome_label_for_candidate(
        candidate={},
        buy=buy_hard_stop,
        qqq_alpha_10d=None,
    )
    assert label == "hard_stop_loser", f"Expected hard_stop_loser, got {label}"

    # 2. selected_big_winner via realized_return >= 0.15
    buy_big_return = {"realized_pnl": 800.0, "realized_return": 0.20}
    sell_big_return = {"exit_trigger": "time_stop", "realized_pnl": 800.0, "realized_return": 0.20}
    buy_big_return["linked_sell"] = sell_big_return
    label = outcome_label_for_candidate(
        candidate={},
        buy=buy_big_return,
        qqq_alpha_10d=None,
    )
    assert label == "selected_big_winner", f"Expected selected_big_winner (return>=0.15), got {label}"

    # 3. selected_big_winner via top-quartile PnL (not necessarily >=15% return)
    # PnL of 600 is in top quartile of [-500, -100, 200, 600] -> Q3 = 500, 600 > 500
    buy_tq = {"realized_pnl": 600.0, "realized_return": 0.05}
    sell_tq = {"exit_trigger": "time_stop", "realized_pnl": 600.0, "realized_return": 0.05}
    buy_tq["linked_sell"] = sell_tq
    label = outcome_label_for_candidate(
        candidate={"selected_pnl_q3": 500.0},
        buy=buy_tq,
        qqq_alpha_10d=None,
    )
    assert label == "selected_big_winner", f"Expected selected_big_winner (top-quartile PnL), got {label}"

    # 4. selected_positive: realized_pnl > 0, not a big winner
    buy_pos = {"realized_pnl": 50.0, "realized_return": 0.03}
    sell_pos = {"exit_trigger": "time_stop", "realized_pnl": 50.0, "realized_return": 0.03}
    buy_pos["linked_sell"] = sell_pos
    label = outcome_label_for_candidate(
        candidate={},
        buy=buy_pos,
        qqq_alpha_10d=None,
    )
    assert label == "selected_positive", f"Expected selected_positive, got {label}"

    # --- NOT BOUGHT candidates ---

    # 5. rejected_other when the candidate is not eligible_but_not_bought
    label = outcome_label_for_candidate(
        candidate={"fwd_10d_return": 0.18, "eligible_but_not_bought": False},
        buy=None,
        qqq_alpha_10d=0.02,
    )
    assert label == "rejected_other", f"Expected rejected_other when ineligible, got {label}"

    # 6. rejected_winner via fwd_10d_return >= 0.15 when eligible_but_not_bought is true
    label = outcome_label_for_candidate(
        candidate={"fwd_10d_return": 0.18, "eligible_but_not_bought": True},
        buy=None,
        qqq_alpha_10d=0.02,
    )
    assert label == "rejected_winner", f"Expected rejected_winner (fwd_10d>=0.15), got {label}"

    # 7. rejected_winner via qqq_alpha >= 0.08 when eligible_but_not_bought is true
    label = outcome_label_for_candidate(
        candidate={"fwd_10d_return": 0.05, "eligible_but_not_bought": True},
        buy=None,
        qqq_alpha_10d=0.10,
    )
    assert label == "rejected_winner", f"Expected rejected_winner (qqq_alpha>=0.08), got {label}"


def test_selected_big_winner_top_quartile_does_not_promote_non_positive_loss_heavy_trades():
    """Loss-heavy selected samples must not turn a non-positive PnL into a winner."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        outcome_label_for_candidate,
    )

    buy = {"realized_pnl": 0.0, "realized_return": 0.02}
    sell = {"exit_trigger": "time_stop", "realized_pnl": 0.0, "realized_return": 0.02}
    buy["linked_sell"] = sell

    label = outcome_label_for_candidate(
        candidate={},
        buy=buy,
        qqq_alpha_10d=None,
    )

    assert label == "non_hard_stop_loser", f"Expected non_hard_stop_loser, got {label}"


# ---------------------------------------------------------------------------
# Step 2 — trade linking
# ---------------------------------------------------------------------------

def test_link_buys_by_ticker_date_basic():
    """BUYs are keyed by (entry_date, ticker); latest SELL is attached."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        link_buys_by_ticker_date,
    )

    buy1 = {
        "side": "BUY",
        "paper_trade_id": "buy-001",
        "ticker": "AAPL",
        "entry_date": "2024-01-10",
        "realized_pnl": -200.0,
        "realized_return": -0.04,
    }
    sell1_early = {
        "side": "SELL",
        "paper_trade_id": "sell-001a",
        "matched_entry_trade_id": "buy-001",
        "exit_trigger": "hard_stop",
        "realized_pnl": -150.0,
        "realized_return": -0.03,
        "timestamp": "2024-01-12T10:00:00",
        "exit_date": "2024-01-12",
    }
    sell1_late = {
        "side": "SELL",
        "paper_trade_id": "sell-001b",
        "matched_entry_trade_id": "buy-001",
        "exit_trigger": "time_stop",
        "realized_pnl": -200.0,
        "realized_return": -0.04,
        "timestamp": "2024-01-15T10:00:00",
        "exit_date": "2024-01-15",
    }
    buy2 = {
        "side": "BUY",
        "paper_trade_id": "buy-002",
        "ticker": "msft",  # lowercase should be normalized to MSFT
        "entry_date": "2024-01-11",
        "realized_pnl": 300.0,
        "realized_return": 0.06,
    }
    # No matching sell for buy2

    report = {"trades": [buy1, sell1_early, sell1_late, buy2]}
    result = link_buys_by_ticker_date(report)

    assert ("2024-01-10", "AAPL") in result
    assert ("2024-01-11", "MSFT") in result

    aapl_buy = result[("2024-01-10", "AAPL")]
    assert aapl_buy["paper_trade_id"] == "buy-001"
    # latest SELL should be sell1_late (later timestamp)
    linked = aapl_buy.get("linked_sell")
    assert linked is not None
    assert linked["paper_trade_id"] == "sell-001b"

    msft_buy = result[("2024-01-11", "MSFT")]
    assert msft_buy.get("linked_sell") is None


def test_link_buys_ignores_sells_without_entry_id():
    """SELL rows lacking matched_entry_trade_id are silently dropped."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        link_buys_by_ticker_date,
    )

    buy = {
        "side": "BUY",
        "paper_trade_id": "buy-X",
        "ticker": "NVDA",
        "entry_date": "2024-02-01",
    }
    sell_orphan = {
        "side": "SELL",
        "paper_trade_id": "sell-orphan",
        # no matched_entry_trade_id
        "exit_trigger": "hard_stop",
        "realized_pnl": -100.0,
    }
    report = {"trades": [buy, sell_orphan]}
    result = link_buys_by_ticker_date(report)
    assert result[("2024-02-01", "NVDA")].get("linked_sell") is None


# ---------------------------------------------------------------------------
# Step 3 — forward return + qqq_alpha
# ---------------------------------------------------------------------------

def _make_panel(ticker: str, rows: list[tuple[str, float]]) -> dict[str, list[dict]]:
    """Helper: build a panel dict from (date, close) tuples."""
    return {
        ticker: [{"date": d, "close": c} for d, c in rows]
    }


def test_forward_return_basic():
    """forward_return: close horizon_days trading rows after anchor, ratio minus 1."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        forward_return,
    )

    panel = {
        "AAPL": [
            {"date": "2024-01-08", "close": 100.0},
            {"date": "2024-01-09", "close": 102.0},
            {"date": "2024-01-10", "close": 105.0},
            {"date": "2024-01-11", "close": 107.0},
            {"date": "2024-01-12", "close": 110.0},
        ]
    }
    # as_of 2024-01-09 → anchor close = 102.0; horizon 3 → row at index anchor+3 = 2024-01-12 close = 110.0
    result = forward_return(panel, "AAPL", "2024-01-09", horizon_days=3)
    assert result is not None
    assert abs(result - (110.0 / 102.0 - 1)) < 1e-9


def test_forward_return_none_when_anchor_missing():
    """Returns None when as_of date has no close on/after it."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        forward_return,
    )

    panel = {
        "AAPL": [
            {"date": "2024-01-08", "close": 100.0},
        ]
    }
    result = forward_return(panel, "AAPL", "2024-01-15", horizon_days=3)
    assert result is None


def test_forward_return_none_when_horizon_missing():
    """Returns None when there are fewer than horizon_days rows after anchor."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        forward_return,
    )

    panel = {
        "AAPL": [
            {"date": "2024-01-08", "close": 100.0},
            {"date": "2024-01-09", "close": 102.0},
        ]
    }
    result = forward_return(panel, "AAPL", "2024-01-08", horizon_days=5)
    assert result is None


def test_forward_return_none_for_unknown_ticker():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        forward_return,
    )

    panel = {"AAPL": [{"date": "2024-01-08", "close": 100.0}]}
    assert forward_return(panel, "GOOG", "2024-01-08", horizon_days=1) is None


def test_qqq_alpha_basic():
    """qqq_alpha = forward_return(ticker) - forward_return(QQQ)."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        qqq_alpha,
    )

    panel = {
        "AAPL": [
            {"date": "2024-01-08", "close": 100.0},
            {"date": "2024-01-09", "close": 120.0},  # +20%
        ],
        "QQQ": [
            {"date": "2024-01-08", "close": 200.0},
            {"date": "2024-01-09", "close": 210.0},  # +5%
        ],
    }
    result = qqq_alpha(panel, "AAPL", "2024-01-08", horizon_days=1)
    assert result is not None
    assert abs(result - (0.20 - 0.05)) < 1e-9


def test_qqq_alpha_none_when_qqq_missing():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        qqq_alpha,
    )

    panel = {
        "AAPL": [
            {"date": "2024-01-08", "close": 100.0},
            {"date": "2024-01-09", "close": 110.0},
        ],
        # No QQQ
    }
    assert qqq_alpha(panel, "AAPL", "2024-01-08", horizon_days=1) is None


# ---------------------------------------------------------------------------
# Step 4 — build_candidate_dataset integration
# ---------------------------------------------------------------------------

def _make_snapshot(as_of: str, candidates: list[dict]) -> dict:
    return {"as_of": as_of, "rows": candidates}


def test_build_candidate_dataset_selected_candidate():
    """A bought candidate gets selected_for_buy=True, correct fwd returns, and an outcome bucket."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "AAPL"

    snapshot = _make_snapshot(as_of, [
        {
            "ticker": ticker,
            "rank": 1,
            "score": 85.0,
            "risk_bucket": "core",
            "first_cluster_flag": True,
            "entry_state": "ACTIONABLE",
            "daily_selected": True,
            "setup_family": "stage2_pullback",
            "setup_subtype": "stage2_setup_ready",
            "setup_quality_score": 0.75,
            "score_role": "coarse_filter_only",
            "selector_alpha_status": "not_validated_for_ranking",
            "stop_price": 95.0,
            "entry_price": 100.0,
        }
    ])

    trace_rows = [
        {
            "as_of": as_of,
            "ticker": ticker,
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        }
    ]

    buy = {
        "side": "BUY",
        "paper_trade_id": "buy-001",
        "ticker": ticker,
        "entry_date": as_of,
        "realized_pnl": 300.0,
        "realized_return": 0.20,
    }
    sell = {
        "side": "SELL",
        "paper_trade_id": "sell-001",
        "matched_entry_trade_id": "buy-001",
        "exit_trigger": "time_stop",
        "exit_date": "2024-01-15",
        "realized_pnl": 300.0,
        "realized_return": 0.20,
        "timestamp": "2024-01-15T10:00:00",
    }
    replay_report = {"trades": [buy, sell]}

    daily_panel_rows = [
        {"ticker": "AAPL", "date": "2024-01-08", "close": 100.0},
        {"ticker": "AAPL", "date": "2024-01-09", "close": 102.0},
        {"ticker": "AAPL", "date": "2024-01-10", "close": 104.0},
        {"ticker": "AAPL", "date": "2024-01-11", "close": 106.0},
        {"ticker": "AAPL", "date": "2024-01-12", "close": 108.0},
        {"ticker": "AAPL", "date": "2024-01-15", "close": 110.0},
        {"ticker": "AAPL", "date": "2024-01-16", "close": 112.0},
        {"ticker": "AAPL", "date": "2024-01-17", "close": 114.0},
        {"ticker": "AAPL", "date": "2024-01-18", "close": 116.0},
        {"ticker": "AAPL", "date": "2024-01-19", "close": 120.0},
        {"ticker": "AAPL", "date": "2024-01-22", "close": 122.0},  # 11th row — needed for fwd_10d
        # QQQ for alpha calculation
        {"ticker": "QQQ", "date": "2024-01-08", "close": 400.0},
        {"ticker": "QQQ", "date": "2024-01-09", "close": 402.0},
        {"ticker": "QQQ", "date": "2024-01-10", "close": 404.0},
        {"ticker": "QQQ", "date": "2024-01-11", "close": 406.0},
        {"ticker": "QQQ", "date": "2024-01-12", "close": 408.0},
        {"ticker": "QQQ", "date": "2024-01-15", "close": 410.0},
        {"ticker": "QQQ", "date": "2024-01-16", "close": 412.0},
        {"ticker": "QQQ", "date": "2024-01-17", "close": 414.0},
        {"ticker": "QQQ", "date": "2024-01-18", "close": 416.0},
        {"ticker": "QQQ", "date": "2024-01-19", "close": 420.0},
        {"ticker": "QQQ", "date": "2024-01-22", "close": 422.0},  # 11th row
    ]

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=daily_panel_rows,
    )

    assert len(dataset) == 1
    row = dataset[0]

    # Identity fields
    assert row["as_of"] == as_of
    assert row["ticker"] == "AAPL"
    assert row["rank"] == 1
    assert row["score"] == 85.0
    assert row["setup_family"] == "stage2_pullback"
    assert row["setup_subtype"] == "stage2_setup_ready"
    assert row["setup_quality_score"] == 0.75
    assert row["score_role"] == "coarse_filter_only"
    assert row["selector_alpha_status"] == "not_validated_for_ranking"
    assert row["leader_filter_status"] == "insufficient_features"
    assert row["leader_filter_role"] == "observation_only_filter_label"
    assert row["leader_filter_alpha_status"] == "not_validated_for_ranking"

    # Selected
    assert row["selected_for_buy"] is True
    assert row["terminal_stage"] == "selected"
    assert row["terminal_disposition"] == "executed_buy"
    # executed_buy is not in the eligible-but-not-bought set
    assert row["eligible_but_not_bought"] is False

    # Stop distance: (100 - 95) / 100 = 0.05
    assert row["stop_distance_pct"] is not None
    assert abs(row["stop_distance_pct"] - 0.05) < 1e-6

    # Forward returns present (10 trading rows available after anchor)
    assert row["fwd_3d_return"] is not None
    assert row["fwd_5d_return"] is not None
    assert row["fwd_10d_return"] is not None

    # Realized outcome from sell
    assert row["realized_pnl"] == 300.0
    assert row["realized_return"] == 0.20
    assert row["exit_trigger"] == "time_stop"

    # Outcome bucket: return 0.20 >= 0.15 → big winner
    assert row["outcome_bucket"] == "selected_big_winner"


def test_build_candidate_dataset_classifies_legacy_richinput_factor_rows():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    snapshot = _make_snapshot(
        "2024-01-08",
        [
            {
                "ticker": "AAPL",
                "rank": 1,
                "score": 95.0,
                "entry_price": 100.0,
                "stop_price": 94.0,
                "active_factor_values": {
                    "rs_score": 96.0,
                    "momentum": 92.0,
                    "rotation_alignment": 35.0,
                    "extension_score": 0.0,
                    "extension_penalty": 0.0,
                    "chasing_penalty_bucket": "none",
                    "liquidity_score": 75.0,
                },
            }
        ],
    )
    daily_panel_rows = [
        {"ticker": "AAPL", "date": "2024-01-08", "close": 100.0},
        {"ticker": "QQQ", "date": "2024-01-08", "close": 400.0},
    ]

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=[],
        replay_report={"trades": []},
        daily_panel_rows=daily_panel_rows,
    )

    assert dataset[0]["setup_family"] == "momentum_breakout"
    assert dataset[0]["setup_subtype"] == "rs_momentum_clean_extension"
    assert dataset[0]["score_role"] == "coarse_filter_only"
    assert dataset[0]["leader_filter_pass"] is True
    assert dataset[0]["leader_filter_status"] == "pass"


def test_build_candidate_dataset_emits_ts21_aligned_forward_returns():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-02"
    snapshot = _make_snapshot(as_of, [{"ticker": "AAPL", "rank": 1, "score": 85.0}])
    daily_panel_rows = []
    for idx in range(22):
        date = f"2024-01-{idx + 2:02d}"
        daily_panel_rows.append({"ticker": "AAPL", "date": date, "close": 100.0 + idx})
        daily_panel_rows.append({"ticker": "QQQ", "date": date, "close": 400.0 + idx})

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=[],
        replay_report={"trades": []},
        daily_panel_rows=daily_panel_rows,
    )

    row = dataset[0]
    assert row["fwd_21d_return"] == pytest.approx(121.0 / 100.0 - 1.0)
    assert row["fwd_21d_alpha_vs_qqq"] == pytest.approx(
        (121.0 / 100.0 - 1.0) - (421.0 / 400.0 - 1.0)
    )
    assert row["daily_panel_end_date"] == "2024-01-23"


def test_build_candidate_dataset_selected_buy_without_realized_exit_is_open_unknown():
    """A selected BUY with no realized exit outcome stays in a neutral unresolved bucket."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "AAPL"

    snapshot = _make_snapshot(as_of, [
        {
            "ticker": ticker,
            "rank": 1,
            "score": 88.0,
            "risk_bucket": "core",
            "first_cluster_flag": True,
            "entry_state": "ACTIONABLE",
            "daily_selected": True,
            "stop_price": 95.0,
            "entry_price": 100.0,
        }
    ])

    trace_rows = [
        {
            "as_of": as_of,
            "ticker": ticker,
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        }
    ]

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-open",
                "ticker": ticker,
                "entry_date": as_of,
            }
        ]
    }

    daily_panel_rows = [
        {"ticker": "AAPL", "date": "2024-01-08", "close": 100.0},
        {"ticker": "AAPL", "date": "2024-01-09", "close": 101.0},
        {"ticker": "AAPL", "date": "2024-01-10", "close": 102.0},
        {"ticker": "AAPL", "date": "2024-01-11", "close": 103.0},
        {"ticker": "AAPL", "date": "2024-01-12", "close": 104.0},
        {"ticker": "AAPL", "date": "2024-01-15", "close": 105.0},
        {"ticker": "AAPL", "date": "2024-01-16", "close": 106.0},
        {"ticker": "AAPL", "date": "2024-01-17", "close": 107.0},
        {"ticker": "AAPL", "date": "2024-01-18", "close": 108.0},
        {"ticker": "AAPL", "date": "2024-01-19", "close": 109.0},
        {"ticker": "QQQ", "date": "2024-01-08", "close": 400.0},
        {"ticker": "QQQ", "date": "2024-01-09", "close": 401.0},
        {"ticker": "QQQ", "date": "2024-01-10", "close": 402.0},
        {"ticker": "QQQ", "date": "2024-01-11", "close": 403.0},
        {"ticker": "QQQ", "date": "2024-01-12", "close": 404.0},
        {"ticker": "QQQ", "date": "2024-01-15", "close": 405.0},
        {"ticker": "QQQ", "date": "2024-01-16", "close": 406.0},
        {"ticker": "QQQ", "date": "2024-01-17", "close": 407.0},
        {"ticker": "QQQ", "date": "2024-01-18", "close": 408.0},
        {"ticker": "QQQ", "date": "2024-01-19", "close": 409.0},
    ]

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=daily_panel_rows,
    )

    assert len(dataset) == 1
    row = dataset[0]
    assert row["selected_for_buy"] is True
    assert row["realized_pnl"] is None
    assert row["realized_return"] is None
    assert row["exit_trigger"] is None
    assert row["outcome_bucket"] == "selected_open_unknown"


def test_build_candidate_dataset_rejected_candidate():
    """A candidate not in the replay report gets selected_for_buy=False and a rejected bucket."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "MSFT"

    snapshot = _make_snapshot(as_of, [
        {
            "ticker": ticker,
            "rank": 5,
            "score": 70.0,
            "risk_bucket": "extended",
            "first_cluster_flag": False,
            "entry_state": "WATCHLIST",
            "daily_selected": False,
            "stop_price": 300.0,
            "entry_price": 320.0,
        }
    ])

    trace_rows = [
        {
            "as_of": as_of,
            "ticker": ticker,
            "terminal_stage": "gate_check",
            "terminal_disposition": "blocked_execution_gate",
        }
    ]

    replay_report = {"trades": []}  # No buys for MSFT

    # Build enough data for fwd returns; MSFT goes up 20%+ in 10 days
    msft_rows = [
        {"ticker": "MSFT", "date": f"2024-01-{8 + i:02d}", "close": 320.0 * (1 + i * 0.025)}
        for i in range(12)
    ]
    qqq_rows = [
        {"ticker": "QQQ", "date": f"2024-01-{8 + i:02d}", "close": 400.0 * (1 + i * 0.005)}
        for i in range(12)
    ]

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=msft_rows + qqq_rows,
    )

    assert len(dataset) == 1
    row = dataset[0]

    assert row["ticker"] == "MSFT"
    assert row["selected_for_buy"] is False
    assert row["terminal_disposition"] == "blocked_execution_gate"
    assert row["eligible_but_not_bought"] is True  # blocked_execution_gate is in the set

    assert row["realized_pnl"] is None
    assert row["realized_return"] is None
    assert row["exit_trigger"] is None

    # fwd_10d_return should be ~25% → rejected_winner
    assert row["fwd_10d_return"] is not None
    assert row["fwd_10d_return"] >= 0.15
    assert row["outcome_bucket"] == "rejected_winner"


def test_build_candidate_dataset_matches_trace_by_exact_snapshot_timestamp():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "AAPL"

    executed_snapshot = {
        "as_of": as_of,
        "generated_at": "2024-01-08T09:35:00Z",
        "rows": [
            {
                "ticker": ticker,
                "rank": 1,
                "score": 91.0,
                "risk_bucket": "core",
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "entry_price": 100.0,
                "stop_price": 95.0,
            }
        ],
    }
    duplicate_snapshot = {
        "as_of": as_of,
        "generated_at": "2024-01-08T15:45:00Z",
        "rows": [
            {
                "ticker": ticker,
                "rank": 2,
                "score": 89.0,
                "risk_bucket": "core",
                "entry_state": "WATCHLIST",
                "daily_selected": False,
                "entry_price": 101.0,
                "stop_price": 96.0,
            }
        ],
    }

    trace_rows = [
        {
            "as_of": as_of,
            "timestamp": "2024-01-08T09:35:00Z",
            "ticker": ticker,
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
            "executed_buy": True,
        },
        {
            "as_of": as_of,
            "timestamp": "2024-01-08T15:45:00Z",
            "ticker": ticker,
            "terminal_stage": "priority",
            "terminal_disposition": "not_selected_by_priority",
            "executed_buy": False,
        },
    ]

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-001",
                "ticker": ticker,
                "entry_date": as_of,
                "realized_pnl": 300.0,
                "realized_return": 0.20,
            },
            {
                "side": "SELL",
                "paper_trade_id": "sell-001",
                "matched_entry_trade_id": "buy-001",
                "exit_trigger": "time_stop",
                "exit_date": "2024-01-15",
                "realized_pnl": 300.0,
                "realized_return": 0.20,
                "timestamp": "2024-01-15T10:00:00",
            },
        ]
    }

    daily_panel_rows = [
        {"ticker": "AAPL", "date": "2024-01-08", "close": 100.0},
        {"ticker": "AAPL", "date": "2024-01-09", "close": 102.0},
        {"ticker": "AAPL", "date": "2024-01-10", "close": 104.0},
        {"ticker": "AAPL", "date": "2024-01-11", "close": 106.0},
        {"ticker": "AAPL", "date": "2024-01-12", "close": 108.0},
        {"ticker": "AAPL", "date": "2024-01-15", "close": 110.0},
        {"ticker": "AAPL", "date": "2024-01-16", "close": 112.0},
        {"ticker": "AAPL", "date": "2024-01-17", "close": 114.0},
        {"ticker": "AAPL", "date": "2024-01-18", "close": 116.0},
        {"ticker": "AAPL", "date": "2024-01-19", "close": 120.0},
        {"ticker": "AAPL", "date": "2024-01-22", "close": 122.0},
        {"ticker": "QQQ", "date": "2024-01-08", "close": 400.0},
        {"ticker": "QQQ", "date": "2024-01-09", "close": 402.0},
        {"ticker": "QQQ", "date": "2024-01-10", "close": 404.0},
        {"ticker": "QQQ", "date": "2024-01-11", "close": 406.0},
        {"ticker": "QQQ", "date": "2024-01-12", "close": 408.0},
        {"ticker": "QQQ", "date": "2024-01-15", "close": 410.0},
        {"ticker": "QQQ", "date": "2024-01-16", "close": 412.0},
        {"ticker": "QQQ", "date": "2024-01-17", "close": 414.0},
        {"ticker": "QQQ", "date": "2024-01-18", "close": 416.0},
        {"ticker": "QQQ", "date": "2024-01-19", "close": 420.0},
        {"ticker": "QQQ", "date": "2024-01-22", "close": 422.0},
    ]

    dataset = build_candidate_dataset(
        snapshots=[executed_snapshot, duplicate_snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=daily_panel_rows,
    )

    assert len(dataset) == 2
    selected_rows = [row for row in dataset if row["selected_for_buy"] is True]
    assert len(selected_rows) == 1

    selected_row = selected_rows[0]
    assert selected_row["rank"] == 1
    assert selected_row["terminal_disposition"] == "executed_buy"
    assert selected_row["realized_pnl"] == 300.0
    assert selected_row["realized_return"] == 0.20
    assert selected_row["outcome_bucket"] == "selected_big_winner"

    duplicate_row = next(row for row in dataset if row["rank"] == 2)
    assert duplicate_row["selected_for_buy"] is False
    assert duplicate_row["terminal_disposition"] == "not_selected_by_priority"
    assert duplicate_row["realized_pnl"] is None
    assert duplicate_row["realized_return"] is None
    assert duplicate_row["exit_trigger"] is None
    assert duplicate_row["outcome_bucket"] == "rejected_winner"


def test_build_candidate_dataset_normalizes_equivalent_utc_timestamp_keys():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "AAPL"

    snapshot = {
        "as_of": as_of,
        "generated_at": "2024-01-08T09:35:00Z",
        "rows": [
            {
                "ticker": ticker,
                "rank": 1,
                "score": 91.0,
                "risk_bucket": "core",
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "entry_price": 100.0,
                "stop_price": 95.0,
            }
        ],
    }
    trace_rows = [
        {
            "as_of": as_of,
            "timestamp": "2024-01-08T09:35:00+00:00",
            "ticker": ticker,
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
            "executed_buy": True,
        }
    ]
    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-001",
                "ticker": ticker,
                "entry_date": as_of,
                "realized_pnl": 300.0,
                "realized_return": 0.20,
            }
        ]
    }

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=[],
    )

    assert len(dataset) == 1
    row = dataset[0]
    assert row["selected_for_buy"] is True
    assert row["terminal_disposition"] == "executed_buy"
    assert row["realized_pnl"] == 300.0


def test_build_candidate_dataset_does_not_fall_back_to_as_of_when_exact_trace_timestamp_misses():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "AAPL"

    snapshot = {
        "as_of": as_of,
        "generated_at": "2024-01-08T09:35:00Z",
        "rows": [
            {
                "ticker": ticker,
                "rank": 1,
                "score": 91.0,
                "risk_bucket": "core",
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "entry_price": 100.0,
                "stop_price": 95.0,
            }
        ],
    }

    trace_rows = [
        {
            "as_of": as_of,
            "ticker": ticker,
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
            "executed_buy": True,
        }
    ]

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-001",
                "ticker": ticker,
                "entry_date": as_of,
                "realized_pnl": 300.0,
                "realized_return": 0.20,
            }
        ]
    }

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=[],
    )

    assert len(dataset) == 1
    row = dataset[0]
    assert row["selected_for_buy"] is False
    assert row["terminal_stage"] is None
    assert row["terminal_disposition"] is None
    assert row["realized_pnl"] is None
    assert row["realized_return"] is None
    assert row["outcome_bucket"] == "rejected_other"


def test_build_candidate_dataset_uses_snapshot_timestamp_fallback():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "AAPL"

    snapshot = {
        "as_of": as_of,
        "timestamp": "2024-01-08T09:35:00Z",
        "rows": [
            {
                "ticker": ticker,
                "rank": 1,
                "score": 91.0,
                "risk_bucket": "core",
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "entry_price": 100.0,
                "stop_price": 95.0,
            }
        ],
    }

    trace_rows = [
        {
            "as_of": as_of,
            "timestamp": "2024-01-08T09:35:00Z",
            "ticker": ticker,
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
            "executed_buy": True,
        }
    ]

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-001",
                "ticker": ticker,
                "entry_date": as_of,
                "realized_pnl": 300.0,
                "realized_return": 0.20,
            }
        ]
    }

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=[],
    )

    assert len(dataset) == 1
    row = dataset[0]
    assert row["selected_for_buy"] is True
    assert row["terminal_disposition"] == "executed_buy"


def test_build_candidate_dataset_no_trace_row():
    """When no trace row matches, terminal_stage and terminal_disposition are None."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-01-08"
    ticker = "GOOG"

    snapshot = _make_snapshot(as_of, [
        {
            "ticker": ticker,
            "rank": 3,
            "score": 75.0,
        }
    ])

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=[],
        replay_report={"trades": []},
        daily_panel_rows=[],
    )

    assert len(dataset) == 1
    row = dataset[0]
    assert row["terminal_stage"] is None
    assert row["terminal_disposition"] is None
    assert row["selected_for_buy"] is False
    assert row["outcome_bucket"] == "rejected_other"


def test_build_candidate_dataset_non_hard_stop_loser():
    """A bought trade with negative PnL but trigger != hard_stop → non_hard_stop_loser."""
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    as_of = "2024-02-01"
    ticker = "TSLA"

    snapshot = _make_snapshot(as_of, [
        {
            "ticker": ticker,
            "rank": 2,
            "score": 80.0,
            "entry_price": 200.0,
            "stop_price": 190.0,
        }
    ])

    buy = {
        "side": "BUY",
        "paper_trade_id": "buy-tsla",
        "ticker": ticker,
        "entry_date": as_of,
    }
    sell = {
        "side": "SELL",
        "paper_trade_id": "sell-tsla",
        "matched_entry_trade_id": "buy-tsla",
        "exit_trigger": "time_stop",
        "exit_date": "2024-02-10",
        "realized_pnl": -80.0,
        "realized_return": -0.04,
        "timestamp": "2024-02-10T10:00:00",
    }

    dataset = build_candidate_dataset(
        snapshots=[snapshot],
        trace_rows=[],
        replay_report={"trades": [buy, sell]},
        daily_panel_rows=[],
    )

    row = dataset[0]
    assert row["selected_for_buy"] is True
    assert row["exit_trigger"] == "time_stop"
    assert row["realized_pnl"] == -80.0
    assert row["outcome_bucket"] == "non_hard_stop_loser"


# ---------------------------------------------------------------------------
# Step 5 — point-in-time correlation basket
# ---------------------------------------------------------------------------

def _panel_rows_for_series(
    ticker: str,
    dates: list[str],
    closes: list[float],
) -> list[dict[str, object]]:
    return [
        {"ticker": ticker, "date": date, "close": close}
        for date, close in zip(dates, closes, strict=True)
    ]


def test_pit_correlation_basket_uses_pre_entry_history_with_20d_preference():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        pit_correlation_basket,
    )

    as_of = "2024-01-26"
    pre_entry_dates = [f"2024-01-{day:02d}" for day in range(1, 26)]
    aaa_closes = [100.0 + value for value in range(25)]
    bbb_closes = [50.0 + value * 1.02 for value in range(25)]
    ccc_closes = [
        200.0, 201.0, 200.0, 202.0, 199.0,
        203.0, 198.0, 204.0, 197.0, 205.0,
        196.0, 206.0, 195.0, 207.0, 194.0,
        208.0, 193.0, 209.0, 192.0, 210.0,
        191.0, 211.0, 190.0, 212.0, 189.0,
    ]
    qqq_closes = [400.0 + value * 0.5 for value in range(25)]

    panel_by_ticker = {
        "AAA": _panel_rows_for_series("AAA", pre_entry_dates, aaa_closes),
        "BBB": _panel_rows_for_series("BBB", pre_entry_dates, bbb_closes),
        "CCC": _panel_rows_for_series("CCC", pre_entry_dates, ccc_closes),
        "QQQ": _panel_rows_for_series("QQQ", pre_entry_dates, qqq_closes),
    }

    candidate = {"ticker": "AAA"}
    peers = [{"ticker": "BBB"}, {"ticker": "CCC"}]

    result = pit_correlation_basket(candidate, peers, panel_by_ticker, as_of)

    assert result["max_pair_corr_to_peers"] is not None
    assert result["max_pair_corr_to_peers"] >= 0.60
    assert result["correlated_peer_count"] == 1
    assert result["basket_insufficient_history"] is False


def test_pit_correlation_basket_flags_insufficient_history_below_10_aligned_returns():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        pit_correlation_basket,
    )

    as_of = "2024-01-09"
    pre_entry_dates = [f"2024-01-{day:02d}" for day in range(1, 9)]
    aaa_closes = [100.0 + value for value in range(8)]
    bbb_closes = [50.0 + value * 1.01 for value in range(8)]

    panel_by_ticker = {
        "AAA": _panel_rows_for_series("AAA", pre_entry_dates, aaa_closes),
        "BBB": _panel_rows_for_series("BBB", pre_entry_dates, bbb_closes),
    }

    result = pit_correlation_basket(
        {"ticker": "AAA"},
        [{"ticker": "BBB"}],
        panel_by_ticker,
        as_of,
    )

    assert result["basket_insufficient_history"] is True


def test_build_candidate_dataset_annotates_open_positions_and_same_day_baskets():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        build_candidate_dataset,
    )

    dates = [f"2024-01-{day:02d}" for day in range(1, 26)]
    aaa_closes = [100.0 + value for value in range(25)]
    bbb_closes = [50.0 + value * 1.02 for value in range(25)]
    ccc_closes = [
        200.0, 201.0, 200.0, 202.0, 199.0,
        203.0, 198.0, 204.0, 197.0, 205.0,
        196.0, 206.0, 195.0, 207.0, 194.0,
        208.0, 193.0, 209.0, 192.0, 210.0,
        191.0, 211.0, 190.0, 212.0, 189.0,
    ]
    qqq_closes = [400.0 + value * 0.5 for value in range(25)]

    daily_panel_rows = (
        _panel_rows_for_series("AAA", dates, aaa_closes)
        + _panel_rows_for_series("BBB", dates, bbb_closes)
        + _panel_rows_for_series("CCC", dates, ccc_closes)
        + _panel_rows_for_series("QQQ", dates, qqq_closes)
    )

    snapshots = [
        _make_snapshot("2024-01-15", [
            {
                "ticker": "BBB",
                "rank": 1,
                "score": 91.0,
                "risk_bucket": "core",
                "first_cluster_flag": True,
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "stop_price": 48.0,
                "entry_price": 50.0,
            }
        ]),
        _make_snapshot("2024-01-26", [
            {
                "ticker": "AAA",
                "rank": 1,
                "score": 95.0,
                "risk_bucket": "core",
                "first_cluster_flag": True,
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "stop_price": 120.0,
                "entry_price": 124.0,
            },
            {
                "ticker": "BBB",
                "rank": 2,
                "score": 92.0,
                "risk_bucket": "core",
                "first_cluster_flag": False,
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "stop_price": 70.0,
                "entry_price": 74.48,
            },
            {
                "ticker": "CCC",
                "rank": 3,
                "score": 89.0,
                "risk_bucket": "extended",
                "first_cluster_flag": False,
                "entry_state": "WATCHLIST",
                "daily_selected": False,
                "stop_price": 180.0,
                "entry_price": 189.0,
            },
        ]),
    ]

    trace_rows = [
        {
            "as_of": "2024-01-15",
            "ticker": "BBB",
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        },
        {
            "as_of": "2024-01-26",
            "ticker": "AAA",
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        },
        {
            "as_of": "2024-01-26",
            "ticker": "BBB",
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        },
        {
            "as_of": "2024-01-26",
            "ticker": "CCC",
            "terminal_stage": "priority",
            "terminal_disposition": "not_selected_by_priority",
        },
    ]

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-bbb-open",
                "ticker": "BBB",
                "entry_date": "2024-01-15",
            },
            {
                "side": "BUY",
                "paper_trade_id": "buy-aaa",
                "ticker": "AAA",
                "entry_date": "2024-01-26",
            },
            {
                "side": "BUY",
                "paper_trade_id": "buy-bbb-day",
                "ticker": "BBB",
                "entry_date": "2024-01-26",
            },
            {
                "side": "SELL",
                "paper_trade_id": "sell-bbb-day",
                "matched_entry_trade_id": "buy-bbb-day",
                "exit_date": "2024-02-05",
                "timestamp": "2024-02-05T10:00:00",
                "exit_trigger": "time_stop",
                "realized_pnl": 150.0,
                "realized_return": 0.04,
            },
            {
                "side": "SELL",
                "paper_trade_id": "sell-aaa",
                "matched_entry_trade_id": "buy-aaa",
                "exit_date": "2024-02-06",
                "timestamp": "2024-02-06T10:00:00",
                "exit_trigger": "time_stop",
                "realized_pnl": 200.0,
                "realized_return": 0.05,
            },
        ]
    }

    dataset = build_candidate_dataset(
        snapshots=snapshots,
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=daily_panel_rows,
    )

    row_by_key = {(row["as_of"], row["ticker"]): row for row in dataset}
    aaa_row = row_by_key[("2024-01-26", "AAA")]

    assert aaa_row["selected_for_buy"] is True
    assert aaa_row["correlated_open_position_count"] == 1
    assert aaa_row["max_pair_corr_to_open_positions"] is not None
    assert aaa_row["max_pair_corr_to_open_positions"] >= 0.60
    assert aaa_row["avg_pair_corr_to_open_positions"] is not None
    assert aaa_row["same_day_correlated_selected_count"] == 1
    assert aaa_row["same_day_correlated_top_eligible_count"] == 1
    assert aaa_row["basket_insufficient_history"] is False
    assert aaa_row["correlation_basket_id"] == "2024-01-26|AAA"


# ---------------------------------------------------------------------------
# Step 6 — attribution summaries and verdicts
# ---------------------------------------------------------------------------

def test_winner_vs_loser_summary_separates_big_winners_from_hard_stops():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        winner_vs_loser_summary,
    )

    rows = [
        {
            "outcome_bucket": "selected_big_winner",
            "score": 92.0,
            "rank": 1,
            "stop_distance_pct": 0.05,
            "fwd_10d_return": 0.18,
            "fwd_10d_alpha_vs_qqq": 0.12,
        },
        {
            "outcome_bucket": "selected_big_winner",
            "score": 88.0,
            "rank": 2,
            "stop_distance_pct": 0.04,
            "fwd_10d_return": 0.16,
            "fwd_10d_alpha_vs_qqq": 0.10,
        },
        {
            "outcome_bucket": "hard_stop_loser",
            "score": 72.0,
            "rank": 4,
            "stop_distance_pct": 0.08,
            "fwd_10d_return": -0.09,
            "fwd_10d_alpha_vs_qqq": -0.11,
        },
        {
            "outcome_bucket": "hard_stop_loser",
            "score": 68.0,
            "rank": 4,
            "stop_distance_pct": 0.09,
            "fwd_10d_return": -0.07,
            "fwd_10d_alpha_vs_qqq": -0.08,
        },
    ]

    summary = winner_vs_loser_summary(rows)

    assert summary["selected_big_winner_count"] == 2
    assert summary["hard_stop_loser_count"] == 2
    assert summary["selected_big_winner_avg_score"] == pytest.approx(90.0)
    assert summary["hard_stop_loser_avg_score"] == pytest.approx(70.0)
    assert summary["selected_big_winner_avg_rank"] == pytest.approx(1.5)
    assert summary["hard_stop_loser_avg_rank"] == pytest.approx(4.0)
    assert summary["score_spread_big_winner_minus_hard_stop"] > 0
    assert summary["rank_spread_big_winner_minus_hard_stop"] > 0


def test_selected_vs_rejected_summary_only_counts_eligible_rejected_winners():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        selected_vs_rejected_summary,
    )

    rows = [
        {
            "outcome_bucket": "selected_big_winner",
            "score": 88.0,
            "rank": 2,
            "eligible_but_not_bought": False,
            "fwd_10d_return": 0.18,
            "fwd_10d_alpha_vs_qqq": 0.09,
        },
        {
            "outcome_bucket": "rejected_winner",
            "score": 94.0,
            "rank": 1,
            "eligible_but_not_bought": True,
            "fwd_10d_return": 0.17,
            "fwd_10d_alpha_vs_qqq": 0.10,
        },
        {
            "outcome_bucket": "rejected_other",
            "score": 96.0,
            "rank": 1,
            "eligible_but_not_bought": False,
            "fwd_10d_return": 0.25,
            "fwd_10d_alpha_vs_qqq": 0.12,
        },
    ]

    summary = selected_vs_rejected_summary(rows)

    assert summary["executed_winner_count"] == 1
    assert summary["eligible_rejected_count"] == 1
    assert summary["rejected_winner_count"] == 1
    assert summary["raw_rejected_winner_count"] == 1
    assert summary["alpha_rejected_winner_count"] == 1
    assert summary["executed_winner_avg_score"] < summary["rejected_winner_avg_score"]
    assert summary["executed_winner_avg_rank"] > summary["rejected_winner_avg_rank"]
    assert summary["executed_winners_outrank_rejected_winners"] is False
    assert summary["executed_winner_score_spread_vs_rejected_winners"] == pytest.approx(-6.0)
    assert summary["executed_winner_score_beats_rejected_winners"] is False


def test_theme_exposure_attribution_captures_correlated_hard_stop_drawdown():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        theme_exposure_attribution,
    )

    rows = [
        {
            "outcome_bucket": "hard_stop_loser",
            "realized_pnl": -100.0,
            "avg_pair_corr_to_open_positions": 0.70,
            "correlated_open_position_count": 2,
        },
        {
            "outcome_bucket": "hard_stop_loser",
            "realized_pnl": -60.0,
            "avg_pair_corr_to_open_positions": 0.65,
            "correlated_open_position_count": 1,
        },
        {
            "outcome_bucket": "hard_stop_loser",
            "realized_pnl": -40.0,
            "avg_pair_corr_to_open_positions": 0.40,
            "correlated_open_position_count": 0,
        },
    ]

    summary = theme_exposure_attribution(rows)

    assert summary["hard_stop_loser_count"] == 3
    assert summary["correlated_hard_stop_count"] == 2
    assert summary["avg_pairwise_corr_hard_stop_basket"] == pytest.approx(0.675)
    assert summary["hard_stop_pnl_capture_rate"] == pytest.approx(0.8)
    assert summary["theme_risk_dominates"] is True


@pytest.mark.parametrize(
    ("winner_loser", "selected_rejected", "theme", "expected_verdict"),
    [
        (
            {
                "selected_big_winner_count": 5,
                "hard_stop_loser_count": 5,
                "score_spread_big_winner_minus_hard_stop": 12.0,
                "rank_spread_big_winner_minus_hard_stop": 1.5,
            },
            {
                "executed_winners_outrank_rejected_winners": True,
                "executed_winner_score_beats_rejected_winners": True,
            },
            {
                "theme_risk_dominates": False,
            },
            "SCORE_HAS_SELECTION_EDGE",
        ),
        (
            {
                "selected_big_winner_count": 5,
                "hard_stop_loser_count": 5,
                "score_spread_big_winner_minus_hard_stop": 6.0,
                "rank_spread_big_winner_minus_hard_stop": 0.5,
            },
            {
                "executed_winners_outrank_rejected_winners": False,
                "executed_winner_score_beats_rejected_winners": False,
            },
            {
                "theme_risk_dominates": True,
            },
            "SCORE_EDGE_WEAK_THEME_RISK_DOMINATES",
        ),
        (
            {
                "selected_big_winner_count": 5,
                "hard_stop_loser_count": 5,
                "score_spread_big_winner_minus_hard_stop": 6.0,
                "rank_spread_big_winner_minus_hard_stop": 0.5,
            },
            {
                "executed_winners_outrank_rejected_winners": False,
                "executed_winner_score_beats_rejected_winners": False,
            },
            {
                "theme_risk_dominates": False,
            },
            "NO_CLEAR_SELECTION_EDGE",
        ),
    ],
)
def test_selection_attribution_verdict_returns_all_three_approved_verdicts(
    winner_loser: dict[str, float],
    selected_rejected: dict[str, bool],
    theme: dict[str, bool],
    expected_verdict: str,
):
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        selection_attribution_verdict,
    )

    verdict = selection_attribution_verdict(winner_loser, selected_rejected, theme)

    assert verdict["verdict"] == expected_verdict


def test_selection_attribution_verdict_blocks_two_vs_three_false_edge():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        selection_attribution_verdict,
    )

    verdict = selection_attribution_verdict(
        {
            "selected_big_winner_count": 2,
            "hard_stop_loser_count": 3,
            "selected_big_winner_avg_score": 100.0,
            "hard_stop_loser_avg_score": 84.5,
            "selected_big_winner_avg_rank": 1.0,
            "hard_stop_loser_avg_rank": 2.33,
            "score_spread_big_winner_minus_hard_stop": 15.5,
            "rank_spread_big_winner_minus_hard_stop": 1.33,
        },
        {
            "executed_winners_outrank_rejected_winners": True,
            "executed_winner_score_beats_rejected_winners": True,
        },
        {
            "theme_risk_dominates": False,
        },
    )

    assert verdict["verdict"] == "INSUFFICIENT_SAMPLE"
    assert verdict["sample_sufficient"] is False
    assert verdict["selected_big_winner_count"] == 2
    assert verdict["hard_stop_loser_count"] == 3
    assert verdict["has_material_winner_loser_edge"] is True


def test_selection_attribution_verdict_requires_selected_vs_rejected_score_edge():
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        selection_attribution_verdict,
    )

    verdict = selection_attribution_verdict(
        {
            "selected_big_winner_count": 5,
            "hard_stop_loser_count": 5,
            "score_spread_big_winner_minus_hard_stop": 14.0,
            "rank_spread_big_winner_minus_hard_stop": 2.0,
        },
        {
            "executed_winners_outrank_rejected_winners": True,
            "executed_winner_score_beats_rejected_winners": False,
        },
        {
            "theme_risk_dominates": False,
        },
    )

    assert verdict["verdict"] == "NO_CLEAR_SELECTION_EDGE"
    assert verdict["executed_winner_score_beats_rejected_winners"] is False


def test_setup_family_summary_groups_outcomes() -> None:
    from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
        setup_family_summary,
    )

    rows = [
        {
            "setup_family": "stage2_pullback",
            "selected_for_buy": True,
            "eligible_but_not_bought": False,
            "outcome_bucket": "selected_positive",
            "fwd_10d_alpha_vs_qqq": 0.04,
            "stop_distance_pct": 0.06,
        },
        {
            "setup_family": "stage2_pullback",
            "selected_for_buy": False,
            "eligible_but_not_bought": True,
            "outcome_bucket": "rejected_winner",
            "fwd_10d_alpha_vs_qqq": 0.11,
            "stop_distance_pct": 0.05,
        },
        {
            "setup_family": "extended_momentum_risk",
            "selected_for_buy": True,
            "eligible_but_not_bought": False,
            "outcome_bucket": "hard_stop_loser",
            "fwd_10d_alpha_vs_qqq": -0.09,
            "stop_distance_pct": 0.18,
        },
    ]

    summary = setup_family_summary(rows)

    assert summary["interpretation"] == "observation_only_not_execution_rule"
    assert summary["aggregation"] == "daily_mean_by_as_of"
    assert summary["families"]["stage2_pullback"]["candidate_count"] == 2
    assert summary["families"]["stage2_pullback"]["day_count"] == 1
    assert summary["families"]["stage2_pullback"]["rejected_winner_count"] == 1
    assert summary["families"]["extended_momentum_risk"]["hard_stop_loser_count"] == 1


def test_cli_builds_selection_attribution_artifacts_from_temp_inputs(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    output_dir = tmp_path / "phase13_selection"
    replay_report_path = tmp_path / "report.json"
    selection_trace_path = tmp_path / "selection_trace.json"
    daily_panel_path = tmp_path / "panel.csv"

    snapshot_payload = {
        "as_of": "2024-01-08",
        "rows": [
            {
                "ticker": "AAPL",
                "rank": 1,
                "score": 92.0,
                "risk_bucket": "core",
                "first_cluster_flag": True,
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "setup_family": "stage2_pullback",
                "setup_subtype": "stage2_setup_ready",
                "setup_quality_score": 0.75,
                "score_role": "coarse_filter_only",
                "selector_alpha_status": "not_validated_for_ranking",
                "entry_price": 100.0,
                "stop_price": 95.0,
            },
            {
                "ticker": "MSFT",
                "rank": 2,
                "score": 78.0,
                "risk_bucket": "core",
                "first_cluster_flag": False,
                "entry_state": "ACTIONABLE",
                "daily_selected": False,
                "setup_family": "extended_momentum_risk",
                "setup_subtype": "wide_stop_high_score",
                "setup_quality_score": 0.25,
                "score_role": "coarse_filter_only",
                "selector_alpha_status": "not_validated_for_ranking",
                "entry_price": 100.0,
                "stop_price": 92.0,
            },
        ],
    }
    (snapshot_dir / "daily_selector_2024-01-08.json").write_text(
        json.dumps(snapshot_payload),
        encoding="utf-8",
    )

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-aapl",
                "ticker": "AAPL",
                "entry_date": "2024-01-08",
                "realized_pnl": 250.0,
                "realized_return": 0.20,
            },
            {
                "side": "SELL",
                "paper_trade_id": "sell-aapl",
                "matched_entry_trade_id": "buy-aapl",
                "exit_date": "2024-01-18",
                "timestamp": "2024-01-18T10:00:00",
                "exit_trigger": "time_stop",
                "realized_pnl": 250.0,
                "realized_return": 0.20,
            },
        ]
    }
    replay_report_path.write_text(json.dumps(replay_report), encoding="utf-8")

    selection_trace = [
        {
            "as_of": "2024-01-08",
            "ticker": "AAPL",
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        },
        {
            "as_of": "2024-01-08",
            "ticker": "MSFT",
            "terminal_stage": "priority",
            "terminal_disposition": "not_selected_by_priority",
        },
    ]
    selection_trace_path.write_text(json.dumps(selection_trace), encoding="utf-8")

    daily_panel_path.write_text(
        "\n".join(
            [
                "ticker,date,open,high,low,close,volume",
                "AAPL,2024-01-08,100,101,99,100,1000",
                "AAPL,2024-01-09,102,103,101,102,1000",
                "AAPL,2024-01-10,104,105,103,104,1000",
                "AAPL,2024-01-11,106,107,105,106,1000",
                "AAPL,2024-01-12,108,109,107,108,1000",
                "AAPL,2024-01-15,110,111,109,110,1000",
                "AAPL,2024-01-16,112,113,111,112,1000",
                "AAPL,2024-01-17,114,115,113,114,1000",
                "AAPL,2024-01-18,116,117,115,116,1000",
                "AAPL,2024-01-19,118,119,117,118,1000",
                "AAPL,2024-01-22,120,121,119,120,1000",
                "MSFT,2024-01-08,100,101,99,100,1000",
                "MSFT,2024-01-09,101,102,100,101,1000",
                "MSFT,2024-01-10,102,103,101,102,1000",
                "MSFT,2024-01-11,103,104,102,103,1000",
                "MSFT,2024-01-12,104,105,103,104,1000",
                "MSFT,2024-01-15,105,106,104,105,1000",
                "MSFT,2024-01-16,106,107,105,106,1000",
                "MSFT,2024-01-17,107,108,106,107,1000",
                "MSFT,2024-01-18,108,109,107,108,1000",
                "MSFT,2024-01-19,109,110,108,109,1000",
                "MSFT,2024-01-22,110,111,109,110,1000",
                "QQQ,2024-01-08,400,401,399,400,1000",
                "QQQ,2024-01-09,401,402,400,401,1000",
                "QQQ,2024-01-10,402,403,401,402,1000",
                "QQQ,2024-01-11,403,404,402,403,1000",
                "QQQ,2024-01-12,404,405,403,404,1000",
                "QQQ,2024-01-15,405,406,404,405,1000",
                "QQQ,2024-01-16,406,407,405,406,1000",
                "QQQ,2024-01-17,407,408,406,407,1000",
                "QQQ,2024-01-18,408,409,407,408,1000",
                "QQQ,2024-01-19,409,410,408,409,1000",
                "QQQ,2024-01-22,410,411,409,410,1000",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_phase13_selection_attribution.py"),
            "--runtime-dir",
            str(runtime_dir),
            "--replay-report",
            str(replay_report_path),
            "--selection-trace",
            str(selection_trace_path),
            "--daily-panel",
            str(daily_panel_path),
            "--output-dir",
            str(output_dir),
        ],
        check=True,
        cwd=_ROOT,
        env={
            "PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}",
            "PATH": os.environ["PATH"],
        },
        capture_output=True,
        text=True,
    )

    winner_loser = json.loads((output_dir / "winner_vs_loser_summary.json").read_text(encoding="utf-8"))
    selected_rejected = json.loads((output_dir / "selected_vs_rejected_summary.json").read_text(encoding="utf-8"))
    theme = json.loads((output_dir / "theme_exposure_attribution.json").read_text(encoding="utf-8"))
    setup_family = json.loads((output_dir / "setup_family_summary.json").read_text(encoding="utf-8"))
    dataset_csv = (output_dir / "candidate_selection_dataset.csv").read_text(encoding="utf-8")
    cli_output = json.loads(result.stdout)

    assert winner_loser["selected_big_winner_count"] == 1
    assert winner_loser["hard_stop_loser_count"] == 0
    assert selected_rejected["executed_winner_count"] == 1
    assert selected_rejected["eligible_rejected_count"] == 1
    assert selected_rejected["rejected_winner_count"] == 0
    assert selected_rejected["executed_winner_score_beats_rejected_winners"] is None
    assert theme["theme_risk_dominates"] is False
    assert setup_family["interpretation"] == "observation_only_not_execution_rule"
    assert setup_family["families"]["stage2_pullback"]["candidate_count"] == 1
    assert cli_output["candidate_count"] == 2
    assert cli_output["verdict"] == "INSUFFICIENT_SAMPLE"
    assert "AAPL" in dataset_csv
    assert "MSFT" in dataset_csv
    assert "setup_family" in dataset_csv
    assert "leader_filter_status" in dataset_csv
    assert "leader_filter_alpha_status" in dataset_csv
    assert "fwd_21d_alpha_vs_qqq" in dataset_csv
    markdown_path = output_dir / "phase13_selection_attribution.md"
    assert markdown_path.exists()
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "sample_sufficient: `False`" in markdown
    assert "## Setup Family" in markdown
    _assert_selection_attribution_markdown(markdown)


def test_cli_falls_back_to_root_daily_selector_artifacts_when_snapshots_are_missing(
    tmp_path: Path,
) -> None:
    runtime_dir = tmp_path / "runtime"
    daily_selector_dir = runtime_dir / "daily_selector_artifacts"
    daily_selector_dir.mkdir(parents=True)
    output_dir = tmp_path / "phase13_selection"
    replay_report_path = tmp_path / "report.json"
    selection_trace_path = tmp_path / "selection_trace.json"
    daily_panel_path = tmp_path / "panel.csv"

    snapshot_payload = {
        "as_of": "2024-01-08",
        "rows": [
            {
                "ticker": "AAPL",
                "rank": 1,
                "score": 92.0,
                "risk_bucket": "core",
                "first_cluster_flag": True,
                "entry_state": "ACTIONABLE",
                "daily_selected": True,
                "entry_price": 100.0,
                "stop_price": 95.0,
            },
            {
                "ticker": "MSFT",
                "rank": 2,
                "score": 78.0,
                "risk_bucket": "core",
                "first_cluster_flag": False,
                "entry_state": "ACTIONABLE",
                "daily_selected": False,
                "entry_price": 100.0,
                "stop_price": 92.0,
            },
        ],
    }
    (daily_selector_dir / "daily_selector_2024-01-08.json").write_text(
        json.dumps(snapshot_payload),
        encoding="utf-8",
    )

    replay_report = {
        "trades": [
            {
                "side": "BUY",
                "paper_trade_id": "buy-aapl",
                "ticker": "AAPL",
                "entry_date": "2024-01-08",
                "realized_pnl": 250.0,
                "realized_return": 0.20,
            },
            {
                "side": "SELL",
                "paper_trade_id": "sell-aapl",
                "matched_entry_trade_id": "buy-aapl",
                "exit_date": "2024-01-18",
                "timestamp": "2024-01-18T10:00:00",
                "exit_trigger": "time_stop",
                "realized_pnl": 250.0,
                "realized_return": 0.20,
            },
        ]
    }
    replay_report_path.write_text(json.dumps(replay_report), encoding="utf-8")

    selection_trace = [
        {
            "as_of": "2024-01-08",
            "ticker": "AAPL",
            "terminal_stage": "selected",
            "terminal_disposition": "executed_buy",
        },
        {
            "as_of": "2024-01-08",
            "ticker": "MSFT",
            "terminal_stage": "priority",
            "terminal_disposition": "not_selected_by_priority",
        },
    ]
    selection_trace_path.write_text(json.dumps(selection_trace), encoding="utf-8")

    daily_panel_path.write_text(
        "\n".join(
            [
                "ticker,date,open,high,low,close,volume",
                "AAPL,2024-01-08,100,101,99,100,1000",
                "AAPL,2024-01-09,102,103,101,102,1000",
                "AAPL,2024-01-10,104,105,103,104,1000",
                "AAPL,2024-01-11,106,107,105,106,1000",
                "AAPL,2024-01-12,108,109,107,108,1000",
                "AAPL,2024-01-15,110,111,109,110,1000",
                "AAPL,2024-01-16,112,113,111,112,1000",
                "AAPL,2024-01-17,114,115,113,114,1000",
                "AAPL,2024-01-18,116,117,115,116,1000",
                "AAPL,2024-01-19,118,119,117,118,1000",
                "AAPL,2024-01-22,120,121,119,120,1000",
                "MSFT,2024-01-08,100,101,99,100,1000",
                "MSFT,2024-01-09,101,102,100,101,1000",
                "MSFT,2024-01-10,102,103,101,102,1000",
                "MSFT,2024-01-11,103,104,102,103,1000",
                "MSFT,2024-01-12,104,105,103,104,1000",
                "MSFT,2024-01-15,105,106,104,105,1000",
                "MSFT,2024-01-16,106,107,105,106,1000",
                "MSFT,2024-01-17,107,108,106,107,1000",
                "MSFT,2024-01-18,108,109,107,108,1000",
                "MSFT,2024-01-19,109,110,108,109,1000",
                "MSFT,2024-01-22,110,111,109,110,1000",
                "QQQ,2024-01-08,400,401,399,400,1000",
                "QQQ,2024-01-09,401,402,400,401,1000",
                "QQQ,2024-01-10,402,403,401,402,1000",
                "QQQ,2024-01-11,403,404,402,403,1000",
                "QQQ,2024-01-12,404,405,403,404,1000",
                "QQQ,2024-01-15,405,406,404,405,1000",
                "QQQ,2024-01-16,406,407,405,406,1000",
                "QQQ,2024-01-17,407,408,406,407,1000",
                "QQQ,2024-01-18,408,409,407,408,1000",
                "QQQ,2024-01-19,409,410,408,409,1000",
                "QQQ,2024-01-22,410,411,409,410,1000",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_phase13_selection_attribution.py"),
            "--runtime-dir",
            str(runtime_dir),
            "--replay-report",
            str(replay_report_path),
            "--selection-trace",
            str(selection_trace_path),
            "--daily-panel",
            str(daily_panel_path),
            "--output-dir",
            str(output_dir),
        ],
        check=True,
        cwd=_ROOT,
        env={
            "PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}",
            "PATH": os.environ["PATH"],
        },
        capture_output=True,
        text=True,
    )

    winner_loser = json.loads((output_dir / "winner_vs_loser_summary.json").read_text(encoding="utf-8"))
    selected_rejected = json.loads((output_dir / "selected_vs_rejected_summary.json").read_text(encoding="utf-8"))
    dataset_csv = (output_dir / "candidate_selection_dataset.csv").read_text(encoding="utf-8")
    cli_output = json.loads(result.stdout)

    assert winner_loser["selected_big_winner_count"] == 1
    assert selected_rejected["executed_winner_count"] == 1
    assert selected_rejected["eligible_rejected_count"] == 1
    assert selected_rejected["rejected_winner_count"] == 0
    assert cli_output["candidate_count"] == 2
    assert cli_output["verdict"] == "INSUFFICIENT_SAMPLE"
    assert "AAPL" in dataset_csv
    assert "MSFT" in dataset_csv
    markdown_path = output_dir / "phase13_selection_attribution.md"
    assert markdown_path.exists()
    _assert_selection_attribution_markdown(markdown_path.read_text(encoding="utf-8"))


def _assert_selection_attribution_markdown(markdown: str) -> None:
    required_sections = [
        "## Coverage",
        "## Outcome Buckets",
        "## Winner vs Loser",
        "## Selected vs Rejected",
        "## Correlation Basket",
        "## Final Verdict",
        "attribution-only, promotes nothing",
    ]
    for section in required_sections:
        assert section in markdown
    assert "| bucket | count |" in markdown
    assert "| metric | value |" in markdown
