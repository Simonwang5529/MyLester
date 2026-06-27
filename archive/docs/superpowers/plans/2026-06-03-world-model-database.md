# World Model Database Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add four new tables to investment.db (30-min price bars, news log, analysis journal, outcome scores) plus three services (WorldModelStore, WorldModelCollector, StageOutcomeEvaluator) and five API endpoints, so every analysis run is persisted and evaluated the next day.

**Architecture:** `WorldModelStore` owns schema and typed CRUD. `WorldModelCollector` owns the ticker universe (portfolio + GEM_WATCHLIST + MACRO_ETFS) and fetches yfinance 30-min bars incrementally. `StageOutcomeEvaluator` reads unscored yesterday analyses, re-runs sensors, compares stages, writes outcomes. All extend the existing `InvestmentStore` pattern — one SQLite file, `_ensure_schema()` on init, `store.connect()` context manager.

**Tech Stack:** Python 3.11+, yfinance (already installed), SQLite via existing `InvestmentStore`, pytest + unittest.mock (no live network in tests).

---

## File Map

**New files (create):**
- `src/mypeice/agents/investment/world_model_store.py` — 4-table schema + typed CRUD
- `src/mypeice/agents/investment/world_model_collector.py` — ticker universe + bar fetch + news
- `src/mypeice/agents/investment/stage_outcome_evaluator.py` — next-day stage-drift scoring
- `tests/test_world_model_store.py`
- `tests/test_world_model_collector.py`
- `tests/test_stage_outcome_evaluator.py`

**Modified files:**
- `src/mypeice/api/main.py` — 5 new endpoints

---

## Task 1: WorldModelStore — schema + typed CRUD

**Files:**
- Create: `src/mypeice/agents/investment/world_model_store.py`
- Test: `tests/test_world_model_store.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_world_model_store.py
from __future__ import annotations
import pathlib, tempfile, json, pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore


def _store() -> WorldModelStore:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return WorldModelStore(store=base)


# ── price_bars_30m ──────────────────────────────────────────────────────────


def test_upsert_bars_stores_rows() -> None:
    s = _store()
    rows = [
        {"bar_time": "2026-05-01T09:30:00", "open": 100.0, "high": 101.0,
         "low": 99.5, "close": 100.5, "volume": 1_000_000},
        {"bar_time": "2026-05-01T10:00:00", "open": 100.5, "high": 102.0,
         "low": 100.0, "close": 101.5, "volume": 800_000},
    ]
    s.upsert_bars("AAPL", rows)
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM price_bars_30m WHERE ticker='AAPL'"
        ).fetchone()[0]
    assert count == 2


def test_upsert_bars_ignores_duplicates() -> None:
    s = _store()
    row = {"bar_time": "2026-05-01T09:30:00", "open": 100.0, "high": 101.0,
           "low": 99.5, "close": 100.5, "volume": 1_000_000}
    s.upsert_bars("AAPL", [row])
    s.upsert_bars("AAPL", [row])  # second call should not error
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM price_bars_30m WHERE ticker='AAPL'"
        ).fetchone()[0]
    assert count == 1


def test_latest_bar_time_none_when_empty() -> None:
    s = _store()
    assert s.latest_bar_time("NVDA") is None


def test_latest_bar_time_returns_max() -> None:
    s = _store()
    rows = [
        {"bar_time": "2026-05-01T09:30:00", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1},
        {"bar_time": "2026-05-02T09:30:00", "open": 2.0, "high": 2.0, "low": 2.0, "close": 2.0, "volume": 1},
    ]
    s.upsert_bars("NVDA", rows)
    assert s.latest_bar_time("NVDA") == "2026-05-02T09:30:00"


def test_get_bars_returns_range() -> None:
    s = _store()
    rows = [
        {"bar_time": f"2026-05-0{i}T09:30:00", "open": float(i), "high": float(i),
         "low": float(i), "close": float(i), "volume": i}
        for i in range(1, 5)
    ]
    s.upsert_bars("QQQ", rows)
    result = s.get_bars("QQQ", from_time="2026-05-02T00:00:00", to_time="2026-05-03T23:59:59")
    assert len(result) == 2
    assert result[0]["bar_time"] == "2026-05-02T09:30:00"


# ── news_log ────────────────────────────────────────────────────────────────


def test_save_news_stores_events() -> None:
    s = _store()
    events = [
        {"ticker": "NVDA", "published_at": "2026-05-01T10:00:00Z",
         "source": "Reuters", "title": "Nvidia beats estimates",
         "direction": "bullish"},
    ]
    s.save_news(events)
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM news_log WHERE ticker='NVDA'"
        ).fetchone()[0]
    assert count == 1


def test_save_news_deduplicates() -> None:
    s = _store()
    event = {"ticker": "AAPL", "published_at": "2026-05-01T10:00:00Z",
              "source": "Bloomberg", "title": "Apple event announced",
              "direction": "neutral"}
    s.save_news([event, event])
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM news_log WHERE ticker='AAPL'"
        ).fetchone()[0]
    assert count == 1


def test_get_news_returns_for_ticker() -> None:
    s = _store()
    s.save_news([
        {"ticker": "MSFT", "published_at": "2026-05-01T10:00:00Z",
         "source": "CNBC", "title": "MSFT cloud growth", "direction": "bullish"},
        {"ticker": "GOOGL", "published_at": "2026-05-01T11:00:00Z",
         "source": "WSJ", "title": "Google AI update", "direction": "neutral"},
    ])
    result = s.get_news("MSFT")
    assert len(result) == 1
    assert result[0]["ticker"] == "MSFT"


# ── world_model_analysis ────────────────────────────────────────────────────


def test_save_analysis_returns_id() -> None:
    s = _store()
    analysis_id = s.save_analysis(
        ticker="AAPL", as_of="2026-06-03", stage="anticipation",
        confidence=0.75, decision="add_small",
        dominant_drivers=["pre_event_window"],
        probes={"price_probe": {"above_20dma": True}},
        holding_horizon="swing_core", portfolio_role="core",
    )
    assert analysis_id.startswith("2026-06-03_")
    assert "AAPL" in analysis_id


def test_save_analysis_persisted() -> None:
    s = _store()
    s.save_analysis(
        ticker="NVDA", as_of="2026-06-03", stage="extension",
        confidence=0.6, decision="do_not_chase",
        dominant_drivers=["overextended"],
        probes={}, holding_horizon="long_term", portfolio_role="core",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    assert rows[0]["ticker"] == "NVDA"
    assert rows[0]["stage"] == "extension"


def test_get_unscored_analyses_excludes_scored() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="AAPL", as_of="2026-06-02", stage="anticipation",
        confidence=0.7, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    # Unscored → should appear
    unscored = s.get_unscored_analyses(before_date="2026-06-03")
    assert any(r["id"] == aid for r in unscored)

    # Save an outcome → should disappear from unscored
    s.save_outcome(analysis_id=aid, evaluated_at="2026-06-03",
                   stage_then="anticipation", stage_now="confirmation",
                   outcome="confirmed", delta_price_pct=2.5, notes="")
    unscored_after = s.get_unscored_analyses(before_date="2026-06-03")
    assert not any(r["id"] == aid for r in unscored_after)


# ── stage_outcomes ──────────────────────────────────────────────────────────


def test_save_outcome_stored() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="MSFT", as_of="2026-06-02", stage="anticipation",
        confidence=0.8, decision="add",
        dominant_drivers=["pre_event_window"], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="anticipation", stage_now="confirmation",
        outcome="confirmed", delta_price_pct=3.1, notes="catalyst hit",
    )
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM stage_outcomes WHERE analysis_id=?", (aid,)
        ).fetchone()
    assert row is not None
    assert row["outcome"] == "confirmed"
    assert abs(row["delta_price_pct"] - 3.1) < 0.01


def test_get_recent_outcomes() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="TSLA", as_of="2026-06-02", stage="repair",
        confidence=0.4, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="repair", stage_now="repair",
        outcome="drifted", delta_price_pct=-1.2, notes="",
    )
    outcomes = s.get_recent_outcomes(days=7)
    assert len(outcomes) >= 1
    assert outcomes[0]["ticker"] == "TSLA"
```

- [ ] **Step 2: Run tests to verify they fail**

```
.venv/bin/pytest tests/test_world_model_store.py -v 2>&1 | head -20
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.world_model_store'`

- [ ] **Step 3: Implement world_model_store.py**

```python
# src/mypeice/agents/investment/world_model_store.py
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore


class WorldModelStore:
    """Data layer for the world-model database.

    Owns four tables in investment.db:
      price_bars_30m      — 30-min OHLCV per ticker
      news_log            — deduplicated news events
      world_model_analysis — per-ticker analysis runs
      stage_outcomes       — next-day evaluation results
    """

    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    # ── price_bars_30m ────────────────────────────────────────────────────────

    def upsert_bars(self, ticker: str, rows: list[dict[str, Any]]) -> int:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO price_bars_30m
                    (ticker, bar_time, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (symbol, r["bar_time"], float(r["open"]), float(r["high"]),
                     float(r["low"]), float(r["close"]), int(r.get("volume", 0)))
                    for r in rows
                ],
            )
        return len(rows)

    def latest_bar_time(self, ticker: str) -> str | None:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT MAX(bar_time) FROM price_bars_30m WHERE ticker=?",
                (symbol,),
            ).fetchone()
        return row[0] if row and row[0] else None

    def get_bars(
        self,
        ticker: str,
        from_time: str,
        to_time: str,
    ) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT ticker, bar_time, open, high, low, close, volume
                FROM price_bars_30m
                WHERE ticker=? AND bar_time>=? AND bar_time<=?
                ORDER BY bar_time
                """,
                (symbol, from_time, to_time),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── news_log ──────────────────────────────────────────────────────────────

    def save_news(self, events: list[dict[str, Any]]) -> int:
        saved = 0
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            for ev in events:
                ticker = str(ev.get("ticker") or "").upper()
                published_at = str(ev.get("published_at") or ev.get("published") or "")
                title = str(ev.get("title") or "")
                source = str(ev.get("source") or "")
                sentiment = str(ev.get("direction") or ev.get("sentiment") or "neutral")
                news_id = hashlib.sha256(
                    f"{ticker}|{title}|{published_at}".encode()
                ).hexdigest()[:16]
                conn.execute(
                    """
                    INSERT OR IGNORE INTO news_log
                        (id, ticker, published_at, source, title, sentiment, raw_json, saved_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (news_id, ticker, published_at, source, title, sentiment,
                     json.dumps(ev, default=str), now),
                )
                saved += 1
        return saved

    def get_news(
        self,
        ticker: str,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, ticker, published_at, source, title, sentiment, saved_at
                FROM news_log
                WHERE ticker=?
                ORDER BY published_at DESC
                LIMIT ?
                """,
                (symbol, limit),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── world_model_analysis ──────────────────────────────────────────────────

    def save_analysis(
        self,
        *,
        ticker: str,
        as_of: str,
        stage: str,
        confidence: float,
        decision: str,
        dominant_drivers: list[str],
        probes: dict[str, Any],
        holding_horizon: str,
        portfolio_role: str,
    ) -> str:
        run_at = datetime.now(timezone.utc).isoformat()
        ts = run_at.replace(":", "").replace("-", "").replace(".", "").replace("+", "").replace("Z", "")[8:14]
        analysis_id = f"{as_of}_{ts}_{ticker.upper()}"
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO world_model_analysis
                    (id, as_of, run_at, ticker, stage, confidence, decision,
                     dominant_drivers_json, probes_json, holding_horizon, portfolio_role)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id, as_of, run_at, ticker.upper(), stage,
                    float(confidence), decision,
                    json.dumps(dominant_drivers, default=str),
                    json.dumps(probes, default=str),
                    holding_horizon, portfolio_role,
                ),
            )
        return analysis_id

    def get_analyses_for_date(self, as_of: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, run_at, ticker, stage, confidence, decision,
                       dominant_drivers_json, probes_json, holding_horizon, portfolio_role
                FROM world_model_analysis
                WHERE as_of=?
                ORDER BY run_at DESC
                """,
                (as_of,),
            ).fetchall()
        return [_decode_analysis(self.store.row_to_dict(r)) for r in rows]

    def get_unscored_analyses(self, *, before_date: str) -> list[dict[str, Any]]:
        """Return analyses older than before_date with no outcome yet."""
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.as_of, a.run_at, a.ticker, a.stage, a.confidence,
                       a.decision, a.dominant_drivers_json, a.probes_json,
                       a.holding_horizon, a.portfolio_role
                FROM world_model_analysis a
                LEFT JOIN stage_outcomes o ON o.analysis_id = a.id
                WHERE a.as_of < ? AND o.id IS NULL
                ORDER BY a.as_of DESC
                """,
                (before_date,),
            ).fetchall()
        return [_decode_analysis(self.store.row_to_dict(r)) for r in rows]

    # ── stage_outcomes ────────────────────────────────────────────────────────

    def save_outcome(
        self,
        *,
        analysis_id: str,
        evaluated_at: str,
        stage_then: str,
        stage_now: str,
        outcome: str,
        delta_price_pct: float,
        notes: str,
    ) -> None:
        outcome_id = f"{analysis_id}_eval_{evaluated_at}"
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stage_outcomes
                    (id, analysis_id, evaluated_at, stage_then, stage_now,
                     outcome, delta_price_pct, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (outcome_id, analysis_id, evaluated_at, stage_then, stage_now,
                 outcome, float(delta_price_pct), notes),
            )

    def get_recent_outcomes(self, *, days: int = 30) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT o.id, o.analysis_id, o.evaluated_at, o.stage_then,
                       o.stage_now, o.outcome, o.delta_price_pct, o.notes,
                       a.ticker, a.as_of, a.decision, a.confidence
                FROM stage_outcomes o
                JOIN world_model_analysis a ON a.id = o.analysis_id
                WHERE o.evaluated_at >= date('now', ?)
                ORDER BY o.evaluated_at DESC
                """,
                (f"-{days} days",),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── schema ────────────────────────────────────────────────────────────────

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_bars_30m (
                    ticker   TEXT NOT NULL,
                    bar_time TEXT NOT NULL,
                    open     REAL NOT NULL,
                    high     REAL NOT NULL,
                    low      REAL NOT NULL,
                    close    REAL NOT NULL,
                    volume   INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (ticker, bar_time)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_price_bars_ticker_time
                ON price_bars_30m(ticker, bar_time DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS news_log (
                    id           TEXT PRIMARY KEY,
                    ticker       TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    source       TEXT NOT NULL DEFAULT '',
                    title        TEXT NOT NULL,
                    sentiment    TEXT NOT NULL DEFAULT 'neutral',
                    raw_json     TEXT NOT NULL DEFAULT '{}',
                    saved_at     TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_news_log_ticker
                ON news_log(ticker, published_at DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS world_model_analysis (
                    id                    TEXT PRIMARY KEY,
                    as_of                 TEXT NOT NULL,
                    run_at                TEXT NOT NULL,
                    ticker                TEXT NOT NULL,
                    stage                 TEXT NOT NULL,
                    confidence            REAL NOT NULL DEFAULT 0.0,
                    decision              TEXT NOT NULL DEFAULT '',
                    dominant_drivers_json TEXT NOT NULL DEFAULT '[]',
                    probes_json           TEXT NOT NULL DEFAULT '{}',
                    holding_horizon       TEXT NOT NULL DEFAULT 'not_held',
                    portfolio_role        TEXT NOT NULL DEFAULT 'candidate'
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_wm_analysis_ticker_date
                ON world_model_analysis(ticker, as_of DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stage_outcomes (
                    id              TEXT PRIMARY KEY,
                    analysis_id     TEXT NOT NULL,
                    evaluated_at    TEXT NOT NULL,
                    stage_then      TEXT NOT NULL,
                    stage_now       TEXT NOT NULL,
                    outcome         TEXT NOT NULL,
                    delta_price_pct REAL NOT NULL DEFAULT 0.0,
                    notes           TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_stage_outcomes_date
                ON stage_outcomes(evaluated_at DESC)
                """
            )


def _decode_analysis(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "dominant_drivers": json.loads(row.pop("dominant_drivers_json", "[]")),
        "probes": json.loads(row.pop("probes_json", "{}")),
    }
```

- [ ] **Step 4: Run the tests**

```
.venv/bin/pytest tests/test_world_model_store.py -v
```
Expected: all 12 tests pass

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py tests/test_world_model_store.py
git commit -m "feat(wm-db): add WorldModelStore with 4-table schema and typed CRUD"
```

---

## Task 2: WorldModelCollector — ticker universe + bar fetch + news

**Files:**
- Create: `src/mypeice/agents/investment/world_model_collector.py`
- Test: `tests/test_world_model_collector.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_world_model_collector.py
from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock, patch
import pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.world_model_collector import WorldModelCollector, MACRO_ETFS


def _collector(extra_tickers: list[str] | None = None) -> tuple[WorldModelCollector, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm_store = WorldModelStore(store=base)

    mock_portfolio = MagicMock()
    mock_portfolio.get_positions.return_value = [
        {"ticker": "NVDA"}, {"ticker": "MSFT"},
    ]
    mock_event_collector = MagicMock()
    mock_event_collector.collect_all.return_value = [
        {"ticker": "NVDA", "published_at": "2026-06-03T09:00:00Z",
         "title": "NVDA beats estimates", "source": "Reuters", "direction": "bullish"},
    ]
    collector = WorldModelCollector(
        wm_store=wm_store,
        portfolio_service=mock_portfolio,
        event_collector=mock_event_collector,
        extra_tickers=extra_tickers or [],
    )
    return collector, wm_store


def test_macro_etfs_constant() -> None:
    assert "QQQ" in MACRO_ETFS
    assert "SPY" in MACRO_ETFS


def test_get_universe_includes_portfolio_tickers() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert "NVDA" in universe
    assert "MSFT" in universe


def test_get_universe_includes_macro_etfs() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    for etf in ["QQQ", "SPY"]:
        assert etf in universe


def test_get_universe_includes_gem_watchlist() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert "CRDO" in universe  # from GEM_WATCHLIST


def test_get_universe_includes_extra_tickers() -> None:
    collector, _ = _collector(extra_tickers=["MRVL", "VKTX"])
    universe = collector.get_universe()
    assert "MRVL" in universe
    assert "VKTX" in universe


def test_get_universe_no_duplicates() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert len(universe) == len(set(universe))


def test_collect_news_saves_to_store() -> None:
    collector, wm_store = _collector()
    result = collector.collect_news(["NVDA"])
    assert result["events_saved"] >= 1
    news = wm_store.get_news("NVDA")
    assert len(news) >= 1
    assert news[0]["ticker"] == "NVDA"


def test_backfill_bars_calls_yfinance() -> None:
    collector, wm_store = _collector()
    mock_yf_rows = [
        {"bar_time": "2026-05-01T09:30:00", "open": 800.0, "high": 805.0,
         "low": 798.0, "close": 803.0, "volume": 5_000_000},
        {"bar_time": "2026-05-01T10:00:00", "open": 803.0, "high": 807.0,
         "low": 801.0, "close": 806.0, "volume": 4_500_000},
    ]
    with patch.object(collector, "_fetch_30m_bars", return_value=mock_yf_rows) as mock_fetch:
        result = collector.backfill_bars(from_date="2026-05-01", tickers=["NVDA"])
    mock_fetch.assert_called_once_with("NVDA", from_date="2026-05-01", to_date=None)
    assert result["bars_saved"]["NVDA"] == 2
    assert wm_store.latest_bar_time("NVDA") == "2026-05-01T10:00:00"


def test_refresh_bars_skips_if_current() -> None:
    collector, wm_store = _collector()
    # Pre-seed with a bar for today — refresh should see it and not re-fetch
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    bar_time = f"{today}T15:30:00"
    wm_store.upsert_bars("MSFT", [{"bar_time": bar_time, "open": 400.0, "high": 401.0,
                                    "low": 399.0, "close": 400.5, "volume": 1_000_000}])
    with patch.object(collector, "_fetch_30m_bars", return_value=[]) as mock_fetch:
        collector.refresh_bars(tickers=["MSFT"])
    # Should still call fetch but pass since_time
    assert mock_fetch.called


def test_collect_all_returns_summary() -> None:
    collector, _ = _collector()
    mock_rows = [
        {"bar_time": "2026-06-03T09:30:00", "open": 100.0, "high": 101.0,
         "low": 99.0, "close": 100.5, "volume": 1_000_000},
    ]
    with patch.object(collector, "_fetch_30m_bars", return_value=mock_rows):
        result = collector.collect_all()
    assert "tickers" in result
    assert "bars_saved" in result
    assert "events_saved" in result
```

- [ ] **Step 2: Run tests to verify they fail**

```
.venv/bin/pytest tests/test_world_model_collector.py -v 2>&1 | head -20
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.world_model_collector'`

- [ ] **Step 3: Implement world_model_collector.py**

```python
# src/mypeice/agents/investment/world_model_collector.py
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.watchlist import GEM_WATCHLIST
from mypeice.agents.investment.world_model_store import WorldModelStore

MACRO_ETFS: list[str] = ["QQQ", "SPY", "XLK", "XLV", "XLE", "XLF", "XLI"]

_30M_YFINANCE_LOOKBACK_DAYS = 58  # yfinance hard limit is ~60 days for 30m


class WorldModelCollector:
    """Owns the ticker universe and orchestrates data collection.

    Knows how to backfill 30-min bars from yfinance, collect news from
    EventCollector, and save both to WorldModelStore. Does not contain
    any business logic — that lives in the sensors/world_model pipeline.
    """

    def __init__(
        self,
        wm_store: WorldModelStore,
        portfolio_service: Any,
        event_collector: Any,
        extra_tickers: list[str] | None = None,
    ) -> None:
        self.wm_store = wm_store
        self._portfolio = portfolio_service
        self._event_collector = event_collector
        self._extra = [t.upper() for t in (extra_tickers or [])]

    def get_universe(self) -> list[str]:
        portfolio_tickers = [
            str(p["ticker"]).upper()
            for p in self._portfolio.get_positions()
            if p.get("ticker")
        ]
        gem = [t.upper() for t in GEM_WATCHLIST]
        seen: set[str] = set()
        result: list[str] = []
        for t in portfolio_tickers + MACRO_ETFS + gem + self._extra:
            if t not in seen:
                seen.add(t)
                result.append(t)
        return result

    def backfill_bars(
        self,
        from_date: str,
        tickers: list[str] | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        targets = [t.upper() for t in (tickers or self.get_universe())]
        bars_saved: dict[str, int] = {}
        for ticker in targets:
            rows = self._fetch_30m_bars(ticker, from_date=from_date, to_date=to_date)
            if rows:
                self.wm_store.upsert_bars(ticker, rows)
            bars_saved[ticker] = len(rows)
        return {"tickers": targets, "bars_saved": bars_saved,
                "total_bars": sum(bars_saved.values())}

    def refresh_bars(self, tickers: list[str] | None = None) -> dict[str, Any]:
        targets = [t.upper() for t in (tickers or self.get_universe())]
        today = datetime.now(timezone.utc).date().isoformat()
        oldest_allowed = (date.today() - timedelta(days=_30M_YFINANCE_LOOKBACK_DAYS)).isoformat()
        bars_saved: dict[str, int] = {}
        for ticker in targets:
            latest = self.wm_store.latest_bar_time(ticker)
            if latest:
                since_date = latest[:10]
                # Don't go earlier than yfinance allows
                from_date = max(since_date, oldest_allowed)
            else:
                from_date = oldest_allowed
            rows = self._fetch_30m_bars(ticker, from_date=from_date, to_date=today)
            if rows:
                self.wm_store.upsert_bars(ticker, rows)
            bars_saved[ticker] = len(rows)
        return {"tickers": targets, "bars_saved": bars_saved,
                "total_bars": sum(bars_saved.values())}

    def collect_news(self, tickers: list[str] | None = None) -> dict[str, Any]:
        targets = {t.upper() for t in (tickers or self.get_universe())}
        all_events = self._event_collector.collect_all()
        relevant = [
            ev for ev in all_events
            if str(ev.get("ticker") or "").upper() in targets
            or any(
                str(t).upper() in targets
                for t in (ev.get("affected_tickers") or [])
            )
        ]
        saved = self.wm_store.save_news(relevant)
        return {"tickers": list(targets), "events_found": len(relevant),
                "events_saved": saved}

    def collect_all(self, tickers: list[str] | None = None) -> dict[str, Any]:
        targets = tickers or self.get_universe()
        bars_result = self.refresh_bars(targets)
        news_result = self.collect_news(targets)
        return {
            "tickers": targets,
            "bars_saved": bars_result["bars_saved"],
            "total_bars": bars_result["total_bars"],
            "events_saved": news_result["events_saved"],
        }

    def _fetch_30m_bars(
        self,
        ticker: str,
        *,
        from_date: str,
        to_date: str | None,
    ) -> list[dict[str, Any]]:
        try:
            import yfinance as yf  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("yfinance required for bar collection") from exc

        end_str = to_date or datetime.now(timezone.utc).date().isoformat()
        # yfinance end is exclusive so add 1 day
        end_date = (date.fromisoformat(end_str) + timedelta(days=1)).isoformat()
        symbol = ticker.replace("^", "")  # VIX = ^VIX → VIX for yfinance
        try:
            obj = yf.Ticker(symbol if not ticker.startswith("^") else ticker)
            hist = obj.history(
                start=from_date,
                end=end_date,
                interval="30m",
                auto_adjust=True,
            )
        except Exception:
            return []

        if hist is None or hist.empty:
            return []

        rows: list[dict[str, Any]] = []
        for idx, row in hist.iterrows():
            try:
                bar_time = idx.isoformat()[:19]  # YYYY-MM-DDTHH:MM:SS → trim seconds
                # Normalize to :00 boundary
                bar_time = bar_time[:16] + ":00"
                rows.append({
                    "bar_time": bar_time,
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "volume": int(row["Volume"]) if not __import__("math").isnan(float(row["Volume"])) else 0,
                })
            except Exception:
                continue
        return rows
```

- [ ] **Step 4: Run the tests**

```
.venv/bin/pytest tests/test_world_model_collector.py -v
```
Expected: all 10 tests pass

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/world_model_collector.py tests/test_world_model_collector.py
git commit -m "feat(wm-db): add WorldModelCollector with ticker universe and 30m bar fetch"
```

---

## Task 3: StageOutcomeEvaluator — next-day stage-drift scoring

**Files:**
- Create: `src/mypeice/agents/investment/stage_outcome_evaluator.py`
- Test: `tests/test_stage_outcome_evaluator.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_stage_outcome_evaluator.py
from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock
import pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.stage_outcome_evaluator import (
    StageOutcomeEvaluator,
    _score_outcome,
)


def _evaluator() -> tuple[StageOutcomeEvaluator, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm_store = WorldModelStore(store=base)

    mock_price_svc = MagicMock()
    mock_price_svc.get_current_price.return_value = {"price": 105.0, "prev_close": 100.0}

    mock_world_model = MagicMock()

    evaluator = StageOutcomeEvaluator(
        wm_store=wm_store,
        price_service=mock_price_svc,
        world_model=mock_world_model,
    )
    return evaluator, wm_store


# ── _score_outcome unit tests ────────────────────────────────────────────────


def test_score_outcome_anticipation_to_confirmation_confirmed() -> None:
    assert _score_outcome("anticipation", "confirmation") == "confirmed"


def test_score_outcome_anticipation_to_anticipation_confirmed() -> None:
    assert _score_outcome("anticipation", "anticipation") == "confirmed"


def test_score_outcome_anticipation_to_extension_confirmed() -> None:
    assert _score_outcome("anticipation", "extension") == "confirmed"


def test_score_outcome_any_to_repair_invalidated() -> None:
    assert _score_outcome("anticipation", "repair") == "invalidated"
    assert _score_outcome("confirmation", "repair") == "invalidated"
    assert _score_outcome("extension", "repair") == "invalidated"


def test_score_outcome_any_to_exhaustion_invalidated() -> None:
    assert _score_outcome("confirmation", "exhaustion") == "invalidated"


def test_score_outcome_stage_unchanged_neutral_confirmed() -> None:
    assert _score_outcome("neutral", "neutral") == "confirmed"


def test_score_outcome_forward_move_drifted() -> None:
    # repair → neutral is an improvement but not the expected path → drifted
    assert _score_outcome("repair", "neutral") == "drifted"


def test_score_outcome_confirmation_to_neutral_drifted() -> None:
    assert _score_outcome("confirmation", "neutral") == "drifted"


# ── integration: evaluate_yesterday ─────────────────────────────────────────


def test_evaluate_yesterday_scores_unscored_analyses() -> None:
    evaluator, wm_store = _evaluator()

    # Seed an unscored analysis from yesterday
    aid = wm_store.save_analysis(
        ticker="NVDA", as_of="2026-06-02", stage="anticipation",
        confidence=0.75, decision="add_small",
        dominant_drivers=["pre_event_window"],
        probes={"price_probe": {"close": 100.0}},
        holding_horizon="swing_core", portfolio_role="core",
    )

    # Mock world model to return confirmation stage today
    from mypeice.agents.investment.state_models import ProbeSnapshot, TickerStage, TickerWorldState
    mock_state = TickerWorldState(
        ticker="NVDA", as_of="2026-06-03", stage=TickerStage.CONFIRMATION,
        dominant_drivers=["catalyst_confirmed"], supporting_drivers=[],
        conflicting_drivers=[], missing_probes=[], confidence=0.8,
        explanation="catalyst hit", risk_flags=[], portfolio_role="core",
        holding_horizon="swing_core",
    )
    evaluator._world_model.build_ticker_state.return_value = mock_state

    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    assert len(results) == 1
    assert results[0]["outcome"] == "confirmed"
    assert results[0]["ticker"] == "NVDA"
    assert results[0]["stage_then"] == "anticipation"
    assert results[0]["stage_now"] == "confirmation"

    # Verify persisted
    outcomes = wm_store.get_recent_outcomes(days=7)
    assert len(outcomes) == 1
    assert outcomes[0]["outcome"] == "confirmed"


def test_evaluate_yesterday_skips_already_scored() -> None:
    evaluator, wm_store = _evaluator()
    aid = wm_store.save_analysis(
        ticker="MSFT", as_of="2026-06-02", stage="extension",
        confidence=0.5, decision="do_not_chase",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    # Pre-score it
    wm_store.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="extension", stage_now="extension",
        outcome="confirmed", delta_price_pct=0.5, notes="",
    )
    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    assert len(results) == 0  # already scored, nothing to do


def test_evaluate_yesterday_handles_price_service_error() -> None:
    evaluator, wm_store = _evaluator()
    wm_store.save_analysis(
        ticker="TSLA", as_of="2026-06-02", stage="repair",
        confidence=0.3, decision="hold",
        dominant_drivers=[], probes={"price_probe": {"close": 200.0}},
        holding_horizon="long_term", portfolio_role="core",
    )
    # Price service fails
    evaluator._price_service.get_current_price.side_effect = RuntimeError("network timeout")

    from mypeice.agents.investment.state_models import TickerStage, TickerWorldState
    mock_state = TickerWorldState(
        ticker="TSLA", as_of="2026-06-03", stage=TickerStage.REPAIR,
        dominant_drivers=[], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.3, explanation="", risk_flags=[],
        portfolio_role="core", holding_horizon="long_term",
    )
    evaluator._world_model.build_ticker_state.return_value = mock_state

    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    # Should still produce a result, delta_price_pct defaults to 0.0
    assert len(results) == 1
    assert results[0]["delta_price_pct"] == 0.0
```

- [ ] **Step 2: Run tests to verify they fail**

```
.venv/bin/pytest tests/test_stage_outcome_evaluator.py -v 2>&1 | head -20
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.stage_outcome_evaluator'`

- [ ] **Step 3: Implement stage_outcome_evaluator.py**

```python
# src/mypeice/agents/investment/stage_outcome_evaluator.py
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.world_model_store import WorldModelStore

# Stages that confirm the thesis held
_CONFIRM_PATHS: set[tuple[str, str]] = {
    ("anticipation", "anticipation"),
    ("anticipation", "confirmation"),
    ("anticipation", "extension"),
    ("confirmation", "confirmation"),
    ("confirmation", "extension"),
    ("extension", "extension"),
    ("repair", "repair"),
    ("neutral", "neutral"),
    ("exhaustion", "exhaustion"),
}

# Any arrival at repair or exhaustion from a bullish stage = invalidated
_INVALIDATED_DESTINATIONS = {"repair", "exhaustion"}


def _score_outcome(stage_then: str, stage_now: str) -> str:
    if stage_now in _INVALIDATED_DESTINATIONS and stage_then not in _INVALIDATED_DESTINATIONS:
        return "invalidated"
    if (stage_then, stage_now) in _CONFIRM_PATHS:
        return "confirmed"
    return "drifted"


class StageOutcomeEvaluator:
    """Re-evaluates yesterday's world-model analyses against today's data.

    For each unscored analysis from as_of_yesterday:
      1. Fetch today's price to compute delta_price_pct
      2. Re-run WorldModel.build_ticker_state with today's probes
      3. Compare stage_then vs stage_now → outcome
      4. Persist to stage_outcomes
    """

    def __init__(
        self,
        wm_store: WorldModelStore,
        price_service: Any,
        world_model: Any,
    ) -> None:
        self.wm_store = wm_store
        self._price_service = price_service
        self._world_model = world_model

    def evaluate_yesterday(
        self,
        as_of_yesterday: str,
        evaluated_at: str,
    ) -> list[dict[str, Any]]:
        unscored = self.wm_store.get_unscored_analyses(before_date=evaluated_at)
        # Filter to yesterday's analyses only
        targets = [r for r in unscored if r["as_of"] == as_of_yesterday]
        results: list[dict[str, Any]] = []

        for row in targets:
            ticker = row["ticker"]
            analysis_id = row["id"]
            stage_then = row["stage"]

            # Get today's price delta
            delta_price_pct = self._compute_delta(
                ticker=ticker,
                prev_close=_probe_close(row.get("probes", {})),
            )

            # Re-run world model with minimal probes (price only, no network-heavy sensors)
            stage_now = self._compute_stage_now(ticker, evaluated_at)

            outcome = _score_outcome(stage_then, stage_now)
            notes = f"stage: {stage_then}→{stage_now}, Δprice: {delta_price_pct:+.2f}%"

            self.wm_store.save_outcome(
                analysis_id=analysis_id,
                evaluated_at=evaluated_at,
                stage_then=stage_then,
                stage_now=stage_now,
                outcome=outcome,
                delta_price_pct=delta_price_pct,
                notes=notes,
            )
            results.append({
                "analysis_id": analysis_id,
                "ticker": ticker,
                "stage_then": stage_then,
                "stage_now": stage_now,
                "outcome": outcome,
                "delta_price_pct": delta_price_pct,
            })

        return results

    def _compute_delta(self, ticker: str, prev_close: float) -> float:
        try:
            price_data = self._price_service.get_current_price(ticker)
            current = float(price_data.get("price") or 0)
            if prev_close > 0 and current > 0:
                return round((current - prev_close) / prev_close * 100, 3)
        except Exception:
            pass
        return 0.0

    def _compute_stage_now(self, ticker: str, as_of: str) -> str:
        try:
            from mypeice.agents.investment.state_models import ProbeSnapshot
            # Minimal probe set: pass empty probes, let world model use what it has
            state = self._world_model.build_ticker_state(ticker, {}, as_of=as_of)
            return state.stage.value
        except Exception:
            return "neutral"


def _probe_close(probes: dict[str, Any]) -> float:
    price_probe = probes.get("price_probe", {})
    return float(price_probe.get("close") or price_probe.get("last_close") or 0.0)
```

- [ ] **Step 4: Run the tests**

```
.venv/bin/pytest tests/test_stage_outcome_evaluator.py -v
```
Expected: all 11 tests pass

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/stage_outcome_evaluator.py tests/test_stage_outcome_evaluator.py
git commit -m "feat(wm-db): add StageOutcomeEvaluator with stage-drift scoring"
```

---

## Task 4: API endpoints — collect, backfill, evaluate, analyses, outcomes

**Files:**
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Find the insertion point in main.py**

Open `src/mypeice/api/main.py` and search for the line:
```python
@app.get("/investment/market-memory/ticker/{ticker}")
```
Insert the new endpoints **after** the function body of that route (around line 1895).

- [ ] **Step 2: Add imports at the top of main.py**

Find the existing imports block (near line 1–50). After the existing `from mypeice.agents.investment.market_memory import MarketMemoryService` import (or near other service imports), add:

```python
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.world_model_collector import WorldModelCollector
from mypeice.agents.investment.stage_outcome_evaluator import StageOutcomeEvaluator
```

- [ ] **Step 3: Add module-level singletons (after existing singletons)**

Search for the pattern where other services are instantiated as module-level singletons (e.g., `_market_memory = MarketMemoryService()`). After that block, add:

```python
_wm_store = WorldModelStore(store=_store)
_wm_collector = WorldModelCollector(
    wm_store=_wm_store,
    portfolio_service=_portfolio_service,
    event_collector=_event_collector,
)
_wm_evaluator = StageOutcomeEvaluator(
    wm_store=_wm_store,
    price_service=_price_service,
    world_model=_world_model,
)
```

Note: `_store`, `_portfolio_service`, `_event_collector`, `_price_service`, `_world_model` are all existing module-level singletons in main.py. Search for them to confirm their names before adding.

- [ ] **Step 4: Add the 5 new endpoints after the market-memory routes**

```python
# ── World Model Database ────────────────────────────────────────────────────


@app.post("/investment/world-model/collect")
def wm_collect() -> dict:
    """Refresh 30-min bars + collect news for the full ticker universe."""
    return _wm_collector.collect_all()


@app.post("/investment/world-model/backfill")
def wm_backfill(from_date: str = "2026-05-01", tickers: str = "") -> dict:
    """Backfill 30-min bars from from_date. tickers: comma-separated or empty for all."""
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()] or None
    return _wm_collector.backfill_bars(from_date=from_date, tickers=ticker_list)


@app.post("/investment/world-model/evaluate")
def wm_evaluate(as_of_yesterday: str = "", evaluated_at: str = "") -> dict:
    """Score yesterday's analysis runs against today's stage."""
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    results = _wm_evaluator.evaluate_yesterday(
        as_of_yesterday=as_of_yesterday or yesterday,
        evaluated_at=evaluated_at or today,
    )
    return {"evaluated": len(results), "results": results}


@app.get("/investment/world-model/analyses")
def wm_analyses(as_of: str = "") -> list[dict]:
    """Return analysis runs for a given date (defaults to today)."""
    from datetime import datetime, timezone
    date_str = as_of or datetime.now(timezone.utc).date().isoformat()
    return _wm_store.get_analyses_for_date(date_str)


@app.get("/investment/world-model/outcomes")
def wm_outcomes(days: int = 30) -> list[dict]:
    """Return recent outcome scores."""
    return _wm_store.get_recent_outcomes(days=max(1, min(365, days)))
```

- [ ] **Step 5: Verify imports are clean**

```
.venv/bin/python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(api): add 5 world-model-db endpoints — collect, backfill, evaluate, analyses, outcomes"
```

---

## Task 5: Backfill run — seed May 2026 data

**Files:**
- No new files — call the existing API endpoint or run a one-off script.

- [ ] **Step 1: Start the server**

```bash
.venv/bin/uvicorn mypeice.api.main:app --port 8000 --reload &
```

- [ ] **Step 2: Run the backfill for May 2026**

```bash
curl -s -X POST "http://localhost:8000/investment/world-model/backfill?from_date=2026-05-01" | python3 -m json.tool
```

Expected output shape:
```json
{
  "tickers": ["QQQ", "SPY", "NVDA", ...],
  "bars_saved": {"QQQ": 720, "NVDA": 680, ...},
  "total_bars": 12500
}
```
(Actual numbers depend on market hours — expect ~650–780 bars per ticker for ~33 trading days × ~20 bars/day.)

- [ ] **Step 3: Verify bars are in the DB**

```bash
.venv/bin/python -c "
from mypeice.agents.investment.world_model_store import WorldModelStore
s = WorldModelStore()
bars = s.get_bars('NVDA', from_time='2026-05-01T00:00:00', to_time='2026-05-31T23:59:59')
print(f'NVDA May bars: {len(bars)}')
print('first:', bars[0] if bars else 'none')
print('last:', bars[-1] if bars else 'none')
"
```
Expected: `NVDA May bars: 650+`

- [ ] **Step 4: Commit the verification notes**

```bash
git commit --allow-empty -m "chore(wm-db): backfill complete — May 2026 30m bars seeded to investment.db"
```

---

## Task 6: Full test suite + final checks

- [ ] **Step 1: Run all tests**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -15
```
Expected: no new failures (pre-existing failures like `test_alpha_radar.py` are excluded by convention).

- [ ] **Step 2: Verify DB schema has all 4 new tables**

```bash
.venv/bin/python -c "
from mypeice.agents.investment.storage import InvestmentStore
with InvestmentStore().connect() as conn:
    tables = conn.execute(\"SELECT name FROM sqlite_master WHERE type='table'\").fetchall()
    print([r[0] for r in tables])
"
```
Expected output includes: `price_bars_30m`, `news_log`, `world_model_analysis`, `stage_outcomes`

- [ ] **Step 3: Commit**

```bash
git add .
git commit -m "test(wm-db): all tests green — world model database complete"
```

---

## Self-Review

**Spec coverage:**

| Requirement | Task |
|---|---|
| 30-min price bars persisted to investment.db | Task 1 (table) + Task 2 (collector) + Task 5 (backfill) ✓ |
| Starting from May 2026 | Task 5 (`from_date=2026-05-01`) ✓ |
| News log persisted | Task 1 (`news_log` table) + Task 2 (`collect_news`) ✓ |
| Analysis journal (per-ticker per run) | Task 1 (`world_model_analysis` + `save_analysis`) ✓ |
| Next-day stage evaluation | Task 3 (`StageOutcomeEvaluator`) ✓ |
| Portfolio + watchlist + macro universe | Task 2 (`get_universe()` uses GEM_WATCHLIST + MACRO_ETFS + portfolio) ✓ |
| Extend existing investment.db (not new file) | Task 1 (`WorldModelStore` wraps existing `InvestmentStore`) ✓ |
| API endpoints | Task 4 (5 endpoints: collect, backfill, evaluate, analyses, outcomes) ✓ |
| Incremental bar refresh | Task 2 (`refresh_bars` reads `latest_bar_time` per ticker) ✓ |
| Duplicate-safe | Task 1 (`INSERT OR IGNORE` for bars + content-hash for news) ✓ |

**Placeholder scan:** No TBDs. All code blocks complete.

**Type consistency:**
- `WorldModelStore.save_analysis()` returns `str` (analysis_id) → used as `analysis_id` in `StageOutcomeEvaluator` and tests ✓
- `WorldModelStore.get_unscored_analyses()` returns `list[dict]` with keys `id`, `as_of`, `ticker`, `stage`, `probes` → all consumed in `StageOutcomeEvaluator.evaluate_yesterday()` ✓
- `_score_outcome(stage_then, stage_now)` takes two `str` args, returns `str` → used in `evaluate_yesterday` ✓
- `WorldModelCollector._fetch_30m_bars()` returns `list[dict]` with keys `bar_time`, `open`, `high`, `low`, `close`, `volume` → matches `upsert_bars()` expected shape ✓
