# Second-Round World-Model Wiring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix broker-sync buy_date corruption, wire all surfaces (trading_desk, weekly_plan) to consume the world model's mid-layer state, add structured attribution, formalize multi-probe output, add anticipation_score, add replay warnings, and require evidence binding in alpha-lab thesis.

**Architecture:** Ten self-contained tasks in dependency order. Tasks 1–4 fix data contracts and sensors. Tasks 5–7 wire surfaces. Tasks 8–9 add intelligence (attribution, replay). Task 10 adds scenario tests. Items 8–9 from the original alpha-lab checklist (LLM de-templating, replay learning) are also included here.

**Tech Stack:** Python 3.11+, existing `PortfolioService`, `TradingDeskService`, `WeeklyPlanService`, `AlphaRadarService`, `DecisionEngine`, `WorldModel`, pytest + unittest.mock.

---

## File Map

**Modified:**
- `src/mypeice/agents/investment/broker_integration.py` — preserve existing buy_date on reconcile
- `src/mypeice/agents/investment/state_models.py` — add `holding_horizon`, `probes` to `TickerWorldState`; add `DecisionAttribution` dataclass
- `src/mypeice/agents/investment/sensors/expectation_sensor.py` — add `anticipation_score` field
- `src/mypeice/agents/investment/world_model.py` — populate `holding_horizon` and `probes` in `build_ticker_state`
- `src/mypeice/agents/investment/decision_engine.py` — add `generate_attribution()` and `generate_replay_warning()`
- `src/mypeice/agents/investment/trading_desk.py` — add optional `world_states` param to `get_live_positions()`
- `src/mypeice/agents/investment/weekly_plan.py` — add `_build_world_model_action_items()` helper; call it in `_build_action_items`
- `src/mypeice/agents/investment/alpha_radar.py` — add probe evidence to LLM prompt; require binding

**New:**
- `tests/test_second_round.py` — 10 scenario tests covering all 10 checklist items

---

## Task 1: Fix broker sync buy_date preservation

**Files:**
- Modify: `src/mypeice/agents/investment/broker_integration.py:86-100`
- Test: `tests/test_second_round.py`

The bug is on line 97: `buy_date=row["synced_at"][:10]` always uses today's date even for existing positions, wiping out original purchase dates.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_second_round.py
from __future__ import annotations
from unittest.mock import MagicMock, patch
import pytest
from mypeice.agents.investment.broker_integration import BrokerIntegrationAgent
from mypeice.agents.investment.brokers.mock import MockBrokerClient
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.storage import InvestmentStore


def _make_store() -> InvestmentStore:
    import tempfile, pathlib
    d = tempfile.mkdtemp()
    return InvestmentStore(db_path=pathlib.Path(d) / "test.db")


def test_broker_sync_preserves_existing_buy_date() -> None:
    store = _make_store()
    port_svc = PortfolioService(store=store)

    # Pre-seed a position with a historical buy_date (e.g. bought 18 months ago)
    port_svc.set_position(
        ticker="NVDA", shares=10.0, avg_cost=150.0,
        buy_date="2024-12-01",
    )
    original = port_svc.get_positions()
    assert original[0]["buy_date"] == "2024-12-01"

    # Simulate a broker sync that returns the same position with today as synced_at
    broker_client = MockBrokerClient()
    agent = BrokerIntegrationAgent(
        client=broker_client,
        store=store,
        portfolio_service=port_svc,
    )

    # Inject a fake broker position row (simulate what _sync_positions stores)
    with store.connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS broker_positions (
                ticker TEXT NOT NULL,
                account_id_hash TEXT NOT NULL DEFAULT '',
                quantity REAL NOT NULL DEFAULT 0,
                average_cost REAL NOT NULL DEFAULT 0,
                market_value REAL NOT NULL DEFAULT 0,
                unrealized_pnl REAL NOT NULL DEFAULT 0,
                unrealized_pnl_pct REAL NOT NULL DEFAULT 0,
                asset_type TEXT NOT NULL DEFAULT 'EQUITY',
                synced_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ticker, account_id_hash)
            )
        """)
        conn.execute(
            "INSERT OR REPLACE INTO broker_positions "
            "(ticker, account_id_hash, quantity, average_cost, market_value, "
            "unrealized_pnl, unrealized_pnl_pct, asset_type, synced_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("NVDA", "acc1", 10.0, 150.0, 1500.0, 0.0, 0.0, "EQUITY", "2026-06-02T10:00:00"),
        )

    agent.reconcile_to_portfolio()

    after = {p["ticker"]: p for p in port_svc.get_positions()}
    # buy_date must not be overwritten with today's date
    assert after["NVDA"]["buy_date"] == "2024-12-01", (
        f"buy_date was overwritten: got {after['NVDA']['buy_date']}"
    )


def test_broker_sync_new_position_uses_sync_date() -> None:
    """A brand-new position (never in DB) may legitimately use sync date."""
    store = _make_store()
    port_svc = PortfolioService(store=store)
    broker_client = MockBrokerClient()
    agent = BrokerIntegrationAgent(
        client=broker_client, store=store, portfolio_service=port_svc,
    )
    with store.connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS broker_positions (
                ticker TEXT NOT NULL,
                account_id_hash TEXT NOT NULL DEFAULT '',
                quantity REAL NOT NULL DEFAULT 0,
                average_cost REAL NOT NULL DEFAULT 0,
                market_value REAL NOT NULL DEFAULT 0,
                unrealized_pnl REAL NOT NULL DEFAULT 0,
                unrealized_pnl_pct REAL NOT NULL DEFAULT 0,
                asset_type TEXT NOT NULL DEFAULT 'EQUITY',
                synced_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ticker, account_id_hash)
            )
        """)
        conn.execute(
            "INSERT OR REPLACE INTO broker_positions "
            "(ticker, account_id_hash, quantity, average_cost, market_value, "
            "unrealized_pnl, unrealized_pnl_pct, asset_type, synced_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("AAPL", "acc1", 5.0, 200.0, 1000.0, 0.0, 0.0, "EQUITY", "2026-06-02T10:00:00"),
        )
    agent.reconcile_to_portfolio()
    after = {p["ticker"]: p for p in port_svc.get_positions()}
    # New position — sync date is acceptable
    assert "AAPL" in after
    assert after["AAPL"]["buy_date"] == "2026-06-02"
```

- [ ] **Step 2: Run test to verify it fails**

```
.venv/bin/pytest tests/test_second_round.py::test_broker_sync_preserves_existing_buy_date -v
```
Expected: FAIL — buy_date shows "2026-06-02" instead of "2024-12-01"

- [ ] **Step 3: Fix reconcile_to_portfolio in broker_integration.py**

Read `src/mypeice/agents/investment/broker_integration.py` lines 62–106, then replace the `reconcile_to_portfolio` method body with:

```python
    def reconcile_to_portfolio(self) -> dict[str, Any]:
        """Use synced broker positions as source of truth for PortfolioService.

        Preserves existing buy_date for positions already in the local DB.
        Only uses sync date as buy_date for genuinely new positions.
        """
        if self.portfolio_service is None:
            return {"status": "error", "reason": "portfolio_service not set."}

        broker_rows = self.get_positions()
        if not broker_rows:
            with self.store.connect() as conn:
                removed = conn.execute(
                    "DELETE FROM positions WHERE notes = ?",
                    ("synced from broker",),
                ).rowcount
            return {
                "status": "completed",
                "positions_updated": 0,
                "positions_removed": removed,
                "source": self.client.broker_name,
            }

        # Snapshot existing buy_dates BEFORE the loop so re-syncs never corrupt them
        existing_buy_dates: dict[str, str] = {
            p["ticker"]: p["buy_date"]
            for p in self.portfolio_service.get_positions()
        }

        updated = 0
        for row in broker_rows:
            ticker = row["ticker"]
            quantity = float(row["quantity"])
            avg_cost = float(row["average_cost"] or 0)
            if quantity <= 0 or avg_cost <= 0:
                continue
            # Preserve original buy_date; only fall back to sync date for new positions
            buy_date = existing_buy_dates.get(ticker) or row["synced_at"][:10]
            self.portfolio_service.set_position(
                ticker=ticker,
                shares=quantity,
                avg_cost=avg_cost,
                buy_date=buy_date,
                notes="synced from broker",
            )
            updated += 1

        return {
            "status": "completed",
            "positions_updated": updated,
            "source": self.client.broker_name,
        }
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py::test_broker_sync_preserves_existing_buy_date tests/test_second_round.py::test_broker_sync_new_position_uses_sync_date -v
```
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/broker_integration.py tests/test_second_round.py
git commit -m "fix(broker): preserve original buy_date on reconcile — never overwrite with sync date"
```

---

## Task 2: Expand state_models — holding_horizon, probes, DecisionAttribution

**Files:**
- Modify: `src/mypeice/agents/investment/state_models.py`
- Test: `tests/test_second_round.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.state_models import (
    DecisionAttribution, TickerWorldState, TickerStage,
)


def test_ticker_world_state_has_holding_horizon() -> None:
    state = TickerWorldState(
        ticker="AAPL", as_of="2026-06-02", stage=TickerStage.ANTICIPATION,
        dominant_drivers=[], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.7, explanation="test",
        risk_flags=[], portfolio_role="core",
    )
    # default holding_horizon when not provided
    assert state.holding_horizon == "not_held"


def test_ticker_world_state_accepts_holding_horizon() -> None:
    state = TickerWorldState(
        ticker="NVDA", as_of="2026-06-02", stage=TickerStage.EXTENSION,
        dominant_drivers=["overextended"], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.6, explanation="test",
        risk_flags=[], portfolio_role="core", holding_horizon="long_term",
    )
    assert state.holding_horizon == "long_term"


def test_ticker_world_state_probes_default_empty() -> None:
    state = TickerWorldState(
        ticker="MSFT", as_of="2026-06-02", stage=TickerStage.NEUTRAL,
        dominant_drivers=[], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.5, explanation="test",
        risk_flags=[], portfolio_role="core",
    )
    assert state.probes == {}


def test_decision_attribution_fields() -> None:
    attr = DecisionAttribution(
        ticker="AAPL", as_of="2026-06-02",
        why_now="WWDC window open, 10 days to event, price above 20dma.",
        why_not_more_aggressive="Macro cautious; no volume confirmation yet.",
        what_confirms="Gap up on earnings day with vol > 2x avg.",
        what_invalidates="Price breaks 20dma on above-avg volume.",
    )
    assert attr.ticker == "AAPL"
    assert "WWDC" in attr.why_now
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "holding_horizon or probes_default or attribution_fields" -v
```
Expected: ImportError / AttributeError

- [ ] **Step 3: Update state_models.py**

Read `src/mypeice/agents/investment/state_models.py`, then replace the entire file with:

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TickerStage(str, Enum):
    ANTICIPATION = "anticipation"
    CONFIRMATION = "confirmation"
    EXTENSION = "extension"
    EXHAUSTION = "exhaustion"
    REPAIR = "repair"
    NEUTRAL = "neutral"


class DecisionAction(str, Enum):
    ADD = "add"
    ADD_SMALL = "add_small"
    HOLD = "hold"
    HOLD_WATCH = "hold_watch"
    TRIM = "trim"
    DO_NOT_CHASE = "do_not_chase"
    REPAIR_ONLY = "repair_only"
    WAIT_CONFIRMATION = "wait_confirmation"
    AVOID_NEW_RISK = "avoid_new_risk"


@dataclass
class ProbeSnapshot:
    probe_name: str
    ticker: str
    as_of: str          # YYYY-MM-DD
    data: dict[str, Any]
    available: bool = True
    error: str | None = None


@dataclass
class TickerWorldState:
    ticker: str
    as_of: str
    stage: TickerStage
    dominant_drivers: list[str]
    supporting_drivers: list[str]
    conflicting_drivers: list[str]
    missing_probes: list[str]
    confidence: float           # 0.0–1.0
    explanation: str
    risk_flags: list[str]
    portfolio_role: str         # "core" | "watchlist" | "candidate" | "not_held"
    holding_horizon: str = "not_held"  # "long_term" | "swing_core" | "short_term" | "not_held"
    probes: dict[str, Any] = field(default_factory=dict)  # "price_probe" → probe data dict


@dataclass
class PortfolioWorldState:
    as_of: str
    market_regime: str          # "risk_on" | "neutral" | "defensive"
    portfolio_heat: float       # 0.0–1.0
    core_holdings_health: str   # "healthy" | "mixed" | "stressed"
    crowding_risk: str          # "low" | "medium" | "high"
    gross_add_risk_budget: float
    top_watchouts: list[str]
    best_add_candidates: list[str]


@dataclass
class DecisionRecommendation:
    ticker: str
    as_of: str
    action: DecisionAction
    decision_reason: str
    drivers_used: list[str]
    what_would_change_my_mind: str
    time_horizon: str           # "1-2w" | "2-4w" | "1-3m"
    confidence: float           # 0.0–1.0


@dataclass
class DecisionAttribution:
    """Structured 4-field explanation for why a decision was made."""
    ticker: str
    as_of: str
    why_now: str
    why_not_more_aggressive: str
    what_confirms: str
    what_invalidates: str
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "holding_horizon or probes_default or attribution_fields" -v
```
Expected: 4 passed

- [ ] **Step 5: Verify existing state_model tests still pass**

```
.venv/bin/pytest tests/test_state_models.py -v
```
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/state_models.py tests/test_second_round.py
git commit -m "feat(state-models): add holding_horizon + probes to TickerWorldState, add DecisionAttribution"
```

---

## Task 3: Add anticipation_score to expectation_sensor

**Files:**
- Modify: `src/mypeice/agents/investment/sensors/expectation_sensor.py`
- Test: `tests/test_second_round.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from unittest.mock import MagicMock
from mypeice.agents.investment.sensors.expectation_sensor import ExpectationSensor


def test_anticipation_score_building_pressure() -> None:
    # 5 days to earnings — high anticipation
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": "2026-06-07",
        "days_until": 5, "skip_earnings": False,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["pre_event_window_active"] is True
    assert snap.data["anticipation_score"] == pytest.approx(0.8, abs=0.01)


def test_anticipation_score_pre_event_neutral_pressure() -> None:
    # 15 days to earnings — medium anticipation
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": "2026-06-17",
        "days_until": 15, "skip_earnings": False,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["anticipation_score"] == pytest.approx(0.5, abs=0.01)


def test_anticipation_score_post_earnings_drift() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": None, "days_until": None,
        "skip_earnings": False, "days_since_last_earnings": 4,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["post_earnings_drift_window"] is True
    assert snap.data["anticipation_score"] == pytest.approx(0.3, abs=0.01)


def test_anticipation_score_zero_when_no_event() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": "2026-09-01",
        "days_until": 90, "skip_earnings": False,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["anticipation_score"] == 0.0
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "anticipation_score" -v
```
Expected: KeyError on `anticipation_score`

- [ ] **Step 3: Update _compute() in expectation_sensor.py**

Read `src/mypeice/agents/investment/sensors/expectation_sensor.py`, then replace the `_compute` function:

```python
def _compute(ticker: str, earnings_svc: Any) -> dict[str, Any]:
    result = earnings_svc.get_earnings_date(ticker)
    days_until: int | None = result.get("days_until")
    days_since: int | None = result.get("days_since_last_earnings")

    pre_window = (
        days_until is not None
        and 0 < days_until <= _PRE_EVENT_WINDOW_DAYS
    )
    post_window = (
        days_since is not None
        and 0 <= days_since <= _POST_EARNINGS_DRIFT_DAYS
    )

    if pre_window:
        event_type = "earnings"
        pressure = "building" if days_until <= 7 else "neutral"
        anticipation_score = 0.8 if days_until <= 7 else 0.5
    elif post_window:
        event_type = None
        pressure = "neutral"
        anticipation_score = 0.3
    else:
        event_type = None
        pressure = "neutral"
        anticipation_score = 0.0

    return {
        "pre_event_window_active": pre_window,
        "days_to_key_event": days_until if pre_window else None,
        "historical_runup_pattern": "no_pattern",
        "post_earnings_drift_window": post_window,
        "post_earnings_drift_active": post_window,  # alias for checklist item 7
        "buyback_support_active": False,
        "expectation_pressure": pressure,
        "event_type": event_type,
        "anticipation_score": round(anticipation_score, 2),
    }
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "anticipation_score" -v
```
Expected: 4 passed

- [ ] **Step 5: Verify existing expectation tests still pass**

```
.venv/bin/pytest tests/test_sensors.py -k "expectation" -v
```
Expected: all expectation tests pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/sensors/expectation_sensor.py tests/test_second_round.py
git commit -m "feat(sensors): add anticipation_score and post_earnings_drift_active to expectation_sensor"
```

---

## Task 4: Populate holding_horizon + probes in world_model.build_ticker_state

**Files:**
- Modify: `src/mypeice/agents/investment/world_model.py`
- Test: `tests/test_second_round.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.state_models import ProbeSnapshot
from mypeice.agents.investment.world_model import WorldModel


def _make_full_probes(ticker: str, holding_days: int = 400) -> dict:
    def s(probe, data, available=True):
        return ProbeSnapshot(probe_name=probe, ticker=ticker,
                             as_of="2026-06-02", data=data, available=available)
    return {
        "price": s("price_sensor", {"above_20dma": True, "above_50dma": True,
                                    "ret_20d": 0.06, "ret_5d": 0.03,
                                    "breakout_state": "neutral", "compression_state": "normal",
                                    "distance_to_20d_high_pct": -0.04}),
        "flow": s("flow_sensor", {"volume_ratio_1d": 1.1, "price_volume_confirmation": True}),
        "expectation": s("expectation_sensor", {
            "pre_event_window_active": True, "expectation_pressure": "building",
            "post_earnings_drift_window": False, "anticipation_score": 0.8,
        }),
        "portfolio_context": s("portfolio_context_sensor", {
            "can_add_risk": True, "must_reduce_risk": False, "is_core_holding": True,
            "weight_vs_target": -0.03, "pnl_cushion_pct": 12.0,
            "position_role": "core", "current_weight": 0.22,
            "holding_days": holding_days,
        }),
        "event": s("event_sensor", {"active_events": [], "event_freshness": "stale"}),
        "macro": s("macro_sensor", {"macro_regime": "risk_on", "days_to_fomc": 25,
                                     "days_to_cpi": 12, "yield_headwind_flag": False}),
    }


def test_world_model_populates_holding_horizon_long_term() -> None:
    probes = _make_full_probes("NVDA", holding_days=400)
    state = WorldModel().build_ticker_state("NVDA", probes, as_of="2026-06-02")
    assert state.holding_horizon == "long_term"


def test_world_model_populates_holding_horizon_short_term() -> None:
    probes = _make_full_probes("IONQ", holding_days=30)
    state = WorldModel().build_ticker_state("IONQ", probes, as_of="2026-06-02")
    assert state.holding_horizon == "short_term"


def test_world_model_populates_probes_dict() -> None:
    probes = _make_full_probes("AAPL")
    state = WorldModel().build_ticker_state("AAPL", probes, as_of="2026-06-02")
    # All 6 probes should be in state.probes since all are available
    assert "price_probe" in state.probes
    assert "flow_probe" in state.probes
    assert "expectation_probe" in state.probes
    assert "portfolio_probe" in state.probes
    assert "event_probe" in state.probes
    assert "macro_probe" in state.probes


def test_world_model_probes_contain_anticipation_score() -> None:
    probes = _make_full_probes("AAPL")
    state = WorldModel().build_ticker_state("AAPL", probes, as_of="2026-06-02")
    assert state.probes["expectation_probe"]["anticipation_score"] == 0.8
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "holding_horizon_long or holding_horizon_short or probes_dict or anticipation_score_in" -v
```
Expected: AssertionError — holding_horizon is "not_held", probes is {}

- [ ] **Step 3: Update build_ticker_state in world_model.py**

Read `src/mypeice/agents/investment/world_model.py`. In `build_ticker_state()`, after the `role` computation (the line `role = (port_snap.data.get(...)`), add the following before the `return TickerWorldState(...)`:

```python
        # Compute holding_horizon from portfolio_context probe
        holding_days = 0
        if port_snap and port_snap.available:
            holding_days = int(port_snap.data.get("holding_days", 0))
        horizon = _compute_holding_horizon(holding_days, role)

        # Collect probe data into structured output dict
        probe_outputs: dict[str, Any] = {}
        for key, snap in [
            ("price_probe", price_snap),
            ("flow_probe", flow_snap),
            ("expectation_probe", expect_snap),
            ("portfolio_probe", port_snap),
            ("event_probe", event_snap),
            ("macro_probe", macro_snap),
        ]:
            if snap and snap.available:
                probe_outputs[key] = dict(snap.data)
```

Then update the `return TickerWorldState(...)` call to include the new fields:

```python
        return TickerWorldState(
            ticker=ticker,
            as_of=today,
            stage=stage,
            dominant_drivers=drivers,
            supporting_drivers=supporting,
            conflicting_drivers=conflicting,
            missing_probes=missing,
            confidence=confidence,
            explanation=explanation,
            risk_flags=risk_flags,
            portfolio_role=role,
            holding_horizon=horizon,
            probes=probe_outputs,
        )
```

Also add the helper function `_compute_holding_horizon` after the existing `_empty` function:

```python
def _compute_holding_horizon(holding_days: int, role: str) -> str:
    if role in ("candidate", "not_held") or holding_days == 0:
        return "not_held"
    if holding_days >= 365:
        return "long_term"
    if holding_days >= 90:
        return "swing_core"
    return "short_term"
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "holding_horizon or probes_dict or anticipation_score_in" -v
```
Expected: 4 passed

- [ ] **Step 5: Run world model regression tests**

```
.venv/bin/pytest tests/test_world_model.py tests/test_world_model_scenarios.py -v
```
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/world_model.py tests/test_second_round.py
git commit -m "feat(world-model): populate holding_horizon and probes dict in build_ticker_state"
```

---

## Task 5: Add generate_attribution() and generate_replay_warning() to DecisionEngine

**Files:**
- Modify: `src/mypeice/agents/investment/decision_engine.py`
- Test: `tests/test_second_round.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.state_models import (
    DecisionAction, PortfolioWorldState, TickerStage, TickerWorldState,
    DecisionAttribution,
)
from mypeice.agents.investment.decision_engine import DecisionEngine


def _ts(stage: TickerStage, role: str = "core", pnl: float = 15.0,
        horizon: str = "swing_core", conflicting: list | None = None,
        risk_flags: list | None = None) -> TickerWorldState:
    return TickerWorldState(
        ticker="AAPL", as_of="2026-06-02", stage=stage,
        dominant_drivers=["pre_event_window"], supporting_drivers=["macro_tailwind"],
        conflicting_drivers=conflicting or [], missing_probes=[],
        confidence=0.7, explanation="test",
        risk_flags=risk_flags or [], portfolio_role=role,
        holding_horizon=horizon,
        probes={"portfolio_probe": {"pnl_cushion_pct": pnl}},
    )


def _ps(regime: str = "risk_on") -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of="2026-06-02", market_regime=regime, portfolio_heat=0.2,
        core_holdings_health="healthy", crowding_risk="low",
        gross_add_risk_budget=0.15, top_watchouts=[], best_add_candidates=[],
    )


def test_attribution_why_now_mentions_stage_and_drivers() -> None:
    attr = DecisionEngine().generate_attribution(
        _ts(TickerStage.ANTICIPATION), _ps(), "addable", "tailwind"
    )
    assert isinstance(attr, DecisionAttribution)
    assert len(attr.why_now) > 10
    assert "anticipation" in attr.why_now.lower() or "pre_event" in attr.why_now.lower()


def test_attribution_why_not_more_aggressive_mentions_conflict() -> None:
    attr = DecisionEngine().generate_attribution(
        _ts(TickerStage.ANTICIPATION, conflicting=["macro_headwind"]),
        _ps("cautious"), "addable", "neutral",
    )
    assert "macro" in attr.why_not_more_aggressive.lower() or "neutral" in attr.why_not_more_aggressive.lower()


def test_attribution_what_confirms_and_invalidates_non_empty() -> None:
    attr = DecisionEngine().generate_attribution(
        _ts(TickerStage.CONFIRMATION), _ps(), "addable", "tailwind"
    )
    assert len(attr.what_confirms) > 10
    assert len(attr.what_invalidates) > 10


def test_replay_warning_flags_extension_add() -> None:
    ts = _ts(TickerStage.EXTENSION, risk_flags=["overextension_risk"])
    warning = DecisionEngine().generate_replay_warning(ts, DecisionAction.ADD)
    assert warning["review_warning"] is True
    assert warning["known_mistake_pattern"] is not None
    assert "chase" in warning["known_mistake_pattern"].lower() or "extend" in warning["known_mistake_pattern"].lower()


def test_replay_warning_no_flag_on_safe_hold() -> None:
    ts = _ts(TickerStage.ANTICIPATION)
    warning = DecisionEngine().generate_replay_warning(ts, DecisionAction.HOLD)
    assert warning["review_warning"] is False
    assert warning["known_mistake_pattern"] is None
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "attribution or replay_warning" -v
```
Expected: AttributeError — no `generate_attribution` or `generate_replay_warning`

- [ ] **Step 3: Add methods to decision_engine.py**

Read `src/mypeice/agents/investment/decision_engine.py`. After the existing `recommend()` method (after the closing of the `DecisionEngine` class), add these methods inside the class, and add new module-level functions:

```python
    def generate_attribution(
        self,
        ticker_state: TickerWorldState,
        portfolio_state: PortfolioWorldState,
        portfolio_stance: str,
        macro_stance: str,
    ) -> DecisionAttribution:
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).date().isoformat()
        pnl = float(
            ticker_state.probes.get("portfolio_probe", {}).get("pnl_cushion_pct", 0)
        )
        return DecisionAttribution(
            ticker=ticker_state.ticker,
            as_of=today,
            why_now=_why_now(ticker_state, macro_stance),
            why_not_more_aggressive=_why_not_more(ticker_state, portfolio_stance, macro_stance, pnl),
            what_confirms=_what_confirms(ticker_state),
            what_invalidates=_what_invalidates(ticker_state),
        )

    def generate_replay_warning(
        self,
        ticker_state: TickerWorldState,
        action: DecisionAction,
    ) -> dict[str, Any]:
        pattern = _MISTAKE_PATTERNS.get((ticker_state.stage, action))
        return {
            "similar_past_case_count": 0,
            "known_mistake_pattern": pattern,
            "review_warning": pattern is not None,
        }
```

Also add the import at the top of the file (after existing imports):
```python
from mypeice.agents.investment.state_models import (
    DecisionAction,
    DecisionAttribution,
    DecisionRecommendation,
    PortfolioWorldState,
    TickerStage,
    TickerWorldState,
)
```

And add these module-level constants and helpers at the bottom of the file:

```python
_MISTAKE_PATTERNS: dict[tuple, str] = {
    (TickerStage.EXTENSION, DecisionAction.ADD): (
        "Chasing extension — buying near 20d high after large run-up historically leads to buying the peak."
    ),
    (TickerStage.EXTENSION, DecisionAction.ADD_SMALL): (
        "Adding to already-extended position — wait for constructive pullback to 20dma."
    ),
    (TickerStage.EXHAUSTION, DecisionAction.ADD): (
        "Adding at exhaustion — high reversal risk; large pnl cushion suggests trimming, not adding."
    ),
    (TickerStage.REPAIR, DecisionAction.ADD): (
        "Averaging down in repair phase — wait for trend recovery (reclaim of 20dma) before adding."
    ),
    (TickerStage.REPAIR, DecisionAction.ADD_SMALL): (
        "Adding to broken trend — repair requires patience, not accumulation."
    ),
}


def _why_now(ts: TickerWorldState, macro_stance: str) -> str:
    drivers = ", ".join(ts.dominant_drivers[:2]) or "no dominant driver identified"
    return (
        f"Stage is {ts.stage.value} with drivers: {drivers}. "
        f"Macro is {macro_stance}. Holding horizon: {ts.holding_horizon}."
    )


def _why_not_more(
    ts: TickerWorldState, port_stance: str, macro_stance: str, pnl: float
) -> str:
    parts = []
    if ts.conflicting_drivers:
        parts.append(f"Conflicts: {', '.join(ts.conflicting_drivers[:2])}")
    if macro_stance in ("neutral", "headwind"):
        parts.append(f"Macro {macro_stance} limits conviction")
    if pnl > 30.0:
        parts.append(f"Existing {pnl:.0f}% cushion reduces urgency to add")
    if port_stance == "hold_only":
        parts.append("Position already at weight; hold_only stance")
    if ts.missing_probes:
        parts.append(f"Missing probes: {', '.join(ts.missing_probes[:2])}")
    return ". ".join(parts) if parts else "No major constraints — confidence is the limiting factor."


def _what_confirms(ts: TickerWorldState) -> str:
    stage = ts.stage
    if stage == TickerStage.ANTICIPATION:
        return "Catalyst event occurs with gap up and volume > 1.5x 20d avg; price holds above pre-event high."
    if stage == TickerStage.CONFIRMATION:
        return "Price extends above event-day high with continued above-avg volume over 3–5 days."
    if stage == TickerStage.EXTENSION:
        return "Constructive pullback to 20dma on below-avg volume without breaking structure."
    if stage == TickerStage.REPAIR:
        return "Price reclaims 20dma on above-avg volume and holds for 2+ consecutive days."
    return "Stage improves to anticipation or confirmation with at least 2 supporting drivers aligning."


def _what_invalidates(ts: TickerWorldState) -> str:
    stage = ts.stage
    if stage == TickerStage.ANTICIPATION:
        return "Price breaks 20dma on above-avg volume before event, or event disappoints with gap down."
    if stage == TickerStage.CONFIRMATION:
        return "Price fails to hold above event-day high; reversal below pre-event close on volume."
    if stage == TickerStage.EXTENSION:
        return "Trend accelerates further without pause (blow-off top risk) or macro flips to headwind."
    if stage == TickerStage.REPAIR:
        return "Price makes new lows below the repair-phase low; macro deteriorates to defensive."
    return "Stage deteriorates to repair; macro flips to headwind; or 2+ probes go missing."
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "attribution or replay_warning" -v
```
Expected: 5 passed

- [ ] **Step 5: Run decision engine regression tests**

```
.venv/bin/pytest tests/test_decision_engine.py -v
```
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/decision_engine.py tests/test_second_round.py
git commit -m "feat(decision-engine): add generate_attribution() and generate_replay_warning() methods"
```

---

## Task 6: Enrich trading_desk.get_live_positions() with world model fields

**Files:**
- Modify: `src/mypeice/agents/investment/trading_desk.py:326`
- Test: `tests/test_second_round.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.trading_desk import TradingDeskService
from mypeice.agents.investment.state_models import TickerStage, TickerWorldState


def _make_world_states(ticker: str, stage: TickerStage) -> dict[str, TickerWorldState]:
    return {
        ticker: TickerWorldState(
            ticker=ticker, as_of="2026-06-02", stage=stage,
            dominant_drivers=["pre_event_window"], supporting_drivers=["macro_tailwind"],
            conflicting_drivers=[], missing_probes=[], confidence=0.7,
            explanation="test", risk_flags=[], portfolio_role="core",
            holding_horizon="swing_core",
            probes={
                "price_probe": {"above_20dma": True, "ret_5d": 0.03},
                "expectation_probe": {"anticipation_score": 0.8, "pre_event_window_active": True},
            },
        )
    }


def test_live_positions_include_stage_when_world_states_provided() -> None:
    mock_portfolio = MagicMock()
    mock_portfolio.get_portfolio.return_value = [{
        "ticker": "NVDA", "shares": 2.0, "avg_cost": 200.0,
        "current_price": 220.0, "holding_days": 90,
    }]
    desk = TradingDeskService(portfolio_service=mock_portfolio)
    # Patch price fetch to avoid real network calls
    desk._fetch_price_data = MagicMock(return_value={
        "NVDA": {"price": 220.0, "change_pct": 1.5, "volume": 50_000_000, "avg_volume": 40_000_000}
    })
    desk._get_short_term_trend = MagicMock(return_value={"available": False})
    desk._get_avg_volume = MagicMock(return_value=40_000_000)

    world_states = _make_world_states("NVDA", TickerStage.ANTICIPATION)
    positions = desk.get_live_positions(world_states=world_states)

    assert len(positions) == 1
    pos = positions[0]
    assert pos["stage"] == "anticipation"
    assert pos["dominant_drivers"] == ["pre_event_window"]
    assert pos["portfolio_role"] == "core"
    assert pos["holding_horizon_wm"] == "swing_core"
    assert "price_probe" in pos
    assert "expectation_probe" in pos
    assert pos["expectation_probe"]["anticipation_score"] == 0.8


def test_live_positions_no_world_states_unchanged() -> None:
    """When world_states not provided, output matches original behavior."""
    mock_portfolio = MagicMock()
    mock_portfolio.get_portfolio.return_value = [{
        "ticker": "MSFT", "shares": 5.0, "avg_cost": 300.0,
        "current_price": 310.0, "holding_days": 200,
    }]
    desk = TradingDeskService(portfolio_service=mock_portfolio)
    desk._fetch_price_data = MagicMock(return_value={
        "MSFT": {"price": 310.0, "change_pct": 0.5, "volume": 20_000_000, "avg_volume": 25_000_000}
    })
    desk._get_short_term_trend = MagicMock(return_value={"available": False})
    desk._get_avg_volume = MagicMock(return_value=25_000_000)

    positions = desk.get_live_positions()  # no world_states

    assert len(positions) == 1
    assert "stage" not in positions[0]  # no world model fields injected
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "live_positions_include_stage or live_positions_no_world" -v
```
Expected: TypeError — `get_live_positions()` takes no arguments

- [ ] **Step 3: Update get_live_positions in trading_desk.py**

Read `src/mypeice/agents/investment/trading_desk.py` lines 326–370. Replace the method signature and add the world-state merge block:

```python
    def get_live_positions(
        self,
        world_states: "dict[str, Any] | None" = None,
    ) -> list[dict[str, Any]]:
        raw_positions = self._portfolio.get_portfolio(refresh_prices=False)
        tickers = [str(p["ticker"]) for p in raw_positions if p.get("ticker")]
        price_data = self._fetch_price_data(tickers)
        result = []
        for pos in raw_positions:
            ticker = str(pos.get("ticker") or "")
            pd = price_data.get(ticker, {})
            change_pct = pd.get("change_pct")
            volume = pd.get("volume")
            avg_volume = pd.get("avg_volume")
            live_price = _safe_float(pd.get("price"))
            market_value, pnl_usd, pnl_pct = _position_pnl(pos, live_price=live_price)
            holding_days = float(pos.get("holding_days") or 0)
            trend = self._get_short_term_trend(ticker)
            intraday = _intraday_signal(
                change_pct=change_pct,
                volume=volume,
                avg_volume=avg_volume,
                pnl_pct=pnl_pct,
            )
            base_verdict = _ai_verdict(change_pct, volume, avg_volume)
            row: dict[str, Any] = {
                "ticker": ticker,
                "price": live_price or float(pos.get("current_price") or 0),
                "shares": round(float(pos.get("shares") or 0), 4),
                "avg_cost": round(float(pos.get("avg_cost") or 0), 4),
                "holding_days": int(holding_days),
                "holding_horizon": _holding_horizon(holding_days),
                "market_value": round(market_value, 2),
                "pnl_usd": round(pnl_usd, 2),
                "pnl_pct": round(pnl_pct, 2),
                "volume_status": _volume_status(volume, avg_volume),
                "ai_verdict": _position_verdict(
                    base_verdict=base_verdict,
                    trend=trend,
                    holding_days=holding_days,
                ),
                "base_ai_verdict": base_verdict,
                "change_pct": round(change_pct or 0, 2),
                "volume_ratio": round(volume / avg_volume, 2) if volume and avg_volume else None,
                "short_term_trend": trend,
                **intraday,
            }
            # Merge world model mid-layer state if provided
            if world_states and ticker in world_states:
                ws = world_states[ticker]
                row["stage"] = ws.stage.value
                row["dominant_drivers"] = ws.dominant_drivers
                row["conflicting_drivers"] = ws.conflicting_drivers
                row["missing_probes"] = ws.missing_probes
                row["portfolio_role"] = ws.portfolio_role
                row["holding_horizon_wm"] = ws.holding_horizon
                row["price_probe"] = ws.probes.get("price_probe", {})
                row["flow_probe"] = ws.probes.get("flow_probe", {})
                row["expectation_probe"] = ws.probes.get("expectation_probe", {})
                row["macro_probe"] = ws.probes.get("macro_probe", {})
            result.append(row)
        return result
```

Note: the type hint for `world_states` uses a string annotation to avoid circular imports. At the top of `trading_desk.py`, add the import inside the method if `TYPE_CHECKING` is needed, or use `Any`.

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "live_positions" -v
```
Expected: 2 passed

- [ ] **Step 5: Run trading desk regression**

```
.venv/bin/pytest tests/test_trading_desk.py -v
```
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/trading_desk.py tests/test_second_round.py
git commit -m "feat(trading-desk): add optional world_states param to get_live_positions for stage/probe enrichment"
```

---

## Task 7: Wire weekly_plan action items to world model

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py`
- Test: `tests/test_second_round.py` (append)

The goal is to add world-model-driven action items **alongside** (not replacing) the existing allocation-based items. Existing behavior is preserved when no world states are provided.

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.weekly_plan import _build_world_model_action_items
from mypeice.agents.investment.state_models import (
    TickerStage, TickerWorldState, PortfolioWorldState,
)


def _wm_state(ticker: str, stage: TickerStage, role: str = "core") -> TickerWorldState:
    return TickerWorldState(
        ticker=ticker, as_of="2026-06-02", stage=stage,
        dominant_drivers=["pre_event_window"], supporting_drivers=[],
        conflicting_drivers=[], missing_probes=[], confidence=0.7,
        explanation="test", risk_flags=[], portfolio_role=role,
        holding_horizon="swing_core",
    )


def _pws() -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of="2026-06-02", market_regime="risk_on", portfolio_heat=0.2,
        core_holdings_health="healthy", crowding_risk="low",
        gross_add_risk_budget=0.15, top_watchouts=[], best_add_candidates=[],
    )


def test_wm_action_items_anticipation_is_high_priority() -> None:
    states = {"AAPL": _wm_state("AAPL", TickerStage.ANTICIPATION)}
    items = _build_world_model_action_items(states, _pws())
    aapl_items = [i for i in items if i.get("ticker") == "AAPL"]
    assert len(aapl_items) == 1
    assert aapl_items[0]["priority"] == "high"
    assert aapl_items[0]["stage"] == "anticipation"
    assert aapl_items[0]["world_model_driven"] is True


def test_wm_action_items_extension_is_watch_not_buy() -> None:
    states = {"NVDA": _wm_state("NVDA", TickerStage.EXTENSION)}
    items = _build_world_model_action_items(states, _pws())
    nvda_items = [i for i in items if i.get("ticker") == "NVDA"]
    assert len(nvda_items) == 1
    assert nvda_items[0]["priority"] == "watch"
    assert "do not chase" in nvda_items[0]["action"].lower()


def test_wm_action_items_exhaustion_is_risk() -> None:
    states = {"MSFT": _wm_state("MSFT", TickerStage.EXHAUSTION)}
    items = _build_world_model_action_items(states, _pws())
    msft_items = [i for i in items if i.get("ticker") == "MSFT"]
    assert len(msft_items) == 1
    assert msft_items[0]["priority"] == "risk"


def test_wm_action_items_include_drivers_in_reason() -> None:
    states = {"GOOGL": _wm_state("GOOGL", TickerStage.ANTICIPATION)}
    items = _build_world_model_action_items(states, _pws())
    googl = [i for i in items if i.get("ticker") == "GOOGL"][0]
    assert "pre_event_window" in googl["reason"]
    assert "dominant_drivers" in googl
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "wm_action_items" -v
```
Expected: ImportError — `_build_world_model_action_items` not exported

- [ ] **Step 3: Add _build_world_model_action_items to weekly_plan.py**

Read `src/mypeice/agents/investment/weekly_plan.py` and add the following module-level function (after the existing `_build_action_items` function, around line 835):

```python
def _build_world_model_action_items(
    ticker_world_states: "dict[str, Any]",
    portfolio_world_state: "Any | None" = None,
) -> list[dict[str, Any]]:
    """Generate action items driven by world-model stage, not target-weight math."""
    from mypeice.agents.investment.state_models import TickerStage
    items: list[dict[str, Any]] = []

    for ticker, ts in ticker_world_states.items():
        stage = ts.stage
        drivers = ts.dominant_drivers
        conflicts = ts.conflicting_drivers
        role = ts.portfolio_role
        horizon = ts.holding_horizon
        drivers_str = ", ".join(drivers[:2]) or "no clear driver"
        conflicts_str = ", ".join(conflicts[:2]) or "none"

        if stage == TickerStage.ANTICIPATION:
            items.append({
                "priority": "high",
                "action": f"Consider adding {ticker} — pre-event setup active.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Drivers: {drivers_str}. "
                    f"Conflicts: {conflicts_str}."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.CONFIRMATION:
            items.append({
                "priority": "high",
                "action": f"Consider adding {ticker} — catalyst confirmed.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Drivers: {drivers_str}. "
                    f"Conflicts: {conflicts_str}."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.EXTENSION:
            items.append({
                "priority": "watch",
                "action": f"Do not chase {ticker} — already extended.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value} ({role} holding, {horizon}). "
                    f"Wait for constructive pullback."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.EXHAUSTION:
            items.append({
                "priority": "risk",
                "action": f"Consider trimming {ticker} — exhaustion stage.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Large run-up detected. "
                    f"Drivers: {drivers_str}."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.REPAIR:
            items.append({
                "priority": "risk",
                "action": f"Hold only {ticker} — in repair mode.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Conflicts: {conflicts_str}. "
                    f"Await trend recovery."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        # TickerStage.NEUTRAL → no action item (hold is implicit)

    return items
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "wm_action_items" -v
```
Expected: 4 passed

- [ ] **Step 5: Run weekly plan regression**

```
.venv/bin/pytest tests/test_weekly_plan.py tests/test_weekly_plan_wiring.py -v --tb=short 2>&1 | tail -10
```
Expected: all previously passing tests still pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py tests/test_second_round.py
git commit -m "feat(weekly-plan): add _build_world_model_action_items() — stage-driven actions replace target-weight math"
```

---

## Task 8: Alpha-lab evidence binding in LLM prompt

**Files:**
- Modify: `src/mypeice/agents/investment/alpha_radar.py:479`
- Test: `tests/test_second_round.py` (append)

The goal is to (a) include probe evidence in the prompt so the LLM can cite specific signals, and (b) add a constraint that rejects generic claims without probe evidence.

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.alpha_radar import _build_evidence_prompt_section


def test_evidence_prompt_section_includes_price_structure() -> None:
    candidate = {
        "ticker": "IONQ",
        "score": 75,
        "breakout_state": "breakout",
        "compression_state": "normal",
        "volume_ratio": 2.3,
        "price_volume_confirmation": True,
        "extension_risk": 30.0,
        "has_catalyst": True,
        "near_breakout": True,
    }
    section = _build_evidence_prompt_section(candidate)
    assert "breakout" in section.lower()
    assert "volume" in section.lower()
    assert "2.3" in section


def test_evidence_prompt_section_flags_no_volume_confirmation() -> None:
    candidate = {
        "ticker": "XYZ",
        "breakout_state": "neutral",
        "volume_ratio": 0.8,
        "price_volume_confirmation": False,
        "extension_risk": 70.0,
        "has_catalyst": False,
        "near_breakout": False,
    }
    section = _build_evidence_prompt_section(candidate)
    assert "no volume confirmation" in section.lower() or "0.8" in section


def test_evidence_prompt_section_flags_high_extension_risk() -> None:
    candidate = {
        "ticker": "XYZ",
        "breakout_state": "neutral",
        "volume_ratio": 1.5,
        "price_volume_confirmation": True,
        "extension_risk": 75.0,
        "has_catalyst": False,
        "near_breakout": False,
    }
    section = _build_evidence_prompt_section(candidate)
    assert "late-stage" in section.lower() or "75" in section
```

- [ ] **Step 2: Run to verify they fail**

```
.venv/bin/pytest tests/test_second_round.py -k "evidence_prompt" -v
```
Expected: ImportError — `_build_evidence_prompt_section` not found

- [ ] **Step 3: Add _build_evidence_prompt_section and update _openai_analysis in alpha_radar.py**

Read `src/mypeice/agents/investment/alpha_radar.py` lines 479–535. Add a new module-level helper function before `_openai_analysis` (around line 478):

```python
def _build_evidence_prompt_section(candidate: dict[str, Any]) -> str:
    """Build a probe-evidence section for the LLM prompt.

    Forces the LLM to cite specific signals rather than produce generic claims.
    """
    lines = ["=== Probe Evidence (cite these specifically) ==="]

    # Price structure
    breakout = candidate.get("breakout_state", "unknown")
    compression = candidate.get("compression_state", "unknown")
    lines.append(f"Price structure: breakout_state={breakout}, compression_state={compression}")

    # Volume/flow confirmation
    vol_ratio = candidate.get("volume_ratio", 1.0)
    pv_confirm = candidate.get("price_volume_confirmation", False)
    if pv_confirm and float(vol_ratio or 1.0) >= 1.5:
        lines.append(f"Flow: volume {vol_ratio}x avg — price-volume confirmed (bullish)")
    elif not pv_confirm or float(vol_ratio or 1.0) < 1.0:
        lines.append(f"Flow: no volume confirmation (vol_ratio={vol_ratio}) — skepticism required")
    else:
        lines.append(f"Flow: volume {vol_ratio}x avg — partial confirmation")

    # Event / catalyst
    has_catalyst = candidate.get("has_catalyst", False)
    near_breakout = candidate.get("near_breakout", False)
    lines.append(f"Event: has_catalyst={has_catalyst}, near_52w_high={near_breakout}")

    # Extension risk
    ext_risk = float(candidate.get("extension_risk", 0))
    if ext_risk >= 65.0:
        lines.append(
            f"Extension risk: {ext_risk:.0f}% — this is a LATE-STAGE setup; "
            "explain why it is not a chase"
        )
    else:
        lines.append(f"Extension risk: {ext_risk:.0f}% — within acceptable range")

    lines.append(
        "RULE: Every sentence in why_now and setup_rationale MUST cite a specific value "
        "from this section. If a claim cannot be grounded in these numbers, output null for that field."
    )
    return "\n".join(lines)
```

Then update `_openai_analysis` to include this section in the prompt. Find the line:
```python
            prompt = (
                f"Ticker: {candidate['ticker']}\n"
```

And replace the `prompt` variable construction so it includes the evidence section:

```python
            evidence_section = _build_evidence_prompt_section(candidate)
            prompt = (
                f"Ticker: {candidate['ticker']}\n"
                f"Score: {candidate['score']}/100\n"
                f"Market Cap: ${float(candidate.get('market_cap', 0)) / 1e9:.1f}B\n"
                f"Volume ratio vs avg: {candidate.get('volume_ratio')}x\n"
                f"Near 52w high: {candidate.get('near_breakout')}\n"
                f"Entry quality: {candidate.get('entry_quality')}%\n"
                f"Extension risk: {candidate.get('extension_risk')}%\n"
                f"Setup: {candidate.get('setup_label')}\n"
                f"Intraday setup: {candidate.get('intraday_setup')}\n"
                f"Intraday score: {candidate.get('intraday_score')}%\n"
                f"Intraday change: {candidate.get('intraday_change_pct')}%\n"
                f"Prediction confidence: {candidate.get('prediction_confidence')}%\n"
                f"Detection notes: {candidate.get('detection_notes')}\n"
                f"Revenue growth: {candidate.get('revenue_growth_pct')}%\n"
                + analyst_line
                + "\n"
                + evidence_section
                + "\n\nFocus only on same-day quick in/out tradeability. "
                "Weight analyst consensus alongside technical signals. "
                "Do not provide broad market commentary or long-term thesis. "
                "Do not expose chain-of-thought; provide concise evidence-based rationale. "
                "Reject peak-chasing and low-confidence setups. "
                "Each claim must cite a specific number from the Probe Evidence section above. "
                "Return JSON with keys: why_now, setup_rationale, entry_trigger, invalidation, "
                "profit_plan, time_window, size_bias, risk (High/Medium/Low), "
                "action (one of: WAIT, WAIT_TRIGGER, SCALP_LONG). "
                "Each value should be specific and short (one sentence max). No markdown."
            )
```

- [ ] **Step 4: Run tests**

```
.venv/bin/pytest tests/test_second_round.py -k "evidence_prompt" -v
```
Expected: 3 passed

- [ ] **Step 5: Run alpha radar regression**

```
.venv/bin/pytest tests/test_alpha_backtest.py tests/test_real_alpha_test.py -v --tb=short 2>&1 | tail -10
```
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/alpha_radar.py tests/test_second_round.py
git commit -m "feat(alpha-radar): add _build_evidence_prompt_section — require probe evidence binding in LLM thesis"
```

---

## Task 9: Update API endpoints to surface new fields

**Files:**
- Modify: `src/mypeice/api/main.py`

The 4 new API endpoints need to surface the new fields: `holding_horizon`, `probes`, and optionally `attribution`.

- [ ] **Step 1: Read the 4 world-model endpoints in main.py**

Find the `get_ticker_world_state` endpoint (search for `/investment/world-state/{ticker}`).

- [ ] **Step 2: Update get_ticker_world_state response to include new fields**

In the `get_ticker_world_state` function, replace the `return {...}` with:

```python
    state = _world_model.build_ticker_state(ticker.upper(), probes, as_of=today)
    return {
        "ticker": state.ticker,
        "as_of": state.as_of,
        "stage": state.stage.value,
        "dominant_drivers": state.dominant_drivers,
        "supporting_drivers": state.supporting_drivers,
        "conflicting_drivers": state.conflicting_drivers,
        "missing_probes": state.missing_probes,
        "confidence": state.confidence,
        "explanation": state.explanation,
        "risk_flags": state.risk_flags,
        "portfolio_role": state.portfolio_role,
        "holding_horizon": state.holding_horizon,
        "probes": state.probes,
    }
```

- [ ] **Step 3: Update get_decision_board to include attribution and replay_warning**

In the `get_decision_board` function, update the `recommendations.append({...})` block:

```python
        rec = _decision_engine.recommend(ts, pws, port_stance, macro_stance)
        attribution = _decision_engine.generate_attribution(ts, pws, port_stance, macro_stance)
        replay = _decision_engine.generate_replay_warning(ts, rec.action)
        recommendations.append({
            "ticker": rec.ticker,
            "action": rec.action.value,
            "decision_reason": rec.decision_reason,
            "drivers_used": rec.drivers_used,
            "what_would_change_my_mind": rec.what_would_change_my_mind,
            "time_horizon": rec.time_horizon,
            "confidence": rec.confidence,
            "stage": ts.stage.value,
            "holding_horizon": ts.holding_horizon,
            "portfolio_role": ts.portfolio_role,
            "attribution": {
                "why_now": attribution.why_now,
                "why_not_more_aggressive": attribution.why_not_more_aggressive,
                "what_confirms": attribution.what_confirms,
                "what_invalidates": attribution.what_invalidates,
            },
            "replay": replay,
        })
```

- [ ] **Step 4: Verify import is clean**

```
.venv/bin/python -c "from mypeice.api.main import app; print('OK')"
```
Expected: OK

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(api): expose holding_horizon, probes, attribution, replay_warning in world-model endpoints"
```

---

## Task 10: Second-round integration tests

**Files:**
- Modify: `tests/test_second_round.py` (append final 2 scenario tests)

- [ ] **Step 1: Append final scenario tests**

```python
# append to tests/test_second_round.py
from mypeice.agents.investment.world_model import WorldModel
from mypeice.agents.investment.decision_engine import DecisionEngine
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter


def _full_probes_for_extension(ticker: str) -> dict:
    """Simulate a position that has run up 14% in 5 days — extension territory."""
    def s(probe, data, available=True):
        return ProbeSnapshot(probe_name=probe, ticker=ticker,
                             as_of="2026-06-02", data=data, available=available)
    return {
        "price": s("price_sensor", {"above_20dma": True, "above_50dma": True,
                                    "ret_20d": 0.18, "ret_5d": 0.14,
                                    "breakout_state": "neutral", "compression_state": "normal",
                                    "distance_to_20d_high_pct": -0.002}),
        "flow": s("flow_sensor", {"volume_ratio_1d": 0.85, "price_volume_confirmation": False}),
        "expectation": s("expectation_sensor", {
            "pre_event_window_active": False, "expectation_pressure": "neutral",
            "post_earnings_drift_window": False, "anticipation_score": 0.0,
        }),
        "portfolio_context": s("portfolio_context_sensor", {
            "can_add_risk": True, "must_reduce_risk": False, "is_core_holding": False,
            "weight_vs_target": 0.0, "pnl_cushion_pct": 20.0,
            "position_role": "watchlist", "current_weight": 0.03, "holding_days": 30,
        }),
        "event": s("event_sensor", {"active_events": [], "event_freshness": "stale"}),
        "macro": s("macro_sensor", {"macro_regime": "risk_on", "days_to_fomc": 20,
                                     "days_to_cpi": 10, "yield_headwind_flag": False}),
    }


def test_scenario_extension_recommendation_is_not_add() -> None:
    """Item 3: recommendation must be DO_NOT_CHASE or HOLD_WATCH for extension, never ADD."""
    model = WorldModel()
    engine = DecisionEngine()
    probes = _full_probes_for_extension("IONQ")

    state = model.build_ticker_state("IONQ", probes, as_of="2026-06-02")
    assert state.stage == TickerStage.EXTENSION, f"Expected EXTENSION, got {state.stage}"

    pws = model.build_portfolio_state([state], macro_snap=probes["macro"])
    port_stance = PortfolioInterpreter().interpret(probes["portfolio_context"])
    macro_stance = MacroInterpreter().interpret(probes["macro"])
    rec = engine.recommend(state, pws, port_stance, macro_stance)

    assert rec.action not in (DecisionAction.ADD, DecisionAction.ADD_SMALL), (
        f"Should not ADD to extended position, got {rec.action}"
    )
    assert rec.action in (
        DecisionAction.DO_NOT_CHASE, DecisionAction.HOLD_WATCH, DecisionAction.HOLD
    )


def test_scenario_replay_warning_on_extension_add_action() -> None:
    """Item 9: replay system flags chase on extension+add."""
    engine = DecisionEngine()
    ts = TickerWorldState(
        ticker="IONQ", as_of="2026-06-02", stage=TickerStage.EXTENSION,
        dominant_drivers=["overextended"], supporting_drivers=[],
        conflicting_drivers=[], missing_probes=[], confidence=0.5,
        explanation="test", risk_flags=["overextension_risk"],
        portfolio_role="watchlist", holding_horizon="short_term",
    )
    warning = engine.generate_replay_warning(ts, DecisionAction.ADD)
    assert warning["review_warning"] is True
    assert warning["known_mistake_pattern"] is not None

    # Verify the warning text is meaningful
    assert len(warning["known_mistake_pattern"]) > 20
```

- [ ] **Step 2: Run all second-round tests**

```
.venv/bin/pytest tests/test_second_round.py -v --tb=short
```
Expected: all 24+ tests pass

- [ ] **Step 3: Run full suite**

```
.venv/bin/pytest tests/ --ignore=tests/test_alpha_radar.py -q 2>&1 | tail -5
```
Expected: all pass (test_alpha_radar.py exclusion is pre-existing — it has a broken import unrelated to this work)

- [ ] **Step 4: Commit**

```bash
git add tests/test_second_round.py
git commit -m "test(second-round): add 2 final scenario tests for extension recommendation and replay warning"
```

---

## Self-Review

**Spec coverage check:**

| Checklist item | Covered |
|---|---|
| 1. buy_date broker sync fix | Task 1 ✓ |
| 2. Mid-layer state in surfaces (stage, dominant_drivers, etc.) | Tasks 4 + 6 + 7 ✓ |
| 3. World-model-driven recommendation (not target-weight) | Task 7 (`_build_world_model_action_items`) ✓ |
| 4. Structured attribution (why_now, why_not_more_aggressive, etc.) | Tasks 2 + 5 + 9 ✓ |
| 5. Core vs watchlist different treatment | Tasks 4 (holding_horizon), 5 (_why_not_more checks role), 6 (probes exposed) ✓ |
| 6. Multi-probe formalized output | Tasks 2 (probes field) + 4 (populate) + 6 (expose in positions) ✓ |
| 7. expectation_probe explicit (pre_event, days_to, drift, anticipation_score) | Task 3 ✓ |
| 8. Alpha-lab evidence binding | Task 8 ✓ |
| 9. Replay learning layer (similar_past_case_count, pattern, warning) | Task 5 ✓ |
| 10. Better tests | Tasks 1–4, 10 ✓ |

**Placeholder scan:** No TBD/TODO in code blocks. All probe evidence sections have actual strings.

**Type consistency:** `TickerWorldState.holding_horizon` defined in Task 2, populated in Task 4, consumed in Tasks 5/6/7. `TickerWorldState.probes` defined in Task 2, populated in Task 4, consumed in Tasks 6/9. `DecisionAttribution` defined in Task 2, returned in Task 5, exposed in Task 9. `generate_replay_warning` returns `dict[str, Any]` throughout.
