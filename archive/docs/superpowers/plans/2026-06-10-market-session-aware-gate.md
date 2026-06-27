# Market Session-Aware Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When the current time is outside 9:30–16:00 ET, shadow-live runs report `session_phase = SESSION_CLOSED`; stale quotes are blocked as `after_hours_stale_quote` (still no trade) instead of `stale_quote`, and after-hours blocks are excluded from daily trading failure stats (missed_opportunity_rate, blocked_reasons, daily_verdict).

**Architecture:**
- Reuse `mypeice.agents.investment.session_context.get_market_session()` (already ET-aware via zoneinfo) — a thin `detect_market_session_phase()` wrapper in `shadow_live/market_session_util.py` maps OPENING_WINDOW / REGULAR_INTRADAY / POWER_HOUR → `REGULAR_HOURS`, everything else → `SESSION_CLOSED`. Window semantics: [9:30, 16:00) ET, weekdays only — matching the existing session_context boundaries.
- `simulate_shadow_run()` computes the phase once per run and stamps `session_phase` on every signal row.
- `_attach_quote()` labels stale quotes `after_hours_stale_quote` when phase is SESSION_CLOSED (still a block — no paper trade on stale data), `stale_quote` during REGULAR_HOURS.
- `daily_shadow_report` counts `after_hours_stale_quote` separately and excludes it from missed_opportunity_rate, blocked_reasons failure stats, and daily_verdict degradation. Report carries top-level `session_phase`.

**Tech Stack:** Python stdlib `zoneinfo` (already used in this codebase — do NOT add pytz).

---

### Task 1: Market session phase wrapper

**Files:**
- Create: `src/mypeice/agents/investment/shadow_live/market_session_util.py`
- Test: `tests/test_market_session_util.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_market_session_util.py
from __future__ import annotations

from datetime import datetime, timezone

from mypeice.agents.investment.shadow_live.market_session_util import (
    REGULAR_HOURS,
    SESSION_CLOSED,
    detect_market_session_phase,
)

# 2026-06-10 is a Wednesday; ET is UTC-4 (EDT) in June.

def test_regular_intraday_is_regular_hours():
    dt = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)  # 10:00 ET
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_opening_window_is_regular_hours():
    dt = datetime(2026, 6, 10, 13, 30, tzinfo=timezone.utc)  # 9:30 ET exactly
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_power_hour_is_regular_hours():
    dt = datetime(2026, 6, 10, 19, 45, tzinfo=timezone.utc)  # 15:45 ET
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_premarket_is_closed():
    dt = datetime(2026, 6, 10, 11, 0, tzinfo=timezone.utc)  # 7:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_market_close_boundary_is_closed():
    dt = datetime(2026, 6, 10, 20, 0, tzinfo=timezone.utc)  # 16:00 ET exactly
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_after_hours_is_closed():
    dt = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_weekend_is_closed():
    dt = datetime(2026, 6, 13, 14, 0, tzinfo=timezone.utc)  # Saturday 10:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_naive_datetime_treated_as_utc():
    dt = datetime(2026, 6, 10, 14, 0)  # naive, == 10:00 ET if UTC
    assert detect_market_session_phase(dt) == REGULAR_HOURS
```

- [ ] **Step 2: Run, expect import failure**

`pytest tests/test_market_session_util.py -v` → FAIL (module not found)

- [ ] **Step 3: Implement**

```python
# src/mypeice/agents/investment/shadow_live/market_session_util.py
"""Phase 13F: market-session-aware gate phase detection.

Reuses the canonical ET session classifier in session_context; this module
only collapses the six session modes into the two phases the shadow-live
quote gate cares about.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..session_context import (
    OPENING_WINDOW,
    POWER_HOUR,
    REGULAR_INTRADAY,
    get_market_session,
)

REGULAR_HOURS = "REGULAR_HOURS"
SESSION_CLOSED = "SESSION_CLOSED"

_REGULAR_MODES = {OPENING_WINDOW, REGULAR_INTRADAY, POWER_HOUR}


def detect_market_session_phase(now: datetime) -> str:
    """REGULAR_HOURS iff `now` falls in 9:30-16:00 ET on a weekday."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if get_market_session(now) in _REGULAR_MODES:
        return REGULAR_HOURS
    return SESSION_CLOSED
```

- [ ] **Step 4: Run tests** → all 8 PASS
- [ ] **Step 5: Commit** `feat(phase13f): add market session phase detection for shadow-live gate`

---

### Task 2: Stamp session_phase on signal rows + after-hours stale labeling

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/paper_execution_simulator.py`
- Test: `tests/test_phase13_schwab_shadow_live.py` (add tests)

- [ ] **Step 1: Write failing tests** (in test_phase13_schwab_shadow_live.py, reuse existing fixtures/patterns in that file — there are existing helpers for building candidates and running the simulator; follow them)

Test A: after-hours run + stale quote → `session_phase == "SESSION_CLOSED"`, `blocked_reason == "after_hours_stale_quote"`, `paper_trade_created is False`.
Test B: regular-hours run + stale quote → `session_phase == "REGULAR_HOURS"`, `blocked_reason == "stale_quote"` (unchanged behavior).
Test C: regular-hours run + fresh quote → `session_phase == "REGULAR_HOURS"`, behavior identical to before (trade created when eligible).

Use `datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)` (17:30 ET) for after-hours and the existing `RUN_TS` (14:35 UTC = 10:35 ET, regular hours) for regular.

- [ ] **Step 2: Run, expect failures** (KeyError session_phase / wrong blocked_reason)

- [ ] **Step 3: Implement in paper_execution_simulator.py**

1. Import: `from .market_session_util import REGULAR_HOURS, SESSION_CLOSED, detect_market_session_phase`
2. In `simulate_shadow_run()` after `trade_judgment_bucket = ...`: `session_phase = detect_market_session_phase(run_ts)`
3. Pass `session_phase` to `_base_signal_row(...)` and `_attach_quote(...)`.
4. `_base_signal_row` gains `session_phase: str` param; add `"session_phase": session_phase,` to the returned dict (next to `"market_session"`).
5. `_attach_quote` gains `session_phase: str` param; replace the stale branch:

```python
    elif quote.freshness_seconds is None or quote.freshness_seconds > cfg.max_quote_age_seconds:
        row["blocked_reason"] = (
            "stale_quote" if session_phase == REGULAR_HOURS else "after_hours_stale_quote"
        )
```

(Block still applies in both cases — never open a paper trade on a stale quote.)

- [ ] **Step 4: Run** `pytest tests/test_phase13_schwab_shadow_live.py -v` → new tests PASS, all existing PASS
- [ ] **Step 5: Commit** `feat(phase13f): label after-hours stale quotes separately in shadow signal rows`

---

### Task 3: Exclude after-hours blocks from daily failure stats

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/daily_shadow_report.py`
- Test: `tests/test_phase13_schwab_shadow_live.py` (extend Task 2's after-hours test or add one)

- [ ] **Step 1: Write failing test**

After-hours run with one stale-quoted candidate; assert on `result.daily_report`:
- `report["session_phase"] == "SESSION_CLOSED"`
- `report["after_hours_stale_quote_count"] == 1`
- `report["blocked_stale_quote_count"] == 0`
- `"after_hours_stale_quote" not in report["blocked_reasons"]`
- `report["missed_opportunity_rate"] == 0.0`
- `report["missed_signal_count"] == 0`
- daily_verdict not degraded by the after-hours block (with no trades created it stays `SHADOW_BLOCKED` — assert instead that a regular-hours stale row yields `blocked_stale_quote_count == 1` / after_hours count 0, and that a mixed run with one created trade + one after-hours-stale row yields `SHADOW_OK`, not `SHADOW_OK_WITH_WARNINGS`).

- [ ] **Step 2: Run, expect failures**

- [ ] **Step 3: Implement in daily_shadow_report.py**

1. `build_daily_shadow_report`: exclude after-hours from failure counter:
```python
    blocked_reasons = Counter(
        str(row.get("blocked_reason"))
        for row in signal_rows
        if row.get("blocked_reason") and row.get("blocked_reason") != "after_hours_stale_quote"
    )
```
2. Add to report dict:
```python
        "session_phase": _session_phase(signal_rows),
        "after_hours_stale_quote_count": quote_freshness_audit["after_hours_stale_quote_count"],
```
with helper:
```python
def _session_phase(rows: list[dict[str, Any]]) -> str | None:
    for row in rows:
        phase = row.get("session_phase")
        if phase:
            return str(phase)
    return None
```
3. `_missed_opportunity_rate` / `missed_signal_count`: keep counting only real failures — missed set stays `{"missing_quote", "missing_bid_ask", "stale_quote"}` (after_hours_stale_quote naturally excluded); change `missed_signal_count` to skip `after_hours_stale_quote`:
```python
        "missed_signal_count": sum(
            1
            for row in signal_rows
            if row.get("blocked_reason") and row.get("blocked_reason") != "after_hours_stale_quote"
        ),
```
4. `_quote_freshness_audit`: add
```python
    after_hours_stale = [row for row in rows if row.get("blocked_reason") == "after_hours_stale_quote"]
```
and to its return dict: `"after_hours_stale_quote_count": len(after_hours_stale),` plus `"session_phase_aware": True,`. Leave `"phase": "13E"` history intact but bump to `"13F"`.
5. `_daily_verdict`: ignore after-hours blocks:
```python
    blocked = any(
        reason
        for row in signal_rows
        if (reason := row.get("blocked_reason")) and reason != "after_hours_stale_quote"
    )
```
6. Append to `REQUIRED_DAILY_REPORT_FIELDS`: `"session_phase"`, `"after_hours_stale_quote_count"`.

- [ ] **Step 4: Run full suite** `pytest tests/test_phase13_schwab_shadow_live.py tests/test_market_session_util.py -v` → all PASS; also `pytest tests/test_phase64_shadow_monitoring.py -v` if it touches the report shape.
- [ ] **Step 5: Commit** `feat(phase13f): exclude after-hours stale blocks from daily failure stats`

---

## Verification Checklist

- [ ] `pytest tests/test_market_session_util.py tests/test_phase13_schwab_shadow_live.py -v` all PASS
- [ ] [9:30, 16:00) ET weekdays = REGULAR_HOURS; premarket / 16:00+ / weekend = SESSION_CLOSED
- [ ] After-hours stale quote: still blocks the trade, labeled `after_hours_stale_quote`, excluded from missed_opportunity_rate / missed_signal_count / blocked_reasons / daily_verdict
- [ ] Regular-hours stale quote: behavior unchanged (`stale_quote`, blocks, counted)
- [ ] Daily report carries `session_phase` and `after_hours_stale_quote_count`
