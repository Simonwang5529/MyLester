# Data Chain Integration — Design Spec
**Date**: 2026-06-03  
**Status**: Approved  
**Scope**: 4 patches closing the broker → events → plan → radar data chain

---

## Core Principle

> No downstream recommendation may claim event-aware reasoning unless its event context is persisted in `interpreted_events` and visible through `WorldModelContextProvider`.

---

## Problem Statement

The system has four data chain断点 that prevent "职业交易员式分析":

1. **Broker sync loses historical position timing** — `broker_positions` has no `first_seen_at`. Every sync deletes and re-inserts rows with `synced_at = now`, so new positions always get `buy_date = today`.
2. **World story events never reach Layer 2** — `MarketStoryService.generate()` writes rich `scored_events` to disk only. `interpreted_events` table stays empty. `WorldModelContextProvider` and `MarketInterpretationEngine` operate on empty memory.
3. **Action layer ignores Active Profit Plan** — `_build_actions()` and `_active_profit_plan()` are computed independently. Plan `decision=avoid` never gates the action list. Scores in `_active_opportunity_from_buy_plan()` are hardcoded constants (catalyst=45, setup=62).
4. **AVGO-type events absent from active radar** — `_position_to_intraday_candidate()` ignores `world_model_context` entirely. Earnings/catalyst events don't touch radar score or ranking.

---

## Architecture (Post-Fix)

```
Schwab/broker sync
  └─ broker_positions.first_seen_at (preserved across re-syncs)  [Patch 1a]
       └─ reconcile_to_portfolio → positions.buy_date (真实入场时间)

MarketStoryService.generate()
  └─ scored_events → wm_store.save_interpreted_event()           [Patch 1b keystone]
       └─ interpreted_events table
            ├─ WorldModelContextProvider.ticker_context()
            │    └─ WeeklyPlanService._world_model_context()
            └─ MarketInterpretationEngine.interpret_ticker()
                 └─ WeeklyPlanService._market_interpretation_context()
                      └─ _active_profit_plan()                   [Patch 2: computed before actions]
                           └─ _build_actions(active_profit_plan) [Patch 2: plan gates actions]
                                └─ TradingDeskService.get_position_intraday_radar()
                                     └─ _position_to_intraday_candidate()  [Patch 3: event-aware]
```

---

## Patch 1a — Broker Position Timing

**File**: `src/mypeice/agents/investment/broker_integration.py`

### Schema change
Add `first_seen_at TEXT` to `broker_positions` with an `ALTER TABLE` migration in `_ensure_schema()`.

### `_sync_positions()` rewrite
Remove the `DELETE FROM broker_positions` at the top of the sync. Replace with:
1. Upsert each position — ON CONFLICT updates quantity/price/synced_at but **excludes** `first_seen_at`.
2. After all upserts, delete rows for this account whose ticker is not in the current API response (closed positions).

```sql
ON CONFLICT(broker, account_id_hash, ticker) DO UPDATE SET
    quantity           = excluded.quantity,
    market_value       = excluded.market_value,
    average_cost       = excluded.average_cost,
    current_price      = excluded.current_price,
    unrealized_pnl     = excluded.unrealized_pnl,
    unrealized_pnl_pct = excluded.unrealized_pnl_pct,
    asset_type         = excluded.asset_type,
    synced_at          = excluded.synced_at
    -- first_seen_at intentionally excluded: first write wins
```

### `reconcile_to_portfolio()` change
```python
buy_date = existing_buy_dates.get(ticker) \
    or (row.get("first_seen_at") or row["synced_at"])[:10]
```

---

## Patch 1b — MarketStory Event Persistence (Keystone)

**File**: `src/mypeice/agents/investment/market_story.py`

### Constructor
```python
def __init__(self, ..., wm_store: WorldModelStore | None = None) -> None:
    ...
    self._wm_store = wm_store
```

### `generate()` — add persistence step
After `scored_events` are produced, before writing to disk:
```python
events_persisted = self._persist_events_to_wm(scored_events, story_date)
```
Include `events_persisted` in the returned metadata dict.

### `_persist_events_to_wm(events, story_date)` — new private method
**Filter**: `impact_score >= 30` AND `affected_tickers` non-empty.

**Field mapping**:

| `interpreted_events` field | Source |
|---|---|
| `event_type` | `event["event_type"]` |
| `affected_tickers` | `event["affected_tickers"]` |
| `direction` | `event["direction"]` |
| `confidence` | `"high"` if score≥70, `"medium"` if ≥40, else `"low"` |
| `time_horizon` | `event.get("time_horizon", "1-2w")` |
| `money_type` | `event.get("money_type", "unknown")` |
| `expected_mechanism` | `event.get("summary") or event["title"]` |
| `invalidators` | `[]` |
| `source_title` | `event["title"]` |
| `source_url` | `event.get("url", "")` |
| `as_of` | `story_date` |

**Idempotency**: `save_interpreted_event()` uses `INSERT OR IGNORE` with a dedup key on `(tickers, event_type, as_of, direction)`. Repeated generates on the same day are safe.

Returns count of newly inserted events.

---

## Patch 2 — Action Layer Follows Active Profit Plan

**File**: `src/mypeice/agents/investment/weekly_plan.py`

### Execution order fix in `generate()`
Move `wm_context`, `market_interpretation`, and `active_profit_plan` to **before** `_build_actions()`. Current order is inverted.

New order:
```
allocation → entry_timing → gems → exit_plans →
wm_context → market_interpretation → active_profit_plan →
_build_actions(active_profit_plan=active_profit_plan)
```

### `_build_actions()` — add plan gating
Add parameter `active_profit_plan: dict[str, Any] | None = None`.

Build a lookup from the plan:
```python
plan_decisions = {
    str(opp.get("ticker", "")).upper(): opp.get("decision")
    for opp in (active_profit_plan or {}).get("opportunities", [])
}
```

For each ticker in `buy_plan`:
- `decision == "avoid"` → skip (don't add to action list)
- `decision in {"watch_cash", "observe_only"}` → downgrade row to watch action, add `action_reason`
- Otherwise → pass through unchanged

### `_active_opportunity_from_buy_plan()` — dynamic scores
Replace hardcoded constants with derived values:

**catalyst_score** from `market_interpretation[ticker]["market_view"]`:

| `market_view` | catalyst_score |
|---|---|
| `bullish_confirmed` | 75 |
| `bullish_tentative` | 58 |
| `neutral` | 40 |
| `bearish_*` | 20 |
| missing/unknown | 45 |

**setup_score** from `entry_timing_verdicts[ticker]["action"]`:

| `action` | delta |
|---|---|
| `buy_now` | +10 |
| `buy_pullback` | 0 |
| `watch` / `wait_*` | −15 |
| missing | 0 |

Base setup_score = 62.

---

## Patch 3 — Radar Event-Aware Scoring

**File**: `src/mypeice/agents/investment/trading_desk.py`

### `_position_to_intraday_candidate()` — event boost
Read `world_model_context` from the position dict (already attached by `get_live_positions()`):

```python
wm = position.get("world_model_context") or {}
memory = wm.get("memory_signal", {})
recent_events = wm.get("recent_events", [])
event_boost, event_context = _event_boost(memory, recent_events)
score = max(0.0, min(100.0, score + event_boost))
```

### New function `_event_boost(memory, recent_events)`

```python
EVENT_TYPES_THAT_MATTER = {
    "earnings", "analyst_rating", "analyst_price_target", "sympathy_move"
}

def _event_boost(memory, recent_events):
    if memory.get("stance") != "use_recent_events" or not recent_events:
        return 0.0, None
    ev = recent_events[0]
    if ev.get("event_type") not in EVENT_TYPES_THAT_MATTER:
        return 0.0, None
    direction = str(ev.get("direction") or "neutral")
    boost = +15.0 if direction == "bullish" else (-10.0 if direction == "bearish" else 0.0)
    return boost, {
        "event_type": ev.get("event_type"),
        "direction": direction,
        "money_type": ev.get("money_type"),
        "time_horizon": ev.get("time_horizon"),
    }
```

### New function `_event_signal_label(event_context)`
Maps event_type → display label:
- `earnings` + bullish → `"EARNINGS_CATALYST"`
- `analyst_rating` / `analyst_price_target` → `"ANALYST_UPGRADE"` / `"ANALYST_DOWNGRADE"` by direction
- `sympathy_move` → `"SYMPATHY_MOVE"`
- else → `None`

### Output fields added to each candidate
- `event_context`: `{event_type, direction, money_type, time_horizon}` or `None`
- `event_signal`: display label string or `None`

### Radar ranking key
```python
key=lambda c: (
    _action_priority(str(c.get("action") or "")),
    bool(c.get("event_context")),        # event-aware candidates rank higher
    float(c.get("prediction_confidence") or 0),
    float(c.get("score") or 0),
),
```

---

## Implementation Order

| Order | Patch | Risk | Unblocks |
|---|---|---|---|
| 1 | P1a (broker timing) | Low | nothing blocked on it |
| 2 | P1b (story → WM store) | Medium | P2, P3 |
| 3 | P2 (action gating) | Medium | nothing (but needs P1b for real data) |
| 4 | P3 (radar enrichment) | Low | nothing (enrichment only) |

P1a and P1b can be implemented in the same commit. P2 and P3 require P1b to have real data flowing.

---

## Testing Notes

- P1a: verify `first_seen_at` is set on first sync and unchanged on subsequent syncs; verify closed positions are removed
- P1b: after `MarketStoryService.generate()`, query `interpreted_events` table and assert count > 0 for events with impact_score ≥ 30
- P2: assert that a ticker with `plan_decision=avoid` does not appear in `_build_actions()` output; assert catalyst_score varies with market_view
- P3: assert that a position with a bullish earnings event gets `event_boost == 15.0` and `event_context` is non-None
