# Data Chain Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close four data chain断点 so broker timing, story events, active profit plan decisions, and intraday radar all operate on real signal instead of empty memory or hardcoded constants.

**Architecture:** Patch 1a adds `first_seen_at` to `broker_positions` and switches from DELETE+INSERT to upsert-then-prune so position timing survives re-syncs. Patch 1b injects `WorldModelStore` into `MarketStoryService` and persists scored events into `interpreted_events` immediately after scoring. Patches 2 and 3 then consume that live data: weekly plan reorders its pipeline so `active_profit_plan` is computed before `_build_actions()` and gates it, and the intraday radar uses world model event signals to boost/penalise scores.

**Tech Stack:** Python 3.11, SQLite (via `InvestmentStore`), pytest, no new dependencies.

---

## File Map

| File | Change |
|---|---|
| `src/mypeice/agents/investment/broker_integration.py` | Schema migration; upsert-then-prune in `_sync_positions`; `first_seen_at` fallback in `reconcile_to_portfolio` |
| `src/mypeice/agents/investment/market_story.py` | `wm_store` constructor param; `_persist_events_to_wm` method; call it in `generate()` |
| `src/mypeice/agents/investment/weekly_plan.py` | Move `wm_context/market_interpretation/active_profit_plan` before `_build_actions`; add plan-gating + dynamic scores to both functions |
| `src/mypeice/agents/investment/trading_desk.py` | `_event_boost`, `_event_signal_label` helpers; `_position_to_intraday_candidate` reads `world_model_context`; radar ranking key |
| `tests/test_investment_agent.py` | Broker `first_seen_at` tests |
| `tests/test_market_story.py` | Event persistence tests |
| `tests/test_weekly_plan.py` | Plan-gating and dynamic score tests |
| `tests/test_trading_desk.py` | Radar event-boost tests |

---

## Task 1: P1a — Broker Position Timing (`first_seen_at`)

**Files:**
- Modify: `src/mypeice/agents/investment/broker_integration.py`
- Test: `tests/test_investment_agent.py`

- [ ] **Step 1: Write failing tests**

Add to `tests/test_investment_agent.py`:

```python
import pathlib, tempfile
from mypeice.agents.investment.broker_integration import BrokerIntegrationAgent
from mypeice.agents.investment.brokers.mock import MockBrokerClient, _ACCOUNT_HASH
from mypeice.agents.investment.storage import InvestmentStore


def _agent() -> BrokerIntegrationAgent:
    d = tempfile.mkdtemp()
    store = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return BrokerIntegrationAgent(client=MockBrokerClient(), store=store)


def test_first_seen_at_set_on_first_sync() -> None:
    agent = _agent()
    agent._sync_positions(_ACCOUNT_HASH)
    positions = agent.get_positions()
    assert len(positions) > 0
    for pos in positions:
        assert pos["first_seen_at"] is not None


def test_first_seen_at_preserved_across_resyncs() -> None:
    agent = _agent()
    agent._sync_positions(_ACCOUNT_HASH)
    first_positions = {p["ticker"]: p["first_seen_at"] for p in agent.get_positions()}

    import time; time.sleep(0.01)  # ensure clock advances
    agent._sync_positions(_ACCOUNT_HASH)
    second_positions = {p["ticker"]: p["first_seen_at"] for p in agent.get_positions()}

    for ticker in first_positions:
        if ticker in second_positions:
            assert second_positions[ticker] == first_positions[ticker], (
                f"{ticker}: first_seen_at changed across re-sync"
            )


def test_reconcile_uses_first_seen_at_as_buy_date() -> None:
    from mypeice.agents.investment.portfolio import PortfolioService
    d = tempfile.mkdtemp()
    store = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    agent = BrokerIntegrationAgent(
        client=MockBrokerClient(),
        store=store,
        portfolio_service=PortfolioService(store=store),
    )
    agent._sync_positions(_ACCOUNT_HASH)
    agent.reconcile_to_portfolio()
    positions = agent.portfolio_service.get_positions()
    assert len(positions) > 0
    for pos in positions:
        # buy_date must be a real date string, not today's date from a later re-sync
        assert pos["buy_date"] is not None
        assert len(pos["buy_date"]) == 10  # YYYY-MM-DD
```

- [ ] **Step 2: Run to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m pytest tests/test_investment_agent.py::test_first_seen_at_set_on_first_sync tests/test_investment_agent.py::test_first_seen_at_preserved_across_resyncs tests/test_investment_agent.py::test_reconcile_uses_first_seen_at_as_buy_date -v 2>&1 | tail -20
```

Expected: FAILED — `first_seen_at` column doesn't exist yet.

- [ ] **Step 3: Add `first_seen_at` to schema and migration**

In `broker_integration.py`, inside `_ensure_schema()`, find the `broker_positions` CREATE TABLE block (around line 394) and add `first_seen_at TEXT` to the column list:

```python
CREATE TABLE IF NOT EXISTS broker_positions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    broker             TEXT NOT NULL,
    account_id_hash    TEXT NOT NULL,
    ticker             TEXT NOT NULL,
    quantity           REAL NOT NULL,
    market_value       REAL,
    average_cost       REAL,
    current_price      REAL,
    unrealized_pnl     REAL,
    unrealized_pnl_pct REAL,
    asset_type         TEXT,
    synced_at          TEXT NOT NULL,
    first_seen_at      TEXT,
    UNIQUE(broker, account_id_hash, ticker)
);
```

After the `CREATE TABLE` block for `broker_positions` (after the closing `);`), add the migration for existing DBs:

```python
try:
    conn.execute(
        "ALTER TABLE broker_positions ADD COLUMN first_seen_at TEXT"
    )
except Exception:
    pass  # column already exists
```

- [ ] **Step 4: Rewrite `_sync_positions()` — upsert-then-prune**

Replace the entire `_sync_positions` method (lines ~215-254) with:

```python
def _sync_positions(self, account_id_hash: str) -> dict[str, Any]:
    try:
        positions = self.client.get_positions(account_id_hash)
    except Exception as exc:
        return {"status": "error", "reason": str(exc)}
    now = datetime.now(timezone.utc).isoformat()
    current_tickers: set[str] = set()
    with self.store.connect() as conn:
        for pos in positions:
            current_tickers.add(pos.ticker)
            conn.execute(
                """
                INSERT INTO broker_positions
                    (broker, account_id_hash, ticker, quantity, market_value,
                     average_cost, current_price, unrealized_pnl,
                     unrealized_pnl_pct, asset_type, synced_at, first_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker, account_id_hash, ticker) DO UPDATE SET
                    quantity           = excluded.quantity,
                    market_value       = excluded.market_value,
                    average_cost       = excluded.average_cost,
                    current_price      = excluded.current_price,
                    unrealized_pnl     = excluded.unrealized_pnl,
                    unrealized_pnl_pct = excluded.unrealized_pnl_pct,
                    asset_type         = excluded.asset_type,
                    synced_at          = excluded.synced_at
                """,
                (
                    pos.broker, pos.account_id_hash, pos.ticker, pos.quantity,
                    pos.market_value, pos.average_cost, pos.current_price,
                    pos.unrealized_pnl, pos.unrealized_pnl_pct,
                    pos.asset_type, now, now,
                ),
            )
        # Prune positions that no longer exist at the broker
        if current_tickers:
            placeholders = ",".join("?" for _ in current_tickers)
            conn.execute(
                f"""
                DELETE FROM broker_positions
                WHERE broker = ? AND account_id_hash = ?
                  AND ticker NOT IN ({placeholders})
                """,
                [self.client.broker_name, account_id_hash, *sorted(current_tickers)],
            )
        else:
            conn.execute(
                "DELETE FROM broker_positions WHERE broker = ? AND account_id_hash = ?",
                (self.client.broker_name, account_id_hash),
            )
    return {"status": "ok", "positions_synced": len(positions)}
```

- [ ] **Step 5: Update `reconcile_to_portfolio()` buy_date fallback**

Find line ~101 in `reconcile_to_portfolio()`:

```python
# OLD:
buy_date = existing_buy_dates.get(ticker) or row["synced_at"][:10]

# NEW:
buy_date = existing_buy_dates.get(ticker) \
    or (row.get("first_seen_at") or row["synced_at"])[:10]
```

- [ ] **Step 6: Run tests**

```bash
python -m pytest tests/test_investment_agent.py::test_first_seen_at_set_on_first_sync tests/test_investment_agent.py::test_first_seen_at_preserved_across_resyncs tests/test_investment_agent.py::test_reconcile_uses_first_seen_at_as_buy_date -v 2>&1 | tail -15
```

Expected: 3 PASSED.

- [ ] **Step 7: Run full broker test suite to check regressions**

```bash
python -m pytest tests/test_investment_agent.py -v -k "broker or sync or reconcile" 2>&1 | tail -20
```

Expected: all PASSED.

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/agents/investment/broker_integration.py tests/test_investment_agent.py
git commit -m "feat(broker): add first_seen_at to broker_positions; upsert-then-prune preserves position timing"
```

---

## Task 2: P1b — MarketStory Persists Events to WorldModelStore (Keystone)

**Files:**
- Modify: `src/mypeice/agents/investment/market_story.py`
- Test: `tests/test_market_story.py`

- [ ] **Step 1: Write failing tests**

Add to `tests/test_market_story.py`:

```python
import pathlib, tempfile
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore


def _wm_store() -> WorldModelStore:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return WorldModelStore(store=base)


def test_generate_persists_high_signal_events_to_wm_store(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "AVGO earnings beat",
                "event_type": "earnings",
                "direction": "bullish",
                "impact_score": 82,
                "affected_tickers": ["AVGO"],
                "url": "https://example.com/avgo",
            },
        ],
    )

    events = wm.get_events_for_tickers(["AVGO"], as_of="2026-06-03", days_back=0)
    assert len(events) == 1
    assert events[0]["event_type"] == "earnings"
    assert events[0]["direction"] == "bullish"
    assert events[0]["confidence"] == "high"


def test_generate_skips_low_score_events(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "Minor rumour",
                "event_type": "general_news",
                "direction": "neutral",
                "impact_score": 20,  # below threshold
                "affected_tickers": ["AAPL"],
            },
        ],
    )

    events = wm.get_events_for_tickers(["AAPL"], as_of="2026-06-03", days_back=0)
    assert len(events) == 0


def test_generate_skips_tickerless_events(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "Fed raises rates",
                "event_type": "macro_rates",
                "direction": "bearish",
                "impact_score": 85,
                "affected_tickers": [],  # no ticker
            },
        ],
    )

    with wm.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM interpreted_events").fetchone()[0]
    assert count == 0


def test_generate_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)
    events = [
        {
            "title": "NVDA data center demand",
            "event_type": "earnings",
            "direction": "bullish",
            "impact_score": 75,
            "affected_tickers": ["NVDA"],
        }
    ]
    service.generate(as_of="2026-06-03", scored_events=events)
    service.generate(as_of="2026-06-03", scored_events=events)

    rows = wm.get_events_for_tickers(["NVDA"], as_of="2026-06-03", days_back=0)
    assert len(rows) == 1  # deduped, not doubled


def test_generate_metadata_includes_events_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)
    result = service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "CRDO sympathy trade",
                "event_type": "sympathy_move",
                "direction": "bullish",
                "impact_score": 60,
                "affected_tickers": ["CRDO"],
            }
        ],
    )
    assert "events_persisted" in result
    assert result["events_persisted"] == 1
```

- [ ] **Step 2: Run to confirm failure**

```bash
python -m pytest tests/test_market_story.py::test_generate_persists_high_signal_events_to_wm_store tests/test_market_story.py::test_generate_skips_low_score_events tests/test_market_story.py::test_generate_is_idempotent tests/test_market_story.py::test_generate_metadata_includes_events_persisted -v 2>&1 | tail -20
```

Expected: FAILED — `MarketStoryService` doesn't accept `wm_store`.

- [ ] **Step 3: Add `wm_store` to `MarketStoryService.__init__`**

In `market_story.py`, find the `__init__` signature (around line 33) and add the parameter:

```python
from mypeice.agents.investment.world_model_store import WorldModelStore

def __init__(
    self,
    artifact_dir: str | Path | None = None,
    collector: EventCollector | None = None,
    classifier: EventClassifier | None = None,
    impact_engine: ImpactEngine | None = None,
    interpretation_engine: MarketInterpretationEngine | None = None,
    wm_store: WorldModelStore | None = None,
) -> None:
    self.artifact_dir = Path(
        artifact_dir
        or os.getenv("MYPEICE_MARKET_STORY_DIR")
        or Path.home() / ".mypeice" / "market_stories"
    )
    self.artifact_dir.mkdir(parents=True, exist_ok=True)
    self.collector = collector or EventCollector()
    self.classifier = classifier or EventClassifier()
    self.impact_engine = impact_engine or ImpactEngine()
    self.interpretation_engine = interpretation_engine or MarketInterpretationEngine()
    self._wm_store = wm_store
```

- [ ] **Step 4: Add `_persist_events_to_wm()` method**

Add this new private method to `MarketStoryService` (place it just before `_build_narrative`):

```python
def _persist_events_to_wm(
    self,
    events: list[dict[str, Any]],
    story_date: str,
) -> int:
    if self._wm_store is None:
        return 0
    inserted = 0
    for ev in events:
        score = float(ev.get("impact_score") or 0)
        tickers = [str(t) for t in (ev.get("affected_tickers") or []) if t]
        if score < 30 or not tickers:
            continue
        if score >= 70:
            confidence = "high"
        elif score >= 40:
            confidence = "medium"
        else:
            confidence = "low"
        _, was_inserted = self._wm_store.save_interpreted_event(
            as_of=story_date,
            event_type=str(ev.get("event_type") or "general_news"),
            affected_tickers=tickers,
            direction=str(ev.get("direction") or "neutral"),
            confidence=confidence,
            time_horizon=str(ev.get("time_horizon") or "1-2w"),
            money_type=str(ev.get("money_type") or "unknown"),
            expected_mechanism=str(ev.get("summary") or ev.get("title") or ""),
            invalidators=[],
            source_title=str(ev.get("title") or ""),
            source_url=str(ev.get("url") or ""),
            raw_json=ev,
        )
        if was_inserted:
            inserted += 1
    return inserted
```

- [ ] **Step 5: Call `_persist_events_to_wm` in `generate()` and include count in return**

In `generate()`, find the line that assigns `scored_events` (around line 73 where `scored_events = self.impact_engine.score_and_act(...)`) and add persistence right after it.

Find the block where `story_clusters` is built (around line 79):

```python
story_clusters = _build_story_clusters(scored_events)
```

Add the call immediately before this line:

```python
events_persisted = self._persist_events_to_wm(scored_events, story_date)
story_clusters = _build_story_clusters(scored_events)
```

Then find `self._metadata(...)` return at the bottom of `generate()` (around line 118):

```python
# OLD:
return self._metadata(story_id, markdown_path=markdown_path, json_path=json_path)

# NEW:
metadata = self._metadata(story_id, markdown_path=markdown_path, json_path=json_path)
metadata["events_persisted"] = events_persisted
return metadata
```

- [ ] **Step 6: Run tests**

```bash
python -m pytest tests/test_market_story.py -v 2>&1 | tail -20
```

Expected: all PASSED.

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/market_story.py tests/test_market_story.py
git commit -m "feat(story): persist scored_events to interpreted_events via wm_store injection"
```

---

## Task 3: P2 — Action Layer Follows Active Profit Plan

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py`
- Test: `tests/test_weekly_plan.py`

- [ ] **Step 1: Write failing tests**

Add to `tests/test_weekly_plan.py`:

```python
from unittest.mock import MagicMock
from mypeice.agents.investment.weekly_plan import (
    WeeklyPlanService,
    _catalyst_score_from_interpretation,
    _setup_score_from_entry_timing,
)


def test_catalyst_score_from_interpretation_bullish_confirmed():
    interp = {"market_view": "bullish_confirmed"}
    assert _catalyst_score_from_interpretation(interp) == 75


def test_catalyst_score_from_interpretation_neutral():
    interp = {"market_view": "neutral"}
    assert _catalyst_score_from_interpretation(interp) == 40


def test_catalyst_score_from_interpretation_bearish():
    interp = {"market_view": "bearish_breakdown"}
    assert _catalyst_score_from_interpretation(interp) == 20


def test_catalyst_score_from_interpretation_missing():
    assert _catalyst_score_from_interpretation({}) == 45


def test_setup_score_from_entry_timing_buy_now():
    assert _setup_score_from_entry_timing({"action": "buy_now"}) == 72  # 62 + 10


def test_setup_score_from_entry_timing_watch():
    assert _setup_score_from_entry_timing({"action": "watch"}) == 47  # 62 - 15


def test_setup_score_from_entry_timing_missing():
    assert _setup_score_from_entry_timing({}) == 62


def test_build_actions_excludes_avoid_tickers():
    from mypeice.agents.investment.weekly_plan import WeeklyPlanService

    allocation = {
        "buy_plan": [
            {"ticker": "CRDO", "amount": 500.0, "entry_status": "buy_now",
             "estimated_shares": 4, "entry_zone": 120.0},
        ],
        "risk_flags": [],
    }
    active_profit_plan = {
        "opportunities": [
            {"ticker": "CRDO", "decision": "avoid"},
        ]
    }
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 1, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation=allocation,
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan=active_profit_plan,
    )
    tickers_in_actions = [
        item.get("ticker") for item in result.get("action_items", [])
    ]
    assert "CRDO" not in tickers_in_actions


def test_build_actions_downgrades_watch_cash_to_watch():
    from mypeice.agents.investment.weekly_plan import WeeklyPlanService

    allocation = {
        "buy_plan": [
            {"ticker": "MRVL", "amount": 400.0, "entry_status": "buy_now",
             "estimated_shares": 3, "entry_zone": 80.0},
        ],
        "risk_flags": [],
    }
    active_profit_plan = {
        "opportunities": [
            {"ticker": "MRVL", "decision": "watch_cash"},
        ]
    }
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 1, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation=allocation,
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan=active_profit_plan,
    )
    watch_items = [
        item for item in result.get("action_items", [])
        if item.get("ticker") == "MRVL"
    ]
    assert len(watch_items) == 1
    assert watch_items[0]["priority"] == "watch"
```

- [ ] **Step 2: Run to confirm failure**

```bash
python -m pytest tests/test_weekly_plan.py::test_catalyst_score_from_interpretation_bullish_confirmed tests/test_weekly_plan.py::test_build_actions_excludes_avoid_tickers tests/test_weekly_plan.py::test_build_actions_downgrades_watch_cash_to_watch -v 2>&1 | tail -20
```

Expected: FAILED — `_catalyst_score_from_interpretation` not importable and `_build_actions` doesn't accept `active_profit_plan` yet.

- [ ] **Step 3: Add module-level helper functions**

Add these two functions to `weekly_plan.py` near the other module-level helpers (bottom of file, after `_float_or_none`):

```python
def _catalyst_score_from_interpretation(interp: dict[str, Any]) -> int:
    view = str(interp.get("market_view") or "").lower()
    if view == "bullish_confirmed":
        return 75
    if view == "bullish_tentative":
        return 58
    if view == "neutral":
        return 40
    if view.startswith("bearish"):
        return 20
    return 45


def _setup_score_from_entry_timing(verdict: dict[str, Any]) -> int:
    action = str(verdict.get("action") or "").lower()
    if action == "buy_now":
        return 72
    if action in {"watch", "wait_pullback", "wait_earnings", "avoid_more"}:
        return 47
    return 62
```

- [ ] **Step 4: Add `active_profit_plan` parameter to `_build_actions`**

Find the `_build_actions` function signature (line ~1217) and add the new parameter:

```python
def _build_actions(
    *,
    broker_status: dict[str, Any],
    portfolio: dict[str, Any],
    allocation: dict[str, Any],
    regime: dict[str, Any],
    gems: list[dict[str, Any]],
    cash_available: float,
    dynamic_main_analysis: dict[str, Any],
    dynamic_sleeve_analysis: dict[str, Any],
    active_profit_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
```

- [ ] **Step 5: Add plan-gating logic inside `_build_actions`**

Inside `_build_actions`, right after the line `buy_plan = allocation.get("buy_plan", [])` (line ~1228), add:

```python
plan_decisions: dict[str, str] = {
    str(opp.get("ticker", "")).upper(): str(opp.get("decision") or "")
    for opp in (active_profit_plan or {}).get("opportunities", [])
}
```

Then find the `for row in buy_plan:` loop (around line ~1253). At the top of that loop, before the `entry_status` check, add:

```python
for row in buy_plan:
    ticker = str(row.get("ticker", "")).upper()
    plan_decision = plan_decisions.get(ticker, "")
    if plan_decision == "avoid":
        continue
    if plan_decision in {"watch_cash", "observe_only"}:
        action_items.append({
            "priority": "watch",
            "action": f"Watch {ticker}; active profit plan has insufficient evidence.",
            "ticker": ticker,
            "amount": 0,
            "estimated_shares": row.get("estimated_shares"),
            "reason": "active_profit_plan: insufficient evidence for capital deployment",
        })
        continue
    entry_status = str(row.get("entry_status") or "")
    # ... rest of existing loop body unchanged
```

- [ ] **Step 6: Update `_active_opportunity_from_buy_plan` to use dynamic scores**

Find `_active_opportunity_from_buy_plan` (around line 603). Find where `catalyst_score` and `score` are set:

```python
# OLD:
score = _profit_quality_score(
    setup_score=62,
    trend=trend,
    entry_status=entry_status,
    catalyst_score=45,
)

# NEW:
interpretation = (market_interpretation or {}).get(ticker, {})
catalyst_score = _catalyst_score_from_interpretation(interpretation)
entry_timing_verdict = {}  # entry_timing_verdicts not passed here; use row fields
if str(row.get("entry_timing_action") or "") == "buy_now":
    setup_score = 72
elif str(row.get("entry_timing_action") or "") in {"watch", "wait_pullback", "wait_earnings", "avoid_more"}:
    setup_score = 47
else:
    setup_score = 62
score = _profit_quality_score(
    setup_score=setup_score,
    trend=trend,
    entry_status=entry_status,
    catalyst_score=catalyst_score,
)
```

Also remove the now-redundant line lower in the same function:
```python
# Remove this line (it's now computed above):
interpretation = (market_interpretation or {}).get(ticker, {})
```

- [ ] **Step 7: Move `wm_context / market_interpretation / active_profit_plan` before `_build_actions` in `generate()`**

In `generate()`, find the current order (around line 263-324). The `actions = self._build_actions(...)` call is around line 263, and `wm_context`, `market_interpretation`, `active_profit_plan` are computed after it (lines 301-324).

Move the three blocks to **before** the `actions` call. The new order inside `generate()` should be:

```python
# 1. existing: gems = self._gem_candidates(...)
# 2. existing: exit_plans computation
# 3. NEW POSITION — moved here:
account_books = self._account_books(portfolio=portfolio, cash_available=cash_available)
wm_context = self._world_model_context(portfolio=portfolio, allocation=allocation, gems=gems)
market_interpretation = self._market_interpretation_context(
    portfolio=portfolio, allocation=allocation, gems=gems
)
core_book_review = self._core_book_review(
    portfolio=portfolio, world_model_context=wm_context
)
active_profit_plan = self._active_profit_plan(
    portfolio=portfolio,
    allocation=allocation,
    gems=gems,
    cash_available=cash_available,
    regime=regime,
    exit_plans=exit_plans,
    world_model_context=wm_context,
    market_interpretation=market_interpretation,
)
# 4. NOW build actions — informed by active_profit_plan
actions = self._build_actions(
    broker_status=broker_status,
    portfolio=portfolio,
    allocation=allocation,
    regime=regime,
    gems=gems,
    cash_available=cash_available,
    dynamic_main_analysis=core_report["dynamic_main_analysis"],
    dynamic_sleeve_analysis=core_report["dynamic_sleeve_analysis"],
    active_profit_plan=active_profit_plan,
)
```

Delete the now-duplicate computation blocks that used to appear after `actions` (the old lines ~297-324).

- [ ] **Step 8: Run tests**

```bash
python -m pytest tests/test_weekly_plan.py -v -k "catalyst_score or setup_score or build_actions" 2>&1 | tail -20
```

Expected: all PASSED.

- [ ] **Step 9: Run broader weekly plan suite**

```bash
python -m pytest tests/test_weekly_plan.py tests/test_weekly_plan_wiring.py -v 2>&1 | tail -20
```

Expected: all PASSED (no regressions from reordering).

- [ ] **Step 10: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py tests/test_weekly_plan.py
git commit -m "feat(weekly-plan): active_profit_plan gates _build_actions; dynamic catalyst/setup scores"
```

---

## Task 4: P3 — Intraday Radar Event-Aware Scoring

**Files:**
- Modify: `src/mypeice/agents/investment/trading_desk.py`
- Test: `tests/test_trading_desk.py`

- [ ] **Step 1: Write failing tests**

Add to `tests/test_trading_desk.py`:

```python
from mypeice.agents.investment.trading_desk import (
    _event_boost,
    _event_signal_label,
    _position_to_intraday_candidate,
)


def test_event_boost_bullish_earnings():
    memory = {"stance": "use_recent_events"}
    events = [{"event_type": "earnings", "direction": "bullish",
               "money_type": "institutional", "time_horizon": "1-2d"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 15.0
    assert ctx is not None
    assert ctx["event_type"] == "earnings"
    assert ctx["direction"] == "bullish"


def test_event_boost_bearish_earnings():
    memory = {"stance": "use_recent_events"}
    events = [{"event_type": "earnings", "direction": "bearish",
               "money_type": "institutional", "time_horizon": "1-2d"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == -10.0
    assert ctx is not None


def test_event_boost_no_stance():
    memory = {"stance": "no_memory"}
    events = [{"event_type": "earnings", "direction": "bullish"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 0.0
    assert ctx is None


def test_event_boost_irrelevant_event_type():
    memory = {"stance": "use_recent_events"}
    events = [{"event_type": "general_news", "direction": "bullish"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 0.0
    assert ctx is None


def test_event_signal_label_earnings_bullish():
    ctx = {"event_type": "earnings", "direction": "bullish"}
    assert _event_signal_label(ctx) == "EARNINGS_CATALYST"


def test_event_signal_label_analyst_upgrade():
    ctx = {"event_type": "analyst_rating", "direction": "bullish"}
    assert _event_signal_label(ctx) == "ANALYST_UPGRADE"


def test_event_signal_label_analyst_downgrade():
    ctx = {"event_type": "analyst_rating", "direction": "bearish"}
    assert _event_signal_label(ctx) == "ANALYST_DOWNGRADE"


def test_event_signal_label_sympathy():
    ctx = {"event_type": "sympathy_move", "direction": "bullish"}
    assert _event_signal_label(ctx) == "SYMPATHY_MOVE"


def test_event_signal_label_none():
    assert _event_signal_label(None) is None


def test_position_to_intraday_candidate_event_boost_applied():
    position = {
        "ticker": "AVGO",
        "intraday_score": 50.0,
        "intraday_confidence": 65.0,
        "intraday_action": "WATCH_TRIGGER",
        "pnl_pct": 2.0,
        "change_pct": 1.5,
        "volume_ratio": 1.8,
        "world_model_context": {
            "memory_signal": {"stance": "use_recent_events"},
            "recent_events": [
                {"event_type": "earnings", "direction": "bullish",
                 "money_type": "institutional", "time_horizon": "1-2d"}
            ],
        },
    }
    result = _position_to_intraday_candidate(position)
    assert result["score"] > 50.0, "Bullish earnings boost should raise score"
    assert result["event_context"] is not None
    assert result["event_signal"] == "EARNINGS_CATALYST"


def test_position_to_intraday_candidate_no_event_no_boost():
    position = {
        "ticker": "NVDA",
        "intraday_score": 50.0,
        "intraday_confidence": 60.0,
        "intraday_action": "WAIT",
        "pnl_pct": 1.0,
        "change_pct": 0.5,
        "volume_ratio": 1.1,
        "world_model_context": {},
    }
    result = _position_to_intraday_candidate(position)
    assert result["score"] == 50.0
    assert result["event_context"] is None
    assert result["event_signal"] is None
```

- [ ] **Step 2: Run to confirm failure**

```bash
python -m pytest tests/test_trading_desk.py::test_event_boost_bullish_earnings tests/test_trading_desk.py::test_event_signal_label_earnings_bullish tests/test_trading_desk.py::test_position_to_intraday_candidate_event_boost_applied -v 2>&1 | tail -20
```

Expected: FAILED — `_event_boost`, `_event_signal_label` not defined.

- [ ] **Step 3: Add `_event_boost` helper function**

Add to `trading_desk.py` after the `_position_invalidation` function at the bottom:

```python
_EVENT_TYPES_THAT_MATTER = frozenset(
    {"earnings", "analyst_rating", "analyst_price_target", "sympathy_move"}
)


def _event_boost(
    memory: dict[str, Any],
    recent_events: list[dict[str, Any]],
) -> tuple[float, dict[str, Any] | None]:
    if memory.get("stance") != "use_recent_events" or not recent_events:
        return 0.0, None
    ev = recent_events[0]
    if str(ev.get("event_type") or "") not in _EVENT_TYPES_THAT_MATTER:
        return 0.0, None
    direction = str(ev.get("direction") or "neutral")
    boost = 15.0 if direction == "bullish" else (-10.0 if direction == "bearish" else 0.0)
    ctx: dict[str, Any] = {
        "event_type": ev.get("event_type"),
        "direction": direction,
        "money_type": ev.get("money_type"),
        "time_horizon": ev.get("time_horizon"),
    }
    return boost, ctx
```

- [ ] **Step 4: Add `_event_signal_label` helper function**

Add immediately after `_event_boost`:

```python
def _event_signal_label(event_context: dict[str, Any] | None) -> str | None:
    if not event_context:
        return None
    etype = str(event_context.get("event_type") or "")
    direction = str(event_context.get("direction") or "")
    if etype == "earnings":
        return "EARNINGS_CATALYST" if direction == "bullish" else "EARNINGS_RISK"
    if etype in {"analyst_rating", "analyst_price_target"}:
        return "ANALYST_UPGRADE" if direction == "bullish" else "ANALYST_DOWNGRADE"
    if etype == "sympathy_move":
        return "SYMPATHY_MOVE"
    return None
```

- [ ] **Step 5: Update `_position_to_intraday_candidate` to read world model context**

Find `_position_to_intraday_candidate` (around line 634). Replace the body to add event boost:

```python
def _position_to_intraday_candidate(position: dict[str, Any]) -> dict[str, Any]:
    action = str(position.get("intraday_action") or "WAIT")
    confidence = float(position.get("intraday_confidence") or 0)
    score = float(position.get("intraday_score") or 0)
    pnl_pct = float(position.get("pnl_pct") or 0)
    change_pct = float(position.get("change_pct") or 0)
    volume_ratio = float(position.get("volume_ratio") or 0)

    wm = position.get("world_model_context") or {}
    memory = wm.get("memory_signal") or {}
    recent_events = wm.get("recent_events") or []
    event_boost_val, event_context = _event_boost(memory, recent_events)
    score = max(0.0, min(100.0, score + event_boost_val))

    setup, label = _position_setup(action, confidence)
    return {
        "ticker": position.get("ticker"),
        "score": round(score, 1),
        "prediction_confidence": round(confidence, 1),
        "confidence_label": label,
        "intraday_score": round(float(position.get("intraday_score") or 0), 1),
        "intraday_setup": setup,
        "intraday_change_pct": round(change_pct, 2),
        "intraday_volume_ratio": round(volume_ratio, 2) if volume_ratio else None,
        "entry_quality": round(max(0.0, min(100.0, 55.0 + pnl_pct * 2.0)), 1),
        "extension_risk": _holding_extension_risk(action, change_pct, pnl_pct),
        "current_price": position.get("price"),
        "market_value": position.get("market_value"),
        "pnl_pct": position.get("pnl_pct"),
        "pnl_usd": position.get("pnl_usd"),
        "shares": position.get("shares"),
        "avg_cost": position.get("avg_cost"),
        "action": _position_action_text(action),
        "why_now": position.get("intraday_reason") or "Current holding requires an intraday operating decision.",
        "setup_rationale": position.get("intraday_reason") or "Live tape and position P/L drive this decision.",
        "entry_trigger": _position_trigger(action),
        "invalidation": _position_invalidation(action),
        "profit_plan": _position_profit_plan(action),
        "time_window": "current session only",
        "size_bias": _position_size_bias(action),
        "risk": _position_risk_label(action, confidence),
        "event_context": event_context,
        "event_signal": _event_signal_label(event_context),
    }
```

- [ ] **Step 6: Update radar ranking key in `get_position_intraday_radar`**

Find `get_position_intraday_radar` (around line 401). Update the `sorted` key:

```python
return sorted(
    radar,
    key=lambda c: (
        _action_priority(str(c.get("action") or "")),
        bool(c.get("event_context")),
        float(c.get("prediction_confidence") or 0),
        float(c.get("score") or 0),
    ),
    reverse=True,
)
```

- [ ] **Step 7: Run tests**

```bash
python -m pytest tests/test_trading_desk.py -v 2>&1 | tail -25
```

Expected: all PASSED.

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/agents/investment/trading_desk.py tests/test_trading_desk.py
git commit -m "feat(radar): event-aware scoring in intraday radar — AVGO/CRDO earnings events boost rank"
```

---

## Final Verification

- [ ] **Run full test suite**

```bash
python -m pytest tests/ -x --tb=short 2>&1 | tail -30
```

Expected: all PASSED, no regressions.

- [ ] **Commit spec doc**

```bash
git add docs/superpowers/specs/2026-06-03-data-chain-integration-design.md docs/superpowers/plans/2026-06-03-data-chain-integration.md
git commit -m "docs: data chain integration spec and implementation plan"
```
