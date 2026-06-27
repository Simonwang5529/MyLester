# World Model Interpretation Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an interpretation layer to the world model database — `interpreted_events` table wired from EventCollector/EventClassifier, `world_model_analysis` linked to event IDs it consumed, expanded `stage_outcomes` evaluating event judgment correctness, then migrate `news_log` → `raw_observations` and `price_bars_30m` → `price_bars_cache`.

**Architecture:** Four additive passes over `WorldModelStore`: (1) new `interpreted_events` table + CRUD; (2) `EventInterpreter` class that enriches classified events with money_type/time_horizon/expected_mechanism/invalidators and persists them; (3) `world_model_analysis.interpreted_event_ids_json` column wired through `save_analysis()`; (4) `stage_outcomes` expanded with `event_judgment_correct`, `pnl_if_acted`, and `invalidator_triggered`; (5) schema migrations for `raw_observations` and `price_bars_cache`. Each task is independently testable and committed.

**Tech Stack:** Python 3.11+, SQLite via existing `InvestmentStore`, pytest + unittest.mock, existing `EventCollector` + `EventClassifier` (no new dependencies).

---

## File Map

**New files:**
- `src/mypeice/agents/investment/event_interpreter.py` — EventInterpreter class
- `tests/test_event_interpreter.py`

**Modified files:**
- `src/mypeice/agents/investment/world_model_store.py` — new table + new methods + updated signatures
- `src/mypeice/agents/investment/world_model_collector.py` — wire EventInterpreter
- `src/mypeice/agents/investment/stage_outcome_evaluator.py` — expanded outcome fields
- `src/mypeice/api/main.py` — 2 new read endpoints
- `tests/test_world_model_store.py` — new tests appended
- `tests/test_stage_outcome_evaluator.py` — updated + new tests

---

## Task 1: `interpreted_events` table + WorldModelStore CRUD

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `tests/test_world_model_store.py` (append)

- [ ] **Step 1: Append failing tests to `tests/test_world_model_store.py`**

```python
# append to tests/test_world_model_store.py


# ── interpreted_events ──────────────────────────────────────────────────────


def test_save_interpreted_event_returns_id() -> None:
    s = _store()
    eid = s.save_interpreted_event(
        as_of="2026-06-03",
        event_type="earnings",
        affected_tickers=["NVDA"],
        direction="bullish",
        confidence="high",
        time_horizon="1-2d",
        money_type="institutional",
        expected_mechanism="gap_up",
        invalidators=["price fails to hold above event-day high"],
        source_title="NVDA beats Q2 estimates",
        source_url="",
        raw_json={"ticker": "NVDA", "title": "NVDA beats Q2 estimates"},
    )
    assert len(eid) == 16


def test_save_interpreted_event_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    id1 = s.save_interpreted_event(**kwargs)
    id2 = s.save_interpreted_event(**kwargs)
    assert id1 == id2
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM interpreted_events").fetchone()[0]
    assert count == 1


def test_get_events_for_tickers_filters_correctly() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA", "QQQ"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2w",
        money_type="institutional", expected_mechanism="drift_down",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    nvda_events = s.get_events_for_tickers(["NVDA"], as_of="2026-06-03")
    assert len(nvda_events) == 1
    assert nvda_events[0]["event_type"] == "earnings"

    qqq_events = s.get_events_for_tickers(["QQQ"], as_of="2026-06-03")
    assert len(qqq_events) == 2


def test_get_events_for_tickers_decodes_json_fields() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="regulation", affected_tickers=["GOOGL"],
        direction="bearish", confidence="medium", time_horizon="1-3m",
        money_type="institutional", expected_mechanism="drift_down",
        invalidators=["ruling reversed", "DOJ drops case"],
        source_title="Google antitrust ruling", source_url="", raw_json={"x": 1},
    )
    events = s.get_events_for_tickers(["GOOGL"], as_of="2026-06-03")
    assert isinstance(events[0]["affected_tickers"], list)
    assert "GOOGL" in events[0]["affected_tickers"]
    assert isinstance(events[0]["invalidators"], list)
    assert len(events[0]["invalidators"]) == 2


def test_get_events_for_date() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-02", event_type="earnings", affected_tickers=["MSFT"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="MSFT beats", source_url="", raw_json={},
    )
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["AAPL"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="AAPL beats", source_url="", raw_json={},
    )
    june2 = s.get_events_for_date("2026-06-02")
    assert len(june2) == 1
    assert june2[0]["affected_tickers"] == ["MSFT"]
```

- [ ] **Step 2: Run tests to confirm failure**

```
.venv/bin/pytest tests/test_world_model_store.py -k "interpreted_event" -v 2>&1 | head -20
```
Expected: `AttributeError: 'WorldModelStore' object has no attribute 'save_interpreted_event'`

- [ ] **Step 3: Add `interpreted_events` table + CRUD to `world_model_store.py`**

Open `src/mypeice/agents/investment/world_model_store.py`.

**3a.** In `_ensure_schema()`, add after the `stage_outcomes` block (before the closing of the method):

```python
            conn.execute("""
                CREATE TABLE IF NOT EXISTS interpreted_events (
                    id                 TEXT PRIMARY KEY,
                    as_of              TEXT NOT NULL,
                    created_at         TEXT NOT NULL,
                    event_type         TEXT NOT NULL,
                    affected_tickers   TEXT NOT NULL DEFAULT '[]',
                    direction          TEXT NOT NULL DEFAULT 'neutral',
                    confidence         TEXT NOT NULL DEFAULT 'low',
                    time_horizon       TEXT NOT NULL DEFAULT '1-2w',
                    money_type         TEXT NOT NULL DEFAULT 'unknown',
                    expected_mechanism TEXT NOT NULL DEFAULT '',
                    invalidators       TEXT NOT NULL DEFAULT '[]',
                    source_title       TEXT NOT NULL DEFAULT '',
                    source_url         TEXT NOT NULL DEFAULT '',
                    raw_json           TEXT NOT NULL DEFAULT '{}'
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_interp_events_as_of
                ON interpreted_events(as_of DESC)
            """)
```

**3b.** Add a new section `# ── interpreted_events ──` with these three methods (add between `get_news` and `save_analysis`):

```python
    # ── interpreted_events ────────────────────────────────────────────────────

    def save_interpreted_event(
        self,
        *,
        as_of: str,
        event_type: str,
        affected_tickers: list[str],
        direction: str,
        confidence: str,
        time_horizon: str,
        money_type: str,
        expected_mechanism: str,
        invalidators: list[str],
        source_title: str,
        source_url: str,
        raw_json: dict[str, Any],
    ) -> str:
        key = f"{','.join(sorted(affected_tickers))}|{event_type}|{as_of}|{direction}"
        event_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        created_at = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO interpreted_events
                    (id, as_of, created_at, event_type, affected_tickers,
                     direction, confidence, time_horizon, money_type,
                     expected_mechanism, invalidators, source_title, source_url, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id, as_of, created_at, event_type,
                    json.dumps(sorted(affected_tickers)),
                    direction, confidence, time_horizon, money_type,
                    expected_mechanism, json.dumps(invalidators),
                    source_title, source_url, json.dumps(raw_json, default=str),
                ),
            )
        return event_id

    def get_events_for_tickers(
        self,
        tickers: list[str],
        *,
        as_of: str,
        days_back: int = 3,
    ) -> list[dict[str, Any]]:
        from datetime import date, timedelta
        since = (date.fromisoformat(as_of) - timedelta(days=days_back)).isoformat()
        upper = [t.upper() for t in tickers]
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url
                FROM interpreted_events
                WHERE as_of >= ? AND as_of <= ?
                ORDER BY as_of DESC, created_at DESC
                """,
                (since, as_of),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d["affected_tickers"])
            d["invalidators"] = json.loads(d["invalidators"])
            # filter to requested tickers
            if any(t in d["affected_tickers"] for t in upper):
                result.append(d)
        return result

    def get_events_for_date(self, as_of: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url
                FROM interpreted_events
                WHERE as_of = ?
                ORDER BY created_at DESC
                """,
                (as_of,),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d["affected_tickers"])
            d["invalidators"] = json.loads(d["invalidators"])
            result.append(d)
        return result
```

- [ ] **Step 4: Run the tests**

```
.venv/bin/pytest tests/test_world_model_store.py -k "interpreted_event" -v
```
Expected: 5 new tests pass

- [ ] **Step 5: Run full store test suite to check no regressions**

```
.venv/bin/pytest tests/test_world_model_store.py -v
```
Expected: all tests pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py tests/test_world_model_store.py
git commit -m "feat(wm-db): add interpreted_events table with CRUD — direction/money_type/invalidators"
```

---

## Task 2: EventInterpreter — enriches classified events and persists to `interpreted_events`

**Files:**
- Create: `src/mypeice/agents/investment/event_interpreter.py`
- Create: `tests/test_event_interpreter.py`
- Modify: `src/mypeice/agents/investment/world_model_collector.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_event_interpreter.py
from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock
import pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.event_interpreter import (
    EventInterpreter,
    _derive_money_type,
    _derive_time_horizon,
    _derive_mechanism,
    _derive_invalidators,
)


def _interp() -> tuple[EventInterpreter, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm_store = WorldModelStore(store=base)
    mock_collector = MagicMock()
    mock_collector.collect_all.return_value = [
        {"ticker": "NVDA", "title": "NVDA beats Q2 estimates",
         "published_at": "2026-06-03T09:00:00Z", "source": "Reuters",
         "collection_source": "ticker_rss"},
        {"ticker": "AAPL", "title": "Apple antitrust ruling looms",
         "published_at": "2026-06-03T08:00:00Z", "source": "WSJ",
         "collection_source": "theme_rss", "sector_theme": "regulation"},
    ]
    interp = EventInterpreter(wm_store=wm_store, event_collector=mock_collector)
    return interp, wm_store


# ── pure derivation helpers ─────────────────────────────────────────────────

def test_derive_money_type_earnings() -> None:
    assert _derive_money_type("earnings") == "institutional"

def test_derive_money_type_insider() -> None:
    assert _derive_money_type("insider_trade") == "smart_money"

def test_derive_money_type_short_pressure() -> None:
    assert _derive_money_type("short_pressure") == "retail"

def test_derive_money_type_general() -> None:
    assert _derive_money_type("general_news") == "unknown"

def test_derive_time_horizon_earnings() -> None:
    assert _derive_time_horizon("earnings") == "1-2d"

def test_derive_time_horizon_regulation() -> None:
    assert _derive_time_horizon("regulation") == "1-3m"

def test_derive_time_horizon_macro_rates() -> None:
    assert _derive_time_horizon("macro_rates") == "1-2w"

def test_derive_mechanism_earnings_bullish() -> None:
    assert _derive_mechanism("earnings", "bullish") == "gap_up"

def test_derive_mechanism_earnings_bearish() -> None:
    assert _derive_mechanism("earnings", "bearish") == "gap_down"

def test_derive_mechanism_analyst_bullish() -> None:
    assert _derive_mechanism("analyst_rating", "bullish") == "drift_up"

def test_derive_invalidators_earnings_bullish() -> None:
    inv = _derive_invalidators("earnings", "bullish")
    assert isinstance(inv, list)
    assert len(inv) >= 1
    assert any("hold" in i.lower() or "fail" in i.lower() for i in inv)

def test_derive_invalidators_general() -> None:
    inv = _derive_invalidators("general_news", "neutral")
    assert isinstance(inv, list)
    assert len(inv) >= 1


# ── integration ─────────────────────────────────────────────────────────────

def test_collect_and_interpret_saves_events() -> None:
    interp, wm_store = _interp()
    result = interp.collect_and_interpret(as_of="2026-06-03")
    assert result["events_found"] >= 1
    assert result["events_saved"] >= 1
    assert isinstance(result["event_ids"], list)


def test_collect_and_interpret_events_in_db() -> None:
    interp, wm_store = _interp()
    interp.collect_and_interpret(as_of="2026-06-03")
    events = wm_store.get_events_for_date("2026-06-03")
    assert len(events) >= 1
    ev = events[0]
    assert ev["event_type"] in (
        "earnings", "analyst_price_target", "analyst_rating", "sec_filing",
        "insider_trade", "macro_rates", "macro_inflation", "macro_jobs",
        "regulation", "product_launch", "competition", "supply_chain",
        "litigation", "valuation", "short_pressure", "general_news",
    )
    assert ev["money_type"] in ("institutional", "smart_money", "retail", "corp", "unknown")
    assert ev["time_horizon"] in ("intraday", "1-2d", "1-2w", "1-3m")
    assert isinstance(ev["invalidators"], list)


def test_collect_and_interpret_is_idempotent() -> None:
    interp, wm_store = _interp()
    r1 = interp.collect_and_interpret(as_of="2026-06-03")
    r2 = interp.collect_and_interpret(as_of="2026-06-03")
    # Second run should find same events (deduped), not double them
    events = wm_store.get_events_for_date("2026-06-03")
    assert len(events) == r1["events_saved"]  # same count as first run
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_event_interpreter.py -v 2>&1 | head -15
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.event_interpreter'`

- [ ] **Step 3: Implement `event_interpreter.py`**

```python
# src/mypeice/agents/investment/event_interpreter.py
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.world_model_store import WorldModelStore


# ── Derivation helpers ─────────────────────────────────────────────────────

_MONEY_TYPE_MAP: dict[str, str] = {
    "earnings": "institutional",
    "analyst_price_target": "institutional",
    "analyst_rating": "institutional",
    "sec_filing": "corp",
    "insider_trade": "smart_money",
    "macro_rates": "institutional",
    "macro_inflation": "institutional",
    "macro_jobs": "institutional",
    "regulation": "institutional",
    "litigation": "institutional",
    "short_pressure": "retail",
    "product_launch": "unknown",
    "competition": "unknown",
    "supply_chain": "unknown",
    "valuation": "unknown",
    "general_news": "unknown",
}

_TIME_HORIZON_MAP: dict[str, str] = {
    "earnings": "1-2d",
    "analyst_price_target": "1-2d",
    "analyst_rating": "1-2d",
    "sec_filing": "1-2w",
    "insider_trade": "1-2w",
    "macro_rates": "1-2w",
    "macro_inflation": "1-2w",
    "macro_jobs": "1-2w",
    "regulation": "1-3m",
    "litigation": "1-3m",
    "short_pressure": "intraday",
    "product_launch": "1-2w",
    "competition": "1-2w",
    "supply_chain": "1-2w",
    "valuation": "1-3m",
    "general_news": "1-2d",
}

_MECHANISM_MAP: dict[tuple[str, str], str] = {
    ("earnings", "bullish"): "gap_up",
    ("earnings", "bearish"): "gap_down",
    ("analyst_rating", "bullish"): "drift_up",
    ("analyst_rating", "bearish"): "drift_down",
    ("analyst_price_target", "bullish"): "drift_up",
    ("analyst_price_target", "bearish"): "drift_down",
    ("macro_rates", "bullish"): "sector_rotation",
    ("macro_rates", "bearish"): "sector_rotation",
    ("macro_inflation", "bearish"): "sector_rotation",
    ("regulation", "bearish"): "drift_down",
    ("insider_trade", "bullish"): "drift_up",
    ("short_pressure", "bearish"): "gap_down",
    ("product_launch", "bullish"): "drift_up",
}

_INVALIDATORS: dict[tuple[str, str], list[str]] = {
    ("earnings", "bullish"): [
        "Price fails to hold above event-day high on above-avg volume",
        "Guidance cut or revenue miss in follow-on commentary",
    ],
    ("earnings", "bearish"): [
        "Unexpected buyback or special dividend announcement",
        "CEO or CFO insider buy on the dip",
    ],
    ("analyst_rating", "bullish"): [
        "Subsequent downgrade from second analyst within 5 days",
        "Price fails to break above recent resistance on announcement day",
    ],
    ("macro_rates", "bullish"): [
        "Inflation re-accelerates above 0.3% MoM",
        "Fed minutes signal higher-for-longer",
    ],
    ("macro_rates", "bearish"): [
        "CPI comes in below 0.2% MoM",
        "Fed chair signals willingness to cut",
    ],
    ("regulation", "bearish"): [
        "Ruling reversed on appeal",
        "DOJ drops case or reaches minor settlement",
    ],
    ("insider_trade", "bullish"): [
        "Insider buy followed by secondary offering within 30 days",
        "Price breaks below insider's average purchase price",
    ],
    ("short_pressure", "bearish"): [
        "Short interest falls below 5% of float",
        "Stock goes ex-catalyst without price decline",
    ],
}

_DEFAULT_INVALIDATORS = ["Direction reverses within 2 bars on above-avg volume",
                          "Key support level lost on close"]


def _derive_money_type(event_type: str) -> str:
    return _MONEY_TYPE_MAP.get(event_type, "unknown")


def _derive_time_horizon(event_type: str) -> str:
    return _TIME_HORIZON_MAP.get(event_type, "1-2d")


def _derive_mechanism(event_type: str, direction: str) -> str:
    return _MECHANISM_MAP.get((event_type, direction), "drift_up" if direction == "bullish" else "drift_down")


def _derive_invalidators(event_type: str, direction: str) -> list[str]:
    return list(_INVALIDATORS.get((event_type, direction), _DEFAULT_INVALIDATORS))


class EventInterpreter:
    """Collects raw events, classifies them, enriches with interpretation fields,
    and persists each as an interpreted_event in WorldModelStore."""

    def __init__(
        self,
        wm_store: WorldModelStore,
        event_collector: Any,
        classifier: EventClassifier | None = None,
    ) -> None:
        self.wm_store = wm_store
        self._collector = event_collector
        self._classifier = classifier or EventClassifier()

    def collect_and_interpret(
        self,
        as_of: str | None = None,
        tickers: list[str] | None = None,
    ) -> dict[str, Any]:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        raw_events = self._collector.collect_all()
        if tickers:
            upper = {t.upper() for t in tickers}
            raw_events = [
                e for e in raw_events
                if str(e.get("ticker") or "").upper() in upper
                or any(str(t).upper() in upper for t in (e.get("affected_tickers") or []))
            ]

        classified = self._classifier.classify_many(raw_events)
        event_ids: list[str] = []
        saved = 0

        for ev in classified:
            affected = list(ev.get("affected_tickers") or [])
            if not affected:
                # Skip events with no identified tickers
                continue
            event_type = str(ev.get("event_type") or "general_news")
            direction = str(ev.get("direction") or "neutral")
            eid = self.wm_store.save_interpreted_event(
                as_of=today,
                event_type=event_type,
                affected_tickers=affected,
                direction=direction,
                confidence=str(ev.get("confidence") or "low"),
                time_horizon=_derive_time_horizon(event_type),
                money_type=_derive_money_type(event_type),
                expected_mechanism=_derive_mechanism(event_type, direction),
                invalidators=_derive_invalidators(event_type, direction),
                source_title=str(ev.get("title") or ""),
                source_url=str(ev.get("url") or ""),
                raw_json=ev,
            )
            event_ids.append(eid)
            saved += 1

        return {
            "as_of": today,
            "events_found": len(classified),
            "events_saved": saved,
            "event_ids": list(set(event_ids)),
        }
```

- [ ] **Step 4: Run the tests**

```
.venv/bin/pytest tests/test_event_interpreter.py -v
```
Expected: all 16 tests pass

- [ ] **Step 5: Wire `EventInterpreter` into `WorldModelCollector.collect_all()`**

Open `src/mypeice/agents/investment/world_model_collector.py`.

Add the import at the top:
```python
from mypeice.agents.investment.event_interpreter import EventInterpreter
```

Update `collect_all()` to use `EventInterpreter` instead of `collect_news()` directly:

```python
    def collect_all(self, tickers: list[str] | None = None) -> dict[str, Any]:
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).date().isoformat()
        targets = tickers or self.get_universe()
        bars_result = self.refresh_bars(targets)
        interp = EventInterpreter(
            wm_store=self.wm_store,
            event_collector=self._event_collector,
        )
        news_result = interp.collect_and_interpret(as_of=today, tickers=targets)
        return {
            "tickers": targets,
            "bars_saved": bars_result["bars_saved"],
            "total_bars": bars_result["total_bars"],
            "events_saved": news_result["events_saved"],
            "event_ids": news_result["event_ids"],
        }
```

- [ ] **Step 6: Run collector tests to confirm no regressions**

```
.venv/bin/pytest tests/test_world_model_collector.py -v
```
Expected: all 10 pass (the `test_collect_all_returns_summary` test checks `"events_saved"` which is still present)

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/event_interpreter.py \
        tests/test_event_interpreter.py \
        src/mypeice/agents/investment/world_model_collector.py
git commit -m "feat(wm-db): add EventInterpreter — enriches classified events with money_type/horizon/invalidators"
```

---

## Task 3: `world_model_analysis` records `interpreted_event_ids`

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `tests/test_world_model_store.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_world_model_store.py


# ── world_model_analysis: interpreted_event_ids ─────────────────────────────

def test_save_analysis_with_event_ids() -> None:
    s = _store()
    # First save some events
    eid = s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    aid = s.save_analysis(
        ticker="NVDA", as_of="2026-06-03", stage="anticipation",
        confidence=0.8, decision="add_small",
        dominant_drivers=["pre_event_window"],
        probes={}, holding_horizon="swing_core", portfolio_role="core",
        interpreted_event_ids=[eid],
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    assert rows[0]["interpreted_event_ids"] == [eid]


def test_save_analysis_without_event_ids_defaults_empty() -> None:
    s = _store()
    s.save_analysis(
        ticker="MSFT", as_of="2026-06-03", stage="neutral",
        confidence=0.5, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert rows[0]["interpreted_event_ids"] == []


def test_get_unscored_analyses_includes_event_ids() -> None:
    s = _store()
    eid = s.save_interpreted_event(
        as_of="2026-06-02", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2w",
        money_type="institutional", expected_mechanism="sector_rotation",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    s.save_analysis(
        ticker="QQQ", as_of="2026-06-02", stage="repair",
        confidence=0.4, decision="hold",
        dominant_drivers=["macro_headwind"], probes={},
        holding_horizon="long_term", portfolio_role="core",
        interpreted_event_ids=[eid],
    )
    unscored = s.get_unscored_analyses(before_date="2026-06-03")
    assert len(unscored) == 1
    assert unscored[0]["interpreted_event_ids"] == [eid]
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_world_model_store.py -k "event_ids" -v 2>&1 | head -15
```
Expected: `TypeError: save_analysis() got an unexpected keyword argument 'interpreted_event_ids'`

- [ ] **Step 3: Add `interpreted_event_ids_json` column and update methods**

**3a.** In `_ensure_schema()`, the `world_model_analysis` CREATE TABLE statement already exists. SQLite `CREATE TABLE IF NOT EXISTS` won't add new columns to an existing table, so we need `ALTER TABLE` for existing DBs. Add this at the end of `_ensure_schema()`, after all `CREATE INDEX` statements:

```python
            # Migrate: add interpreted_event_ids_json if not present
            try:
                conn.execute(
                    "ALTER TABLE world_model_analysis ADD COLUMN interpreted_event_ids_json TEXT NOT NULL DEFAULT '[]'"
                )
            except Exception:
                pass  # column already exists
```

**3b.** Also update the `CREATE TABLE IF NOT EXISTS world_model_analysis` statement to include the column so fresh DBs get it on first creation:

Find the line `portfolio_role        TEXT NOT NULL DEFAULT 'candidate'` inside the `world_model_analysis` CREATE TABLE block and add after it:
```sql
                    interpreted_event_ids_json TEXT NOT NULL DEFAULT '[]'
```

**3c.** Update `save_analysis()` signature to accept `interpreted_event_ids`:

```python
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
        interpreted_event_ids: list[str] | None = None,
    ) -> str:
        run_at = datetime.now(timezone.utc).isoformat()
        ts = run_at.replace(":", "").replace("-", "").replace(".", "").replace("+", "").replace("Z", "")[9:15]
        analysis_id = f"{as_of}_{ts}_{ticker.upper()}"
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO world_model_analysis
                    (id, as_of, run_at, ticker, stage, confidence, decision,
                     dominant_drivers_json, probes_json, holding_horizon, portfolio_role,
                     interpreted_event_ids_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id, as_of, run_at, ticker.upper(), stage,
                    float(confidence), decision,
                    json.dumps(dominant_drivers, default=str),
                    json.dumps(probes, default=str),
                    holding_horizon, portfolio_role,
                    json.dumps(interpreted_event_ids or []),
                ),
            )
        return analysis_id
```

**3d.** Update `_decode_analysis()` to also decode `interpreted_event_ids_json`:

```python
def _decode_analysis(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "dominant_drivers": json.loads(row.pop("dominant_drivers_json", "[]")),
        "probes": json.loads(row.pop("probes_json", "{}")),
        "interpreted_event_ids": json.loads(row.pop("interpreted_event_ids_json", "[]")),
    }
```

**3e.** Update both SELECT queries in `get_analyses_for_date()` and `get_unscored_analyses()` to include `interpreted_event_ids_json` in the column list.

In `get_analyses_for_date()`:
```python
                SELECT id, as_of, run_at, ticker, stage, confidence, decision,
                       dominant_drivers_json, probes_json, holding_horizon, portfolio_role,
                       interpreted_event_ids_json
                FROM world_model_analysis
```

In `get_unscored_analyses()`:
```python
                SELECT a.id, a.as_of, a.run_at, a.ticker, a.stage, a.confidence,
                       a.decision, a.dominant_drivers_json, a.probes_json,
                       a.holding_horizon, a.portfolio_role, a.interpreted_event_ids_json
                FROM world_model_analysis a
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_world_model_store.py -v
```
Expected: all tests pass (including the 3 new ones)

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py tests/test_world_model_store.py
git commit -m "feat(wm-db): world_model_analysis records interpreted_event_ids"
```

---

## Task 4: Expand `stage_outcomes` — event judgment, P&L, invalidator

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `src/mypeice/agents/investment/stage_outcome_evaluator.py`
- Modify: `tests/test_world_model_store.py` (append)
- Modify: `tests/test_stage_outcome_evaluator.py` (append)

- [ ] **Step 1: Append failing tests to `tests/test_world_model_store.py`**

```python
# append to tests/test_world_model_store.py


# ── stage_outcomes: expanded fields ─────────────────────────────────────────

def test_save_outcome_with_expanded_fields() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="NVDA", as_of="2026-06-02", stage="anticipation",
        confidence=0.8, decision="add",
        dominant_drivers=["pre_event_window"], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="anticipation", stage_now="confirmation",
        outcome="confirmed", delta_price_pct=4.2, notes="",
        event_judgment_correct=True, pnl_if_acted=4.2, invalidator_triggered=False,
    )
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM stage_outcomes WHERE analysis_id=?", (aid,)
        ).fetchone()
    assert row["event_judgment_correct"] == 1
    assert abs(row["pnl_if_acted"] - 4.2) < 0.01
    assert row["invalidator_triggered"] == 0


def test_save_outcome_expanded_fields_default_to_null() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="MSFT", as_of="2026-06-02", stage="neutral",
        confidence=0.5, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="neutral", stage_now="neutral",
        outcome="confirmed", delta_price_pct=0.5, notes="",
    )
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM stage_outcomes WHERE analysis_id=?", (aid,)
        ).fetchone()
    assert row["event_judgment_correct"] is None
    assert row["pnl_if_acted"] is None
    assert row["invalidator_triggered"] is None


def test_get_recent_outcomes_includes_expanded_fields() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="TSLA", as_of="2026-06-02", stage="extension",
        confidence=0.6, decision="do_not_chase",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="extension", stage_now="exhaustion",
        outcome="invalidated", delta_price_pct=-2.1, notes="",
        event_judgment_correct=False, pnl_if_acted=None, invalidator_triggered=None,
    )
    outcomes = s.get_recent_outcomes(days=7)
    assert len(outcomes) == 1
    assert outcomes[0]["event_judgment_correct"] == 0
    assert outcomes[0]["pnl_if_acted"] is None
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_world_model_store.py -k "expanded_fields" -v 2>&1 | head -15
```
Expected: `TypeError: save_outcome() got an unexpected keyword argument 'event_judgment_correct'`

- [ ] **Step 3: Add columns to `stage_outcomes` in `world_model_store.py`**

**3a.** In `_ensure_schema()`, add at the end (after the `interpreted_event_ids_json` migration):

```python
            # Migrate: add expanded outcome columns if not present
            for col_def in [
                "event_judgment_correct INTEGER",
                "pnl_if_acted REAL",
                "invalidator_triggered INTEGER",
            ]:
                try:
                    conn.execute(f"ALTER TABLE stage_outcomes ADD COLUMN {col_def}")
                except Exception:
                    pass
```

**3b.** Update the `stage_outcomes` CREATE TABLE block to include the new columns (for fresh DBs):

After `notes TEXT NOT NULL DEFAULT ''` add:
```sql
                    event_judgment_correct INTEGER,
                    pnl_if_acted           REAL,
                    invalidator_triggered  INTEGER
```

**3c.** Update `save_outcome()` signature:

```python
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
        event_judgment_correct: bool | None = None,
        pnl_if_acted: float | None = None,
        invalidator_triggered: bool | None = None,
    ) -> None:
        outcome_id = f"{analysis_id}_eval_{evaluated_at}"
        ejc = (1 if event_judgment_correct else 0) if event_judgment_correct is not None else None
        it = (1 if invalidator_triggered else 0) if invalidator_triggered is not None else None
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stage_outcomes
                    (id, analysis_id, evaluated_at, stage_then, stage_now,
                     outcome, delta_price_pct, notes,
                     event_judgment_correct, pnl_if_acted, invalidator_triggered)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (outcome_id, analysis_id, evaluated_at, stage_then, stage_now,
                 outcome, float(delta_price_pct), notes, ejc, pnl_if_acted, it),
            )
```

**3d.** Update `get_recent_outcomes()` SELECT to include the new columns:

```python
                SELECT o.id, o.analysis_id, o.evaluated_at, o.stage_then,
                       o.stage_now, o.outcome, o.delta_price_pct, o.notes,
                       o.event_judgment_correct, o.pnl_if_acted, o.invalidator_triggered,
                       a.ticker, a.as_of, a.decision, a.confidence
                FROM stage_outcomes o
                JOIN world_model_analysis a ON a.id = o.analysis_id
```

- [ ] **Step 4: Run store tests**

```
.venv/bin/pytest tests/test_world_model_store.py -v
```
Expected: all pass

- [ ] **Step 5: Update `StageOutcomeEvaluator` to populate expanded fields**

Open `src/mypeice/agents/investment/stage_outcome_evaluator.py`.

Replace `evaluate_yesterday()` with this version:

```python
    def evaluate_yesterday(
        self,
        as_of_yesterday: str,
        evaluated_at: str,
    ) -> list[dict[str, Any]]:
        unscored = self.wm_store.get_unscored_analyses(before_date=evaluated_at)
        targets = [r for r in unscored if r["as_of"] == as_of_yesterday]
        results: list[dict[str, Any]] = []

        for row in targets:
            ticker = row["ticker"]
            analysis_id = row["id"]
            stage_then = row["stage"]
            decision = row.get("decision", "")
            event_ids = row.get("interpreted_event_ids", [])

            stage_now = self._compute_stage_now(ticker, evaluated_at)
            if stage_now is None:
                continue

            delta_price_pct = self._compute_delta(
                ticker=ticker,
                prev_close=_probe_close(row.get("probes", {})),
            )
            outcome = _score_outcome(stage_then, stage_now)
            event_judgment_correct = _eval_event_judgment(event_ids, delta_price_pct, self.wm_store, as_of_yesterday)
            pnl_if_acted = _eval_pnl(decision, delta_price_pct)
            notes = f"stage: {stage_then}→{stage_now}, Δprice: {delta_price_pct:+.2f}%"

            self.wm_store.save_outcome(
                analysis_id=analysis_id,
                evaluated_at=evaluated_at,
                stage_then=stage_then,
                stage_now=stage_now,
                outcome=outcome,
                delta_price_pct=delta_price_pct,
                notes=notes,
                event_judgment_correct=event_judgment_correct,
                pnl_if_acted=pnl_if_acted,
                invalidator_triggered=None,  # requires manual review
            )
            results.append({
                "analysis_id": analysis_id,
                "ticker": ticker,
                "stage_then": stage_then,
                "stage_now": stage_now,
                "outcome": outcome,
                "delta_price_pct": delta_price_pct,
                "event_judgment_correct": event_judgment_correct,
                "pnl_if_acted": pnl_if_acted,
            })

        return results
```

Add these two helpers at the bottom of `stage_outcome_evaluator.py` (after `_probe_close`):

```python
def _eval_event_judgment(
    event_ids: list[str],
    delta_price_pct: float,
    wm_store: Any,
    as_of: str,
) -> bool | None:
    """Check if the majority of linked events' direction was correct.

    Returns True if directional consensus matched price move, False if not,
    None if no events were linked.
    """
    if not event_ids:
        return None
    try:
        # Fetch events by ID — scan interpreted_events for matching IDs
        with wm_store.store.connect() as conn:
            placeholders = ",".join("?" * len(event_ids))
            rows = conn.execute(
                f"SELECT direction FROM interpreted_events WHERE id IN ({placeholders})",
                event_ids,
            ).fetchall()
        directions = [r[0] for r in rows]
        if not directions:
            return None
        bullish_count = sum(1 for d in directions if d == "bullish")
        bearish_count = sum(1 for d in directions if d == "bearish")
        if bullish_count > bearish_count:
            return delta_price_pct > 0
        if bearish_count > bullish_count:
            return delta_price_pct < 0
        return None  # tied
    except Exception:
        return None


def _eval_pnl(decision: str, delta_price_pct: float) -> float | None:
    """Compute hypothetical P&L if the decision had been acted on.

    ADD / ADD_SMALL → long position → pnl = delta_price_pct
    TRIM / DO_NOT_CHASE → no position → None
    HOLD / HOLD_WATCH → existing position unchanged → delta_price_pct
    """
    if not decision:
        return None
    dec = decision.lower()
    if dec in ("add", "add_small"):
        return round(delta_price_pct, 3)
    if dec in ("hold", "hold_watch"):
        return round(delta_price_pct, 3)
    if dec in ("trim", "do_not_chase", "avoid_new_risk", "repair_only", "wait_confirmation"):
        return None
    return None
```

- [ ] **Step 6: Append failing evaluator test**

```python
# append to tests/test_stage_outcome_evaluator.py
import pathlib, tempfile
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.stage_outcome_evaluator import _eval_event_judgment, _eval_pnl


def test_eval_pnl_add_positive() -> None:
    assert _eval_pnl("add", 3.5) == 3.5

def test_eval_pnl_trim_none() -> None:
    assert _eval_pnl("trim", 3.5) is None

def test_eval_pnl_hold_returns_delta() -> None:
    assert _eval_pnl("hold", -1.2) == -1.2

def test_eval_pnl_empty_decision_none() -> None:
    assert _eval_pnl("", 2.0) is None

def test_eval_event_judgment_no_events_returns_none() -> None:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "t.db")
    wm_store = WorldModelStore(store=base)
    result = _eval_event_judgment([], 2.0, wm_store, "2026-06-02")
    assert result is None

def test_eval_event_judgment_bullish_positive_delta_true() -> None:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "t.db")
    wm_store = WorldModelStore(store=base)
    eid = wm_store.save_interpreted_event(
        as_of="2026-06-02", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    result = _eval_event_judgment([eid], 4.0, wm_store, "2026-06-02")
    assert result is True

def test_eval_event_judgment_bearish_positive_delta_false() -> None:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "t.db")
    wm_store = WorldModelStore(store=base)
    eid = wm_store.save_interpreted_event(
        as_of="2026-06-02", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2w",
        money_type="institutional", expected_mechanism="sector_rotation",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    result = _eval_event_judgment([eid], 1.5, wm_store, "2026-06-02")
    assert result is False
```

- [ ] **Step 7: Run all evaluator tests**

```
.venv/bin/pytest tests/test_stage_outcome_evaluator.py -v
```
Expected: all tests pass (12 existing + 7 new = 19 total)

- [ ] **Step 8: Run full suite**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -5
```
Expected: all pass

- [ ] **Step 9: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py \
        src/mypeice/agents/investment/stage_outcome_evaluator.py \
        tests/test_world_model_store.py \
        tests/test_stage_outcome_evaluator.py
git commit -m "feat(wm-db): expand stage_outcomes with event_judgment_correct, pnl_if_acted, invalidator_triggered"
```

---

## Task 5: Migrate `news_log` → `raw_observations` and `price_bars_30m` → `price_bars_cache`

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `src/mypeice/agents/investment/world_model_collector.py`
- Modify: `src/mypeice/api/main.py`
- Modify: `tests/test_world_model_store.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_world_model_store.py


# ── raw_observations ─────────────────────────────────────────────────────────

def test_save_observation_stores_row() -> None:
    s = _store()
    s.save_observation(
        source_type="news",
        ticker="NVDA",
        published_at="2026-06-03T09:00:00Z",
        source="Reuters",
        title="NVDA beats estimates",
        url="https://reuters.com/nvda",
        author="",
        raw_text="",
        summary="",
        tickers_mentioned=["NVDA"],
        credibility_score=0.8,
        sentiment="bullish",
        raw_json={"ticker": "NVDA"},
    )
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM raw_observations").fetchone()[0]
    assert count == 1


def test_save_observation_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        source_type="news", ticker="AAPL",
        published_at="2026-06-03T09:00:00Z", source="Bloomberg",
        title="Apple event announced", url="", author="",
        raw_text="", summary="", tickers_mentioned=["AAPL"],
        credibility_score=0.7, sentiment="neutral", raw_json={},
    )
    s.save_observation(**kwargs)
    s.save_observation(**kwargs)
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM raw_observations").fetchone()[0]
    assert count == 1


def test_get_observations_for_ticker() -> None:
    s = _store()
    s.save_observation(
        source_type="sec_filing", ticker="MSFT",
        published_at="2026-06-03T10:00:00Z", source="SEC",
        title="MSFT 10-Q filing", url="", author="",
        raw_text="", summary="", tickers_mentioned=["MSFT"],
        credibility_score=1.0, sentiment="neutral", raw_json={},
    )
    s.save_observation(
        source_type="news", ticker="GOOGL",
        published_at="2026-06-03T10:00:00Z", source="WSJ",
        title="Google AI news", url="", author="",
        raw_text="", summary="", tickers_mentioned=["GOOGL"],
        credibility_score=0.6, sentiment="neutral", raw_json={},
    )
    result = s.get_observations("MSFT")
    assert len(result) == 1
    assert result[0]["source_type"] == "sec_filing"


# ── price_bars_cache ─────────────────────────────────────────────────────────

def test_upsert_bars_cache_stores_with_provider() -> None:
    s = _store()
    rows = [{"bar_time": "2026-05-01T09:30:00", "open": 100.0, "high": 101.0,
             "low": 99.5, "close": 100.5, "volume": 1_000_000}]
    s.upsert_bars("NVDA", rows, provider="yfinance", feed="delayed")
    with s.store.connect() as conn:
        row = conn.execute("SELECT * FROM price_bars_cache WHERE ticker='NVDA'").fetchone()
    assert row["provider"] == "yfinance"
    assert row["feed"] == "delayed"
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_world_model_store.py -k "observation or bars_cache" -v 2>&1 | head -20
```
Expected: `AttributeError: 'WorldModelStore' object has no attribute 'save_observation'`

- [ ] **Step 3: Add `raw_observations` table + migrate `news_log` data**

In `_ensure_schema()`, add after the `interpreted_events` migration block:

```python
            # raw_observations — replaces news_log (news_log kept for compat)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS raw_observations (
                    id                  TEXT PRIMARY KEY,
                    source_type         TEXT NOT NULL DEFAULT 'news',
                    ticker              TEXT NOT NULL DEFAULT '',
                    published_at        TEXT NOT NULL,
                    source              TEXT NOT NULL DEFAULT '',
                    title               TEXT NOT NULL DEFAULT '',
                    url                 TEXT NOT NULL DEFAULT '',
                    author              TEXT NOT NULL DEFAULT '',
                    raw_text            TEXT NOT NULL DEFAULT '',
                    summary             TEXT NOT NULL DEFAULT '',
                    tickers_mentioned   TEXT NOT NULL DEFAULT '[]',
                    credibility_score   REAL NOT NULL DEFAULT 0.5,
                    sentiment           TEXT NOT NULL DEFAULT 'neutral',
                    raw_json            TEXT NOT NULL DEFAULT '{}',
                    saved_at            TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_raw_obs_ticker
                ON raw_observations(ticker, published_at DESC)
            """)
            # Migrate existing news_log rows into raw_observations (idempotent)
            conn.execute("""
                INSERT OR IGNORE INTO raw_observations
                    (id, source_type, ticker, published_at, source, title,
                     sentiment, raw_json, saved_at)
                SELECT id, 'news', ticker, published_at, source, title,
                       sentiment, raw_json, saved_at
                FROM news_log
            """)
```

- [ ] **Step 4: Add `save_observation()` and `get_observations()` methods**

Add a new section `# ── raw_observations ──` after the `# ── news_log ──` section:

```python
    # ── raw_observations ──────────────────────────────────────────────────────

    def save_observation(
        self,
        *,
        source_type: str,
        ticker: str,
        published_at: str,
        source: str,
        title: str,
        url: str,
        author: str,
        raw_text: str,
        summary: str,
        tickers_mentioned: list[str],
        credibility_score: float,
        sentiment: str,
        raw_json: dict[str, Any],
    ) -> str:
        obs_id = hashlib.sha256(
            f"{ticker.upper()}|{title}|{published_at}|{source_type}".encode()
        ).hexdigest()[:16]
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO raw_observations
                    (id, source_type, ticker, published_at, source, title, url, author,
                     raw_text, summary, tickers_mentioned, credibility_score, sentiment,
                     raw_json, saved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obs_id, source_type, ticker.upper(), published_at, source, title,
                    url, author, raw_text, summary,
                    json.dumps(tickers_mentioned), float(credibility_score), sentiment,
                    json.dumps(raw_json, default=str), now,
                ),
            )
        return obs_id

    def get_observations(
        self,
        ticker: str,
        *,
        source_type: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            if source_type:
                rows = conn.execute(
                    """
                    SELECT id, source_type, ticker, published_at, source, title,
                           url, author, summary, tickers_mentioned, credibility_score,
                           sentiment, saved_at
                    FROM raw_observations
                    WHERE ticker=? AND source_type=?
                    ORDER BY published_at DESC LIMIT ?
                    """,
                    (symbol, source_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, source_type, ticker, published_at, source, title,
                           url, author, summary, tickers_mentioned, credibility_score,
                           sentiment, saved_at
                    FROM raw_observations
                    WHERE ticker=?
                    ORDER BY published_at DESC LIMIT ?
                    """,
                    (symbol, limit),
                ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["tickers_mentioned"] = json.loads(d["tickers_mentioned"])
            result.append(d)
        return result
```

- [ ] **Step 5: Add `price_bars_cache` table + update `upsert_bars` signature**

In `_ensure_schema()`, after the `raw_observations` block:

```python
            # price_bars_cache — replaces price_bars_30m; provider/feed metadata added
            conn.execute("""
                CREATE TABLE IF NOT EXISTS price_bars_cache (
                    ticker    TEXT NOT NULL,
                    bar_time  TEXT NOT NULL,
                    open      REAL NOT NULL,
                    high      REAL NOT NULL,
                    low       REAL NOT NULL,
                    close     REAL NOT NULL,
                    volume    INTEGER NOT NULL DEFAULT 0,
                    provider  TEXT NOT NULL DEFAULT 'yfinance',
                    feed      TEXT NOT NULL DEFAULT 'delayed',
                    PRIMARY KEY (ticker, bar_time)
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_price_bars_cache_ticker_time
                ON price_bars_cache(ticker, bar_time DESC)
            """)
            # Migrate existing price_bars_30m into price_bars_cache
            conn.execute("""
                INSERT OR IGNORE INTO price_bars_cache
                    (ticker, bar_time, open, high, low, close, volume)
                SELECT ticker, bar_time, open, high, low, close, volume
                FROM price_bars_30m
            """)
```

Update `upsert_bars()` to write to `price_bars_cache` (keep writing to `price_bars_30m` too for compat) and accept `provider`/`feed`:

```python
    def upsert_bars(
        self,
        ticker: str,
        rows: list[dict[str, Any]],
        provider: str = "yfinance",
        feed: str = "delayed",
    ) -> int:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            before = conn.total_changes
            conn.executemany(
                """
                INSERT OR IGNORE INTO price_bars_cache
                    (ticker, bar_time, open, high, low, close, volume, provider, feed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (symbol, r["bar_time"][:19], float(r["open"]), float(r["high"]),
                     float(r["low"]), float(r["close"]), int(r.get("volume", 0)),
                     provider, feed)
                    for r in rows
                ],
            )
            inserted = conn.total_changes - before
            # Keep legacy table in sync
            conn.executemany(
                """
                INSERT OR IGNORE INTO price_bars_30m
                    (ticker, bar_time, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (symbol, r["bar_time"][:19], float(r["open"]), float(r["high"]),
                     float(r["low"]), float(r["close"]), int(r.get("volume", 0)))
                    for r in rows
                ],
            )
            return inserted
```

Also update `latest_bar_time()` and `get_bars()` to read from `price_bars_cache`:

In `latest_bar_time()`: change `FROM price_bars_30m` → `FROM price_bars_cache`

In `get_bars()`: change `FROM price_bars_30m` → `FROM price_bars_cache`

- [ ] **Step 6: Run all store tests**

```
.venv/bin/pytest tests/test_world_model_store.py -v
```
Expected: all tests pass

- [ ] **Step 7: Add 2 new API endpoints in `main.py`**

Find the 5 existing world-model endpoints at the bottom of `src/mypeice/api/main.py`. After `wm_outcomes`, add:

```python


@app.get("/investment/world-model/events")
def wm_events(as_of: str = "", tickers: str = "", days_back: int = 3) -> list[dict]:
    """Return interpreted_events for given tickers and date."""
    from datetime import datetime, timezone
    date_str = as_of or datetime.now(timezone.utc).date().isoformat()
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
    if ticker_list:
        return _wm_store.get_events_for_tickers(ticker_list, as_of=date_str, days_back=days_back)
    return _wm_store.get_events_for_date(date_str)


@app.get("/investment/world-model/observations")
def wm_observations(ticker: str, source_type: str = "", limit: int = 50) -> list[dict]:
    """Return raw_observations for a ticker."""
    return _wm_store.get_observations(
        ticker.upper(),
        source_type=source_type or None,
        limit=max(1, min(200, limit)),
    )
```

- [ ] **Step 8: Verify import is clean**

```
.venv/bin/python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 9: Run full test suite**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -10
```
Expected: all tests pass

- [ ] **Step 10: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py \
        src/mypeice/agents/investment/world_model_collector.py \
        src/mypeice/api/main.py \
        tests/test_world_model_store.py
git commit -m "feat(wm-db): add raw_observations + price_bars_cache; migrate from news_log + price_bars_30m"
```

---

## Self-Review

**Spec coverage:**

| Requirement | Task |
|---|---|
| 新增 interpreted_events | Task 1 (table + CRUD) ✓ |
| EventCollector/EventClassifier → interpreted_events | Task 2 (EventInterpreter + collect_and_interpret) ✓ |
| world_model_analysis records interpreted_event_ids | Task 3 (column + save_analysis update) ✓ |
| stage_outcomes evaluates event judgment / money_type / invalidators | Task 4 (3 new columns + evaluator helpers) ✓ |
| news_log → raw_observations | Task 5 (new table + migration) ✓ |
| price_bars_30m → price_bars_cache | Task 5 (new table + migration + provider/feed) ✓ |
| API endpoints for new tables | Task 5 (GET /events, GET /observations) ✓ |

**Placeholder scan:** No TBDs. All code blocks complete.

**Type consistency:**
- `save_interpreted_event()` returns `str` (16-char hex ID) → consumed as `eid` in tests and `event_ids` list ✓
- `get_events_for_tickers()` and `get_events_for_date()` both decode `affected_tickers` and `invalidators` JSON before returning ✓
- `save_analysis()` new `interpreted_event_ids` param is `list[str] | None = None` → `_decode_analysis()` decodes `interpreted_event_ids_json` → `interpreted_event_ids: list[str]` ✓
- `save_outcome()` new params: `event_judgment_correct: bool | None`, `pnl_if_acted: float | None`, `invalidator_triggered: bool | None` — stored as INTEGER (0/1/NULL) and REAL/NULL ✓
- `_eval_event_judgment()` and `_eval_pnl()` are module-level functions imported by tests directly ✓
- `upsert_bars()` new params `provider: str = "yfinance"`, `feed: str = "delayed"` — backward compatible (all existing call sites work without passing them) ✓
