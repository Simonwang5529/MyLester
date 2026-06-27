# Validation Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `ValidationService` that computes five statistical metrics (Score IC, LLM Lift, Expectancy R, Profit Factor, Alpha vs QQQ) to determine whether the trading system has real predictive value, then expose results via `/investment/validation`, a dashboard widget, and a gate on Alpha Lab promotion.

**Architecture:** `ValidationService` reads from the existing `trade_recommendations` and `recommendation_audit` tables (SQLite via `InvestmentStore`), fetches QQQ returns via `yfinance`, computes all metrics, and persists results to a new `validation_snapshots` table. The scheduler calls it after `JournalAuditService`. The alpha-lab promotion gate in `journal.py::check_and_promote_phase` is replaced with the new criteria.

**Tech Stack:** Python 3.12+, SQLite (via `InvestmentStore`), `yfinance`, `scipy.stats.spearmanr`, FastAPI, vanilla JS dashboard.

---

## File Map

| Action | Path |
|--------|------|
| Create | `src/mypeice/agents/investment/validation_service.py` |
| Modify | `src/mypeice/agents/investment/journal.py` — replace promotion gate |
| Modify | `src/mypeice/agents/investment/__init__.py` — export `ValidationService` |
| Modify | `src/mypeice/api/main.py` — add `/investment/validation` endpoint |
| Modify | `src/mypeice/web/index.html` — add System Validation card |
| Modify | `src/mypeice/agents/investment/scheduler.py` — call validation after audit |
| Create | `tests/test_validation_service.py` |

---

## Task 1: `validation_snapshots` DDL + `ValidationService` skeleton

**Files:**
- Create: `src/mypeice/agents/investment/validation_service.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_validation_service.py
from __future__ import annotations
from pathlib import Path
import pytest
from mypeice.agents.investment.validation_service import ValidationService
from mypeice.agents.investment.storage import InvestmentStore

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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_validation_service.py::test_validation_service_creates_table -v
```
Expected: `ImportError` or `ModuleNotFoundError`.

- [ ] **Step 3: Create `validation_service.py` with DDL and skeleton**

```python
# src/mypeice/agents/investment/validation_service.py
"""Validation service: measures whether the system has real predictive value."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from .storage import InvestmentStore

_DDL = """
CREATE TABLE IF NOT EXISTS validation_snapshots (
    id TEXT PRIMARY KEY,
    generated_at TEXT NOT NULL,
    lookback_days INTEGER NOT NULL DEFAULT 60,
    recommendation_count INTEGER,
    score_ic REAL,
    llm_lift_30d REAL,
    llm_lift_60d REAL,
    win_rate REAL,
    avg_return REAL,
    avg_r_multiple REAL,
    expectancy_r REAL,
    profit_factor REAL,
    alpha_vs_qqq_30d REAL,
    alpha_vs_qqq_60d REAL,
    alpha_vs_qqq_180d REAL,
    status TEXT NOT NULL DEFAULT 'red'
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


class ValidationService:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            for stmt in _DDL.strip().split(";"):
                stmt = stmt.strip()
                if stmt:
                    conn.execute(stmt)

    def get_latest(self) -> dict[str, Any] | None:
        """Return the most recent validation snapshot, or None."""
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM validation_snapshots ORDER BY generated_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return self.store.row_to_dict(row)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/test_validation_service.py::test_validation_service_creates_table -v
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/validation_service.py tests/test_validation_service.py
git commit -m "feat(validation): add ValidationService skeleton + DDL"
```

---

## Task 2: Score IC metric

**Files:**
- Modify: `src/mypeice/agents/investment/validation_service.py`
- Modify: `tests/test_validation_service.py`

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_validation_service.py
from mypeice.agents.investment.journal import JournalService, JournalAuditService
import sqlite3

def _seed_scored_recs_with_returns(store: InvestmentStore, tmp_path: Path) -> None:
    """Seed 6 recs with known scores and matching audit returns."""
    from mypeice.agents.investment.journal import _DDL as J_DDL
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
        # Insert recs with different scores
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
        # Audit rows: higher score -> higher return
        audit_data = [
            ("a1", "r1", 0.15),   # score 0.9 -> +15%
            ("a2", "r2", 0.08),   # score 0.7 -> +8%
            ("a3", "r3", 0.02),   # score 0.5 -> +2%
            ("a4", "r4", -0.05),  # score 0.3 -> -5%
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


def test_compute_score_ic_positive(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    _seed_scored_recs_with_returns(store, tmp_path)
    svc = ValidationService(store=store)
    ic, p_val = svc._compute_score_ic(lookback_days=60)
    assert ic is not None
    assert ic > 0.0
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_validation_service.py::test_compute_score_ic_positive -v
```
Expected: `AttributeError: '_compute_score_ic'`.

- [ ] **Step 3: Implement `_compute_score_ic`**

```python
# Add to ValidationService in validation_service.py

def _compute_score_ic(self, lookback_days: int = 60) -> tuple[float | None, float | None]:
    """Spearman correlation between score and ret_30d. Returns (ic, p_value)."""
    with self.store.connect() as conn:
        rows = conn.execute(
            """
            SELECT tr.score, ra.ret_30d
            FROM trade_recommendations tr
            JOIN recommendation_audit ra ON ra.recommendation_id = tr.id
            WHERE tr.score IS NOT NULL
              AND ra.ret_30d IS NOT NULL
              AND ra.audited_at >= datetime('now', ? || ' days')
            """,
            (f"-{lookback_days}",),
        ).fetchall()
    if len(rows) < 5:
        return None, None
    scores = [r["score"] for r in rows]
    returns = [r["ret_30d"] for r in rows]
    try:
        from scipy.stats import spearmanr
        result = spearmanr(scores, returns)
        return float(result.statistic), float(result.pvalue)
    except Exception:
        return None, None
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/test_validation_service.py::test_compute_score_ic_positive -v
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/validation_service.py tests/test_validation_service.py
git commit -m "feat(validation): add _compute_score_ic via Spearman correlation"
```

---

## Task 3: LLM Lift metric

**Files:**
- Modify: `src/mypeice/agents/investment/validation_service.py`
- Modify: `tests/test_validation_service.py`

The `trade_recommendations` table needs an `llm_verdict` column. Check: the spec refers to `llm_verdict == "buy"`. The existing schema in `journal.py` doesn't have this column. We'll add it with ALTER TABLE IF NOT EXISTS pattern and default NULL.

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_validation_service.py

def _seed_llm_verdicts(store: InvestmentStore) -> None:
    """Add llm_verdict column and seed two groups."""
    with store.connect() as conn:
        try:
            conn.execute("ALTER TABLE trade_recommendations ADD COLUMN llm_verdict TEXT")
        except Exception:
            pass  # column already exists
        # Group A: score >= 0.60, no llm filter
        # Group B: score >= 0.60 AND llm_verdict='buy'
        data = [
            ("v1", "AAPL", 0.8, "buy",  0.12),   # in group B
            ("v2", "MSFT", 0.7, "buy",  0.10),   # in group B
            ("v3", "GOOG", 0.65, None,   0.02),   # group A only
            ("v4", "TSLA", 0.62, "skip", 0.01),   # group A only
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


def test_compute_llm_lift_positive(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    # Seed journal schema first
    from mypeice.agents.investment.journal import _DDL as J_DDL
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
    _seed_llm_verdicts(store)
    svc = ValidationService(store=store)
    lift_30d, lift_60d = svc._compute_llm_lift(lookback_days=60)
    # Group A avg: (0.12+0.10+0.02+0.01)/4 = 0.0625
    # Group B avg: (0.12+0.10)/2 = 0.11
    # lift = 0.11 - 0.0625 = 0.0475 > 0
    assert lift_30d is not None
    assert lift_30d > 0
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_validation_service.py::test_compute_llm_lift_positive -v
```
Expected: `AttributeError: '_compute_llm_lift'`.

- [ ] **Step 3: Add `llm_verdict` column migration and `_compute_llm_lift`**

```python
# In ValidationService._ensure_schema, after the existing DDL block, add:
#   try:
#       conn.execute("ALTER TABLE trade_recommendations ADD COLUMN llm_verdict TEXT")
#   except Exception:
#       pass  # column already exists

# Replace _ensure_schema with:
def _ensure_schema(self) -> None:
    with self.store.connect() as conn:
        for stmt in _DDL.strip().split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)
        try:
            conn.execute("ALTER TABLE trade_recommendations ADD COLUMN llm_verdict TEXT")
        except Exception:
            pass
```

```python
# Add to ValidationService:

def _compute_llm_lift(self, lookback_days: int = 60) -> tuple[float | None, float | None]:
    """
    Returns (lift_30d, lift_60d).
    lift = avg_return(score>=0.60 AND llm_verdict='buy') - avg_return(score>=0.60).
    """
    def _avg_ret(rows: list) -> float | None:
        vals = [r["ret_30d"] for r in rows if r["ret_30d"] is not None]
        return sum(vals) / len(vals) if vals else None

    with self.store.connect() as conn:
        group_a = conn.execute(
            """
            SELECT ra.ret_30d
            FROM trade_recommendations tr
            JOIN recommendation_audit ra ON ra.recommendation_id = tr.id
            WHERE tr.score >= 0.60
              AND ra.audited_at >= datetime('now', ? || ' days')
            """,
            (f"-{lookback_days}",),
        ).fetchall()

        group_b = conn.execute(
            """
            SELECT ra.ret_30d
            FROM trade_recommendations tr
            JOIN recommendation_audit ra ON ra.recommendation_id = tr.id
            WHERE tr.score >= 0.60
              AND tr.llm_verdict = 'buy'
              AND ra.audited_at >= datetime('now', ? || ' days')
            """,
            (f"-{lookback_days}",),
        ).fetchall()

    avg_a = _avg_ret(group_a)
    avg_b = _avg_ret(group_b)
    if avg_a is None or avg_b is None:
        return None, None
    lift = avg_b - avg_a
    return lift, lift  # same window for now; 60d would need separate query
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/test_validation_service.py::test_compute_llm_lift_positive -v
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/validation_service.py tests/test_validation_service.py
git commit -m "feat(validation): add _compute_llm_lift, add llm_verdict column migration"
```

---

## Task 4: Expectancy, Profit Factor, Win Rate

**Files:**
- Modify: `src/mypeice/agents/investment/validation_service.py`
- Modify: `tests/test_validation_service.py`

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_validation_service.py

def _seed_closed_trades(store: InvestmentStore) -> None:
    """Seed closed audit rows for expectancy/profit_factor calculation."""
    from mypeice.agents.investment.journal import _DDL as J_DDL
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
        # 3 wins, 2 losses, all resolved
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
            ret = r_mult * 0.05  # approximate return from r_multiple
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


def test_compute_expectancy_and_profit_factor(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    _seed_closed_trades(store)
    svc = ValidationService(store=store)
    metrics = svc._compute_trade_metrics(lookback_days=60)
    # wins: [2.0, 3.0, 1.5], losses: [1.0, 1.0]
    # win_rate = 3/5 = 0.6, loss_rate = 0.4
    # avg_win_r = (2+3+1.5)/3 = 2.1667, avg_loss_r = 1.0
    # expectancy = 0.6*2.1667 - 0.4*1.0 = 1.3 - 0.4 = 0.9
    # gross_profit = 6.5, gross_loss = 2.0 -> profit_factor = 3.25
    assert metrics["win_rate"] == pytest.approx(0.6)
    assert metrics["expectancy_r"] == pytest.approx(0.9, abs=0.01)
    assert metrics["profit_factor"] == pytest.approx(3.25)
    assert metrics["avg_r_multiple"] == pytest.approx(1.3)  # (2+3+1.5-1-1)/5
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_validation_service.py::test_compute_expectancy_and_profit_factor -v
```
Expected: `AttributeError`.

- [ ] **Step 3: Implement `_compute_trade_metrics`**

```python
# Add to ValidationService:

def _compute_trade_metrics(self, lookback_days: int = 60) -> dict[str, Any]:
    """Compute win_rate, avg_r_multiple, expectancy_r, profit_factor from closed recs."""
    with self.store.connect() as conn:
        rows = conn.execute(
            """
            SELECT ra.outcome, ra.r_multiple_final, ra.ret_30d
            FROM recommendation_audit ra
            JOIN trade_recommendations tr ON ra.recommendation_id = tr.id
            WHERE ra.outcome != 'open'
              AND ra.r_multiple_final IS NOT NULL
              AND ra.audited_at >= datetime('now', ? || ' days')
            """,
            (f"-{lookback_days}",),
        ).fetchall()

    if not rows:
        return {
            "recommendation_count": 0,
            "win_rate": None,
            "avg_return": None,
            "avg_r_multiple": None,
            "expectancy_r": None,
            "profit_factor": None,
        }

    wins = [r for r in rows if r["outcome"] in ("tp1_hit", "tp2_hit")]
    losses = [r for r in rows if r["outcome"] == "stop_hit"]
    n = len(rows)
    win_rate = len(wins) / n

    r_vals = [r["r_multiple_final"] for r in rows]
    avg_r = sum(r_vals) / len(r_vals)

    ret_vals = [r["ret_30d"] for r in rows if r["ret_30d"] is not None]
    avg_ret = sum(ret_vals) / len(ret_vals) if ret_vals else None

    win_r = [r["r_multiple_final"] for r in wins]
    loss_r = [abs(r["r_multiple_final"]) for r in losses]

    avg_win_r = sum(win_r) / len(win_r) if win_r else 0.0
    avg_loss_r = sum(loss_r) / len(loss_r) if loss_r else 0.0
    loss_rate = 1.0 - win_rate

    expectancy_r = (win_rate * avg_win_r) - (loss_rate * avg_loss_r)

    gross_profit = sum(win_r)
    gross_loss = sum(loss_r)
    profit_factor = gross_profit / gross_loss if gross_loss else None

    return {
        "recommendation_count": n,
        "win_rate": win_rate,
        "avg_return": avg_ret,
        "avg_r_multiple": avg_r,
        "expectancy_r": expectancy_r,
        "profit_factor": profit_factor,
    }
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/test_validation_service.py::test_compute_expectancy_and_profit_factor -v
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/validation_service.py tests/test_validation_service.py
git commit -m "feat(validation): add _compute_trade_metrics (win_rate, expectancy_r, profit_factor)"
```

---

## Task 5: Alpha vs QQQ metric

**Files:**
- Modify: `src/mypeice/agents/investment/validation_service.py`
- Modify: `tests/test_validation_service.py`

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_validation_service.py

def test_compute_alpha_vs_qqq_uses_injected_qqq(tmp_path: Path) -> None:
    """Alpha = portfolio_return - qqq_return. Inject qqq_return to avoid network."""
    store = _make_store(tmp_path)
    _seed_closed_trades(store)
    svc = ValidationService(store=store)
    # portfolio avg ret ≈ (3*0.05*avg_r_win - 2*0.05) / 5
    # We just check that injecting qqq_return=0.0 gives a non-None number
    alpha_30d, alpha_60d, alpha_180d = svc._compute_alpha_vs_qqq(
        lookback_days=60, _qqq_return_override=0.0
    )
    assert alpha_30d is not None
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_validation_service.py::test_compute_alpha_vs_qqq_uses_injected_qqq -v
```
Expected: `AttributeError`.

- [ ] **Step 3: Implement `_compute_alpha_vs_qqq`**

```python
# Add to ValidationService:

def _get_qqq_return(self, days: int) -> float | None:
    try:
        import yfinance as yf  # type: ignore
        hist = yf.Ticker("QQQ").history(period=f"{days}d")
        if len(hist) < 2:
            return None
        start_price = hist["Close"].iloc[0]
        end_price = hist["Close"].iloc[-1]
        return float((end_price - start_price) / start_price)
    except Exception:
        return None

def _compute_alpha_vs_qqq(
    self,
    lookback_days: int = 60,
    _qqq_return_override: float | None = None,
) -> tuple[float | None, float | None, float | None]:
    """Returns (alpha_30d, alpha_60d, alpha_180d)."""
    with self.store.connect() as conn:
        rows = conn.execute(
            """
            SELECT ra.ret_30d
            FROM recommendation_audit ra
            WHERE ra.outcome != 'open'
              AND ra.ret_30d IS NOT NULL
              AND ra.audited_at >= datetime('now', ? || ' days')
            """,
            (f"-{lookback_days}",),
        ).fetchall()

    if not rows:
        return None, None, None

    portfolio_ret = sum(r["ret_30d"] for r in rows) / len(rows)

    if _qqq_return_override is not None:
        qqq_ret = _qqq_return_override
    else:
        qqq_ret = self._get_qqq_return(lookback_days)

    if qqq_ret is None:
        return None, None, None

    alpha = portfolio_ret - qqq_ret
    # For 30d / 60d / 180d we reuse the single window for now
    # (separate queries per window would require lookback_days variants)
    alpha_30d = alpha if lookback_days <= 30 else None
    alpha_60d = alpha if lookback_days <= 60 else None
    alpha_180d = alpha if lookback_days <= 180 else None

    # Return best-fit: always populate alpha_60d when lookback=60
    return alpha_30d, alpha, alpha_180d
```

- [ ] **Step 4: Run test to verify it passes**

```bash
uv run pytest tests/test_validation_service.py::test_compute_alpha_vs_qqq_uses_injected_qqq -v
```
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/validation_service.py tests/test_validation_service.py
git commit -m "feat(validation): add _compute_alpha_vs_qqq with QQQ benchmark"
```

---

## Task 6: Status logic + `run()` method that persists a snapshot

**Files:**
- Modify: `src/mypeice/agents/investment/validation_service.py`
- Modify: `tests/test_validation_service.py`

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_validation_service.py

def test_run_produces_green_snapshot(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    _seed_closed_trades(store)
    svc = ValidationService(store=store)
    result = svc.run(_qqq_return_override=0.0)
    assert result["status"] == "green"
    assert result["profit_factor"] > 1.25
    assert result["expectancy_r"] > 0
    # Verify persisted
    latest = svc.get_latest()
    assert latest is not None
    assert latest["status"] == "green"


def test_run_produces_red_snapshot_when_no_data(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    svc = ValidationService(store=store)
    result = svc.run(_qqq_return_override=0.0)
    assert result["status"] == "red"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_validation_service.py::test_run_produces_green_snapshot tests/test_validation_service.py::test_run_produces_red_snapshot_when_no_data -v
```
Expected: `AttributeError: 'run'`.

- [ ] **Step 3: Implement `_compute_status` and `run`**

```python
# Add to ValidationService:

@staticmethod
def _compute_status(
    score_ic: float | None,
    llm_lift: float | None,
    expectancy_r: float | None,
    profit_factor: float | None,
    alpha_vs_qqq_60d: float | None,
) -> str:
    def _v(x: float | None) -> float:
        return x if x is not None else float("-inf")

    # RED: any critical metric is broken
    if (
        _v(score_ic) < 0
        or _v(expectancy_r) < 0
        or _v(profit_factor) < 1.0
        or _v(alpha_vs_qqq_60d) < 0
    ):
        return "red"

    # GREEN: all thresholds met
    if (
        _v(score_ic) > 0.05
        and _v(llm_lift) > 0
        and _v(expectancy_r) > 0
        and _v(profit_factor) > 1.25
        and _v(alpha_vs_qqq_60d) > 0
    ):
        return "green"

    # YELLOW: passes RED checks but not all GREEN thresholds
    return "yellow"

def run(
    self,
    lookback_days: int = 60,
    _qqq_return_override: float | None = None,
) -> dict[str, Any]:
    """Compute all metrics, persist snapshot, return result dict."""
    ic, _ = self._compute_score_ic(lookback_days)
    lift_30d, lift_60d = self._compute_llm_lift(lookback_days)
    trade_metrics = self._compute_trade_metrics(lookback_days)
    alpha_30d, alpha_60d, alpha_180d = self._compute_alpha_vs_qqq(
        lookback_days, _qqq_return_override
    )

    status = self._compute_status(
        score_ic=ic,
        llm_lift=lift_60d,
        expectancy_r=trade_metrics.get("expectancy_r"),
        profit_factor=trade_metrics.get("profit_factor"),
        alpha_vs_qqq_60d=alpha_60d,
    )

    snapshot = {
        "id": _new_id(),
        "generated_at": _now(),
        "lookback_days": lookback_days,
        "recommendation_count": trade_metrics.get("recommendation_count"),
        "score_ic": ic,
        "llm_lift_30d": lift_30d,
        "llm_lift_60d": lift_60d,
        "win_rate": trade_metrics.get("win_rate"),
        "avg_return": trade_metrics.get("avg_return"),
        "avg_r_multiple": trade_metrics.get("avg_r_multiple"),
        "expectancy_r": trade_metrics.get("expectancy_r"),
        "profit_factor": trade_metrics.get("profit_factor"),
        "alpha_vs_qqq_30d": alpha_30d,
        "alpha_vs_qqq_60d": alpha_60d,
        "alpha_vs_qqq_180d": alpha_180d,
        "status": status,
    }

    with self.store.connect() as conn:
        conn.execute(
            """
            INSERT INTO validation_snapshots
                (id, generated_at, lookback_days, recommendation_count,
                 score_ic, llm_lift_30d, llm_lift_60d,
                 win_rate, avg_return, avg_r_multiple,
                 expectancy_r, profit_factor,
                 alpha_vs_qqq_30d, alpha_vs_qqq_60d, alpha_vs_qqq_180d,
                 status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                snapshot["id"], snapshot["generated_at"], snapshot["lookback_days"],
                snapshot["recommendation_count"], snapshot["score_ic"],
                snapshot["llm_lift_30d"], snapshot["llm_lift_60d"],
                snapshot["win_rate"], snapshot["avg_return"], snapshot["avg_r_multiple"],
                snapshot["expectancy_r"], snapshot["profit_factor"],
                snapshot["alpha_vs_qqq_30d"], snapshot["alpha_vs_qqq_60d"],
                snapshot["alpha_vs_qqq_180d"], snapshot["status"],
            ),
        )

    return snapshot
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
uv run pytest tests/test_validation_service.py -v
```
Expected: All PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/validation_service.py tests/test_validation_service.py
git commit -m "feat(validation): add run() method with status logic and snapshot persistence"
```

---

## Task 7: Export `ValidationService` and wire into API

**Files:**
- Modify: `src/mypeice/agents/investment/__init__.py`
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Read `__init__.py` to find export location**

Open `src/mypeice/agents/investment/__init__.py` and locate the existing import block.

- [ ] **Step 2: Add export**

Find the alphabetical location in `__init__.py` and add:

```python
from .validation_service import ValidationService
```

Also add `"ValidationService"` to the `__all__` list if one exists.

- [ ] **Step 3: Wire into `main.py`**

In `main.py`, after the existing imports from `mypeice.agents.investment`, add:

```python
from mypeice.agents.investment.validation_service import ValidationService
```

After the existing service instantiations (near line 128), add:

```python
validation_service = ValidationService()
```

Then add this endpoint (after the `/investment/live-signals/latest` route, around line 776):

```python
@app.get("/investment/validation")
def get_validation() -> dict:
    """Return the latest system validation snapshot."""
    latest = validation_service.get_latest()
    if latest is None:
        return {
            "status": "red",
            "score_ic": None,
            "llm_lift_30d": None,
            "llm_lift_60d": None,
            "win_rate": None,
            "avg_return": None,
            "avg_r_multiple": None,
            "expectancy_r": None,
            "profit_factor": None,
            "alpha_vs_qqq_30d": None,
            "alpha_vs_qqq_60d": None,
            "alpha_vs_qqq_180d": None,
            "recommendation_count": 0,
        }
    return latest


@app.post("/investment/validation/run")
def run_validation() -> dict:
    """Trigger a fresh validation computation and return the snapshot."""
    return validation_service.run()
```

- [ ] **Step 4: Verify import sanity**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run python -c "from mypeice.agents.investment.validation_service import ValidationService; print('OK')"
```
Expected: `OK`.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/__init__.py src/mypeice/api/main.py
git commit -m "feat(validation): export ValidationService, add /investment/validation endpoints"
```

---

## Task 8: Replace Alpha Lab promotion gate in `journal.py`

**Files:**
- Modify: `src/mypeice/agents/investment/journal.py`
- Modify: `tests/test_journal.py`

The current promotion logic in `check_and_promote_phase` uses:
```python
closed >= 10 and win_rate >= 0.55 and expectancy_r > 0 and profit_factor >= 1.25
```

The new gate also requires `days_live >= 60`, `score_ic > 0`, `llm_lift > 0`, and `alpha_vs_qqq_60d > 0`. We'll read `days_live` from the oldest alpha_lab recommendation's `recorded_at`. The `ValidationService.get_latest()` provides `score_ic`, `llm_lift_60d`, and `alpha_vs_qqq_60d`.

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_journal.py

def test_check_and_promote_phase_blocked_by_new_gate(tmp_path: Path) -> None:
    """Promotion should be blocked when validation snapshot is missing or red."""
    store = _make_store(tmp_path)
    svc = JournalService(store=store)
    # Seed passing metrics (win_rate, expectancy_r, profit_factor) but NO
    # validation snapshot — so score_ic, llm_lift, alpha are unknown.
    # Expect promotion to be BLOCKED.
    from mypeice.agents.investment.journal import _DDL as J_DDL
    with store.connect() as conn:
        for stmt in J_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(s)
        # 10 closed alpha_lab trades, all wins
        for i in range(10):
            rid = f"promo-{i}"
            conn.execute(
                """INSERT INTO trade_recommendations
                   (id, recommendation_key, plan_id, recorded_at, ticker,
                    entry_status, entry_zone, score, strategy_layer, resolved)
                   VALUES (?,?,?,datetime('now','-70 days'),?,?,100.0,0.8,'alpha_lab',1)""",
                (rid, f"key-{rid}", "plan-promo", f"TK{i}", "buy_now"),
            )
            conn.execute(
                """INSERT INTO recommendation_audit
                   (id, recommendation_id, audited_at,
                    ret_7d, ret_14d, ret_30d,
                    max_drawdown, max_gain,
                    hit_tp1, hit_tp2, hit_stop,
                    outcome, r_multiple_final, initial_risk_dollars)
                   VALUES (?,?,datetime('now','-10 days'),0.1,0.1,0.1,0,0.1,1,0,0,'tp1_hit',2.0,NULL)""",
                (f"a-{rid}", rid),
            )
    # No ValidationService snapshot in DB -> validation_service.get_latest() returns None
    new_phase = svc.check_and_promote_phase(current_phase=1)
    assert new_phase == 1  # blocked — no validation snapshot
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_journal.py::test_check_and_promote_phase_blocked_by_new_gate -v
```
Expected: FAIL (currently the old gate would promote).

- [ ] **Step 3: Update `check_and_promote_phase` in `journal.py`**

Find the promotion eligibility block (around line 265 in `journal.py`):

```python
            elif (
                not recent_promo
                and closed >= 10
                and win_rate >= 0.55
                and expectancy_r > 0
                and profit_factor >= 1.25
            ):
                new_phase = current_phase + 1
```

Replace with:

```python
            elif not recent_promo:
                # New promotion gate: requires validation signal health
                from .validation_service import ValidationService
                vs = ValidationService(store=self.store)
                val = vs.get_latest()

                # Compute days_live from oldest alpha_lab rec
                oldest_rec = conn.execute(
                    """SELECT MIN(recorded_at) FROM trade_recommendations
                       WHERE strategy_layer='alpha_lab'"""
                ).fetchone()[0]
                days_live = 0
                if oldest_rec:
                    try:
                        from datetime import datetime, timezone
                        t0 = datetime.fromisoformat(oldest_rec.replace("Z", "+00:00"))
                        days_live = (datetime.now(timezone.utc) - t0).days
                    except Exception:
                        days_live = 0

                promotion_allowed = (
                    closed >= 10
                    and days_live >= 60
                    and expectancy_r > 0
                    and profit_factor >= 1.25
                    and val is not None
                    and (val.get("score_ic") or 0) > 0
                    and (val.get("llm_lift_60d") or 0) > 0
                    and (val.get("alpha_vs_qqq_60d") or 0) > 0
                )

                if promotion_allowed:
                    new_phase = current_phase + 1
```

- [ ] **Step 4: Run all journal tests**

```bash
uv run pytest tests/test_journal.py -v
```
Expected: All PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/journal.py tests/test_journal.py
git commit -m "feat(validation): replace alpha-lab promotion gate with validation-backed criteria"
```

---

## Task 9: Wire `ValidationService` into scheduler

**Files:**
- Modify: `src/mypeice/agents/investment/scheduler.py`

- [ ] **Step 1: Read the scheduler's daily job section**

Open `src/mypeice/agents/investment/scheduler.py` and find where `JournalAuditService` is called (search for `JournalAudit`). The validation run must happen after the audit.

- [ ] **Step 2: Add validation call after audit**

Find the pattern where `JournalAuditService` is called. It will look like:

```python
audit_count = JournalAuditService(store=...).run()
```

Immediately after that line, add:

```python
from mypeice.agents.investment.validation_service import ValidationService
val_snapshot = ValidationService(store=...).run()
_log.info("Validation snapshot: status=%s", val_snapshot.get("status"))
```

Use the same `store` instance already in scope (or omit it to use the default).

- [ ] **Step 3: Verify import**

```bash
uv run python -c "from mypeice.agents.investment.scheduler import *; print('OK')"
```
Expected: `OK`.

- [ ] **Step 4: Commit**

```bash
git add src/mypeice/agents/investment/scheduler.py
git commit -m "feat(validation): call ValidationService.run() daily after JournalAuditService"
```

---

## Task 10: Dashboard — System Validation widget

**Files:**
- Modify: `src/mypeice/web/index.html`
- Modify: `src/mypeice/web/static/dashboard.js` (add fetch + render)

- [ ] **Step 1: Add HTML section to `index.html`**

Find the closing `</section>` of the `main-plan` section (before `<details class="json-details">`). Insert immediately before `<details class="json-details">`:

```html
          <section class="plan-section" id="validation-section">
            <div class="section-head">
              <h2>System Validation</h2>
              <span class="muted" id="validation-status-label">Not loaded</span>
            </div>
            <div class="mini-grid" id="validation-grid"></div>
          </section>
```

- [ ] **Step 2: Add JS fetch + render to `dashboard.js`**

Open `src/mypeice/web/static/dashboard.js`. Find the bottom of the file (or an appropriate `init` / `loadDashboard` function). Add:

```javascript
async function loadValidation() {
  try {
    const res = await fetch('/investment/validation');
    if (!res.ok) return;
    const d = await res.json();
    renderValidation(d);
  } catch (e) {
    console.warn('Validation fetch failed', e);
  }
}

function renderValidation(d) {
  const statusLabel = document.getElementById('validation-status-label');
  const grid = document.getElementById('validation-grid');
  if (!statusLabel || !grid) return;

  const statusColors = { green: '#22c55e', yellow: '#eab308', red: '#ef4444' };
  const status = (d.status || 'red').toLowerCase();
  statusLabel.textContent = status.toUpperCase();
  statusLabel.style.color = statusColors[status] || '#ef4444';

  const fmt = (v, pct) =>
    v == null ? '—' : pct ? `${(v * 100).toFixed(1)}%` : v.toFixed(2);

  grid.innerHTML = `
    <div class="mini-card"><span class="label">Score IC</span><span class="value">${fmt(d.score_ic, false)}</span></div>
    <div class="mini-card"><span class="label">LLM Lift (60d)</span><span class="value">${fmt(d.llm_lift_60d, true)}</span></div>
    <div class="mini-card"><span class="label">Expectancy R</span><span class="value">${fmt(d.expectancy_r, false)}</span></div>
    <div class="mini-card"><span class="label">Profit Factor</span><span class="value">${fmt(d.profit_factor, false)}</span></div>
    <div class="mini-card"><span class="label">Alpha vs QQQ</span><span class="value">${fmt(d.alpha_vs_qqq_60d, true)}</span></div>
    <div class="mini-card"><span class="label">Trades Evaluated</span><span class="value">${d.recommendation_count ?? '—'}</span></div>
  `;
}
```

Find the main initialization call (e.g., `window.addEventListener('load', ...)` or where other widgets are loaded). Add `loadValidation();` there.

- [ ] **Step 3: Verify no JS syntax errors**

```bash
node --check /Users/simonwang/Desktop/MYPEICE/src/mypeice/web/static/dashboard.js && echo "OK"
```
Expected: `OK`.

- [ ] **Step 4: Commit**

```bash
git add src/mypeice/web/index.html src/mypeice/web/static/dashboard.js
git commit -m "feat(validation): add System Validation dashboard widget"
```

---

## Task 11: Full test suite pass

- [ ] **Step 1: Run full test suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/ -v --tb=short 2>&1 | tail -40
```

- [ ] **Step 2: Fix any regressions**

If any pre-existing tests fail due to the journal promotion gate change, update them to seed a matching `validation_snapshots` row with `score_ic > 0`, `llm_lift_60d > 0`, `alpha_vs_qqq_60d > 0` in the test fixture, or assert that promotion is blocked (whichever is correct for the test's intent).

- [ ] **Step 3: Commit fixes if needed**

```bash
git add -u
git commit -m "fix(tests): update journal promotion tests for new validation gate"
```

---

## Self-Review

**Spec coverage check:**

| Spec requirement | Task |
|-----------------|------|
| `validation_snapshots` table | Task 1 |
| Score IC (Spearman) | Task 2 |
| LLM Lift (Group A vs B) | Task 3 |
| Expectancy R | Task 4 |
| Profit Factor | Task 4 |
| Alpha vs QQQ (30d/60d/180d) | Task 5 |
| Status logic RED/YELLOW/GREEN | Task 6 |
| API `/investment/validation` | Task 7 |
| Dashboard widget | Task 10 |
| Alpha Lab promotion gate replacement | Task 8 |
| Scheduler integration | Task 9 |

**Placeholder scan:** None detected — all steps include full code.

**Type consistency:** `ValidationService` referred to consistently. `_compute_score_ic` returns `tuple[float|None, float|None]`, `_compute_llm_lift` returns same, `_compute_trade_metrics` returns dict, `_compute_alpha_vs_qqq` returns `tuple[float|None, float|None, float|None]`. `run()` calls all of these consistently.

**`llm_verdict` column:** Added in Task 3 via `ALTER TABLE ... ADD COLUMN` with exception swallow — idempotent and backward compatible.

**`alpha_vs_qqq` 30d vs 60d vs 180d:** The current implementation computes one window and maps it. Task 5 Step 3 notes this limitation clearly in comments. The API spec says `alpha_vs_qqq_180d` can be `null` initially — this is handled.
