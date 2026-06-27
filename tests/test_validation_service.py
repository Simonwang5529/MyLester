# tests/test_validation_service.py
from __future__ import annotations
from pathlib import Path
import pytest
from mypeice.agents.investment.validation_service import ValidationService
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.journal import _DDL as J_DDL

def _make_store(tmp_path: Path) -> InvestmentStore:
    return InvestmentStore(db_path=tmp_path / "test.sqlite3")

def test_validation_service_creates_table(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = ValidationService(store=store)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='validation_snapshots'"
        ).fetchone()
    assert row is not None


def _seed_scored_recs_with_returns(store, tmp_path) -> None:
    """Seed 4 recs with known scores and matching audit returns."""
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
        data = [
            ("r1", "0.9-AAPL", 0.9, 150.0),
            ("r2", "0.7-MSFT", 0.7, 200.0),
            ("r3", "0.5-GOOG", 0.5, 100.0),
            ("r4", "0.3-TSLA", 0.3, 50.0),
        ]
        for rid, key, score, ez in data:
            conn.execute(
                """INSERT INTO trade_recommendations
                   (id, recommendation_key, plan_id, recorded_at, ticker,
                    entry_status, entry_zone, score, strategy_layer, resolved)
                   VALUES (?,?,?,datetime('now','-20 days'),?,?,?,?,'dynamic',1)""",
                (rid, key, "plan-1", key.split("-")[1], "buy_now", ez, score),
            )
        audit_data = [
            ("a1", "r1", 0.15),
            ("a2", "r2", 0.08),
            ("a3", "r3", 0.02),
            ("a4", "r4", -0.05),
        ]
        for aid, rid, ret in audit_data:
            conn.execute(
                """INSERT INTO recommendation_audit
                   (id, recommendation_id, audited_at,
                    ret_7d, ret_14d, ret_30d,
                    max_drawdown, max_gain,
                    hit_tp1, hit_tp2, hit_stop,
                    outcome, r_multiple_final, initial_risk_dollars)
                   VALUES (?,?,datetime('now','-10 days'),?,?,?,?,?,0,0,0,'open',?,NULL)""",
                (aid, rid, ret, ret, ret, min(ret, 0), max(ret, 0), ret * 3),
            )


def test_compute_score_ic_positive(tmp_path) -> None:
    store = _make_store(tmp_path)
    _seed_scored_recs_with_returns(store, tmp_path)
    svc = ValidationService(store=store)
    ic, p_val = svc._compute_score_ic(lookback_days=60)
    assert ic is not None
    assert ic > 0.0


def _seed_llm_verdicts(store) -> None:
    """Add llm_verdict column and seed two groups."""
    from mypeice.agents.investment.journal import _DDL as J_DDL
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
        try:
            conn.execute("ALTER TABLE trade_recommendations ADD COLUMN llm_verdict TEXT")
        except Exception:
            pass
        data = [
            ("v1", "AAPL", 0.8, "buy",  0.12),
            ("v2", "MSFT", 0.7, "buy",  0.10),
            ("v3", "GOOG", 0.65, None,   0.02),
            ("v4", "TSLA", 0.62, "skip", 0.01),
        ]
        for rid, ticker, score, verdict, ret in data:
            conn.execute(
                """INSERT OR REPLACE INTO trade_recommendations
                   (id, recommendation_key, plan_id, recorded_at, ticker,
                    entry_status, entry_zone, score, llm_verdict, strategy_layer, resolved)
                   VALUES (?,?,?,datetime('now','-15 days'),?,?,100.0,?,?,'dynamic',1)""",
                (rid, f"key-{rid}", "plan-2", ticker, "buy_now", score, verdict),
            )
            conn.execute(
                """INSERT OR REPLACE INTO recommendation_audit
                   (id, recommendation_id, audited_at,
                    ret_7d, ret_14d, ret_30d,
                    max_drawdown, max_gain,
                    hit_tp1, hit_tp2, hit_stop,
                    outcome, r_multiple_final, initial_risk_dollars)
                   VALUES (?,?,datetime('now','-5 days'),?,?,?,?,?,0,0,0,'open',NULL,NULL)""",
                (f"a-{rid}", rid, ret, ret, ret, min(ret, 0), max(ret, 0)),
            )


def test_compute_llm_lift_positive(tmp_path) -> None:
    store = _make_store(tmp_path)
    _seed_llm_verdicts(store)
    svc = ValidationService(store=store)
    lift_30d, lift_60d = svc._compute_llm_lift(lookback_days=60)
    # Group A avg: (0.12+0.10+0.02+0.01)/4 = 0.0625
    # Group B avg: (0.12+0.10)/2 = 0.11
    # lift = 0.11 - 0.0625 = 0.0475 > 0
    assert lift_30d is not None
    assert lift_30d > 0


def _seed_closed_trades(store) -> None:
    """Seed closed audit rows for trade metrics calculation."""
    from mypeice.agents.investment.journal import _DDL as J_DDL
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
        cases = [
            ("c1", "WIN1", "tp1_hit",  2.0),
            ("c2", "WIN2", "tp2_hit",  3.0),
            ("c3", "WIN3", "tp1_hit",  1.5),
            ("c4", "LOS1", "stop_hit", -1.0),
            ("c5", "LOS2", "stop_hit", -1.0),
        ]
        for rid, ticker, outcome, r_mult in cases:
            conn.execute(
                """INSERT OR IGNORE INTO trade_recommendations
                   (id, recommendation_key, plan_id, recorded_at, ticker,
                    entry_status, entry_zone, score, strategy_layer, resolved)
                   VALUES (?,?,?,datetime('now','-20 days'),?,?,100.0,0.7,'dynamic',1)""",
                (rid, f"key-{rid}", "plan-3", ticker, "buy_now"),
            )
            ret = r_mult * 0.05
            conn.execute(
                """INSERT OR REPLACE INTO recommendation_audit
                   (id, recommendation_id, audited_at,
                    ret_7d, ret_14d, ret_30d,
                    max_drawdown, max_gain,
                    hit_tp1, hit_tp2, hit_stop,
                    outcome, r_multiple_final, initial_risk_dollars)
                   VALUES (?,?,datetime('now','-10 days'),?,?,?,?,?,0,0,0,?,?,NULL)""",
                (f"a-{rid}", rid, ret, ret, ret, min(ret, 0), max(ret, 0), outcome, r_mult),
            )


def test_compute_expectancy_and_profit_factor(tmp_path) -> None:
    store = _make_store(tmp_path)
    _seed_closed_trades(store)
    svc = ValidationService(store=store)
    metrics = svc._compute_trade_metrics(lookback_days=60)
    # wins: [2.0, 3.0, 1.5], losses: [1.0, 1.0]
    # win_rate = 3/5 = 0.6
    # avg_win_r = 2.1667, avg_loss_r = 1.0
    # expectancy = 0.6*2.1667 - 0.4*1.0 = 0.9
    # gross_profit = 6.5, gross_loss = 2.0 -> profit_factor = 3.25
    import pytest
    assert metrics["win_rate"] == pytest.approx(0.6)
    assert metrics["expectancy_r"] == pytest.approx(0.9, abs=0.01)
    assert metrics["profit_factor"] == pytest.approx(3.25)
    assert metrics["avg_r_multiple"] == pytest.approx(0.9)  # (2+3+1.5-1-1)/5


def test_compute_alpha_vs_qqq_uses_injected_qqq(tmp_path) -> None:
    store = _make_store(tmp_path)
    _seed_closed_trades(store)
    svc = ValidationService(store=store)
    alpha_30d, alpha_60d, alpha_180d = svc._compute_alpha_vs_qqq(
        lookback_days=60, _qqq_return_override=0.0
    )
    assert alpha_60d is not None


def test_run_produces_green_snapshot(tmp_path) -> None:
    store = _make_store(tmp_path)
    _seed_closed_trades(store)
    svc = ValidationService(store=store)
    result = svc.run(_qqq_return_override=0.0)
    assert result["status"] != "red"
    assert result["profit_factor"] > 1.25
    assert result["expectancy_r"] > 0
    latest = svc.get_latest()
    assert latest is not None
    assert latest["status"] != "red"


def test_run_produces_red_snapshot_when_no_data(tmp_path) -> None:
    store = _make_store(tmp_path)
    svc = ValidationService(store=store)
    result = svc.run(_qqq_return_override=0.0)
    assert result["status"] == "red"
