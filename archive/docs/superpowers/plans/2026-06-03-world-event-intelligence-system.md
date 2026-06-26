# World Event Intelligence System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transform the event system from "events are stored" to "every action is event-auditable" — each generated recommendation exposes which persisted events it consumed, whether those events are still valid, what probes are missing, and why that specific action was permitted or denied.

**Architecture:** Seven additive layers over the existing world-model DB: (1) lifecycle state on `interpreted_events` — fresh/stale/invalidated; (2) canonical ontology fields — event_family/subtype/materiality_tier/market_channel; (3) evidence package columns on `world_model_analysis` — evidence_strength/missing_probes/contra_evidence/allowed_action; (4) wire evidence package into `WeeklyPlanService` actions so every action dict carries event audit fields; (5) `sympathy_edges` table + `EarningsSympathyMapper` DB write so read-through relationships are persisted; (6) `OutcomeCalibrator` aggregation with API endpoint; (7) Dashboard Decision Audit — 4-panel layout replacing raw JSON dump. Tasks 1-3 touch only `world_model_store.py` and can run in parallel. Task 4 depends on Tasks 1+3. Tasks 5-6 are independent. Task 7 depends on Task 3+4 (endpoints already exist).

**Tech Stack:** Python 3.11+, SQLite via `InvestmentStore`, pytest, vanilla JS/CSS for dashboard. No new dependencies.

---

## Scope Note

Three independent delivery clusters if time-boxing is needed:
- **P0 Audit Core (do first):** Tasks 1 → 3 → 4 — minimal set to make every action event-auditable
- **Structural Intelligence:** Tasks 2, 5, 6 — richer event metadata, read-through graph, calibration
- **UI:** Task 7 — dashboard Decision Audit (requires Tasks 3+4 to be complete)

---

## Current State (what already exists)

- `interpreted_events` table: id, as_of, created_at, event_type, affected_tickers, direction, confidence, time_horizon, money_type, expected_mechanism, invalidators, source_title, source_url, raw_json
- `world_model_analysis` table: id, as_of, run_at, ticker, stage, confidence, decision, dominant_drivers_json, probes_json, holding_horizon, portfolio_role, interpreted_event_ids_json
- `stage_outcomes` table: id, analysis_id, evaluated_at, stage_then, stage_now, outcome, delta_price_pct, notes, event_judgment_correct, pnl_if_acted, invalidator_triggered
- `raw_observations`, `price_bars_cache` tables
- `EventInterpreter.collect_and_interpret()` — persists events, returns event_ids
- API: `/investment/world-model/analyses`, `/investment/world-model/events`, `/investment/world-model/outcomes`, `/investment/world-model/observations` — all exist
- `WeeklyPlanService.__init__()` does NOT accept `wm_store` yet

---

## File Map

**New files:**
- `src/mypeice/agents/investment/event_lifecycle.py` — lifecycle manager: stale/invalidate events
- `src/mypeice/agents/investment/outcome_calibrator.py` — hit-rate stats by decision type
- `tests/test_event_lifecycle.py`
- `tests/test_outcome_calibrator.py`

**Modified files:**
- `src/mypeice/agents/investment/world_model_store.py` — lifecycle columns, ontology columns, evidence columns, sympathy_edges table, active-events query, new API queries
- `src/mypeice/agents/investment/event_interpreter.py` — derive ontology fields (event_family, subtype, materiality_tier, market_channel)
- `src/mypeice/agents/investment/earnings_sympathy_mapper.py` — persist sympathy edges to DB in `map_earnings_event()`
- `src/mypeice/agents/investment/weekly_plan.py` — add `wm_store` param, `_build_evidence_package()` helper, attach evidence package to every action
- `src/mypeice/api/main.py` — 3 new endpoints: `/active-events`, `/sympathy-edges`, `/calibration`
- `src/mypeice/web/index.html` — Decision Audit section markup
- `src/mypeice/web/static/dashboard.js` — 4-panel Decision Audit JS
- `src/mypeice/web/static/dashboard.css` — 4-panel styles
- `tests/test_world_model_store.py` — new tests appended
- `tests/test_weekly_plan.py` — evidence package field assertions
- `tests/test_event_interpreter.py` — ontology field assertions

---

## Task 1: Event Lifecycle — `lifecycle_state`, `expires_at`, `invalidated_at` on `interpreted_events`

**Files:**
- Create: `src/mypeice/agents/investment/event_lifecycle.py`
- Create: `tests/test_event_lifecycle.py`
- Modify: `src/mypeice/agents/investment/world_model_store.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_event_lifecycle.py
from __future__ import annotations
import pathlib, tempfile
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.event_lifecycle import (
    EventLifecycleManager,
    _compute_expires_at,
    _compute_half_life,
)


def _wm() -> WorldModelStore:
    d = tempfile.mkdtemp()
    return WorldModelStore(store=InvestmentStore(db_path=pathlib.Path(d) / "t.db"))


def test_compute_expires_at_intraday() -> None:
    assert _compute_expires_at("2026-06-03", "intraday") == "2026-06-04"

def test_compute_expires_at_1_2d() -> None:
    assert _compute_expires_at("2026-06-03", "1-2d") == "2026-06-05"

def test_compute_expires_at_1_2w() -> None:
    assert _compute_expires_at("2026-06-03", "1-2w") == "2026-06-17"

def test_compute_expires_at_1_3m() -> None:
    assert _compute_expires_at("2026-06-03", "1-3m") == "2026-09-01"

def test_compute_half_life_intraday() -> None:
    assert _compute_half_life("intraday") == 0.5

def test_compute_half_life_1_2d() -> None:
    assert _compute_half_life("1-2d") == 2.0

def test_compute_half_life_1_2w() -> None:
    assert _compute_half_life("1-2w") == 7.0

def test_compute_half_life_1_3m() -> None:
    assert _compute_half_life("1-3m") == 21.0


def test_saved_event_has_lifecycle_fields() -> None:
    wm = _wm()
    eid, _ = wm.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    events = wm.get_events_for_date("2026-06-03")
    assert len(events) == 1
    ev = events[0]
    assert ev["lifecycle_state"] == "fresh"
    assert ev["expires_at"] == "2026-06-05"
    assert abs(ev["half_life_days"] - 2.0) < 0.01
    assert ev["invalidated_at"] is None
    assert ev["invalidated_by_event_id"] is None


def test_mark_stale_events_updates_state() -> None:
    wm = _wm()
    wm.save_interpreted_event(
        as_of="2026-06-01", event_type="earnings", affected_tickers=["AAPL"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="AAPL beats", source_url="", raw_json={},
    )
    mgr = EventLifecycleManager(wm)
    count = mgr.mark_stale_events(as_of="2026-06-05")
    assert count >= 1
    events = wm.get_events_for_date("2026-06-01")
    assert events[0]["lifecycle_state"] == "stale"


def test_invalidate_event() -> None:
    wm = _wm()
    eid1, _ = wm.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["TSLA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="TSLA beats", source_url="", raw_json={},
    )
    eid2, _ = wm.save_interpreted_event(
        as_of="2026-06-04", event_type="earnings", affected_tickers=["TSLA"],
        direction="bearish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_down",
        invalidators=[], source_title="TSLA guidance cut", source_url="", raw_json={},
    )
    mgr = EventLifecycleManager(wm)
    mgr.invalidate_event(eid1, invalidated_by=eid2, as_of="2026-06-04")
    events = wm.get_events_for_date("2026-06-03")
    ev = events[0]
    assert ev["lifecycle_state"] == "invalidated"
    assert ev["invalidated_at"] is not None
    assert ev["invalidated_by_event_id"] == eid2


def test_get_active_events_excludes_stale() -> None:
    wm = _wm()
    wm.save_interpreted_event(
        as_of="2026-06-01", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="drift_down",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    wm.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["QQQ"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="Tech beats", source_url="", raw_json={},
    )
    mgr = EventLifecycleManager(wm)
    mgr.mark_stale_events(as_of="2026-06-05")
    active = wm.get_active_events_for_tickers(["QQQ"], as_of="2026-06-05")
    assert len(active) == 1
    assert active[0]["as_of"] == "2026-06-03"
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_event_lifecycle.py -v 2>&1 | head -15
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.event_lifecycle'`

- [ ] **Step 3: Add lifecycle columns to `world_model_store.py` schema**

In `_ensure_schema()`, after the line that creates `idx_interp_events_as_of`, add this migration block:

```python
            # Migrate: add lifecycle columns to interpreted_events
            for col_def in [
                "lifecycle_state TEXT NOT NULL DEFAULT 'fresh'",
                "expires_at TEXT",
                "half_life_days REAL NOT NULL DEFAULT 2.0",
                "invalidated_at TEXT",
                "invalidated_by_event_id TEXT",
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE interpreted_events ADD COLUMN {col_def}"
                    )
                except Exception:
                    pass  # column already exists
```

Also update the `CREATE TABLE IF NOT EXISTS interpreted_events` DDL block (so fresh DBs get them on first run). After `raw_json TEXT NOT NULL DEFAULT '{}'`, append:

```sql
                    lifecycle_state         TEXT NOT NULL DEFAULT 'fresh',
                    expires_at              TEXT,
                    half_life_days          REAL NOT NULL DEFAULT 2.0,
                    invalidated_at          TEXT,
                    invalidated_by_event_id TEXT
```

- [ ] **Step 4: Update `save_interpreted_event()` to write lifecycle fields**

In `world_model_store.py`, replace the existing `save_interpreted_event()` body with:

```python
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
    ) -> tuple[str, bool]:
        from mypeice.agents.investment.event_lifecycle import (
            _compute_expires_at,
            _compute_half_life,
        )
        affected_tickers = [t.upper() for t in affected_tickers]
        key = f"{','.join(sorted(affected_tickers))}|{event_type}|{as_of}|{direction}"
        event_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        created_at = datetime.now(timezone.utc).isoformat()
        expires_at = _compute_expires_at(as_of, time_horizon)
        half_life = _compute_half_life(time_horizon)
        with self.store.connect() as conn:
            before = conn.total_changes
            conn.execute(
                """
                INSERT OR IGNORE INTO interpreted_events
                    (id, as_of, created_at, event_type, affected_tickers,
                     direction, confidence, time_horizon, money_type,
                     expected_mechanism, invalidators, source_title, source_url,
                     raw_json, lifecycle_state, expires_at, half_life_days)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'fresh', ?, ?)
                """,
                (
                    event_id, as_of, created_at, event_type,
                    json.dumps(sorted(affected_tickers)),
                    direction, confidence, time_horizon, money_type,
                    expected_mechanism, json.dumps(invalidators),
                    source_title, source_url, json.dumps(raw_json, default=str),
                    expires_at, half_life,
                ),
            )
            was_inserted = conn.total_changes > before
        return event_id, was_inserted
```

- [ ] **Step 5: Update `get_events_for_date()` and `get_events_for_tickers()` to include lifecycle columns**

In both methods, extend the SELECT list to:

```sql
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url,
                       lifecycle_state, expires_at, half_life_days,
                       invalidated_at, invalidated_by_event_id
```

- [ ] **Step 6: Add lifecycle management methods to `WorldModelStore`**

After `get_events_for_date()`, add:

```python
    def get_active_events_for_tickers(
        self,
        tickers: list[str],
        *,
        as_of: str,
        days_back: int = 7,
    ) -> list[dict[str, Any]]:
        """Return only fresh/active (non-stale, non-invalidated) events."""
        since = (date.fromisoformat(as_of) - timedelta(days=days_back)).isoformat()
        upper = [t.upper() for t in tickers]
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url,
                       lifecycle_state, expires_at, half_life_days,
                       invalidated_at, invalidated_by_event_id
                FROM interpreted_events
                WHERE as_of >= ? AND as_of <= ?
                  AND lifecycle_state NOT IN ('stale', 'invalidated')
                ORDER BY as_of DESC, created_at DESC
                """,
                (since, as_of),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d["affected_tickers"])
            d["invalidators"] = json.loads(d["invalidators"])
            if any(t in d["affected_tickers"] for t in upper):
                result.append(d)
        return result

    def get_expired_event_ids(self, *, as_of: str) -> list[str]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id FROM interpreted_events
                WHERE expires_at < ? AND lifecycle_state = 'fresh'
                """,
                (as_of,),
            ).fetchall()
        return [r[0] for r in rows]

    def update_event_lifecycle(
        self,
        event_id: str,
        *,
        lifecycle_state: str,
        invalidated_at: str | None = None,
        invalidated_by_event_id: str | None = None,
    ) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                UPDATE interpreted_events
                SET lifecycle_state = ?,
                    invalidated_at = ?,
                    invalidated_by_event_id = ?
                WHERE id = ?
                """,
                (lifecycle_state, invalidated_at, invalidated_by_event_id, event_id),
            )
```

- [ ] **Step 7: Implement `event_lifecycle.py`**

```python
# src/mypeice/agents/investment/event_lifecycle.py
from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mypeice.agents.investment.world_model_store import WorldModelStore


_HORIZON_EXPIRE_DAYS: dict[str, int] = {
    "intraday": 1,
    "1-2d": 2,
    "1-2w": 14,
    "1-3m": 90,
}

_HORIZON_HALF_LIFE: dict[str, float] = {
    "intraday": 0.5,
    "1-2d": 2.0,
    "1-2w": 7.0,
    "1-3m": 21.0,
}


def _compute_expires_at(as_of: str, time_horizon: str) -> str:
    days = _HORIZON_EXPIRE_DAYS.get(time_horizon, 2)
    return (date.fromisoformat(as_of) + timedelta(days=days)).isoformat()


def _compute_half_life(time_horizon: str) -> float:
    return _HORIZON_HALF_LIFE.get(time_horizon, 2.0)


class EventLifecycleManager:
    """Manages the lifecycle state of interpreted_events.

    Stale: event's expires_at has passed.
    Invalidated: a newer contradictory event explicitly overwrites this one.
    """

    def __init__(self, wm_store: WorldModelStore) -> None:
        self._store = wm_store

    def mark_stale_events(self, *, as_of: str) -> int:
        """Mark all expired events as stale. Returns count updated."""
        event_ids = self._store.get_expired_event_ids(as_of=as_of)
        for eid in event_ids:
            self._store.update_event_lifecycle(eid, lifecycle_state="stale")
        return len(event_ids)

    def invalidate_event(
        self,
        event_id: str,
        *,
        invalidated_by: str,
        as_of: str,
    ) -> None:
        """Mark an event as invalidated by a newer contradictory event."""
        from datetime import datetime, timezone
        self._store.update_event_lifecycle(
            event_id,
            lifecycle_state="invalidated",
            invalidated_at=datetime.now(timezone.utc).isoformat(),
            invalidated_by_event_id=invalidated_by,
        )
```

- [ ] **Step 8: Run all lifecycle tests**

```
.venv/bin/pytest tests/test_event_lifecycle.py -v
```
Expected: all 13 tests pass

- [ ] **Step 9: Run full store + interpreter test suites to confirm no regressions**

```
.venv/bin/pytest tests/test_world_model_store.py tests/test_event_interpreter.py -v 2>&1 | tail -5
```
Expected: all pass

- [ ] **Step 10: Commit**

```bash
git add src/mypeice/agents/investment/event_lifecycle.py \
        src/mypeice/agents/investment/world_model_store.py \
        tests/test_event_lifecycle.py
git commit -m "feat(weis): event lifecycle — lifecycle_state/expires_at/half_life_days/invalidated_at on interpreted_events"
```

---

## Task 2: Canonical Ontology — `event_family`, `event_subtype`, `materiality_tier`, `market_channel`

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `src/mypeice/agents/investment/event_interpreter.py`
- Modify: `tests/test_event_interpreter.py` (append)

- [ ] **Step 1: Append failing tests to `tests/test_event_interpreter.py`**

```python
# append to tests/test_event_interpreter.py

from mypeice.agents.investment.event_interpreter import (
    _derive_event_family,
    _derive_event_subtype,
    _derive_materiality_tier,
    _derive_market_channel,
)


def test_derive_event_family_earnings() -> None:
    assert _derive_event_family("earnings") == "corporate"

def test_derive_event_family_macro_rates() -> None:
    assert _derive_event_family("macro_rates") == "macro"

def test_derive_event_family_analyst_rating() -> None:
    assert _derive_event_family("analyst_rating") == "analyst"

def test_derive_event_family_regulation() -> None:
    assert _derive_event_family("regulation") == "regulatory"

def test_derive_event_subtype_earnings_bullish() -> None:
    assert _derive_event_subtype("earnings", "bullish") == "earnings.beat_and_raise"

def test_derive_event_subtype_earnings_bearish() -> None:
    assert _derive_event_subtype("earnings", "bearish") == "earnings.miss_or_cut"

def test_derive_event_subtype_analyst_rating_bullish() -> None:
    assert _derive_event_subtype("analyst_rating", "bullish") == "analyst.rating_upgrade"

def test_derive_materiality_tier_earnings() -> None:
    assert _derive_materiality_tier("earnings") == "tier1"

def test_derive_materiality_tier_analyst_rating() -> None:
    assert _derive_materiality_tier("analyst_rating") == "tier2"

def test_derive_materiality_tier_general_news() -> None:
    assert _derive_materiality_tier("general_news") == "tier3"

def test_derive_market_channel_earnings() -> None:
    assert _derive_market_channel("earnings") == "price"

def test_derive_market_channel_insider_trade() -> None:
    assert _derive_market_channel("insider_trade") == "flow"

def test_collect_and_interpret_events_have_ontology_fields() -> None:
    interp, wm_store = _interp()
    interp.collect_and_interpret(as_of="2026-06-03")
    events = wm_store.get_events_for_date("2026-06-03")
    assert len(events) >= 1
    ev = events[0]
    assert ev["event_family"] in ("corporate", "analyst", "macro", "regulatory", "technical")
    assert ev["materiality_tier"] in ("tier1", "tier2", "tier3")
    assert ev["market_channel"] in ("price", "flow", "options", "volume")
    assert ev["event_subtype"] != ""
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_event_interpreter.py -k "family or subtype or materiality or channel or ontology" -v 2>&1 | head -15
```
Expected: `ImportError: cannot import name '_derive_event_family'`

- [ ] **Step 3: Add ontology migration to `world_model_store.py` `_ensure_schema()`**

After the lifecycle migration block, add:

```python
            for col_def in [
                "event_family TEXT NOT NULL DEFAULT 'corporate'",
                "event_subtype TEXT NOT NULL DEFAULT ''",
                "materiality_tier TEXT NOT NULL DEFAULT 'tier2'",
                "market_channel TEXT NOT NULL DEFAULT 'price'",
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE interpreted_events ADD COLUMN {col_def}"
                    )
                except Exception:
                    pass
```

Also update the `CREATE TABLE IF NOT EXISTS interpreted_events` DDL to include these four columns (for fresh DBs) after `invalidated_by_event_id TEXT`:

```sql
                    event_family    TEXT NOT NULL DEFAULT 'corporate',
                    event_subtype   TEXT NOT NULL DEFAULT '',
                    materiality_tier TEXT NOT NULL DEFAULT 'tier2',
                    market_channel  TEXT NOT NULL DEFAULT 'price'
```

Update `save_interpreted_event()` signature to accept the four new optional params and INSERT them:

```python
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
        event_family: str = "corporate",
        event_subtype: str = "",
        materiality_tier: str = "tier2",
        market_channel: str = "price",
    ) -> tuple[str, bool]:
```

In the INSERT statement, add these four params at the end of the column list and values:

```python
                INSERT OR IGNORE INTO interpreted_events
                    (id, as_of, created_at, event_type, affected_tickers,
                     direction, confidence, time_horizon, money_type,
                     expected_mechanism, invalidators, source_title, source_url,
                     raw_json, lifecycle_state, expires_at, half_life_days,
                     event_family, event_subtype, materiality_tier, market_channel)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'fresh', ?, ?, ?, ?, ?, ?)
```

And add `event_family, event_subtype, materiality_tier, market_channel` to the values tuple after `half_life`.

Update the SELECT lists in `get_events_for_date()`, `get_events_for_tickers()`, and `get_active_events_for_tickers()` to include all four columns.

- [ ] **Step 4: Add ontology derivation helpers to `event_interpreter.py`**

Add these functions and maps after the existing `_derive_invalidators` function:

```python
_FAMILY_MAP: dict[str, str] = {
    "earnings": "corporate",
    "sec_filing": "corporate",
    "product_launch": "corporate",
    "insider_trade": "corporate",
    "competition": "corporate",
    "supply_chain": "corporate",
    "analyst_price_target": "analyst",
    "analyst_rating": "analyst",
    "valuation": "analyst",
    "macro_rates": "macro",
    "macro_inflation": "macro",
    "macro_jobs": "macro",
    "regulation": "regulatory",
    "litigation": "regulatory",
    "short_pressure": "technical",
    "general_news": "corporate",
}

_SUBTYPE_MAP: dict[tuple[str, str], str] = {
    ("earnings", "bullish"): "earnings.beat_and_raise",
    ("earnings", "bearish"): "earnings.miss_or_cut",
    ("earnings", "neutral"): "earnings.in_line",
    ("analyst_rating", "bullish"): "analyst.rating_upgrade",
    ("analyst_rating", "bearish"): "analyst.rating_downgrade",
    ("analyst_price_target", "bullish"): "analyst.pt_raise",
    ("analyst_price_target", "bearish"): "analyst.pt_cut",
    ("macro_rates", "bullish"): "macro.rate_cut_expectation",
    ("macro_rates", "bearish"): "macro.rate_hike_or_hold",
    ("regulation", "bearish"): "regulatory.restriction_or_ban",
    ("regulation", "bullish"): "regulatory.restriction_lifted",
    ("insider_trade", "bullish"): "insider.buy",
    ("insider_trade", "bearish"): "insider.sell",
    ("sec_filing", "neutral"): "sec.routine_filing",
}

_MATERIALITY_MAP: dict[str, str] = {
    "earnings": "tier1",
    "macro_rates": "tier1",
    "macro_inflation": "tier1",
    "macro_jobs": "tier1",
    "regulation": "tier1",
    "analyst_rating": "tier2",
    "analyst_price_target": "tier2",
    "insider_trade": "tier2",
    "product_launch": "tier2",
    "sec_filing": "tier2",
    "litigation": "tier2",
    "supply_chain": "tier2",
    "competition": "tier2",
    "short_pressure": "tier2",
    "valuation": "tier3",
    "general_news": "tier3",
}

_CHANNEL_MAP: dict[str, str] = {
    "earnings": "price",
    "analyst_rating": "price",
    "analyst_price_target": "price",
    "macro_rates": "price",
    "macro_inflation": "price",
    "macro_jobs": "price",
    "regulation": "price",
    "litigation": "price",
    "insider_trade": "flow",
    "sec_filing": "flow",
    "short_pressure": "volume",
    "product_launch": "price",
    "competition": "price",
    "supply_chain": "price",
    "valuation": "options",
    "general_news": "price",
}


def _derive_event_family(event_type: str) -> str:
    return _FAMILY_MAP.get(event_type, "corporate")


def _derive_event_subtype(event_type: str, direction: str) -> str:
    return _SUBTYPE_MAP.get((event_type, direction), f"{event_type}.{direction}")


def _derive_materiality_tier(event_type: str) -> str:
    return _MATERIALITY_MAP.get(event_type, "tier2")


def _derive_market_channel(event_type: str) -> str:
    return _CHANNEL_MAP.get(event_type, "price")
```

- [ ] **Step 5: Wire ontology fields into `EventInterpreter.collect_and_interpret()`**

In `collect_and_interpret()`, update the `save_interpreted_event()` call to pass ontology fields:

```python
            eid, _ = self.wm_store.save_interpreted_event(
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
                event_family=_derive_event_family(event_type),
                event_subtype=_derive_event_subtype(event_type, direction),
                materiality_tier=_derive_materiality_tier(event_type),
                market_channel=_derive_market_channel(event_type),
            )
```

- [ ] **Step 6: Run tests**

```
.venv/bin/pytest tests/test_event_interpreter.py tests/test_world_model_store.py -v 2>&1 | tail -8
```
Expected: all pass (13 new ontology tests + all existing)

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py \
        src/mypeice/agents/investment/event_interpreter.py \
        tests/test_event_interpreter.py
git commit -m "feat(weis): canonical ontology — event_family/subtype/materiality_tier/market_channel on interpreted_events"
```

---

## Task 3: Evidence Package on `world_model_analysis` — `evidence_strength`, `missing_probes`, `contra_evidence`, `allowed_action`

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `tests/test_world_model_store.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_world_model_store.py


# ── world_model_analysis: evidence package ──────────────────────────────────

def test_save_analysis_with_evidence_package() -> None:
    s = _store()
    eid, _ = s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    s.save_analysis(
        ticker="NVDA", as_of="2026-06-03", stage="anticipation",
        confidence=0.8, decision="add_small",
        dominant_drivers=["pre_event_window"], probes={},
        holding_horizon="swing_core", portfolio_role="core",
        interpreted_event_ids=[eid],
        evidence_strength="strong",
        missing_probes=["options_expected_move", "capital_flow"],
        contra_evidence=["macro_headwind_rate_hike"],
        allowed_action="add_small",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    row = rows[0]
    assert row["evidence_strength"] == "strong"
    assert row["missing_probes"] == ["options_expected_move", "capital_flow"]
    assert row["contra_evidence"] == ["macro_headwind_rate_hike"]
    assert row["allowed_action"] == "add_small"


def test_save_analysis_evidence_defaults() -> None:
    s = _store()
    s.save_analysis(
        ticker="MSFT", as_of="2026-06-03", stage="neutral",
        confidence=0.5, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    row = rows[0]
    assert row["evidence_strength"] == "insufficient"
    assert row["missing_probes"] == []
    assert row["contra_evidence"] == []
    assert row["allowed_action"] == "validate_first"


def test_get_unscored_analyses_includes_evidence_fields() -> None:
    s = _store()
    s.save_analysis(
        ticker="AAPL", as_of="2026-06-02", stage="confirmation",
        confidence=0.7, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
        evidence_strength="moderate",
        allowed_action="hold",
    )
    unscored = s.get_unscored_analyses(before_date="2026-06-04")
    assert len(unscored) == 1
    assert unscored[0]["evidence_strength"] == "moderate"
    assert unscored[0]["allowed_action"] == "hold"
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_world_model_store.py -k "evidence_package or evidence_defaults or evidence_fields" -v 2>&1 | head -15
```
Expected: `TypeError: save_analysis() got an unexpected keyword argument 'evidence_strength'`

- [ ] **Step 3: Add evidence package columns to `_ensure_schema()`**

After the lifecycle migration block, add:

```python
            for col_def in [
                "evidence_strength TEXT NOT NULL DEFAULT 'insufficient'",
                "missing_probes_ep_json TEXT NOT NULL DEFAULT '[]'",
                "contra_evidence_json TEXT NOT NULL DEFAULT '[]'",
                "allowed_action TEXT NOT NULL DEFAULT 'validate_first'",
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE world_model_analysis ADD COLUMN {col_def}"
                    )
                except Exception:
                    pass
```

Also update the `CREATE TABLE IF NOT EXISTS world_model_analysis` DDL to include these four columns after `interpreted_event_ids_json TEXT NOT NULL DEFAULT '[]'`:

```sql
                    evidence_strength      TEXT NOT NULL DEFAULT 'insufficient',
                    missing_probes_ep_json TEXT NOT NULL DEFAULT '[]',
                    contra_evidence_json   TEXT NOT NULL DEFAULT '[]',
                    allowed_action         TEXT NOT NULL DEFAULT 'validate_first'
```

- [ ] **Step 4: Update `save_analysis()` to accept and persist evidence package**

Replace the existing `save_analysis()` with:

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
        evidence_strength: str = "insufficient",
        missing_probes: list[str] | None = None,
        contra_evidence: list[str] | None = None,
        allowed_action: str = "validate_first",
    ) -> str:
        run_at = datetime.now(timezone.utc).isoformat()
        ts = (
            run_at.replace(":", "")
            .replace("-", "")
            .replace(".", "")
            .replace("+", "")
            .replace("Z", "")
        )[9:15]
        analysis_id = f"{as_of}_{ts}_{ticker.upper()}"
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO world_model_analysis
                    (id, as_of, run_at, ticker, stage, confidence, decision,
                     dominant_drivers_json, probes_json, holding_horizon, portfolio_role,
                     interpreted_event_ids_json, evidence_strength,
                     missing_probes_ep_json, contra_evidence_json, allowed_action)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id, as_of, run_at, ticker.upper(), stage,
                    float(confidence), decision,
                    json.dumps(dominant_drivers, default=str),
                    json.dumps(probes, default=str),
                    holding_horizon, portfolio_role,
                    json.dumps(interpreted_event_ids or []),
                    evidence_strength,
                    json.dumps(missing_probes or []),
                    json.dumps(contra_evidence or []),
                    allowed_action,
                ),
            )
        return analysis_id
```

- [ ] **Step 5: Update `_decode_analysis()` to decode the two new JSON fields**

Replace `_decode_analysis()` with:

```python
def _decode_analysis(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "dominant_drivers": json.loads(row.pop("dominant_drivers_json", "[]")),
        "probes": json.loads(row.pop("probes_json", "{}")),
        "interpreted_event_ids": json.loads(row.pop("interpreted_event_ids_json", "[]")),
        "missing_probes": json.loads(row.pop("missing_probes_ep_json", "[]")),
        "contra_evidence": json.loads(row.pop("contra_evidence_json", "[]")),
    }
```

- [ ] **Step 6: Update SELECT lists in `get_analyses_for_date()` and `get_unscored_analyses()`**

In `get_analyses_for_date()`, change the SELECT to:

```sql
                SELECT id, as_of, run_at, ticker, stage, confidence, decision,
                       dominant_drivers_json, probes_json, holding_horizon, portfolio_role,
                       interpreted_event_ids_json, evidence_strength,
                       missing_probes_ep_json, contra_evidence_json, allowed_action
                FROM world_model_analysis
```

In `get_unscored_analyses()`, change the SELECT to:

```sql
                SELECT a.id, a.as_of, a.run_at, a.ticker, a.stage, a.confidence,
                       a.decision, a.dominant_drivers_json, a.probes_json,
                       a.holding_horizon, a.portfolio_role, a.interpreted_event_ids_json,
                       a.evidence_strength, a.missing_probes_ep_json,
                       a.contra_evidence_json, a.allowed_action
                FROM world_model_analysis a
```

- [ ] **Step 7: Run all store tests**

```
.venv/bin/pytest tests/test_world_model_store.py -v 2>&1 | tail -8
```
Expected: all tests pass (including 3 new evidence package tests)

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py tests/test_world_model_store.py
git commit -m "feat(weis): evidence package on world_model_analysis — evidence_strength/missing_probes/contra_evidence/allowed_action"
```

---

## Task 4: Evidence Package Wiring (P0-App) — Every action in `weekly_plan` carries event audit fields

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py`
- Modify: `tests/test_weekly_plan.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_weekly_plan.py


def _make_weekly_service_with_wm(wm_store=None):
    """Build a WeeklyPlanService with an optional wm_store for evidence package tests."""
    from mypeice.agents.investment.allocation import AllocationService
    from mypeice.agents.investment.weekly_plan import WeeklyPlanService
    return WeeklyPlanService(
        portfolio_service=StubPortfolioService(),
        allocation_service=AllocationService(price_service=StubPriceService()),
        price_service=StubPriceService(),
        broker_agent=StubBrokerAgent(),
        gem_service=StubGemService(),
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),
        world_model_context_provider=StubWorldModelContextProvider(),
        market_interpretation_provider=StubMarketInterpretationProvider(),
        wm_store=wm_store,
    )


def test_actions_include_evidence_package_fields() -> None:
    """Each action dict must carry event_ids_used, evidence_strength, allowed_action."""
    svc = _make_weekly_service_with_wm(wm_store=None)
    plan = svc.generate(refresh_prices=False)
    action_items = plan["actions"].get("action_items", [])
    for action in action_items:
        assert "event_ids_used" in action, f"Missing event_ids_used: {action}"
        assert "evidence_strength" in action, f"Missing evidence_strength: {action}"
        assert "allowed_action" in action, f"Missing allowed_action: {action}"


def test_no_wm_store_yields_validate_first() -> None:
    """With no wm_store, every action defaults to validate_first / insufficient."""
    svc = _make_weekly_service_with_wm(wm_store=None)
    plan = svc.generate(refresh_prices=False)
    action_items = plan["actions"].get("action_items", [])
    for action in action_items:
        assert action["event_ids_used"] == []
        assert action["evidence_strength"] == "insufficient"
        assert action["allowed_action"] == "validate_first"
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_weekly_plan.py -k "evidence_package or validate_first" -v 2>&1 | head -15
```
Expected: `TypeError: WeeklyPlanService.__init__() got an unexpected keyword argument 'wm_store'`

- [ ] **Step 3: Add `wm_store` param to `WeeklyPlanService.__init__()`**

In `src/mypeice/agents/investment/weekly_plan.py`, find the `__init__` method of `WeeklyPlanService`. Add `wm_store: Any | None = None` to the param list and `self._wm_store = wm_store` to the body:

```python
    def __init__(
        self,
        *,
        portfolio_service: PortfolioService,
        allocation_service: AllocationService,
        price_service: PriceService,
        broker_agent: BrokerIntegrationAgent,
        gem_service: GemBacktestService,
        dynamic_core_selector: DynamicCoreSelector | None = None,
        discovery_service: MarketDiscoveryService | None = None,
        small_cap_service: SmallCapResearchService | None = None,
        exit_plan_service: ExitPlanService | None = None,
        journal_service: JournalService | None = None,
        entry_timing_service: Any | None = None,
        world_model_context_provider: Any | None = None,
        market_interpretation_provider: Any | None = None,
        wm_store: Any | None = None,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.allocation_service = allocation_service
        self.price_service = price_service
        self.broker_agent = broker_agent
        self.gem_service = gem_service
        self.dynamic_core_selector = dynamic_core_selector
        self.discovery_service = discovery_service
        self.small_cap_service = small_cap_service
        self.exit_plan_service = exit_plan_service
        self.journal_service = journal_service
        self.world_model_context_provider = world_model_context_provider
        self._exit_plan_svc = exit_plan_service or NoOpExitPlanService()
        self._journal_svc = journal_service or NoOpJournalService()
        self._entry_timing_svc = entry_timing_service
        self.market_interpretation_provider = market_interpretation_provider
        self._wm_store = wm_store
```

- [ ] **Step 4: Add `_build_evidence_package()` helper to `weekly_plan.py`**

Add this module-level function near `_active_evidence_profile` (around line 1531):

```python
def _build_evidence_package(
    ticker: str,
    wm_store: Any,
    as_of: str,
) -> dict[str, Any]:
    """Return event audit fields for an action. Safe default when wm_store is None."""
    _EMPTY = {
        "event_ids_used": [],
        "evidence_strength": "insufficient",
        "missing_probes": [],
        "allowed_action": "validate_first",
    }
    if wm_store is None:
        return _EMPTY
    try:
        events = wm_store.get_active_events_for_tickers([ticker], as_of=as_of)
    except Exception:
        return _EMPTY
    if not events:
        return {**_EMPTY, "missing_probes": ["any_interpreted_event"]}
    event_ids = [ev["id"] for ev in events]
    tiers = [ev.get("materiality_tier", "tier3") for ev in events]
    tier1 = tiers.count("tier1")
    tier2 = tiers.count("tier2")
    if tier1 >= 1:
        strength = "strong"
    elif tier2 >= 2 or (tier2 >= 1 and len(tiers) >= 3):
        strength = "moderate"
    elif tier2 >= 1 or len(tiers) >= 2:
        strength = "weak"
    else:
        strength = "insufficient"
    channels = {ev.get("market_channel", "price") for ev in events}
    missing = []
    if "flow" not in channels:
        missing.append("capital_flow")
    if "options" not in channels:
        missing.append("options_expected_move")
    allowed = {"strong": "add_small", "moderate": "add_small", "weak": "validate_first"}.get(
        strength, "validate_first"
    )
    return {
        "event_ids_used": event_ids,
        "evidence_strength": strength,
        "missing_probes": missing,
        "allowed_action": allowed,
    }
```

- [ ] **Step 5: Wire `_build_evidence_package()` into `_build_actions()`**

In `_build_actions()`, at the top of the method body, add:

```python
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).date().isoformat()
```

Then, for every `actions.append(action)` call that builds a buy or watch action from the `buy_plan` loop (around lines 1278-1310), attach the evidence package before appending:

```python
                pkg = _build_evidence_package(ticker_upper, self._wm_store, today)
                action.update(pkg)
                actions.append(action)
```

Do the same for gem candidate actions (around lines 1340-1365).

For watch-only rows (where entry_status leads to a watch/validate action), apply the same pattern.

- [ ] **Step 6: Run tests**

```
.venv/bin/pytest tests/test_weekly_plan.py -v 2>&1 | tail -8
```
Expected: all pass including 2 new evidence package tests

- [ ] **Step 7: Run full test suite**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -8
```
Expected: all pass

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py tests/test_weekly_plan.py
git commit -m "feat(weis): wire evidence package into weekly_plan actions — event_ids_used/evidence_strength/allowed_action"
```

---

## Task 5: Read-through Graph — `sympathy_edges` table + `EarningsSympathyMapper` writes to DB

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Modify: `src/mypeice/agents/investment/earnings_sympathy_mapper.py`
- Modify: `src/mypeice/api/main.py`
- Modify: `tests/test_world_model_store.py` (append)

- [ ] **Step 1: Append failing store tests**

```python
# append to tests/test_world_model_store.py


# ── sympathy_edges ───────────────────────────────────────────────────────────

def test_save_sympathy_edge_stores_row() -> None:
    s = _store()
    eid = s.save_sympathy_edge(
        source_ticker="AVGO", affected_ticker="MRVL",
        mechanism="custom_silicon_and_networking_peer", confidence=0.92,
        as_of="2026-06-03", directness_score=0.92,
        themes=["ai_custom_silicon", "networking"],
        read_through="Direct read-through from AVGO custom AI silicon demand.",
        source_event_id=None,
    )
    assert isinstance(eid, str) and len(eid) == 16


def test_save_sympathy_edge_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        source_ticker="AVGO", affected_ticker="CRDO",
        mechanism="ai_connectivity_peer", confidence=0.86, as_of="2026-06-03",
        directness_score=0.86, themes=["networking"],
        read_through="High-beta AI connectivity peer.", source_event_id=None,
    )
    id1 = s.save_sympathy_edge(**kwargs)
    id2 = s.save_sympathy_edge(**kwargs)
    assert id1 == id2
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM sympathy_edges").fetchone()[0]
    assert count == 1


def test_get_sympathy_edges_returns_affected_tickers() -> None:
    s = _store()
    for affected, mechanism in [("MRVL", "custom_silicon_peer"), ("CRDO", "connectivity_peer")]:
        s.save_sympathy_edge(
            source_ticker="AVGO", affected_ticker=affected,
            mechanism=mechanism, confidence=0.85, as_of="2026-06-03",
            directness_score=0.85, themes=["networking"],
            read_through=f"{affected} read-through", source_event_id=None,
        )
    edges = s.get_sympathy_edges("AVGO", as_of="2026-06-03")
    assert len(edges) == 2
    affected_set = {e["affected_ticker"] for e in edges}
    assert "MRVL" in affected_set and "CRDO" in affected_set
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_world_model_store.py -k "sympathy_edge" -v 2>&1 | head -15
```
Expected: `AttributeError: 'WorldModelStore' object has no attribute 'save_sympathy_edge'`

- [ ] **Step 3: Add `sympathy_edges` table to `_ensure_schema()`**

After the `price_bars_cache` migration block:

```python
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sympathy_edges (
                    id               TEXT PRIMARY KEY,
                    source_ticker    TEXT NOT NULL,
                    affected_ticker  TEXT NOT NULL,
                    mechanism        TEXT NOT NULL DEFAULT '',
                    confidence       REAL NOT NULL DEFAULT 0.5,
                    directness_score REAL NOT NULL DEFAULT 0.5,
                    themes_json      TEXT NOT NULL DEFAULT '[]',
                    read_through     TEXT NOT NULL DEFAULT '',
                    source_event_id  TEXT,
                    as_of            TEXT NOT NULL,
                    created_at       TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_sympathy_edges_source_date
                ON sympathy_edges(source_ticker, as_of DESC)
            """)
```

- [ ] **Step 4: Add `save_sympathy_edge()` and `get_sympathy_edges()` methods**

Add after the `get_active_events_for_tickers()` method:

```python
    # ── sympathy_edges ────────────────────────────────────────────────────────

    def save_sympathy_edge(
        self,
        *,
        source_ticker: str,
        affected_ticker: str,
        mechanism: str,
        confidence: float,
        as_of: str,
        directness_score: float,
        themes: list[str],
        read_through: str,
        source_event_id: str | None,
    ) -> str:
        key = f"{source_ticker.upper()}|{affected_ticker.upper()}|{mechanism}|{as_of}"
        edge_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO sympathy_edges
                    (id, source_ticker, affected_ticker, mechanism, confidence,
                     directness_score, themes_json, read_through,
                     source_event_id, as_of, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edge_id, source_ticker.upper(), affected_ticker.upper(),
                    mechanism, float(confidence), float(directness_score),
                    json.dumps(themes), read_through, source_event_id, as_of, now,
                ),
            )
        return edge_id

    def get_sympathy_edges(
        self,
        source_ticker: str,
        *,
        as_of: str,
        days_back: int = 3,
    ) -> list[dict[str, Any]]:
        since = (date.fromisoformat(as_of) - timedelta(days=days_back)).isoformat()
        symbol = source_ticker.upper()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, source_ticker, affected_ticker, mechanism, confidence,
                       directness_score, themes_json, read_through,
                       source_event_id, as_of
                FROM sympathy_edges
                WHERE source_ticker=? AND as_of >= ? AND as_of <= ?
                ORDER BY directness_score DESC
                """,
                (symbol, since, as_of),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["themes"] = json.loads(d.pop("themes_json"))
            result.append(d)
        return result
```

- [ ] **Step 5: Run store sympathy tests**

```
.venv/bin/pytest tests/test_world_model_store.py -k "sympathy" -v
```
Expected: 3 tests pass

- [ ] **Step 6: Wire `EarningsSympathyMapper.map_earnings_event()` to persist edges**

In `src/mypeice/agents/investment/earnings_sympathy_mapper.py`, update `map_earnings_event()` to accept an optional `wm_store` parameter. After building `mapped` and before the `return`, persist each candidate to DB:

```python
    def map_earnings_event(
        self,
        source_ticker: str,
        *,
        event_text: str | None = None,
        portfolio_tickers: list[str] | None = None,
        wm_store: Any | None = None,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        ticker = self._normalize(source_ticker)
        candidates = _SOURCE_MAP.get(ticker, self._generic_candidates(ticker))
        portfolio = {self._normalize(item) for item in (portfolio_tickers or [])}
        themes = self._infer_themes(ticker, event_text)

        mapped = [
            {
                "ticker": candidate.ticker,
                "relationship": candidate.relationship,
                "theme_match": list(candidate.theme_match),
                "directness_score": candidate.directness_score,
                "read_through": candidate.read_through,
                "in_portfolio": candidate.ticker in portfolio,
            }
            for candidate in candidates
        ]

        if wm_store is not None:
            for cand in candidates:
                try:
                    wm_store.save_sympathy_edge(
                        source_ticker=ticker,
                        affected_ticker=cand.ticker,
                        mechanism=cand.relationship,
                        confidence=cand.directness_score,
                        as_of=today,
                        directness_score=cand.directness_score,
                        themes=list(cand.theme_match),
                        read_through=cand.read_through,
                        source_event_id=None,
                    )
                except Exception:
                    pass
        # ... rest of existing method (return statement)
```

Note: Read `map_earnings_event()` fully before editing — preserve the existing return dict structure. Only add the `wm_store` / `as_of` params and the DB-persist block before the return.

- [ ] **Step 7: Add `/investment/world-model/sympathy-edges` API endpoint**

In `src/mypeice/api/main.py`, after the `/investment/world-model/observations` endpoint:

```python

@app.get("/investment/world-model/sympathy-edges")
def wm_sympathy_edges(
    source_ticker: str,
    as_of: str = "",
    days_back: int = 3,
) -> list[dict]:
    """Return persisted sympathy (read-through) edges for a source ticker."""
    from datetime import datetime, timezone
    date_str = as_of or datetime.now(timezone.utc).date().isoformat()
    return _wm_store.get_sympathy_edges(
        source_ticker.upper(), as_of=date_str, days_back=days_back
    )
```

- [ ] **Step 8: Verify import**

```
.venv/bin/python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 9: Run full suite**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -8
```
Expected: all pass

- [ ] **Step 10: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py \
        src/mypeice/agents/investment/earnings_sympathy_mapper.py \
        src/mypeice/api/main.py \
        tests/test_world_model_store.py
git commit -m "feat(weis): sympathy_edges table + EarningsSympathyMapper persists read-through graph to DB"
```

---

## Task 6: Outcome Calibration — `OutcomeCalibrator` + `/calibration` API endpoint

**Files:**
- Create: `src/mypeice/agents/investment/outcome_calibrator.py`
- Create: `tests/test_outcome_calibrator.py`
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_outcome_calibrator.py
from __future__ import annotations
import pathlib, tempfile
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.outcome_calibrator import OutcomeCalibrator


def _wm_with_outcomes() -> WorldModelStore:
    d = tempfile.mkdtemp()
    wm = WorldModelStore(store=InvestmentStore(db_path=pathlib.Path(d) / "t.db"))
    for ticker, stage, decision, s_now, delta, ejc, pnl in [
        ("NVDA", "anticipation", "add",       "confirmation", 5.0,  True,  5.0),
        ("AAPL", "anticipation", "add",       "confirmation", 3.0,  True,  3.0),
        ("MSFT", "anticipation", "add",       "repair",       -2.0, False, -2.0),
        ("TSLA", "neutral",      "hold_watch","neutral",       1.5,  None,  None),
    ]:
        aid = wm.save_analysis(
            ticker=ticker, as_of="2026-06-02", stage=stage, confidence=0.7,
            decision=decision, dominant_drivers=[], probes={},
            holding_horizon="swing_core", portfolio_role="core",
        )
        wm.save_outcome(
            analysis_id=aid, evaluated_at="2026-06-03",
            stage_then=stage, stage_now=s_now,
            outcome="confirmed" if s_now not in ("repair", "exhaustion") else "invalidated",
            delta_price_pct=delta, notes="",
            event_judgment_correct=ejc, pnl_if_acted=pnl, invalidator_triggered=None,
        )
    return wm


def test_overall_accuracy_returns_required_keys() -> None:
    cal = OutcomeCalibrator(_wm_with_outcomes())
    result = cal.overall_accuracy(days_back=30)
    assert "n_total" in result
    assert "n_with_judgment" in result
    assert "n_correct_direction" in result
    assert "accuracy_pct" in result


def test_overall_accuracy_values() -> None:
    cal = OutcomeCalibrator(_wm_with_outcomes())
    result = cal.overall_accuracy(days_back=30)
    assert result["n_total"] >= 4
    assert result["n_with_judgment"] == 3  # 3 rows have event_judgment_correct set
    assert result["n_correct_direction"] == 2  # 2 True, 1 False
    assert abs(result["accuracy_pct"] - 66.67) < 1.0


def test_stats_by_decision_returns_list() -> None:
    cal = OutcomeCalibrator(_wm_with_outcomes())
    stats = cal.stats_by_decision(days_back=30)
    assert isinstance(stats, list)
    assert len(stats) >= 1
    for row in stats:
        assert "decision" in row
        assert "n_total" in row
        assert "avg_pnl" in row
        assert "win_rate_pct" in row


def test_stats_by_decision_add_positive_pnl() -> None:
    cal = OutcomeCalibrator(_wm_with_outcomes())
    stats = cal.stats_by_decision(days_back=30)
    add_row = next((s for s in stats if s["decision"] == "add"), None)
    assert add_row is not None
    assert add_row["n_total"] >= 3  # 3 "add" rows
    # avg pnl of 5.0, 3.0, -2.0 = 2.0
    assert add_row["avg_pnl"] is not None
    assert add_row["avg_pnl"] > 0
```

- [ ] **Step 2: Run to confirm failure**

```
.venv/bin/pytest tests/test_outcome_calibrator.py -v 2>&1 | head -15
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.outcome_calibrator'`

- [ ] **Step 3: Implement `outcome_calibrator.py`**

```python
# src/mypeice/agents/investment/outcome_calibrator.py
from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from mypeice.agents.investment.world_model_store import WorldModelStore


class OutcomeCalibrator:
    """Aggregates stage_outcomes to compute hit rates by decision type and overall accuracy.

    Only rows with event_judgment_correct IS NOT NULL count toward directional accuracy.
    """

    def __init__(self, wm_store: WorldModelStore) -> None:
        self._store = wm_store

    def overall_accuracy(self, *, days_back: int = 90) -> dict[str, Any]:
        with self._store.store.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*)                                          AS n_total,
                    COUNT(o.event_judgment_correct)                   AS n_with_judgment,
                    SUM(CASE WHEN o.event_judgment_correct = 1 THEN 1 ELSE 0 END) AS n_correct,
                    AVG(CASE WHEN o.pnl_if_acted IS NOT NULL THEN o.pnl_if_acted END) AS avg_pnl
                FROM stage_outcomes o
                WHERE o.evaluated_at >= date('now', ?)
                """,
                (f"-{days_back} days",),
            ).fetchone()
        n_total = row[0] or 0
        n_with_judgment = row[1] or 0
        n_correct = row[2] or 0
        avg_pnl = row[3]
        accuracy_pct = (
            round(n_correct / n_with_judgment * 100, 2) if n_with_judgment > 0 else 0.0
        )
        return {
            "n_total": n_total,
            "n_with_judgment": n_with_judgment,
            "n_correct_direction": n_correct,
            "accuracy_pct": accuracy_pct,
            "avg_pnl_pct": round(avg_pnl, 3) if avg_pnl is not None else None,
            "days_back": days_back,
        }

    def stats_by_decision(self, *, days_back: int = 90) -> list[dict[str, Any]]:
        with self._store.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    a.decision,
                    COUNT(*)                                          AS n_total,
                    AVG(o.pnl_if_acted)                               AS avg_pnl,
                    SUM(CASE WHEN o.pnl_if_acted > 0 THEN 1 ELSE 0 END) AS n_wins,
                    COUNT(o.pnl_if_acted)                             AS n_with_pnl
                FROM stage_outcomes o
                JOIN world_model_analysis a ON a.id = o.analysis_id
                WHERE o.evaluated_at >= date('now', ?)
                GROUP BY a.decision
                ORDER BY n_total DESC
                """,
                (f"-{days_back} days",),
            ).fetchall()
        result = []
        for r in rows:
            n_with_pnl = r[4] or 0
            n_wins = r[3] or 0
            avg_pnl = r[2]
            result.append({
                "decision": r[0],
                "n_total": r[1],
                "avg_pnl": round(avg_pnl, 3) if avg_pnl is not None else None,
                "win_rate_pct": (
                    round(n_wins / n_with_pnl * 100, 1) if n_with_pnl > 0 else None
                ),
                "n_with_pnl": n_with_pnl,
            })
        return result
```

- [ ] **Step 4: Run calibrator tests**

```
.venv/bin/pytest tests/test_outcome_calibrator.py -v
```
Expected: all 4 tests pass

- [ ] **Step 5: Add `/investment/world-model/calibration` API endpoint**

In `src/mypeice/api/main.py`, after the sympathy-edges endpoint:

```python

@app.get("/investment/world-model/calibration")
def wm_calibration(days_back: int = 90) -> dict:
    """Return outcome calibration stats — overall accuracy and breakdown by decision type."""
    from mypeice.agents.investment.outcome_calibrator import OutcomeCalibrator
    cal = OutcomeCalibrator(_wm_store)
    return {
        "overall": cal.overall_accuracy(days_back=max(1, min(365, days_back))),
        "by_decision": cal.stats_by_decision(days_back=max(1, min(365, days_back))),
    }
```

- [ ] **Step 6: Verify import**

```
.venv/bin/python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 7: Run full suite**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -8
```
Expected: all pass

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/agents/investment/outcome_calibrator.py \
        src/mypeice/api/main.py \
        tests/test_outcome_calibrator.py
git commit -m "feat(weis): OutcomeCalibrator — accuracy by decision type; /calibration API endpoint"
```

---

## Task 7: Dashboard Decision Audit — 4-panel layout

**Files:**
- Modify: `src/mypeice/web/index.html`
- Modify: `src/mypeice/web/static/dashboard.js`
- Modify: `src/mypeice/web/static/dashboard.css`
- Modify: `src/mypeice/api/main.py` (add `/active-events` endpoint)

**Prerequisite:** Tasks 3 and 4 must be complete (evidence fields on analyses and wired through actions).

- [ ] **Step 1: Add `GET /investment/world-model/active-events` endpoint**

The dashboard JS needs an endpoint that returns only `fresh`/`active` events. In `src/mypeice/api/main.py`, after the existing `/investment/world-model/events` endpoint:

```python

@app.get("/investment/world-model/active-events")
def wm_active_events(tickers: str = "", days_back: int = 7) -> list[dict]:
    """Return non-stale, non-invalidated events for the given tickers."""
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
    if not ticker_list:
        # Return all active events across all tickers via raw query
        with _wm_store.store.connect() as conn:
            since = __import__('datetime').date.fromisoformat(today) - __import__('datetime').timedelta(days=days_back)
            rows = conn.execute(
                """
                SELECT id, as_of, event_type, event_subtype, affected_tickers,
                       direction, confidence, materiality_tier, market_channel,
                       lifecycle_state, expires_at, source_title
                FROM interpreted_events
                WHERE as_of >= ? AND lifecycle_state NOT IN ('stale','invalidated')
                ORDER BY as_of DESC, created_at DESC
                LIMIT 100
                """,
                (since.isoformat(),),
            ).fetchall()
        result = []
        for r in rows:
            d = _wm_store.store.row_to_dict(r)
            d["affected_tickers"] = __import__('json').loads(d["affected_tickers"])
            result.append(d)
        return result
    return _wm_store.get_active_events_for_tickers(
        ticker_list, as_of=today, days_back=days_back
    )
```

- [ ] **Step 2: Add Decision Audit section to `index.html`**

Open `src/mypeice/web/index.html`. Find the closing `</main>` or the last section before `</body>`. Add the 4-panel markup before it:

```html
<!-- Decision Audit ─────────────────────────────────────────────────────── -->
<section id="decision-audit" class="audit-section">
  <h2 class="section-title">Decision Audit</h2>
  <div class="audit-grid">
    <div class="audit-panel">
      <h3>Decision Queue</h3>
      <div class="audit-panel-body" id="audit-queue-body">Loading…</div>
    </div>
    <div class="audit-panel">
      <h3>World Event Memory</h3>
      <div class="audit-panel-body" id="audit-events-body">Loading…</div>
    </div>
    <div class="audit-panel">
      <h3>Missing Probes</h3>
      <div class="audit-panel-body" id="audit-probes-body">Loading…</div>
    </div>
    <div class="audit-panel">
      <h3>Action Audit Trail</h3>
      <div class="audit-panel-body" id="audit-trail-body">Loading…</div>
    </div>
  </div>
</section>
```

- [ ] **Step 3: Add 4-panel CSS to `dashboard.css`**

Append to `src/mypeice/web/static/dashboard.css`:

```css
/* ── Decision Audit ──────────────────────────────────────────────────────── */
.audit-section { margin: 24px 0; }

.audit-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.audit-panel {
  background: var(--surface, #1e1e2e);
  border: 1px solid var(--border, #313244);
  border-radius: 8px;
  overflow: hidden;
}

.audit-panel h3 {
  font-size: 0.85rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted, #a6adc8);
  padding: 10px 16px;
  border-bottom: 1px solid var(--border, #313244);
  margin: 0;
}

.audit-panel-body {
  padding: 12px 16px;
  font-size: 0.82rem;
  line-height: 1.6;
  max-height: 320px;
  overflow-y: auto;
}

.audit-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 4px 0;
  border-bottom: 1px solid var(--border-light, #2a2a3e);
  flex-wrap: wrap;
}
.audit-row:last-child { border-bottom: none; }

.audit-ticker { font-weight: 600; color: var(--accent, #89b4fa); min-width: 55px; }

.audit-tag {
  display: inline-block;
  font-size: 0.72rem;
  padding: 1px 6px;
  border-radius: 4px;
  font-weight: 500;
  white-space: nowrap;
}
.audit-tag-strong      { background:#a6e3a120; color:#a6e3a1; }
.audit-tag-moderate    { background:#fab38720; color:#fab387; }
.audit-tag-weak        { background:#f3813520; color:#f38135; }
.audit-tag-insufficient{ background:#f3808020; color:#f38080; }
.audit-tag-fresh       { background:#89b4fa20; color:#89b4fa; }
.audit-tag-stale       { background:#58587020; color:#585b70; }
.audit-tag-invalidated { background:#f3808020; color:#f38080; }
.audit-tag-bullish     { background:#a6e3a120; color:#a6e3a1; }
.audit-tag-bearish     { background:#f3808020; color:#f38080; }
.audit-tag-neutral     { background:#89b4fa20; color:#89b4fa; }

.audit-muted { color: var(--muted, #a6adc8); font-size: 0.78rem; }

.audit-trail-entry {
  padding: 6px 0;
  border-bottom: 1px solid var(--border-light, #2a2a3e);
}
.audit-trail-entry:last-child { border-bottom: none; }

@media (max-width: 900px) { .audit-grid { grid-template-columns: 1fr; } }
```

- [ ] **Step 4: Append Decision Audit JavaScript to `dashboard.js`**

Append to `src/mypeice/web/static/dashboard.js`:

```javascript
// ── Decision Audit ─────────────────────────────────────────────────────────

function _auditTodayStr() {
  return new Date().toISOString().slice(0, 10);
}

async function loadAuditDecisionQueue() {
  const body = document.getElementById('audit-queue-body');
  if (!body) return;
  try {
    const r = await fetch('/investment/world-model/analyses?as_of=' + _auditTodayStr());
    const analyses = await r.json();
    if (!analyses.length) { body.innerHTML = '<em>No analyses for today.</em>'; return; }
    body.innerHTML = analyses.map(a => {
      const strength = a.evidence_strength || 'insufficient';
      const allowed = a.allowed_action || 'validate_first';
      const n = (a.interpreted_event_ids || []).length;
      return `<div class="audit-row">
        <span class="audit-ticker">${a.ticker}</span>
        <span>${a.stage} → ${a.decision}</span>
        <span class="audit-tag audit-tag-${strength}">${strength}</span>
        <span class="audit-tag">${allowed}</span>
        <span class="audit-muted">${n} event${n !== 1 ? 's' : ''}</span>
      </div>`;
    }).join('');
  } catch (e) { body.innerHTML = `<em>Error: ${e.message}</em>`; }
}

async function loadAuditEventMemory() {
  const body = document.getElementById('audit-events-body');
  if (!body) return;
  try {
    const r = await fetch('/investment/world-model/active-events?days_back=5');
    const events = await r.json();
    if (!events.length) { body.innerHTML = '<em>No active events in memory.</em>'; return; }
    body.innerHTML = events.map(ev => {
      const tickers = (ev.affected_tickers || []).slice(0, 3).join(', ');
      const lc = ev.lifecycle_state || 'fresh';
      const dir = ev.direction || 'neutral';
      const subtype = ev.event_subtype || ev.event_type || '';
      return `<div class="audit-row">
        <span class="audit-ticker">${tickers}</span>
        <span class="audit-muted">${subtype}</span>
        <span class="audit-tag audit-tag-${dir}">${dir}</span>
        <span class="audit-tag audit-tag-${lc}">${lc}</span>
        <span class="audit-muted">${ev.as_of}</span>
      </div>`;
    }).join('');
  } catch (e) { body.innerHTML = `<em>Error: ${e.message}</em>`; }
}

async function loadAuditMissingProbes() {
  const body = document.getElementById('audit-probes-body');
  if (!body) return;
  try {
    const r = await fetch('/investment/world-model/analyses?as_of=' + _auditTodayStr());
    const analyses = await r.json();
    const withMissing = analyses.filter(a => (a.missing_probes || []).length > 0);
    if (!withMissing.length) { body.innerHTML = '<em>All probes satisfied.</em>'; return; }
    body.innerHTML = withMissing.map(a =>
      `<div class="audit-row">
        <span class="audit-ticker">${a.ticker}</span>
        <span class="audit-muted">Missing: ${(a.missing_probes || []).join(', ')}</span>
      </div>`
    ).join('');
  } catch (e) { body.innerHTML = `<em>Error: ${e.message}</em>`; }
}

async function loadAuditTrail() {
  const body = document.getElementById('audit-trail-body');
  if (!body) return;
  try {
    const r = await fetch('/investment/world-model/outcomes?days=14');
    const outcomes = await r.json();
    if (!outcomes.length) { body.innerHTML = '<em>No scored outcomes yet.</em>'; return; }
    body.innerHTML = outcomes.slice(0, 20).map(o => {
      const ejc = o.event_judgment_correct;
      const pnl = o.pnl_if_acted != null
        ? `${o.pnl_if_acted > 0 ? '+' : ''}${Number(o.pnl_if_acted).toFixed(2)}%`
        : '—';
      const badge = ejc === 1 ? 'strong' : ejc === 0 ? 'insufficient' : 'moderate';
      const check = ejc === 1 ? '✓' : ejc === 0 ? '✗' : '?';
      return `<div class="audit-trail-entry">
        <div class="audit-row">
          <span class="audit-ticker">${o.ticker}</span>
          <span>${o.decision} → ${o.outcome}</span>
          <span class="audit-tag audit-tag-${badge}">direction ${check}</span>
          <span class="audit-muted">${pnl}</span>
        </div>
        <div class="audit-muted">${o.stage_then} → ${o.stage_now} · ${o.evaluated_at}</div>
      </div>`;
    }).join('');
  } catch (e) { body.innerHTML = `<em>Error: ${e.message}</em>`; }
}

async function loadDecisionAudit() {
  await Promise.all([
    loadAuditDecisionQueue(),
    loadAuditEventMemory(),
    loadAuditMissingProbes(),
    loadAuditTrail(),
  ]);
}

document.addEventListener('DOMContentLoaded', () => {
  if (document.getElementById('audit-queue-body')) {
    loadDecisionAudit();
  }
});
```

- [ ] **Step 5: Verify the server starts cleanly**

```
.venv/bin/python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 6: Run full suite**

```
.venv/bin/pytest tests/ -q --tb=short 2>&1 | tail -8
```
Expected: all pass

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/web/index.html \
        src/mypeice/web/static/dashboard.js \
        src/mypeice/web/static/dashboard.css \
        src/mypeice/api/main.py
git commit -m "feat(weis): dashboard Decision Audit — 4-panel layout: Decision Queue / Event Memory / Missing Probes / Audit Trail"
```

---

## Self-Review

### Spec Coverage

| Requirement from spec | Task | Status |
|---|---|---|
| Event Lifecycle — fresh/active/decaying/stale/invalidated, expires_at, half_life_days, invalidated_at | Task 1 | ✓ |
| Canonical Ontology — event_family, event_subtype, materiality_tier, market_channel | Task 2 | ✓ |
| Evidence Package Contract — event_ids_used, evidence_strength, missing_probes, contra_evidence, allowed_action | Tasks 3+4 | ✓ |
| Hard rule: events=0 → validate_first | Task 4 `_build_evidence_package` | ✓ |
| Hard rule: event_ids_used on every action | Task 4 `action.update(pkg)` | ✓ |
| Hard rule: lifecycle gate (stale/invalidated excluded) | Task 1 `get_active_events_for_tickers` | ✓ |
| Read-through / Causal Graph — sympathy_edges table + EarningsSympathyMapper writes | Task 5 | ✓ |
| Outcome Calibration — hit rate by decision type | Task 6 | ✓ |
| Dashboard Decision Audit — 4 panels | Task 7 | ✓ |
| Expectation vs Reaction as fixed probes | Partial — `missing_probes` flags absence of flow/options channels. Full `consensus_expectation` / `price_reaction_pct` fields on `interpreted_events` require a wired market data provider; flagged as follow-on |
| Contradiction Handling — conflicting_events, bear_case | Partial — `contra_evidence` field on `world_model_analysis` captures manually supplied contra evidence. Auto-detection (same ticker, opposite direction, overlapping horizon) is follow-on in `EventLifecycleManager` |
| Calibration by event_type/source | Partial — Task 6 covers decision type. Event_type breakdown extends naturally by adding `GROUP BY event_type` join; flagged as follow-on |

### Placeholder Scan

No TBDs. All code blocks are complete implementations.

### Type Consistency

- `save_interpreted_event()` returns `tuple[str, bool]` throughout — existing call sites already handle this signature ✓
- `get_active_events_for_tickers()` returns same dict structure as `get_events_for_tickers()` with lifecycle fields added ✓
- `_build_evidence_package()` returns `dict` with keys `event_ids_used`, `evidence_strength`, `missing_probes`, `allowed_action` — used exactly via `action.update(pkg)` in Task 4 ✓
- `_decode_analysis()` decodes `missing_probes_ep_json` → `missing_probes` key — matched by dashboard JS `a.missing_probes` ✓
- `save_sympathy_edge()` returns `str` (16-char hex) — consistent with other store save methods ✓
- `OutcomeCalibrator.overall_accuracy()` keys `n_total`, `n_with_judgment`, `n_correct_direction`, `accuracy_pct` match test assertions exactly ✓
- `save_analysis()` new params are all keyword-only with defaults — backward-compatible with all existing call sites ✓
