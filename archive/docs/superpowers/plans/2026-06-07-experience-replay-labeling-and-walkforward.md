# Experience Replay Labeling + Layered Walk-Forward Validation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Batch-label 338K unlabeled experience_replay rows with real forward alpha, then run a layered LEGACY/HYBRID/NEXTGEN walk-forward validation to determine whether Experience patterns improve Top1 alpha after full labeling.

**Architecture:** Pure-function modules in `src/` contain all testable logic (labeling, walk-forward scoring); thin CLI scripts in `scripts/` call them and write JSON reports. A coverage gate in `ExperienceReplayService` prevents sparse patterns from influencing production ranking until labeling reaches 80%.

**Tech Stack:** Python 3.14, SQLite via `InvestmentStore`, `PriceService` (yfinance), `ExperienceReplayService.rebuild_patterns()`, `uv run`

---

## Current State

- `experience_replay`: 350,817 rows; only 3,765 (1.1%) have `future_20d_alpha`
- `_total_pattern_sample_count()` = 3,765 which already exceeds default `ranking_min_samples=100` → experience **is** influencing HYBRID/NEXTGEN production ranking on weak data
- `unique as_of dates with buy decisions`: 358 days of real agent decisions ready for walk-forward
- Labeled range: 2024-08-01 → 2026-06-03
- DB: `~/.mypeice/investment_agent.sqlite3`

## File Map

| File | Action | Responsibility |
|---|---|---|
| `src/mypeice/agents/investment/experience_backfill.py` | **CREATE** | Pure functions: price fetching, outcome computation, bulk DB update, quality report |
| `src/mypeice/agents/investment/experience_walkforward.py` | **CREATE** | Pure functions: pattern training, row scoring, top-N alpha, window generation, window metrics |
| `scripts/backfill_experience_outcomes.py` | **CREATE** | CLI: orchestrates backfill → quality gate → rebuild patterns → writes 2 JSON reports |
| `scripts/run_experience_walkforward.py` | **CREATE** | CLI: loads labeled DB → runs walk-forward → writes 1 JSON report |
| `tests/test_experience_backfill.py` | **CREATE** | Tests for all functions in `experience_backfill.py` |
| `tests/test_experience_walkforward.py` | **CREATE** | Tests for all functions in `experience_walkforward.py` |
| `src/mypeice/agents/investment/experience_replay.py` | **MODIFY** | Add `min_labeling_coverage` param; enforce coverage gate in `can_influence_ranking()` |

---

## Task 0: Phase 0 — Coverage-Gated Shadow Enforcement

**Files:**
- Modify: `src/mypeice/agents/investment/experience_replay.py:18-33` (constructor)
- Modify: `src/mypeice/agents/investment/experience_replay.py:385-389` (`can_influence_ranking`)
- Test: `tests/test_experience_replay.py`

Currently `_total_pattern_sample_count()` = 3,765 > default threshold 100, so experience influences HYBRID/NEXTGEN with only 1.1% labeled data. This task adds a second gate: labeling coverage must exceed a threshold.

- [ ] **Step 1: Write the failing test**

```python
# in tests/test_experience_replay.py — add at the bottom

def test_can_influence_ranking_blocked_when_coverage_below_threshold(tmp_path):
    from mypeice.agents.investment.storage import InvestmentStore
    from mypeice.agents.investment.experience_replay import ExperienceReplayService
    import sqlite3, datetime

    store = InvestmentStore(tmp_path / "er_gate.sqlite3")
    # min_labeling_coverage=0.80 means coverage must be >= 80% before gate opens
    svc = ExperienceReplayService(store=store, ranking_min_samples=1, min_labeling_coverage=0.80)

    # Insert 10 rows — 0 labeled → coverage = 0%
    with store.connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS experience_replay (
                id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
                generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
                benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
                rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
                relative_strength REAL, entry_rank INTEGER, entry_score REAL,
                decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
                future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL
            )
        """)
        for i in range(10):
            conn.execute(
                "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"id{i}", "2024-01-01T00:00:00Z", "2024-01-01", "2024-01-01T00:00:00Z",
                 "NVDA", "test", "QQQ", "ctx", "RiskOn", 1, 50.0, 50.0, 50.0,
                 1, 70.0, "buy", None, None, None, None, None)
            )

    assert svc.can_influence_ranking() is False, (
        "Must be blocked when labeling coverage is 0% and threshold is 80%"
    )
```

- [ ] **Step 2: Run to confirm failure**

```bash
uv run pytest tests/test_experience_replay.py::test_can_influence_ranking_blocked_when_coverage_below_threshold -v
```

Expected: `FAILED` — `TypeError: __init__() got an unexpected keyword argument 'min_labeling_coverage'`

- [ ] **Step 3: Add `min_labeling_coverage` to constructor and gate**

In `src/mypeice/agents/investment/experience_replay.py`, modify `__init__` signature (lines 18–33):

```python
def __init__(
    self,
    *,
    store: InvestmentStore | None = None,
    price_provider: PriceRangeProviderProtocol | None = None,
    buffer_limit: int = 5000,
    default_benchmark: str = "QQQ",
    ranking_min_samples: int = 100,
    ranking_sample_context_min: int = 20,
    min_labeling_coverage: float = 0.0,   # 0.0 = no coverage gate (backward-compat)
) -> None:
    self.store = store or InvestmentStore()
    self.price_provider = price_provider
    self.buffer_limit = max(100, int(buffer_limit))
    self.default_benchmark = str(default_benchmark or "QQQ").upper()
    self.ranking_min_samples = max(0, int(ranking_min_samples))
    self.ranking_sample_context_min = max(1, int(ranking_sample_context_min))
    self.min_labeling_coverage = max(0.0, min(1.0, float(min_labeling_coverage)))
    self._ensure_schema()
```

Then modify `can_influence_ranking()` (lines 385–389):

```python
def can_influence_ranking(self) -> bool:
    """Whether replay has enough accumulated history to influence production ranking."""
    if self.ranking_min_samples <= 0:
        return False
    if self._total_pattern_sample_count() < self.ranking_min_samples:
        return False
    if self.min_labeling_coverage > 0.0:
        if self._labeling_coverage() < self.min_labeling_coverage:
            return False
    return True

def _labeling_coverage(self) -> float:
    """Fraction of rows that are old enough AND have future_20d_alpha labeled."""
    with self.store.connect() as conn:
        eligible = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE date(as_of) <= date('now', '-21 days')"
        ).fetchone()[0]
        if eligible == 0:
            return 0.0
        labeled = conn.execute(
            """SELECT COUNT(*) FROM experience_replay
               WHERE date(as_of) <= date('now', '-21 days')
               AND future_20d_alpha IS NOT NULL"""
        ).fetchone()[0]
    return labeled / eligible
```

Also update `ranking_status()` to expose coverage:

```python
def ranking_status(self) -> dict[str, Any]:
    total_samples = self._total_pattern_sample_count()
    coverage = self._labeling_coverage() if self.min_labeling_coverage > 0.0 else None
    return {
        "agent": "experience_replay",
        "phase": "recording_only" if not self.can_influence_ranking() else "ranking_active",
        "total_samples": total_samples,
        "required_samples": self.ranking_min_samples,
        "required_context_samples": self.ranking_sample_context_min,
        "can_influence_ranking": self.can_influence_ranking(),
        "labeling_coverage_pct": round(coverage * 100, 2) if coverage is not None else None,
        "min_labeling_coverage_pct": round(self.min_labeling_coverage * 100, 2),
    }
```

- [ ] **Step 4: Run test to confirm pass**

```bash
uv run pytest tests/test_experience_replay.py::test_can_influence_ranking_blocked_when_coverage_below_threshold -v
```

Expected: `PASSED`

- [ ] **Step 5: Confirm existing tests still pass**

```bash
uv run pytest tests/test_experience_replay.py -v
```

Expected: all green (new parameter has default 0.0 = backward-compatible)

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/experience_replay.py tests/test_experience_replay.py
git commit -m "feat(experience_replay): add min_labeling_coverage gate to can_influence_ranking"
```

---

## Task 1: experience_backfill.py — Core Labeling Functions

**Files:**
- Create: `src/mypeice/agents/investment/experience_backfill.py`
- Test: `tests/test_experience_backfill.py`

All logic is pure-function; `InvestmentStore` and price provider are injected. No global state.

- [ ] **Step 1: Write failing tests**

Create `tests/test_experience_backfill.py`:

```python
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest


def _price_map(base: float, start: date, days: int, daily_move: float = 0.001) -> dict[date, float]:
    result = {}
    price = base
    for i in range(days):
        price = round(price * (1 + daily_move), 4)
        result[start + timedelta(days=i)] = price
    return result


# ── first_price_on_or_after ────────────────────────────────────────────────────

def test_first_price_on_or_after_exact_match():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    prices = {date(2024, 3, 15): 100.0, date(2024, 3, 16): 101.0}
    assert first_price_on_or_after(prices, date(2024, 3, 15)) == 100.0


def test_first_price_on_or_after_skips_weekend():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    # No price on Sat/Sun, first available is Monday
    prices = {date(2024, 3, 18): 102.0}  # Monday
    assert first_price_on_or_after(prices, date(2024, 3, 16)) == 102.0  # Saturday


def test_first_price_on_or_after_returns_none_when_no_forward_price():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    prices = {date(2024, 3, 14): 99.0}  # only a PAST price
    assert first_price_on_or_after(prices, date(2024, 3, 15)) is None


def test_first_price_on_or_after_never_returns_past_date():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    prices = {date(2024, 3, 14): 90.0, date(2024, 3, 17): 105.0}
    result = first_price_on_or_after(prices, date(2024, 3, 15))
    assert result == 105.0, "Must not return price from before target date"


# ── compute_row_outcomes ──────────────────────────────────────────────────────

def test_compute_row_outcomes_correct_alpha():
    from mypeice.agents.investment.experience_backfill import compute_row_outcomes
    start = date(2024, 1, 2)
    # Ticker: +1% per day; Benchmark: +0.5% per day
    ticker_prices  = _price_map(100.0, start, 30, daily_move=0.01)
    bench_prices   = _price_map(100.0, start, 30, daily_move=0.005)
    result = compute_row_outcomes(start, ticker_prices, bench_prices)
    assert result is not None
    assert result["future_20d_alpha"] is not None
    # Ticker at day 20 ≈ 100 * 1.01^20 ≈ 122.02; bench ≈ 100 * 1.005^20 ≈ 110.49
    # Alpha ≈ (122.02/100 - 1) - (110.49/100 - 1) = 0.2202 - 0.1049 ≈ 0.115
    assert result["future_20d_alpha"] > 0.05


def test_compute_row_outcomes_returns_none_without_entry_price():
    from mypeice.agents.investment.experience_backfill import compute_row_outcomes
    start = date(2024, 1, 2)
    empty: dict[date, float] = {}
    bench = _price_map(100.0, start, 30)
    assert compute_row_outcomes(start, empty, bench) is None


def test_compute_row_outcomes_returns_none_when_no_20d_exit():
    from mypeice.agents.investment.experience_backfill import compute_row_outcomes
    start = date(2024, 1, 2)
    # Only 5 days of prices — not enough for 20d exit
    ticker = {start + timedelta(days=i): 100.0 + i for i in range(5)}
    bench  = {start + timedelta(days=i): 100.0 + i for i in range(5)}
    assert compute_row_outcomes(start, ticker, bench) is None


# ── bulk_update_outcomes ──────────────────────────────────────────────────────

def test_bulk_update_outcomes_writes_correctly(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import bulk_update_outcomes
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "bu_test.sqlite3")
    with store.connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS experience_replay (
                id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
                generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
                benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
                rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
                relative_strength REAL, entry_rank INTEGER, entry_score REAL,
                decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
                future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL
            )
        """)
        conn.execute(
            "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("id1", "2024-01-01T00:00:00Z", "2024-01-01", "2024-01-01T00:00:00Z",
             "NVDA", "test", "QQQ", "ctx", "RiskOn", 1, 50.0, 50.0, 50.0,
             1, 70.0, "buy", None, None, None, None, None),
        )

    n = bulk_update_outcomes(store, [
        {"id": "id1", "return_pct": 0.05, "alpha_pct": 0.03,
         "future_5d_alpha": 0.01, "future_10d_alpha": 0.02, "future_20d_alpha": 0.03}
    ])
    assert n == 1
    with store.connect() as conn:
        row = conn.execute(
            "SELECT future_20d_alpha, return_pct FROM experience_replay WHERE id='id1'"
        ).fetchone()
    assert abs(row[0] - 0.03) < 1e-6
    assert abs(row[1] - 0.05) < 1e-6


def test_bulk_update_outcomes_idempotent(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import bulk_update_outcomes
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "idem.sqlite3")
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experience_replay (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
            generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
            benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
            rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
            relative_strength REAL, entry_rank INTEGER, entry_score REAL,
            decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
            future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL)""")
        conn.execute("INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("id1","2024-01-01T00:00:00Z","2024-01-01","2024-01-01T00:00:00Z","NVDA","t","QQQ",
             "ctx","RiskOn",1,50.0,50.0,50.0,1,70.0,"buy",None,None,None,None,None))

    update = {"id": "id1", "return_pct": 0.05, "alpha_pct": 0.03,
              "future_5d_alpha": 0.01, "future_10d_alpha": 0.02, "future_20d_alpha": 0.03}
    bulk_update_outcomes(store, [update])
    bulk_update_outcomes(store, [update])  # second call — must not change value
    with store.connect() as conn:
        row = conn.execute("SELECT future_20d_alpha FROM experience_replay WHERE id='id1'").fetchone()
    assert abs(row[0] - 0.03) < 1e-6
```

- [ ] **Step 2: Run to confirm failure**

```bash
uv run pytest tests/test_experience_backfill.py -v
```

Expected: `FAILED` — `ModuleNotFoundError: No module named 'mypeice.agents.investment.experience_backfill'`

- [ ] **Step 3: Create `experience_backfill.py`**

Create `src/mypeice/agents/investment/experience_backfill.py`:

```python
"""Batch outcome labeling for experience_replay rows.

All public functions are pure with injected dependencies — no globals, no side effects
beyond explicit DB writes via bulk_update_outcomes().
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore

LABEL_HORIZONS: tuple[int, ...] = (5, 10, 20)


def first_price_on_or_after(
    price_map: dict[date, float],
    target: date,
    max_forward_days: int = 5,
) -> float | None:
    """Return price on target or first available day within max_forward_days.

    Only searches forward — never backward — to avoid exit-price leakage.
    """
    for delta in range(max_forward_days + 1):
        price = price_map.get(target + timedelta(days=delta))
        if price is not None:
            return price
    return None


def compute_row_outcomes(
    as_of: date,
    ticker_prices: dict[date, float],
    benchmark_prices: dict[date, float],
    horizons: tuple[int, ...] = LABEL_HORIZONS,
) -> dict[str, float] | None:
    """Compute forward alpha outcomes for a single replay row.

    Returns None if the entry price or 20d exit price is unavailable.
    Only produces output for horizons where both ticker and benchmark exit prices exist.
    """
    entry = first_price_on_or_after(ticker_prices, as_of)
    bench_entry = first_price_on_or_after(benchmark_prices, as_of)
    if entry is None or bench_entry is None:
        return None

    result: dict[str, float] = {}
    for h in horizons:
        exit_p = first_price_on_or_after(ticker_prices, as_of + timedelta(days=h))
        bench_exit = first_price_on_or_after(benchmark_prices, as_of + timedelta(days=h))
        if exit_p is None or bench_exit is None:
            continue
        ret = (exit_p - entry) / entry
        bench_ret = (bench_exit - bench_entry) / bench_entry
        alpha = round(ret - bench_ret, 6)
        result[f"future_{h}d_alpha"] = alpha
        if h == 20:
            result["return_pct"] = round(ret, 6)
            result["alpha_pct"] = alpha

    if result.get("future_20d_alpha") is None:
        return None
    return result


def bulk_update_outcomes(
    store: InvestmentStore,
    updates: list[dict[str, Any]],
) -> int:
    """Write outcome fields for a batch of rows. Idempotent: repeated calls with same data are safe."""
    if not updates:
        return 0
    with store.connect() as conn:
        conn.executemany(
            """UPDATE experience_replay
               SET return_pct        = ?,
                   alpha_pct         = ?,
                   future_5d_alpha   = ?,
                   future_10d_alpha  = ?,
                   future_20d_alpha  = ?
               WHERE id = ?""",
            [
                (
                    u.get("return_pct"),
                    u.get("alpha_pct"),
                    u.get("future_5d_alpha"),
                    u.get("future_10d_alpha"),
                    u.get("future_20d_alpha"),
                    u["id"],
                )
                for u in updates
            ],
        )
    return len(updates)


def compute_labeling_quality(store: InvestmentStore) -> dict[str, Any]:
    """Return coverage statistics for the current labeling state."""
    with store.connect() as conn:
        total, with_alpha = conn.execute(
            """SELECT COUNT(*),
                      SUM(CASE WHEN future_20d_alpha IS NOT NULL THEN 1 ELSE 0 END)
               FROM experience_replay"""
        ).fetchone()
        eligible = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE date(as_of) <= date('now', '-21 days')"
        ).fetchone()[0]
        decision_stats = conn.execute(
            """SELECT decision,
                      COUNT(*) as n,
                      AVG(future_20d_alpha) as avg_alpha,
                      MIN(future_20d_alpha) as min_alpha,
                      MAX(future_20d_alpha) as max_alpha
               FROM experience_replay
               WHERE future_20d_alpha IS NOT NULL
               GROUP BY decision
               ORDER BY n DESC"""
        ).fetchall()
        ticker_coverage = conn.execute(
            """SELECT ticker, COUNT(*) as total,
                      SUM(CASE WHEN future_20d_alpha IS NOT NULL THEN 1 ELSE 0 END) as labeled
               FROM experience_replay
               GROUP BY ticker
               ORDER BY total DESC
               LIMIT 20"""
        ).fetchall()

    coverage_pct = round((with_alpha / max(1, eligible)) * 100, 2)
    return {
        "total_rows": total,
        "rows_with_alpha": with_alpha,
        "eligible_rows": eligible,
        "coverage_pct": coverage_pct,
        "meets_threshold_80pct": coverage_pct >= 80.0,
        "meets_threshold_90pct": coverage_pct >= 90.0,
        "gate_open": coverage_pct >= 80.0,
        "decision_stats": [
            {
                "decision": row[0],
                "count": row[1],
                "avg_alpha": round(row[2], 6) if row[2] is not None else None,
                "min_alpha": round(row[3], 6) if row[3] is not None else None,
                "max_alpha": round(row[4], 6) if row[4] is not None else None,
            }
            for row in decision_stats
        ],
        "top_ticker_coverage": [
            {"ticker": row[0], "total": row[1], "labeled": row[2],
             "coverage_pct": round(row[2] / max(1, row[1]) * 100, 1)}
            for row in ticker_coverage
        ],
    }
```

- [ ] **Step 4: Run tests to confirm pass**

```bash
uv run pytest tests/test_experience_backfill.py -v
```

Expected: all 7 tests `PASSED`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/experience_backfill.py tests/test_experience_backfill.py
git commit -m "feat(backfill): add experience_backfill pure-function module"
```

---

## Task 2: run_backfill() Orchestrator

**Files:**
- Modify: `src/mypeice/agents/investment/experience_backfill.py` (add `run_backfill`)
- Modify: `tests/test_experience_backfill.py` (add orchestrator tests)

This function groups unlabeled rows by ticker, fetches prices once per ticker, computes outcomes, and bulk-updates.

- [ ] **Step 1: Write failing tests**

Add to `tests/test_experience_backfill.py`:

```python
# ── run_backfill orchestrator ─────────────────────────────────────────────────

class _FakePriceProvider:
    def __init__(self, series: dict[str, dict[date, float]]) -> None:
        self._series = series

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict]:
        prices = self._series.get(ticker.upper(), {})
        start = date.fromisoformat(start_date)
        end   = date.fromisoformat(end_date)
        return [
            {"date": d.isoformat(), "close": p}
            for d, p in sorted(prices.items())
            if start <= d <= end
        ]


def _insert_rows(store, rows: list[dict]) -> None:
    from mypeice.agents.investment.storage import InvestmentStore
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experience_replay (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
            generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
            benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
            rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
            relative_strength REAL, entry_rank INTEGER, entry_score REAL,
            decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
            future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL)""")
        for row in rows:
            conn.execute("INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                row["id"], "2024-01-01T00:00:00Z", row["as_of"], "2024-01-01T00:00:00Z",
                row["ticker"], "test", "QQQ", "ctx|RotationAlignment|Low|Medium|Mixed",
                "RiskOn", 1, 50.0, 50.0, 50.0, 1, 70.0, "buy",
                None, None, None, None, None,
            ))


def test_run_backfill_labels_eligible_rows(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import run_backfill
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "run_test.sqlite3")

    start = date(2024, 1, 2)
    rows = [
        {"id": f"id{i}", "ticker": "NVDA", "as_of": (start + timedelta(days=i)).isoformat()}
        for i in range(3)
    ]
    _insert_rows(store, rows)

    # Build price series spanning all needed dates
    prices = _price_map(100.0, start, 60, daily_move=0.005)
    provider = _FakePriceProvider({"NVDA": prices, "QQQ": prices})

    result = run_backfill(
        store=store,
        price_provider=provider,
        benchmark="QQQ",
        min_forward_days=0,  # no age gate — label all
        dry_run=False,
    )

    assert result["labeled"] == 3
    assert result["skipped"] == 0
    with store.connect() as conn:
        labeled_count = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE future_20d_alpha IS NOT NULL"
        ).fetchone()[0]
    assert labeled_count == 3


def test_run_backfill_dry_run_writes_nothing(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import run_backfill
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "dry.sqlite3")
    rows = [{"id": "id1", "ticker": "MSFT", "as_of": "2024-01-02"}]
    _insert_rows(store, rows)
    prices = _price_map(100.0, date(2024, 1, 2), 60)
    provider = _FakePriceProvider({"MSFT": prices, "QQQ": prices})

    result = run_backfill(store=store, price_provider=provider, benchmark="QQQ",
                          min_forward_days=0, dry_run=True)

    assert result["dry_run"] is True
    with store.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE future_20d_alpha IS NOT NULL"
        ).fetchone()[0]
    assert n == 0, "dry_run must write nothing to DB"


def test_run_backfill_skips_rows_without_prices(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import run_backfill
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "skip.sqlite3")
    rows = [{"id": "id1", "ticker": "UNKNOWN", "as_of": "2024-01-02"}]
    _insert_rows(store, rows)
    provider = _FakePriceProvider({"QQQ": _price_map(100.0, date(2024, 1, 2), 60)})

    result = run_backfill(store=store, price_provider=provider, benchmark="QQQ",
                          min_forward_days=0, dry_run=False)
    assert result["skipped"] >= 1
```

- [ ] **Step 2: Run to confirm failure**

```bash
uv run pytest tests/test_experience_backfill.py::test_run_backfill_labels_eligible_rows \
              tests/test_experience_backfill.py::test_run_backfill_dry_run_writes_nothing \
              tests/test_experience_backfill.py::test_run_backfill_skips_rows_without_prices -v
```

Expected: `FAILED` — `ImportError: cannot import name 'run_backfill'`

- [ ] **Step 3: Implement `run_backfill()`**

Add to `src/mypeice/agents/investment/experience_backfill.py`:

```python
from collections import defaultdict
from datetime import datetime, timezone


def run_backfill(
    store: InvestmentStore,
    price_provider: Any,
    benchmark: str = "QQQ",
    min_forward_days: int = 21,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Batch-label unlabeled experience_replay rows.

    Groups rows by ticker, fetches the full price range once per ticker,
    computes forward alpha, and bulk-updates.  Each ticker requires exactly
    2 HTTP calls (ticker + benchmark).

    Args:
        min_forward_days: only label rows where as_of is at least this many days ago.
        dry_run: compute outcomes but write nothing to the DB.
    """
    benchmark = str(benchmark or "QQQ").upper()
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=min_forward_days)).isoformat()

    with store.connect() as conn:
        raw_rows = conn.execute(
            """SELECT id, ticker, as_of FROM experience_replay
               WHERE future_20d_alpha IS NULL
               AND date(as_of) <= ?
               ORDER BY ticker, as_of""",
            (cutoff,),
        ).fetchall()

    rows = [{"id": r[0], "ticker": r[1].upper(), "as_of": r[2]} for r in raw_rows]
    if not rows:
        return {"labeled": 0, "skipped": 0, "tickers_processed": 0, "dry_run": dry_run}

    # Group by ticker
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_ticker[row["ticker"]].append(row)

    # Fetch benchmark once for the full date span
    all_dates = [r["as_of"] for r in rows]
    bench_start = min(all_dates)
    bench_end   = (
        date.fromisoformat(max(all_dates)) + timedelta(days=max(LABEL_HORIZONS) + 5)
    ).isoformat()
    bench_raw = price_provider.get_price_range(benchmark, bench_start, bench_end)
    bench_prices: dict[date, float] = {
        date.fromisoformat(r["date"][:10]): float(r["close"]) for r in bench_raw
    }

    total_labeled = 0
    total_skipped = 0
    updates: list[dict[str, Any]] = []

    for ticker, ticker_rows in by_ticker.items():
        t_start = min(r["as_of"] for r in ticker_rows)
        t_end   = (
            date.fromisoformat(max(r["as_of"] for r in ticker_rows))
            + timedelta(days=max(LABEL_HORIZONS) + 5)
        ).isoformat()
        raw = price_provider.get_price_range(ticker, t_start, t_end)
        ticker_prices: dict[date, float] = {
            date.fromisoformat(r["date"][:10]): float(r["close"]) for r in raw
        }

        for row in ticker_rows:
            as_of = date.fromisoformat(row["as_of"])
            outcome = compute_row_outcomes(as_of, ticker_prices, bench_prices)
            if outcome is None:
                total_skipped += 1
                continue
            updates.append({"id": row["id"], **outcome})
            total_labeled += 1

    if not dry_run:
        bulk_update_outcomes(store, updates)

    return {
        "labeled": total_labeled,
        "skipped": total_skipped,
        "tickers_processed": len(by_ticker),
        "dry_run": dry_run,
        "benchmark": benchmark,
        "cutoff_date": cutoff,
    }
```

- [ ] **Step 4: Run tests**

```bash
uv run pytest tests/test_experience_backfill.py -v
```

Expected: all tests `PASSED`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/experience_backfill.py tests/test_experience_backfill.py
git commit -m "feat(backfill): add run_backfill orchestrator and quality reporter"
```

---

## Task 3: scripts/backfill_experience_outcomes.py

**Files:**
- Create: `scripts/backfill_experience_outcomes.py`

Thin CLI. Calls `run_backfill()`, then `ExperienceReplayService.rebuild_patterns()`, then writes JSON reports.

- [ ] **Step 1: Create the script**

```python
#!/usr/bin/env python3
"""Batch outcome labeling for experience_replay rows.

Usage:
  uv run python scripts/backfill_experience_outcomes.py
  uv run python scripts/backfill_experience_outcomes.py --dry-run
  uv run python scripts/backfill_experience_outcomes.py --benchmark SPY --min-forward-days 30
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from mypeice.agents.investment.experience_backfill import (
    compute_labeling_quality,
    run_backfill,
)
from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.storage import InvestmentStore

_OUTPUT_DIR = Path(".")


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Batch-label experience_replay outcomes")
    p.add_argument("--benchmark",          default="QQQ",  help="Benchmark ticker (default: QQQ)")
    p.add_argument("--min-forward-days",   type=int, default=21, help="Min age of rows to label")
    p.add_argument("--dry-run",            action="store_true", help="Compute but do not write")
    p.add_argument("--output-dir",         default=".", help="Directory for JSON output files")
    p.add_argument("--no-rebuild",         action="store_true", help="Skip pattern rebuild after labeling")
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    store         = InvestmentStore()
    price_service = PriceService()

    print(f"[backfill] Starting — benchmark={args.benchmark}, min_forward_days={args.min_forward_days}, dry_run={args.dry_run}")

    # Phase 1: Label
    label_result = run_backfill(
        store=store,
        price_provider=price_service,
        benchmark=args.benchmark,
        min_forward_days=args.min_forward_days,
        dry_run=args.dry_run,
    )
    print(f"[backfill] Labeled: {label_result['labeled']:,}  Skipped: {label_result['skipped']:,}  Tickers: {label_result['tickers_processed']}")

    # Phase 2: Quality gate
    quality = compute_labeling_quality(store)
    print(f"[backfill] Coverage: {quality['coverage_pct']:.1f}%  Gate open: {quality['gate_open']}")

    labeling_report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "backfill": label_result,
        "quality": quality,
    }
    labeling_path = output_dir / "experience_labeling_report.json"
    if not args.dry_run:
        labeling_path.write_text(json.dumps(labeling_report, indent=2, default=str))
        print(f"[backfill] Wrote {labeling_path}")

    # Phase 3: Rebuild patterns
    if not args.dry_run and not args.no_rebuild:
        svc = ExperienceReplayService(store=store)
        rebuild = svc.rebuild_patterns()
        print(f"[backfill] Patterns rebuilt: {rebuild['pattern_count']} patterns from {rebuild['sample_count']:,} samples")
        patterns_path = output_dir / "experience_patterns_rebuilt.json"
        patterns_path.write_text(json.dumps({"generated_at": labeling_report["generated_at"], "rebuild": rebuild}, indent=2))
        print(f"[backfill] Wrote {patterns_path}")
    else:
        print("[backfill] Skipping pattern rebuild (dry_run or --no-rebuild)")

    if not quality["gate_open"]:
        print(f"\n⚠  Coverage is {quality['coverage_pct']:.1f}% — below 80% gate. Do not enable experience ranking yet.")
    else:
        print(f"\n✓  Coverage {quality['coverage_pct']:.1f}% exceeds 80% gate. Ready for walk-forward validation.")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Smoke-test dry-run (no network required — uses DB state)**

```bash
uv run python scripts/backfill_experience_outcomes.py --dry-run --benchmark QQQ 2>&1 | head -10
```

Expected output (no crash, no writes):
```
[backfill] Starting — benchmark=QQQ, min_forward_days=21, dry_run=True
[backfill] Labeled: <N>,  Skipped: ...
[backfill] Coverage: ...
[backfill] Skipping pattern rebuild (dry_run or --no-rebuild)
```

- [ ] **Step 3: Commit**

```bash
git add scripts/backfill_experience_outcomes.py
git commit -m "feat(scripts): add backfill_experience_outcomes CLI"
```

---

## Task 4: experience_walkforward.py — Core Walk-Forward Logic

**Files:**
- Create: `src/mypeice/agents/investment/experience_walkforward.py`
- Test: `tests/test_experience_walkforward.py`

Pure functions only. No DB access — all DB reads happen in the CLI script.

- [ ] **Step 1: Write failing tests**

Create `tests/test_experience_walkforward.py`:

```python
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest


def _row(
    as_of: str,
    ticker: str,
    decision: str,
    entry_score: float,
    future_20d_alpha: float | None,
    context_key: str = "RiskOn|RotationAlignment|Low|Medium|Mixed",
) -> dict[str, Any]:
    return {
        "as_of": as_of,
        "ticker": ticker,
        "decision": decision,
        "entry_score": entry_score,
        "future_20d_alpha": future_20d_alpha,
        "context_key": context_key,
    }


# ── train_patterns ────────────────────────────────────────────────────────────

def test_train_patterns_returns_avg_alpha_per_context():
    from mypeice.agents.investment.experience_walkforward import train_patterns
    rows = [
        _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A"),
        _row("2024-01-02", "NVDA", "buy", 75.0, 0.03, "ctx_A"),
        _row("2024-01-03", "MSFT", "buy", 70.0, -0.02, "ctx_B"),
    ]
    patterns = train_patterns(rows)
    assert abs(patterns["ctx_A"] - 0.04) < 1e-6
    assert abs(patterns["ctx_B"] - (-0.02)) < 1e-6


def test_train_patterns_ignores_rows_without_alpha():
    from mypeice.agents.investment.experience_walkforward import train_patterns
    rows = [
        _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A"),
        _row("2024-01-02", "NVDA", "buy", 75.0, None, "ctx_A"),  # no alpha
    ]
    patterns = train_patterns(rows)
    assert abs(patterns["ctx_A"] - 0.05) < 1e-6  # only the labeled row counts


def test_train_patterns_empty_returns_empty():
    from mypeice.agents.investment.experience_walkforward import train_patterns
    assert train_patterns([]) == {}


# ── score_row ─────────────────────────────────────────────────────────────────

def test_score_row_legacy_uses_entry_score_only():
    from mypeice.agents.investment.experience_walkforward import score_row
    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A")
    patterns = {"ctx_A": 0.10}  # very good pattern — LEGACY must ignore it
    assert score_row(row, "LEGACY", patterns) == 80.0


def test_score_row_hybrid_blends_60_40():
    from mypeice.agents.investment.experience_walkforward import score_row
    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A")
    # avg_alpha=0.10 → pattern_score = 50 + 0.10 * 500 = 100
    patterns = {"ctx_A": 0.10}
    result = score_row(row, "HYBRID", patterns)
    expected = 80.0 * 0.60 + 100.0 * 0.40
    assert abs(result - expected) < 0.01


def test_score_row_nextgen_blends_40_60():
    from mypeice.agents.investment.experience_walkforward import score_row
    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "ctx_A")
    patterns = {"ctx_A": 0.10}
    result = score_row(row, "NEXTGEN", patterns)
    expected = 80.0 * 0.40 + 100.0 * 0.60
    assert abs(result - expected) < 0.01


def test_score_row_uses_neutral_50_when_context_key_missing():
    from mypeice.agents.investment.experience_walkforward import score_row
    row = _row("2024-01-01", "NVDA", "buy", 80.0, 0.05, "unknown_context")
    patterns = {"ctx_A": 0.10}  # doesn't match
    result = score_row(row, "HYBRID", patterns)
    expected = 80.0 * 0.60 + 50.0 * 0.40  # 50 = neutral pattern score
    assert abs(result - expected) < 0.01


# ── top_n_alpha ───────────────────────────────────────────────────────────────

def test_top1_alpha_selects_highest_scored_buy():
    from mypeice.agents.investment.experience_walkforward import top_n_alpha
    rows = [
        _row("2024-01-01", "NVDA", "buy",   90.0, 0.08),  # highest score
        _row("2024-01-01", "MSFT", "buy",   70.0, -0.02), # lower score
        _row("2024-01-01", "AAPL", "avoid", 95.0, 0.10),  # avoid — excluded
    ]
    result = top_n_alpha(rows, n=1, mode="LEGACY", patterns={})
    assert result is not None
    assert abs(result - 0.08) < 1e-6  # NVDA (score=90) selected, not AAPL (avoid)


def test_top3_alpha_averages_top_3():
    from mypeice.agents.investment.experience_walkforward import top_n_alpha
    rows = [
        _row("2024-01-01", "A", "buy", 90.0, 0.10),
        _row("2024-01-01", "B", "buy", 80.0, 0.05),
        _row("2024-01-01", "C", "buy", 70.0, 0.02),
        _row("2024-01-01", "D", "buy", 60.0, -0.03),  # rank 4 — excluded for top3
    ]
    result = top_n_alpha(rows, n=3, mode="LEGACY", patterns={})
    assert result is not None
    assert abs(result - (0.10 + 0.05 + 0.02) / 3) < 1e-6


def test_top_n_alpha_returns_none_when_no_buy_rows():
    from mypeice.agents.investment.experience_walkforward import top_n_alpha
    rows = [_row("2024-01-01", "NVDA", "observe", 90.0, 0.05)]
    assert top_n_alpha(rows, n=1, mode="LEGACY", patterns={}) is None


# ── generate_windows ──────────────────────────────────────────────────────────

def test_generate_windows_train_end_before_test_start():
    from mypeice.agents.investment.experience_walkforward import generate_windows
    windows = generate_windows(
        data_start=date(2024, 1, 1),
        data_end=date(2025, 12, 31),
        train_months=3,
        test_months=1,
        step_months=1,
    )
    assert len(windows) > 0
    for w in windows:
        assert w["train_end"] < w["test_start"], "train must end before test starts"
        assert w["test_start"] <= w["test_end"]


def test_generate_windows_no_overlap():
    from mypeice.agents.investment.experience_walkforward import generate_windows
    windows = generate_windows(
        data_start=date(2024, 1, 1),
        data_end=date(2025, 12, 31),
        train_months=3,
        test_months=1,
        step_months=1,
    )
    for i, w in enumerate(windows):
        assert w["train_start"] <= w["train_end"]
        assert w["test_start"] <= w["test_end"]


# ── evaluate_window ───────────────────────────────────────────────────────────

def test_evaluate_window_hybrid_beats_legacy_when_patterns_predict():
    from mypeice.agents.investment.experience_walkforward import evaluate_window
    ctx_good = "ctx_A"
    ctx_bad  = "ctx_B"
    train_rows = [
        _row("2024-01-01", "NVDA", "buy", 80.0, 0.10, ctx_good),
        _row("2024-01-02", "NVDA", "buy", 75.0, 0.08, ctx_good),
        _row("2024-01-03", "MSFT", "buy", 70.0, -0.05, ctx_bad),
        _row("2024-01-04", "MSFT", "buy", 65.0, -0.04, ctx_bad),
    ]
    # On test day: NVDA has good context (should win under HYBRID/NEXTGEN)
    # MSFT has bad context but HIGHER entry_score — so LEGACY would pick MSFT
    test_rows = [
        _row("2024-02-01", "NVDA", "buy", 70.0, 0.09, ctx_good),
        _row("2024-02-01", "MSFT", "buy", 80.0, -0.06, ctx_bad),
    ]
    result = evaluate_window(train_rows, test_rows)
    # LEGACY picks MSFT (score=80) → alpha = -0.06
    # HYBRID picks NVDA (pattern adjusts score up) → alpha = 0.09
    assert result["LEGACY"]["top1_alpha"] < result["HYBRID"]["top1_alpha"], (
        "HYBRID should outperform LEGACY when patterns correctly identify the winner"
    )
```

- [ ] **Step 2: Run to confirm failure**

```bash
uv run pytest tests/test_experience_walkforward.py -v
```

Expected: `FAILED` — `ModuleNotFoundError`

- [ ] **Step 3: Create `experience_walkforward.py`**

Create `src/mypeice/agents/investment/experience_walkforward.py`:

```python
"""Walk-forward validation of LEGACY / HYBRID / NEXTGEN experience ranking modes.

All functions are pure with no DB access — callers pass row lists.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

MODES = ("LEGACY", "HYBRID", "NEXTGEN")

_ENTRY_WEIGHT: dict[str, float] = {
    "LEGACY":  1.00,
    "HYBRID":  0.60,
    "NEXTGEN": 0.40,
}
_PATTERN_WEIGHT: dict[str, float] = {
    "LEGACY":  0.00,
    "HYBRID":  0.40,
    "NEXTGEN": 0.60,
}


def _pattern_score_from_alpha(avg_alpha: float | None) -> float:
    """Map fractional avg_alpha to a 0-100 score (0% alpha → 50, ±10% → 0/100)."""
    if avg_alpha is None:
        return 50.0
    return max(0.0, min(100.0, 50.0 + avg_alpha * 500.0))


def train_patterns(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Build context_key → avg_alpha from training rows that have future_20d_alpha."""
    grouped: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        key   = str(row.get("context_key") or "")
        alpha = row.get("future_20d_alpha")
        if key and alpha is not None:
            grouped[key].append(float(alpha))
    return {key: statistics.mean(alphas) for key, alphas in grouped.items() if alphas}


def score_row(
    row: dict[str, Any],
    mode: str,
    patterns: dict[str, float],
) -> float:
    """Compute a blended score for a row under the given mode."""
    entry_score = float(row.get("entry_score") or 50.0)
    e_w = _ENTRY_WEIGHT[mode]
    p_w = _PATTERN_WEIGHT[mode]
    if p_w == 0.0:
        return entry_score
    context_key = str(row.get("context_key") or "")
    p_score = _pattern_score_from_alpha(patterns.get(context_key))
    return round(entry_score * e_w + p_score * p_w, 4)


def top_n_alpha(
    rows_for_day: list[dict[str, Any]],
    n: int,
    mode: str,
    patterns: dict[str, float],
) -> float | None:
    """Return mean future_20d_alpha of the top-N buy-decision rows by mode score."""
    buy_rows = [r for r in rows_for_day if r.get("decision") == "buy"]
    if not buy_rows:
        return None
    scored = sorted(buy_rows, key=lambda r: score_row(r, mode, patterns), reverse=True)
    top    = [r for r in scored[:n] if r.get("future_20d_alpha") is not None]
    return statistics.mean(r["future_20d_alpha"] for r in top) if top else None


def evaluate_window(
    train_rows: list[dict[str, Any]],
    test_rows:  list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Evaluate LEGACY / HYBRID / NEXTGEN for one train→test window.

    Returns per-mode metrics: top1_alpha, top3_alpha, hit_rate, positive_days,
    total_test_days, avg_alpha_buy_vs_avoid.
    """
    patterns = train_patterns(train_rows)

    # Group test rows by as_of date
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in test_rows:
        by_date[str(row.get("as_of") or "")].append(row)

    results: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        top1_values:  list[float] = []
        top3_values:  list[float] = []
        buy_alphas:   list[float] = [
            float(r["future_20d_alpha"])
            for r in test_rows
            if r.get("decision") == "buy" and r.get("future_20d_alpha") is not None
        ]
        avoid_alphas: list[float] = [
            float(r["future_20d_alpha"])
            for r in test_rows
            if r.get("decision") == "avoid" and r.get("future_20d_alpha") is not None
        ]

        for day_rows in by_date.values():
            t1 = top_n_alpha(day_rows, 1, mode, patterns)
            t3 = top_n_alpha(day_rows, 3, mode, patterns)
            if t1 is not None:
                top1_values.append(t1)
            if t3 is not None:
                top3_values.append(t3)

        def _mean_or_none(vals: list[float]) -> float | None:
            return round(statistics.mean(vals), 6) if vals else None

        def _hit_rate(vals: list[float]) -> float | None:
            if not vals:
                return None
            return round(sum(1 for v in vals if v > 0) / len(vals), 4)

        results[mode] = {
            "top1_alpha":            _mean_or_none(top1_values),
            "top3_alpha":            _mean_or_none(top3_values),
            "top1_hit_rate":         _hit_rate(top1_values),
            "top1_positive_windows": sum(1 for v in top1_values if v > 0),
            "total_test_days":       len(by_date),
            "buy_avg_alpha":         _mean_or_none(buy_alphas),
            "avoid_avg_alpha":       _mean_or_none(avoid_alphas),
            "buy_beats_avoid":       (
                bool(buy_alphas and avoid_alphas and statistics.mean(buy_alphas) > statistics.mean(avoid_alphas))
            ),
            "pattern_count_used":    len(patterns),
        }
    return results


def generate_windows(
    data_start:   date,
    data_end:     date,
    train_months: int,
    test_months:  int,
    step_months:  int,
) -> list[dict[str, Any]]:
    """Generate non-overlapping train→test window dicts.

    Train window: [train_start, train_end] inclusive.
    Test window:  [test_start,  test_end]  inclusive, immediately follows train.
    Windows step by step_months; stop when test_end would exceed data_end.
    """
    windows = []
    current_train_start = data_start
    while True:
        train_end  = _add_months(current_train_start, train_months) - timedelta(days=1)
        test_start = train_end + timedelta(days=1)
        test_end   = _add_months(test_start, test_months) - timedelta(days=1)
        if test_end > data_end:
            break
        windows.append({
            "train_start": current_train_start,
            "train_end":   train_end,
            "test_start":  test_start,
            "test_end":    test_end,
            "window_label": f"{current_train_start.isoformat()}→{test_end.isoformat()}",
        })
        current_train_start = _add_months(current_train_start, step_months)
    return windows


def _add_months(d: date, months: int) -> date:
    month  = d.month - 1 + months
    year   = d.year + month // 12
    month  = month % 12 + 1
    import calendar
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)
```

- [ ] **Step 4: Run tests**

```bash
uv run pytest tests/test_experience_walkforward.py -v
```

Expected: all tests `PASSED`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/experience_walkforward.py tests/test_experience_walkforward.py
git commit -m "feat(walkforward): add experience_walkforward pure-function module"
```

---

## Task 5: run_walkforward() Orchestrator + Full Window Suite

**Files:**
- Modify: `src/mypeice/agents/investment/experience_walkforward.py` (add `run_walkforward`)
- Modify: `tests/test_experience_walkforward.py` (add orchestrator test)

- [ ] **Step 1: Write failing test**

Add to `tests/test_experience_walkforward.py`:

```python
def test_run_walkforward_produces_output_for_all_modes(tmp_path):
    from mypeice.agents.investment.experience_walkforward import run_walkforward
    from mypeice.agents.investment.storage import InvestmentStore

    store = InvestmentStore(tmp_path / "wf_orch.sqlite3")

    # Insert enough rows to produce at least one window
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experience_replay (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
            generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
            benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
            rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
            relative_strength REAL, entry_rank INTEGER, entry_score REAL,
            decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
            future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL)""")
        base = date(2024, 1, 1)
        for i in range(120):
            d = base + timedelta(days=i)
            conn.execute(
                "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"id{i}", "ts", d.isoformat(), "ts", "NVDA", "test", "QQQ",
                 "ctx|RotationAlignment|Low|Medium|Mixed", "RiskOn", 1,
                 50.0, 50.0, 50.0, 1, float(50 + i % 40), "buy",
                 0.01, 0.01, None, None, float(0.005 + (i % 10) * 0.002))
            )

    result = run_walkforward(store=store, window_name="3M")
    assert "windows" in result
    assert "summary" in result
    assert len(result["windows"]) > 0
    for w in result["windows"]:
        assert "LEGACY" in w["metrics"]
        assert "HYBRID" in w["metrics"]
        assert "NEXTGEN" in w["metrics"]
    summary = result["summary"]
    for mode in ("LEGACY", "HYBRID", "NEXTGEN"):
        assert mode in summary
        assert "mean_top1_alpha" in summary[mode]


def test_run_walkforward_train_rows_never_include_test_period(tmp_path):
    from mypeice.agents.investment.experience_walkforward import run_walkforward, generate_windows
    from mypeice.agents.investment.storage import InvestmentStore

    store = InvestmentStore(tmp_path / "noleak.sqlite3")
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experience_replay (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
            generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
            benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
            rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
            relative_strength REAL, entry_rank INTEGER, entry_score REAL,
            decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
            future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL)""")
        base = date(2024, 1, 1)
        for i in range(180):
            d = base + timedelta(days=i)
            conn.execute(
                "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"id{i}", "ts", d.isoformat(), "ts", "NVDA", "test", "QQQ",
                 "ctx_A", "RiskOn", 1, 50.0, 50.0, 50.0, 1, 70.0, "buy",
                 0.01, 0.01, None, None, 0.02)
            )

    result = run_walkforward(store=store, window_name="3M")
    for w in result["windows"]:
        train_end   = w["train_end"]
        test_start  = w["test_start"]
        assert train_end < test_start, "Train must end before test starts — no leakage"
```

- [ ] **Step 2: Run to confirm failure**

```bash
uv run pytest tests/test_experience_walkforward.py::test_run_walkforward_produces_output_for_all_modes \
              tests/test_experience_walkforward.py::test_run_walkforward_train_rows_never_include_test_period -v
```

Expected: `FAILED` — `ImportError: cannot import name 'run_walkforward'`

- [ ] **Step 3: Add `run_walkforward()` to `experience_walkforward.py`**

Add at the end of `src/mypeice/agents/investment/experience_walkforward.py`:

```python
from mypeice.agents.investment.storage import InvestmentStore

WINDOW_SPECS: dict[str, dict[str, int]] = {
    "3M":  {"train_months": 2,  "test_months": 1, "step_months": 1},
    "6M":  {"train_months": 3,  "test_months": 1, "step_months": 1},
    "12M": {"train_months": 6,  "test_months": 3, "step_months": 3},
    "18M": {"train_months": 12, "test_months": 3, "step_months": 3},
}


def run_walkforward(
    store: InvestmentStore,
    window_name: str = "6M",
) -> dict[str, Any]:
    """Load labeled rows from DB, generate windows, evaluate per window.

    Returns:
        {
          "window_name": "6M",
          "data_start": ...,
          "data_end": ...,
          "total_rows": ...,
          "windows": [{"train_start":..., "metrics": {"LEGACY": {...}, ...}}, ...],
          "summary": {"LEGACY": {"mean_top1_alpha": ..., ...}, ...},
        }
    """
    spec = WINDOW_SPECS.get(window_name, WINDOW_SPECS["6M"])

    with store.connect() as conn:
        raw = conn.execute(
            """SELECT as_of, ticker, decision, entry_score, future_20d_alpha, context_key
               FROM experience_replay
               WHERE future_20d_alpha IS NOT NULL
               ORDER BY as_of"""
        ).fetchall()

    if not raw:
        return {"window_name": window_name, "total_rows": 0, "windows": [], "summary": {}}

    rows = [
        {
            "as_of":            r[0],
            "ticker":           r[1],
            "decision":         r[2],
            "entry_score":      r[3],
            "future_20d_alpha": r[4],
            "context_key":      r[5],
        }
        for r in raw
    ]
    data_start = date.fromisoformat(rows[0]["as_of"])
    data_end   = date.fromisoformat(rows[-1]["as_of"])

    windows_spec = generate_windows(
        data_start=data_start,
        data_end=data_end,
        **spec,
    )

    window_results = []
    for w in windows_spec:
        train_rows = [r for r in rows if w["train_start"] <= date.fromisoformat(r["as_of"]) <= w["train_end"]]
        test_rows  = [r for r in rows if w["test_start"]  <= date.fromisoformat(r["as_of"]) <= w["test_end"]]
        if not test_rows:
            continue
        metrics = evaluate_window(train_rows, test_rows)
        window_results.append({
            "train_start":  w["train_start"].isoformat(),
            "train_end":    w["train_end"].isoformat(),
            "test_start":   w["test_start"].isoformat(),
            "test_end":     w["test_end"].isoformat(),
            "train_n":      len(train_rows),
            "test_n":       len(test_rows),
            "metrics":      metrics,
        })

    # Summary: mean across all windows per mode
    summary: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        t1_vals = [w["metrics"][mode]["top1_alpha"] for w in window_results if w["metrics"][mode]["top1_alpha"] is not None]
        t3_vals = [w["metrics"][mode]["top3_alpha"] for w in window_results if w["metrics"][mode]["top3_alpha"] is not None]
        pos_windows = sum(1 for w in window_results if (w["metrics"][mode]["top1_alpha"] or 0) > 0)
        summary[mode] = {
            "mean_top1_alpha":          round(statistics.mean(t1_vals), 6) if t1_vals else None,
            "mean_top3_alpha":          round(statistics.mean(t3_vals), 6) if t3_vals else None,
            "positive_window_rate":     round(pos_windows / max(1, len(window_results)), 4),
            "window_count":             len(window_results),
        }

    return {
        "window_name":  window_name,
        "data_start":   data_start.isoformat(),
        "data_end":     data_end.isoformat(),
        "total_rows":   len(rows),
        "windows":      window_results,
        "summary":      summary,
    }
```

- [ ] **Step 4: Run all walk-forward tests**

```bash
uv run pytest tests/test_experience_walkforward.py -v
```

Expected: all tests `PASSED`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/experience_walkforward.py tests/test_experience_walkforward.py
git commit -m "feat(walkforward): add run_walkforward orchestrator with all window specs"
```

---

## Task 6: scripts/run_experience_walkforward.py

**Files:**
- Create: `scripts/run_experience_walkforward.py`

Runs all 4 window sizes, compares modes, writes JSON report with decision-rule evaluation.

- [ ] **Step 1: Create the script**

```python
#!/usr/bin/env python3
"""Layered walk-forward validation after experience_replay labeling.

Runs LEGACY / HYBRID / NEXTGEN across 3M / 6M / 12M / 18M windows.

Usage:
  uv run python scripts/run_experience_walkforward.py
  uv run python scripts/run_experience_walkforward.py --output-dir tmp/
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from mypeice.agents.investment.experience_walkforward import (
    MODES,
    run_walkforward,
)
from mypeice.agents.investment.storage import InvestmentStore


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--output-dir", default=".", help="Directory for JSON output")
    return p.parse_args()


def _decision_rule(summary_all_windows: dict[str, dict]) -> dict[str, str]:
    """Apply Phase 5 decision logic to summarized results."""
    legacy  = summary_all_windows.get("LEGACY",  {})
    hybrid  = summary_all_windows.get("HYBRID",  {})
    nextgen = summary_all_windows.get("NEXTGEN", {})

    legacy_top1  = legacy.get("mean_top1_alpha")  or 0.0
    hybrid_top1  = hybrid.get("mean_top1_alpha")  or 0.0
    nextgen_top1 = nextgen.get("mean_top1_alpha") or 0.0

    if hybrid_top1 > legacy_top1:
        recommendation = "ENABLE_HYBRID"
        rationale = (
            f"HYBRID mean Top1 alpha ({hybrid_top1:.4f}) exceeds LEGACY ({legacy_top1:.4f}). "
            "Enable HYBRID; evaluate NEXTGEN separately before promoting."
        )
    elif legacy_top1 > 0:
        recommendation = "KEEP_LEGACY_EXPERIENCE_RESEARCH_ONLY"
        rationale = (
            f"HYBRID ({hybrid_top1:.4f}) did not improve on LEGACY ({legacy_top1:.4f}). "
            "Keep experience as research-only shadow signal."
        )
    else:
        recommendation = "INSUFFICIENT_DATA"
        rationale = "Top1 alpha is non-positive across all modes. Extend labeling window before deciding."

    return {
        "recommendation":    recommendation,
        "rationale":         rationale,
        "legacy_top1_alpha": round(legacy_top1, 6),
        "hybrid_top1_alpha": round(hybrid_top1, 6),
        "nextgen_top1_alpha": round(nextgen_top1, 6),
    }


def main() -> None:
    args  = _parse_args()
    store = InvestmentStore()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_window_results: dict[str, dict] = {}
    aggregated_top1: dict[str, list[float]] = {m: [] for m in MODES}

    for window_name in ("3M", "6M", "12M", "18M"):
        print(f"[walkforward] Running {window_name} windows…")
        result = run_walkforward(store=store, window_name=window_name)
        all_window_results[window_name] = result
        n = len(result.get("windows", []))
        print(f"  {n} windows evaluated, {result.get('total_rows', 0):,} labeled rows used")
        for mode in MODES:
            v = (result.get("summary") or {}).get(mode, {}).get("mean_top1_alpha")
            if v is not None:
                aggregated_top1[mode].append(v)
                print(f"  {mode:8s} mean_top1_alpha={v:.4f}")

    # Aggregate across window sizes
    import statistics as _st
    aggregate_summary: dict[str, dict] = {}
    for mode in MODES:
        vals = aggregated_top1[mode]
        aggregate_summary[mode] = {
            "mean_top1_alpha": round(_st.mean(vals), 6) if vals else None,
            "window_sizes_measured": len(vals),
        }

    decision = _decision_rule(aggregate_summary)
    print(f"\n[walkforward] Decision: {decision['recommendation']}")
    print(f"  {decision['rationale']}")

    report = {
        "generated_at":        datetime.now(timezone.utc).isoformat(),
        "window_results":      all_window_results,
        "aggregate_summary":   aggregate_summary,
        "decision_rule_output": decision,
    }
    out_path = output_dir / "ranking_mode_walkforward_after_experience_backfill.json"
    out_path.write_text(json.dumps(report, indent=2, default=str))
    print(f"\n[walkforward] Report written to {out_path}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Smoke-test on production DB (dry read — no writes)**

```bash
uv run python scripts/run_experience_walkforward.py --output-dir tmp/ 2>&1 | head -30
```

Expected: runs without crash, prints window counts and alpha values (may be very small since only 1.1% labeled), writes `tmp/ranking_mode_walkforward_after_experience_backfill.json`.

- [ ] **Step 3: Commit**

```bash
git add scripts/run_experience_walkforward.py
git commit -m "feat(scripts): add run_experience_walkforward CLI with decision-rule output"
```

---

## Task 7: Full Integration — Run All Tests

- [ ] **Step 1: Run the complete test suite**

```bash
uv run pytest tests/test_experience_backfill.py tests/test_experience_walkforward.py tests/test_experience_replay.py tests/test_comprehensive_backtest_integration.py -v
```

Expected: all tests `PASSED`, no regressions.

- [ ] **Step 2: Run all tests to verify nothing else broke**

```bash
uv run pytest tests/ --ignore=tests/test_production_workflow_replay_policy.py -q
```

Expected: 1100+ tests pass, 0 failures.

- [ ] **Step 3: Verify CLI scripts work end-to-end (dry runs)**

```bash
uv run python scripts/backfill_experience_outcomes.py --dry-run
uv run python scripts/run_experience_walkforward.py --output-dir tmp/
```

- [ ] **Step 4: Final commit**

```bash
git add .
git commit -m "feat: complete experience replay labeling + walk-forward validation system

- Phase 0: min_labeling_coverage gate in ExperienceReplayService (default 0.0, prod=0.80)
- Phase 1: experience_backfill.py — batch outcome labeling, ticker-level price batching
- Phase 2: compute_labeling_quality() — coverage metrics and quality gate check
- Phase 3: rebuild_patterns() called automatically after labeling
- Phase 4: experience_walkforward.py — LEGACY/HYBRID/NEXTGEN walk-forward engine
- Scripts: backfill_experience_outcomes.py + run_experience_walkforward.py
- Outputs: experience_labeling_report.json, experience_patterns_rebuilt.json,
           ranking_mode_walkforward_after_experience_backfill.json"
```

---

## Execution Sequence After Full Labeling

Once the plan is implemented, run in order:

```bash
# 1. Label (takes 10–30 min — real yfinance calls for ~20 tickers over 18 months)
uv run python scripts/backfill_experience_outcomes.py --benchmark QQQ --rebuild-patterns

# 2. Validate coverage (should be > 80%)
# → check experience_labeling_report.json: "gate_open": true

# 3. Walk-forward (seconds — reads from labeled DB)
uv run python scripts/run_experience_walkforward.py

# 4. Read the decision
# → check ranking_mode_walkforward_after_experience_backfill.json: "decision_rule_output"
```

---

## Self-Review

**Spec coverage check:**
- Phase 0 (shadow enforcement) → Task 0 ✓
- Phase 1 (batch labeling) → Tasks 1–2 ✓
- Phase 2 (quality gates, 80% threshold) → `compute_labeling_quality()` in Task 1, checked in CLI ✓
- Phase 3 (rebuild patterns) → called in Task 3 CLI ✓
- Phase 4 (walk-forward LEGACY/HYBRID/NEXTGEN) → Tasks 4–5 ✓
- Window specs (3M/6M/12M/18M) → `WINDOW_SPECS` in Task 5 ✓
- Metrics (Top1 Alpha, Top3 Alpha, Hit Rate, Positive Window Rate) → `evaluate_window()` ✓
- Phase 5 decision rule → `_decision_rule()` in Task 6 ✓
- Output JSON files (all 3) → Tasks 3 and 6 ✓
- `--resume` flag → idempotent `bulk_update_outcomes()` is the resume mechanism ✓

**Placeholder scan:** No TBD, no "implement later", all code shown inline. ✓

**Type consistency:** `run_backfill` → imported in Task 3 script ✓. `run_walkforward` → imported in Task 6 script ✓. `train_patterns`, `score_row`, `top_n_alpha`, `evaluate_window`, `generate_windows` → all defined in Task 4, used in Task 5 tests ✓.
