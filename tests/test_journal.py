"""Tests for the trade journal (journal.py)."""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest

from mypeice.agents.investment.journal import (
    JournalAuditService,
    JournalService,
    NoOpJournalService,
)
from mypeice.agents.investment.storage import InvestmentStore


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_store(tmp_path: Path) -> InvestmentStore:
    db = tmp_path / "test.sqlite3"
    return InvestmentStore(db_path=db)


def _simple_plan(tickers: list[str] | None = None, with_gems: bool = False) -> dict[str, Any]:
    tickers = tickers or ["AAPL", "MSFT"]
    plan: dict[str, Any] = {
        "generated_at": "2026-01-15T00:00:00+00:00",
        "plan_id": "plan-001",
        "allocation": {
            "buy_plan": [
                {
                    "ticker": t,
                    "amount": 150.0,
                    "entry_status": "buy_now",
                    "score": 0.8,
                }
                for t in tickers
            ]
        },
        "exit_plans": {},
    }
    if with_gems:
        plan["gem_candidates"] = [
            {
                "ticker": "SMLL",
                "entry_zone": 5.0,
                "entry_status": "buy_now",
                "score": 0.7,
            }
        ]
    return plan


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_upsert_recommendations_idempotent(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = JournalService(store=store)
    plan = _simple_plan()

    count1 = svc.upsert_recommendations(plan)
    count2 = svc.upsert_recommendations(plan)

    assert count1 == 2
    assert count2 == 0  # INSERT OR IGNORE — no new rows

    with store.connect() as conn:
        total = conn.execute("SELECT COUNT(*) FROM trade_recommendations").fetchone()[0]
    assert total == 2


def test_upsert_extracts_gem_candidates(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = JournalService(store=store)
    plan = _simple_plan(with_gems=True)

    svc.upsert_recommendations(plan)

    with store.connect() as conn:
        rows = conn.execute(
            "SELECT ticker, strategy_layer FROM trade_recommendations WHERE strategy_layer='alpha_lab'"
        ).fetchall()

    assert len(rows) == 1
    assert rows[0]["ticker"] == "SMLL"
    assert rows[0]["strategy_layer"] == "alpha_lab"


def test_get_latest_summary_empty(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = JournalService(store=store)
    summary = svc.get_latest_summary()

    assert "recommendation_summary" in summary
    assert "execution_summary" in summary
    assert "alpha_lab" in summary

    rec = summary["recommendation_summary"]
    assert rec["open_recommendations"] == 0
    assert rec["closed_30d"] == 0
    assert rec["win_rate_30d"] is None

    ex = summary["execution_summary"]
    assert ex["linked_actual_trades_30d"] == 0
    assert ex["manual_override_count"] == 0

    al = summary["alpha_lab"]
    assert "phase" in al
    assert "closed_trades_60d" in al
    assert "promotion_eligible" in al


def test_noop_journal_returns_empty() -> None:
    svc = NoOpJournalService()
    assert svc.get_latest_summary() == {}
    assert svc.upsert_recommendations({}) == 0
    assert svc.record_actual_trade({"ticker": "X", "execution_price": 1.0}) == ""
    svc.enqueue_audit_if_stale()  # should not raise


def test_record_actual_trade(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = JournalService(store=store)

    trade_id = svc.record_actual_trade(
        {
            "ticker": "AAPL",
            "side": "buy",
            "quantity": 10,
            "execution_price": 180.0,
            "broker": "schwab",
        }
    )

    assert trade_id != ""

    with store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM actual_trades WHERE id=?", (trade_id,)
        ).fetchone()

    assert row is not None
    assert row["ticker"] == "AAPL"
    assert row["execution_price"] == 180.0


def test_check_and_promote_phase_insufficient_trades(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = JournalService(store=store)

    # No alpha_lab trades at all — should not promote
    new_phase = svc.check_and_promote_phase(current_phase=1)
    assert new_phase == 1  # stays at phase 1


def test_check_and_promote_phase_blocked_without_validation(tmp_path) -> None:
    """Promotion blocked when no validation snapshot exists (score_ic etc. unknown)."""
    from mypeice.agents.investment.storage import InvestmentStore
    from mypeice.agents.investment.journal import JournalService, _DDL as J_DDL

    db = tmp_path / "test.sqlite3"
    store = InvestmentStore(db_path=db)
    svc = JournalService(store=store)

    with store.connect() as conn:
        # 10 closed alpha_lab trades: 8 wins (r=2.0) + 2 losses (r=-0.5),
        # recorded 70 days ago — satisfies old gate (win_rate=0.8, pf=8.0, exp=1.5)
        for i in range(10):
            rid = f"promo-{i}"
            conn.execute(
                """INSERT INTO trade_recommendations
                   (id, recommendation_key, plan_id, recorded_at, ticker,
                    entry_status, entry_zone, score, strategy_layer, resolved)
                   VALUES (?,?,?,datetime('now','-70 days'),?,?,100.0,0.8,'alpha_lab',1)""",
                (rid, f"key-{rid}", "plan-promo", f"TK{i}", "buy_now"),
            )
            if i < 8:
                outcome, r_mult = "tp1_hit", 2.0
            else:
                outcome, r_mult = "stop_hit", -0.5
            conn.execute(
                """INSERT INTO recommendation_audit
                   (id, recommendation_id, audited_at,
                    ret_7d, ret_14d, ret_30d,
                    max_drawdown, max_gain,
                    hit_tp1, hit_tp2, hit_stop,
                    outcome, r_multiple_final, initial_risk_dollars)
                   VALUES (?,?,datetime('now','-10 days'),0.1,0.1,0.1,0,0.1,?,0,?,?,?,NULL)""",
                (f"a-{rid}", rid, 1 if i < 8 else 0, 0 if i < 8 else 1, outcome, r_mult),
            )

    # No ValidationService snapshot in DB — promotion must be blocked
    new_phase = svc.check_and_promote_phase(current_phase=1)
    assert new_phase == 1  # blocked — no validation snapshot
