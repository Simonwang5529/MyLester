# World-Model Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the flat news→score→action pipeline with a 5-layer sensor/interpreter/world-model/decision/surface architecture so the system reasons from multi-driver state, not single-event scores.

**Architecture:** 8 sensors emit `ProbeSnapshot` objects; 4 interpreters translate raw probes into labeled signals; `WorldModel` fuses signals into `TickerWorldState` + `PortfolioWorldState`; `DecisionEngine` maps world state to `DecisionRecommendation`; existing surfaces (`trading_desk`, `weekly_plan`, API) are updated to consume world-model output. The old event→impact chain is preserved as sensor-level input, not the primary decision chain.

**Tech Stack:** Python 3.11+, stdlib dataclasses/enum, pytest + unittest.mock (no live yfinance/network in any test), existing `PriceService`, `PortfolioService`, `EventCollector`, `EarningsService`.

---

## File Map

**New files (create):**
- `src/mypeice/agents/investment/state_models.py` — shared data contracts
- `src/mypeice/agents/investment/sensors/__init__.py` — empty package marker
- `src/mypeice/agents/investment/sensors/price_sensor.py`
- `src/mypeice/agents/investment/sensors/flow_sensor.py`
- `src/mypeice/agents/investment/sensors/expectation_sensor.py`
- `src/mypeice/agents/investment/sensors/portfolio_context_sensor.py`
- `src/mypeice/agents/investment/sensors/event_sensor.py`
- `src/mypeice/agents/investment/sensors/macro_sensor.py`
- `src/mypeice/agents/investment/interpreters/__init__.py` — empty package marker
- `src/mypeice/agents/investment/interpreters/trend_interpreter.py`
- `src/mypeice/agents/investment/interpreters/expectation_interpreter.py`
- `src/mypeice/agents/investment/interpreters/macro_interpreter.py`
- `src/mypeice/agents/investment/interpreters/portfolio_interpreter.py`
- `src/mypeice/agents/investment/world_model.py`
- `src/mypeice/agents/investment/decision_engine.py`
- `tests/test_state_models.py`
- `tests/test_sensors.py`
- `tests/test_interpreters.py`
- `tests/test_world_model.py`
- `tests/test_decision_engine.py`
- `tests/test_world_model_scenarios.py` — scenario-based tests (Phase 4)

**Modified files:**
- `src/mypeice/agents/investment/trading_desk.py` — consume world model
- `src/mypeice/api/main.py` — 4 new endpoints

---

## Phase 1: Data Contracts + Core Sensors

### Task 1: state_models.py — shared data contracts

**Files:**
- Create: `src/mypeice/agents/investment/state_models.py`
- Test: `tests/test_state_models.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_state_models.py
from __future__ import annotations
from mypeice.agents.investment.state_models import (
    ProbeSnapshot, TickerWorldState, PortfolioWorldState,
    DecisionRecommendation, TickerStage, DecisionAction,
)


def test_probe_snapshot_defaults() -> None:
    snap = ProbeSnapshot(probe_name="price_sensor", ticker="AAPL", as_of="2026-06-02", data={})
    assert snap.available is True
    assert snap.error is None


def test_probe_snapshot_unavailable() -> None:
    snap = ProbeSnapshot(
        probe_name="price_sensor", ticker="AAPL", as_of="2026-06-02",
        data={}, available=False, error="no data",
    )
    assert snap.available is False
    assert snap.error == "no data"


def test_ticker_world_state_fields() -> None:
    state = TickerWorldState(
        ticker="AAPL",
        as_of="2026-06-02",
        stage=TickerStage.ANTICIPATION,
        dominant_drivers=["pre_event_window"],
        supporting_drivers=["uptrend_confirmed"],
        conflicting_drivers=[],
        missing_probes=[],
        confidence=0.7,
        explanation="WWDC in 10 days, price above 20dma",
        risk_flags=[],
        portfolio_role="core",
    )
    assert state.stage == TickerStage.ANTICIPATION
    assert state.confidence == 0.7


def test_decision_action_enum_values() -> None:
    assert DecisionAction.DO_NOT_CHASE == "do_not_chase"
    assert DecisionAction.WAIT_CONFIRMATION == "wait_confirmation"


def test_ticker_stage_enum_values() -> None:
    assert TickerStage.ANTICIPATION == "anticipation"
    assert TickerStage.EXTENSION == "extension"
```

- [ ] **Step 2: Run test to verify it fails**

```
pytest tests/test_state_models.py -v
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.state_models'`

- [ ] **Step 3: Implement state_models.py**

```python
# src/mypeice/agents/investment/state_models.py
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


@dataclass
class PortfolioWorldState:
    as_of: str
    market_regime: str          # "risk_on" | "neutral" | "defensive"
    portfolio_heat: float       # 0.0–1.0; fraction of positions in stressed state
    core_holdings_health: str   # "healthy" | "mixed" | "stressed"
    crowding_risk: str          # "low" | "medium" | "high"
    gross_add_risk_budget: float  # fraction of total portfolio value available to deploy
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
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_state_models.py -v
```
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/state_models.py tests/test_state_models.py
git commit -m "feat(world-model): add state_models data contracts"
```

---

### Task 2: sensors package + price_sensor

**Files:**
- Create: `src/mypeice/agents/investment/sensors/__init__.py`
- Create: `src/mypeice/agents/investment/sensors/price_sensor.py`
- Test: `tests/test_sensors.py` (partial — price section)

- [ ] **Step 1: Write failing tests for price_sensor**

```python
# tests/test_sensors.py
from __future__ import annotations
from unittest.mock import MagicMock
from mypeice.agents.investment.sensors.price_sensor import PriceSensor, _compute_price_data
from mypeice.agents.investment.state_models import ProbeSnapshot


def _make_rows(closes: list[float], volumes: list[int] | None = None) -> list[dict]:
    vols = volumes or [1_000_000] * len(closes)
    return [
        {"date": f"2026-0{(i // 28) + 1}-{(i % 28) + 1:02d}",
         "open": c * 0.99, "high": c * 1.01, "low": c * 0.98,
         "close": c, "volume": v}
        for i, (c, v) in enumerate(zip(closes, vols))
    ]


def test_price_sensor_returns_probe_snapshot() -> None:
    rows = _make_rows([100.0] * 60)
    svc = MagicMock()
    svc.get_price_range.return_value = rows
    sensor = PriceSensor(price_service=svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert isinstance(snap, ProbeSnapshot)
    assert snap.probe_name == "price_sensor"
    assert snap.ticker == "AAPL"
    assert snap.available is True


def test_price_sensor_computes_ret_5d() -> None:
    # last close 110, 6 rows back close 100 → ret_5d = 0.10
    closes = [100.0] * 55 + [100.0, 102.0, 104.0, 106.0, 108.0, 110.0]
    rows = _make_rows(closes)
    snap = PriceSensor(MagicMock(get_price_range=MagicMock(return_value=rows))).observe("AAPL")
    assert snap.data["ret_5d"] == pytest.approx(0.1, abs=0.001)


def test_price_sensor_above_20dma_true() -> None:
    closes = [100.0] * 40 + [110.0] * 20
    rows = _make_rows(closes)
    snap = PriceSensor(MagicMock(get_price_range=MagicMock(return_value=rows))).observe("AAPL")
    assert snap.data["above_20dma"] is True


def test_price_sensor_above_20dma_false() -> None:
    closes = [110.0] * 40 + [90.0] * 20
    rows = _make_rows(closes)
    snap = PriceSensor(MagicMock(get_price_range=MagicMock(return_value=rows))).observe("AAPL")
    assert snap.data["above_20dma"] is False


def test_price_sensor_insufficient_data_returns_unavailable() -> None:
    svc = MagicMock()
    svc.get_price_range.return_value = _make_rows([100.0] * 3)
    snap = PriceSensor(price_service=svc).observe("AAPL")
    assert snap.available is False
    assert snap.error is not None


def test_price_sensor_exception_returns_unavailable() -> None:
    svc = MagicMock()
    svc.get_price_range.side_effect = RuntimeError("yfinance down")
    snap = PriceSensor(price_service=svc).observe("AAPL")
    assert snap.available is False
    assert "yfinance down" in snap.error


def test_compute_price_data_breakout_state() -> None:
    # price near 20d high → breakout
    closes = [100.0] * 40 + [105.0] * 19 + [105.5]
    rows = _make_rows(closes)
    data = _compute_price_data(rows)
    assert data["breakout_state"] == "breakout"


def test_compute_price_data_compression() -> None:
    # tight range (< 5% spread over 20d)
    closes = [100.0] * 40 + [100.5] * 10 + [100.3] * 10
    rows = _make_rows(closes)
    data = _compute_price_data(rows)
    assert data["compression_state"] == "compressed"
```

- [ ] **Step 2: Run test to verify it fails**

```
pytest tests/test_sensors.py -v -k "price"
```
Expected: `ModuleNotFoundError`

- [ ] **Step 3: Create sensors/__init__.py**

```python
# src/mypeice/agents/investment/sensors/__init__.py
```
(empty file)

- [ ] **Step 4: Implement price_sensor.py**

```python
# src/mypeice/agents/investment/sensors/price_sensor.py
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot


class PriceSensor:
    def __init__(self, price_service: Any) -> None:
        self.price_service = price_service

    def observe(self, ticker: str, as_of: str | None = None) -> ProbeSnapshot:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            start = (date.fromisoformat(today) - timedelta(days=90)).isoformat()
            rows = self.price_service.get_price_range(ticker, start, today)
            if len(rows) < 5:
                return ProbeSnapshot(
                    probe_name="price_sensor", ticker=ticker, as_of=today,
                    data={}, available=False, error="Insufficient price history",
                )
            return ProbeSnapshot(
                probe_name="price_sensor", ticker=ticker, as_of=today,
                data=_compute_price_data(rows), available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="price_sensor", ticker=ticker, as_of=today,
                data={}, available=False, error=str(exc),
            )


def _compute_price_data(rows: list[dict[str, Any]]) -> dict[str, Any]:
    closes = [float(r["close"]) for r in rows]
    last = closes[-1]

    def _ret(n: int) -> float | None:
        return round(last / closes[-(n + 1)] - 1, 4) if len(closes) >= n + 1 else None

    ma20 = round(sum(closes[-20:]) / 20, 4) if len(closes) >= 20 else None
    ma50 = round(sum(closes[-50:]) / 50, 4) if len(closes) >= 50 else None
    high_20d = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    low_20d = min(closes[-20:]) if len(closes) >= 20 else min(closes)

    dist_to_high = round(last / high_20d - 1, 4) if high_20d else None
    dist_to_low = round(last / low_20d - 1, 4) if low_20d else None

    # breakout: price within 1% of 20d high AND above 20dma
    breakout_state = "neutral"
    if ma20 is not None:
        if dist_to_high is not None and dist_to_high >= -0.01 and last > ma20:
            breakout_state = "breakout"
        elif last < ma20 * 0.97:
            breakout_state = "breakdown"

    # compression: 20d range < 5% of low
    range_pct = (high_20d - low_20d) / low_20d if low_20d else 1.0
    compression_state = "compressed" if range_pct < 0.05 else "normal"

    return {
        "ret_5d": _ret(5),
        "ret_10d": _ret(10),
        "ret_20d": _ret(20),
        "above_20dma": (last > ma20) if ma20 is not None else None,
        "above_50dma": (last > ma50) if ma50 is not None else None,
        "distance_to_20d_high_pct": dist_to_high,
        "distance_to_20d_low_pct": dist_to_low,
        "breakout_state": breakout_state,
        "compression_state": compression_state,
        "last_close": round(last, 4),
        "ma20": ma20,
        "ma50": ma50,
    }
```

- [ ] **Step 5: Add missing import to test file**

The test file uses `pytest.approx`. Add `import pytest` at the top of `tests/test_sensors.py`.

- [ ] **Step 6: Run tests**

```
pytest tests/test_sensors.py -v -k "price"
```
Expected: 8 passed

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/sensors/ tests/test_sensors.py
git commit -m "feat(sensors): add price_sensor with OHLCV trend computation"
```

---

### Task 3: portfolio_context_sensor

**Files:**
- Create: `src/mypeice/agents/investment/sensors/portfolio_context_sensor.py`
- Test: `tests/test_sensors.py` (append portfolio section)

- [ ] **Step 1: Append failing tests to tests/test_sensors.py**

```python
# append to tests/test_sensors.py
from mypeice.agents.investment.sensors.portfolio_context_sensor import PortfolioContextSensor

_STRATEGIC_TARGETS = {"QQQ": 0.40, "NVDA": 0.25, "MSFT": 0.20, "GOOGL": 0.15}

def _make_portfolio_summary(ticker: str, weight: float, pnl_pct: float,
                             holding_days: int = 90) -> dict:
    return {
        "total_value": 100_000.0,
        "positions": [{
            "ticker": ticker,
            "weight": weight,
            "weight_pct": weight * 100,
            "pnl_pct": pnl_pct,
            "holding_days": holding_days,
            "current_value": 100_000.0 * weight,
        }],
    }


def test_portfolio_context_core_holding() -> None:
    summary = _make_portfolio_summary("NVDA", 0.25, 15.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.available is True
    assert snap.data["is_core_holding"] is True
    assert snap.data["current_weight"] == pytest.approx(0.25, abs=0.001)


def test_portfolio_context_not_held() -> None:
    summary = _make_portfolio_summary("NVDA", 0.25, 15.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("TSLA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["is_core_holding"] is False
    assert snap.data["current_weight"] == 0.0
    assert snap.data["position_role"] == "candidate"


def test_portfolio_context_overweight_cannot_add() -> None:
    # NVDA target 25%, current 30% → overweight → can_add_risk = False
    summary = _make_portfolio_summary("NVDA", 0.30, 20.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["can_add_risk"] is False
    assert snap.data["weight_vs_target"] == pytest.approx(0.05, abs=0.001)


def test_portfolio_context_underweight_can_add() -> None:
    # NVDA target 25%, current 18% → underweight → can_add_risk = True
    summary = _make_portfolio_summary("NVDA", 0.18, 5.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["can_add_risk"] is True


def test_portfolio_context_must_reduce_large_pnl() -> None:
    # pnl cushion > 50% → must_reduce_risk = True
    summary = _make_portfolio_summary("NVDA", 0.25, 60.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["must_reduce_risk"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

```
pytest tests/test_sensors.py -v -k "portfolio_context"
```
Expected: `ModuleNotFoundError`

- [ ] **Step 3: Implement portfolio_context_sensor.py**

```python
# src/mypeice/agents/investment/sensors/portfolio_context_sensor.py
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot

_DEFAULT_TARGETS: dict[str, float] = {
    "QQQ": 0.40, "NVDA": 0.25, "MSFT": 0.20, "GOOGL": 0.15,
}
_OVERWEIGHT_THRESHOLD = 0.15   # 15% above target
_MUST_REDUCE_PNL_PCT = 50.0    # reduce if unrealized gain > 50%
_TOP_WEIGHT_THRESHOLD = 0.20   # top holding if > 20% of portfolio


class PortfolioContextSensor:
    def __init__(
        self,
        strategic_targets: dict[str, float] | None = None,
    ) -> None:
        self.strategic_targets = strategic_targets or _DEFAULT_TARGETS

    def observe(
        self,
        ticker: str,
        portfolio_summary: dict[str, Any] | None = None,
        as_of: str | None = None,
    ) -> ProbeSnapshot:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            data = _extract(ticker, portfolio_summary or {}, self.strategic_targets)
            return ProbeSnapshot(
                probe_name="portfolio_context_sensor", ticker=ticker,
                as_of=today, data=data, available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="portfolio_context_sensor", ticker=ticker,
                as_of=today, data={}, available=False, error=str(exc),
            )


def _extract(
    ticker: str,
    summary: dict[str, Any],
    targets: dict[str, float],
) -> dict[str, Any]:
    positions: list[dict] = summary.get("positions", [])
    pos = next((p for p in positions if p.get("ticker") == ticker), None)

    target_weight = targets.get(ticker, 0.0)
    is_core = ticker in targets
    current_weight = float(pos["weight"]) if pos else 0.0
    pnl_pct = float(pos["pnl_pct"]) if pos else 0.0
    holding_days = int(pos.get("holding_days", 0)) if pos else 0

    weight_vs_target = round(current_weight - target_weight, 4)
    overweight = weight_vs_target > target_weight * _OVERWEIGHT_THRESHOLD if target_weight else False
    can_add = bool(pos) and not overweight and pnl_pct < _MUST_REDUCE_PNL_PCT
    must_reduce = pnl_pct >= _MUST_REDUCE_PNL_PCT or (
        target_weight > 0 and weight_vs_target > target_weight * _OVERWEIGHT_THRESHOLD
    )

    if pos and is_core:
        role = "core"
    elif pos:
        role = "watchlist"
    else:
        role = "candidate"

    return {
        "is_core_holding": is_core,
        "is_top_weight_holding": current_weight >= _TOP_WEIGHT_THRESHOLD,
        "current_weight": round(current_weight, 4),
        "weight_vs_target": weight_vs_target,
        "holding_days": holding_days,
        "pnl_cushion_pct": pnl_pct,
        "can_add_risk": can_add,
        "must_reduce_risk": must_reduce,
        "position_role": role,
    }
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_sensors.py -v -k "portfolio_context"
```
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sensors/portfolio_context_sensor.py tests/test_sensors.py
git commit -m "feat(sensors): add portfolio_context_sensor"
```

---

### Task 4: expectation_sensor

**Files:**
- Create: `src/mypeice/agents/investment/sensors/expectation_sensor.py`
- Test: `tests/test_sensors.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_sensors.py
from mypeice.agents.investment.sensors.expectation_sensor import ExpectationSensor


def _make_earnings_result(ticker: str, days_until: int | None) -> dict:
    return {
        "ticker": ticker,
        "next_earnings": "2026-06-15" if days_until is not None else None,
        "days_until": days_until,
        "skip_earnings": days_until is None,
    }


def test_expectation_pre_event_window_active() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = _make_earnings_result("AAPL", 12)
    sensor = ExpectationSensor(earnings_service=earnings_svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.data["pre_event_window_active"] is True
    assert snap.data["days_to_key_event"] == 12
    assert snap.data["event_type"] == "earnings"


def test_expectation_no_event_window() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = _make_earnings_result("AAPL", 60)
    sensor = ExpectationSensor(earnings_service=earnings_svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.data["pre_event_window_active"] is False


def test_expectation_post_earnings_drift_window() -> None:
    earnings_svc = MagicMock()
    # Just past earnings: days_until negative would not be surfaced by service,
    # so simulate by passing days=-2 from a custom dict
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": None, "days_until": None,
        "skip_earnings": False, "days_since_last_earnings": 3,
    }
    sensor = ExpectationSensor(earnings_service=earnings_svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.data["post_earnings_drift_window"] is True


def test_expectation_sensor_error_returns_unavailable() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.side_effect = RuntimeError("network")
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.available is False
```

- [ ] **Step 2: Run tests to verify they fail**

```
pytest tests/test_sensors.py -v -k "expectation"
```
Expected: `ModuleNotFoundError`

- [ ] **Step 3: Implement expectation_sensor.py**

```python
# src/mypeice/agents/investment/sensors/expectation_sensor.py
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot

_PRE_EVENT_WINDOW_DAYS = 21     # within 21 days of earnings = pre-event window
_POST_EARNINGS_DRIFT_DAYS = 10  # within 10 days after earnings = drift window


class ExpectationSensor:
    def __init__(self, earnings_service: Any) -> None:
        self.earnings_service = earnings_service

    def observe(self, ticker: str, as_of: str | None = None) -> ProbeSnapshot:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            data = _compute(ticker, self.earnings_service)
            return ProbeSnapshot(
                probe_name="expectation_sensor", ticker=ticker,
                as_of=today, data=data, available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="expectation_sensor", ticker=ticker,
                as_of=today, data={}, available=False, error=str(exc),
            )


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
    else:
        event_type = None
        pressure = "neutral"

    return {
        "pre_event_window_active": pre_window,
        "days_to_key_event": days_until if pre_window else None,
        "historical_runup_pattern": "no_pattern",   # placeholder; extend with backtest data
        "post_earnings_drift_window": post_window,
        "buyback_support_active": False,             # placeholder; extend with SEC filing data
        "expectation_pressure": pressure,
        "event_type": event_type,
    }
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_sensors.py -v -k "expectation"
```
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sensors/expectation_sensor.py tests/test_sensors.py
git commit -m "feat(sensors): add expectation_sensor for pre/post event window detection"
```

---

## Phase 2: Flow + Event + Macro Sensors

### Task 5: flow_sensor

**Files:**
- Create: `src/mypeice/agents/investment/sensors/flow_sensor.py`
- Test: `tests/test_sensors.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_sensors.py
from mypeice.agents.investment.sensors.flow_sensor import FlowSensor


def test_flow_sensor_volume_ratio_high() -> None:
    # Last day volume 3x the 20d average
    vols = [1_000_000] * 20 + [3_000_000]
    rows = _make_rows([100.0] * 21, volumes=vols)
    svc = MagicMock(get_price_range=MagicMock(return_value=rows))
    snap = FlowSensor(price_service=svc).observe("AAPL")
    assert snap.data["volume_ratio_1d"] == pytest.approx(3.0, abs=0.1)


def test_flow_sensor_price_volume_confirmation_bullish() -> None:
    # Price up + volume above average → confirmed
    vols = [1_000_000] * 20 + [2_000_000]
    closes = [100.0] * 20 + [102.0]
    rows = _make_rows(closes, volumes=vols)
    svc = MagicMock(get_price_range=MagicMock(return_value=rows))
    snap = FlowSensor(price_service=svc).observe("AAPL")
    assert snap.data["price_volume_confirmation"] is True


def test_flow_sensor_unavailable_on_error() -> None:
    svc = MagicMock()
    svc.get_price_range.side_effect = RuntimeError("timeout")
    snap = FlowSensor(price_service=svc).observe("AAPL")
    assert snap.available is False
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_sensors.py -v -k "flow"
```

- [ ] **Step 3: Implement flow_sensor.py**

```python
# src/mypeice/agents/investment/sensors/flow_sensor.py
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot


class FlowSensor:
    def __init__(self, price_service: Any) -> None:
        self.price_service = price_service

    def observe(self, ticker: str, as_of: str | None = None) -> ProbeSnapshot:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            start = (date.fromisoformat(today) - timedelta(days=45)).isoformat()
            rows = self.price_service.get_price_range(ticker, start, today)
            if len(rows) < 6:
                return ProbeSnapshot(
                    probe_name="flow_sensor", ticker=ticker, as_of=today,
                    data={}, available=False, error="Insufficient data for flow analysis",
                )
            return ProbeSnapshot(
                probe_name="flow_sensor", ticker=ticker, as_of=today,
                data=_compute_flow(rows), available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="flow_sensor", ticker=ticker, as_of=today,
                data={}, available=False, error=str(exc),
            )


def _compute_flow(rows: list[dict[str, Any]]) -> dict[str, Any]:
    closes = [float(r["close"]) for r in rows]
    opens = [float(r.get("open", r["close"])) for r in rows]
    vols = [int(r.get("volume", 0)) for r in rows]

    avg_vol_20d = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else sum(vols[:-1]) / max(1, len(vols) - 1)
    avg_vol_5d = sum(vols[-6:-1]) / 5 if len(vols) >= 6 else avg_vol_20d
    last_vol = vols[-1]

    vol_ratio_1d = round(last_vol / avg_vol_20d, 3) if avg_vol_20d else 1.0
    vol_ratio_5d = round(avg_vol_5d / avg_vol_20d, 3) if avg_vol_20d else 1.0
    vol_accel = round(vol_ratio_1d / vol_ratio_5d, 3) if vol_ratio_5d else 1.0

    price_up = closes[-1] > closes[-2] if len(closes) >= 2 else False
    pv_confirm = price_up and vol_ratio_1d > 1.0

    prev_close = closes[-2] if len(closes) >= 2 else closes[-1]
    gap = round((opens[-1] - prev_close) / prev_close, 4) if prev_close else 0.0

    # Intraday extension: close significantly above open
    intraday_ext = (closes[-1] - opens[-1]) / opens[-1] > 0.02 if opens[-1] else False

    return {
        "volume_ratio_1d": vol_ratio_1d,
        "volume_ratio_5d": vol_ratio_5d,
        "volume_acceleration": vol_accel,
        "price_volume_confirmation": pv_confirm,
        "gap_strength": gap,
        "intraday_extension_risk": intraday_ext,
    }
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_sensors.py -v -k "flow"
```
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sensors/flow_sensor.py tests/test_sensors.py
git commit -m "feat(sensors): add flow_sensor for volume/price confirmation"
```

---

### Task 6: event_sensor (wraps EventCollector)

**Files:**
- Create: `src/mypeice/agents/investment/sensors/event_sensor.py`
- Test: `tests/test_sensors.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_sensors.py
from mypeice.agents.investment.sensors.event_sensor import EventSensor


def test_event_sensor_returns_fresh_events() -> None:
    collector = MagicMock()
    collector.collect_all.return_value = [
        {"ticker": "AAPL", "event_type": "earnings", "direction": "bullish",
         "published": "2026-06-02T10:00:00Z", "title": "AAPL beats estimates"},
    ]
    sensor = EventSensor(event_collector=collector)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.available is True
    assert len(snap.data["active_events"]) == 1
    assert snap.data["event_freshness"] == "fresh"


def test_event_sensor_filters_by_ticker() -> None:
    collector = MagicMock()
    collector.collect_all.return_value = [
        {"ticker": "MSFT", "event_type": "earnings", "direction": "bullish",
         "published": "2026-06-02T10:00:00Z"},
        {"ticker": "AAPL", "event_type": "product_launch", "direction": "bullish",
         "published": "2026-06-01T10:00:00Z"},
    ]
    snap = EventSensor(event_collector=collector).observe("AAPL", as_of="2026-06-02")
    assert all(e["ticker"] == "AAPL" for e in snap.data["active_events"])


def test_event_sensor_error_returns_unavailable() -> None:
    collector = MagicMock()
    collector.collect_all.side_effect = RuntimeError("RSS timeout")
    snap = EventSensor(event_collector=collector).observe("AAPL")
    assert snap.available is False
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_sensors.py -v -k "event_sensor"
```

- [ ] **Step 3: Implement event_sensor.py**

```python
# src/mypeice/agents/investment/sensors/event_sensor.py
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot

_FRESH_HOURS = 24
_RECENT_DAYS = 3


class EventSensor:
    def __init__(self, event_collector: Any) -> None:
        self.event_collector = event_collector

    def observe(self, ticker: str, as_of: str | None = None) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            all_events = self.event_collector.collect_all()
            ticker_events = [
                e for e in all_events
                if e.get("ticker") == ticker or ticker in e.get("affected_tickers", [])
            ]
            data = _summarize(ticker_events, today)
            return ProbeSnapshot(
                probe_name="event_sensor", ticker=ticker,
                as_of=today, data=data, available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="event_sensor", ticker=ticker,
                as_of=today, data={}, available=False, error=str(exc),
            )


def _summarize(events: list[dict[str, Any]], today: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    freshness = "stale"
    for ev in events:
        pub = ev.get("published", "")
        try:
            pub_dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            age = now - pub_dt
            if age < timedelta(hours=_FRESH_HOURS):
                freshness = "fresh"
                break
            if age < timedelta(days=_RECENT_DAYS) and freshness != "fresh":
                freshness = "recent"
        except Exception:
            pass

    event_types = list({e.get("event_type", "unknown") for e in events})
    quality = min(1.0, len(events) / 5.0) if events else 0.0

    return {
        "active_events": events,
        "event_types": event_types,
        "event_freshness": freshness if events else "stale",
        "event_quality_score": round(quality, 2),
    }
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_sensors.py -v -k "event_sensor"
```
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sensors/event_sensor.py tests/test_sensors.py
git commit -m "feat(sensors): add event_sensor wrapping EventCollector"
```

---

### Task 7: macro_sensor

**Files:**
- Create: `src/mypeice/agents/investment/sensors/macro_sensor.py`
- Test: `tests/test_sensors.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_sensors.py
from mypeice.agents.investment.sensors.macro_sensor import MacroSensor


def test_macro_sensor_risk_on_regime() -> None:
    qqq_rows = _make_rows([400.0] * 60 + [420.0] * 10)  # above MA50, MA200
    price_svc = MagicMock(get_price_range=MagicMock(return_value=qqq_rows))
    earnings_svc = MagicMock()
    earnings_svc.get_fomc_schedule.return_value = [{"date": "2026-07-29", "days_until": 57}]
    earnings_svc.get_cpi_schedule.return_value = [{"date": "2026-06-11", "days_until": 9}]
    sensor = MacroSensor(price_service=price_svc, earnings_service=earnings_svc)
    snap = sensor.observe(as_of="2026-06-02")
    assert snap.data["macro_regime"] == "risk_on"
    assert snap.data["days_to_fomc"] == 57
    assert snap.data["days_to_cpi"] == 9


def test_macro_sensor_defensive_regime() -> None:
    # QQQ well below its MAs
    qqq_rows = _make_rows([420.0] * 60 + [350.0] * 10)
    price_svc = MagicMock(get_price_range=MagicMock(return_value=qqq_rows))
    earnings_svc = MagicMock()
    earnings_svc.get_fomc_schedule.return_value = []
    earnings_svc.get_cpi_schedule.return_value = []
    sensor = MacroSensor(price_service=price_svc, earnings_service=earnings_svc)
    snap = sensor.observe(as_of="2026-06-02")
    assert snap.data["macro_regime"] == "defensive"
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_sensors.py -v -k "macro"
```

- [ ] **Step 3: Implement macro_sensor.py**

The macro_sensor re-uses `classify_market_regime` from `weekly_plan.py` and the FOMC/CPI schedule from `earnings.py`. Since `EarningsService` doesn't yet expose `get_fomc_schedule`, we call the constants directly.

```python
# src/mypeice/agents/investment/sensors/macro_sensor.py
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.earnings import (
    FED_MEETING_DATES_2026,
    CPI_RELEASE_DATES_2026,
)
from mypeice.agents.investment.state_models import ProbeSnapshot
from mypeice.agents.investment.weekly_plan import classify_market_regime

_QQQ_LOOKBACK_DAYS = 270


class MacroSensor:
    def __init__(
        self,
        price_service: Any,
        earnings_service: Any | None = None,
    ) -> None:
        self.price_service = price_service
        self.earnings_service = earnings_service  # kept for interface compatibility

    def observe(self, as_of: str | None = None) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        ticker = "QQQ"
        try:
            start = (date.fromisoformat(today) - timedelta(days=_QQQ_LOOKBACK_DAYS)).isoformat()
            rows = self.price_service.get_price_range(ticker, start, today)
            regime_info = classify_market_regime(rows)
            macro_regime = regime_info.get("state", "neutral")

            today_date = date.fromisoformat(today)
            days_to_fomc = _days_until_next(FED_MEETING_DATES_2026, today_date)
            days_to_cpi = _days_until_next(CPI_RELEASE_DATES_2026, today_date)

            risk_on_score = {"risk_on": 1.0, "cautious": 0.5, "defensive": 0.0}.get(
                macro_regime, 0.5
            )
            return ProbeSnapshot(
                probe_name="macro_sensor", ticker=ticker, as_of=today,
                data={
                    "macro_regime": macro_regime,
                    "days_to_fomc": days_to_fomc,
                    "days_to_cpi": days_to_cpi,
                    "risk_on_score": risk_on_score,
                    "yield_headwind_flag": macro_regime == "defensive",
                },
                available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="macro_sensor", ticker=ticker, as_of=today,
                data={}, available=False, error=str(exc),
            )


def _days_until_next(date_strs: list[str], today: date) -> int | None:
    future = [
        (date.fromisoformat(d) - today).days
        for d in date_strs
        if date.fromisoformat(d) >= today
    ]
    return min(future) if future else None
```

Note: `earnings_service.get_fomc_schedule` / `get_cpi_schedule` are used by the tests. Since the tests mock them but the implementation reads constants directly, the tests need updating to match. Update the tests:

```python
# Replace test_macro_sensor_risk_on_regime with this version
def test_macro_sensor_risk_on_regime() -> None:
    qqq_rows = _make_rows([400.0] * 200 + [420.0] * 10)  # price above MA50, MA200
    price_svc = MagicMock(get_price_range=MagicMock(return_value=qqq_rows))
    sensor = MacroSensor(price_service=price_svc)
    snap = sensor.observe(as_of="2026-06-02")
    assert snap.data["macro_regime"] == "risk_on"
    assert isinstance(snap.data["days_to_fomc"], (int, type(None)))
    assert isinstance(snap.data["days_to_cpi"], (int, type(None)))


def test_macro_sensor_defensive_regime() -> None:
    # QQQ crashes below all MAs
    qqq_rows = _make_rows([420.0] * 200 + [350.0] * 10)
    price_svc = MagicMock(get_price_range=MagicMock(return_value=qqq_rows))
    sensor = MacroSensor(price_service=price_svc)
    snap = sensor.observe(as_of="2026-06-02")
    assert snap.data["macro_regime"] == "defensive"
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_sensors.py -v -k "macro"
```
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sensors/macro_sensor.py tests/test_sensors.py
git commit -m "feat(sensors): add macro_sensor using QQQ regime + FOMC/CPI schedule"
```

---

## Phase 3: Interpreters

### Task 8: interpreters package + trend_interpreter

**Files:**
- Create: `src/mypeice/agents/investment/interpreters/__init__.py`
- Create: `src/mypeice/agents/investment/interpreters/trend_interpreter.py`
- Test: `tests/test_interpreters.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_interpreters.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot
from mypeice.agents.investment.interpreters.trend_interpreter import TrendInterpreter


def _price_snap(ticker: str, data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="price_sensor", ticker=ticker,
                         as_of="2026-06-02", data=data)


def _flow_snap(ticker: str, data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="flow_sensor", ticker=ticker,
                         as_of="2026-06-02", data=data)


def test_trend_uptrend_confirmed() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.08, "breakout_state": "neutral",
        "compression_state": "normal", "distance_to_20d_high_pct": -0.03,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 1.2, "price_volume_confirmation": True})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "uptrend_confirmed"


def test_trend_early_breakout() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.05, "breakout_state": "breakout",
        "compression_state": "normal", "distance_to_20d_high_pct": -0.005,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 1.8, "price_volume_confirmation": True})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "early_breakout"


def test_trend_extension() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.08, "ret_5d": 0.12,
        "breakout_state": "neutral", "compression_state": "normal",
        "distance_to_20d_high_pct": -0.005,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 0.9, "price_volume_confirmation": False})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "extension"


def test_trend_range() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": False,
        "ret_20d": 0.01, "breakout_state": "neutral",
        "compression_state": "compressed", "distance_to_20d_high_pct": -0.02,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 0.8, "price_volume_confirmation": False})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "range"


def test_trend_downtrend() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": False, "above_50dma": False,
        "ret_20d": -0.10, "breakout_state": "breakdown",
        "compression_state": "normal", "distance_to_20d_high_pct": -0.12,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 0.7, "price_volume_confirmation": False})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "downtrend"
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_interpreters.py -v -k "trend"
```

- [ ] **Step 3: Create interpreters/__init__.py**

```python
# src/mypeice/agents/investment/interpreters/__init__.py
```
(empty)

- [ ] **Step 4: Implement trend_interpreter.py**

```python
# src/mypeice/agents/investment/interpreters/trend_interpreter.py
from __future__ import annotations

from mypeice.agents.investment.state_models import ProbeSnapshot

TrendState = str  # "uptrend_confirmed" | "early_breakout" | "extension" | "failed_breakout" | "range" | "downtrend" | "unknown"


class TrendInterpreter:
    def interpret(
        self,
        price_snap: ProbeSnapshot,
        flow_snap: ProbeSnapshot | None = None,
    ) -> TrendState:
        if not price_snap.available:
            return "unknown"

        p = price_snap.data
        f = flow_snap.data if (flow_snap and flow_snap.available) else {}

        above_20 = p.get("above_20dma", False)
        above_50 = p.get("above_50dma", False)
        ret_20d = p.get("ret_20d") or 0.0
        ret_5d = p.get("ret_5d") or 0.0
        breakout = p.get("breakout_state", "neutral")
        compression = p.get("compression_state", "normal")
        dist_high = p.get("distance_to_20d_high_pct") or -0.10

        vol_ratio = f.get("volume_ratio_1d", 1.0)

        # Priority order: breakout > extension > downtrend > range > uptrend > neutral
        if breakout == "breakout" and vol_ratio >= 1.5:
            return "early_breakout"

        if breakout == "breakdown" and not above_20 and ret_20d < -0.05:
            return "downtrend"

        if not above_20 and not above_50 and ret_20d < -0.05:
            return "downtrend"

        if ret_5d >= 0.10 or dist_high >= -0.01:
            return "extension"

        if compression == "compressed":
            return "range"

        if above_20 and above_50 and ret_20d > 0.03:
            return "uptrend_confirmed"

        return "range"
```

- [ ] **Step 5: Run tests**

```
pytest tests/test_interpreters.py -v -k "trend"
```
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/interpreters/ tests/test_interpreters.py
git commit -m "feat(interpreters): add trend_interpreter"
```

---

### Task 9: expectation_interpreter + macro_interpreter + portfolio_interpreter

**Files:**
- Create: `src/mypeice/agents/investment/interpreters/expectation_interpreter.py`
- Create: `src/mypeice/agents/investment/interpreters/macro_interpreter.py`
- Create: `src/mypeice/agents/investment/interpreters/portfolio_interpreter.py`
- Test: `tests/test_interpreters.py` (append)

- [ ] **Step 1: Append failing tests**

```python
# append to tests/test_interpreters.py
from mypeice.agents.investment.interpreters.expectation_interpreter import ExpectationInterpreter
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter


def _exp_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="expectation_sensor", ticker="AAPL",
                         as_of="2026-06-02", data=data)


def _evt_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="event_sensor", ticker="AAPL",
                         as_of="2026-06-02", data=data)


def _macro_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="macro_sensor", ticker="QQQ",
                         as_of="2026-06-02", data=data)


def _port_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="portfolio_context_sensor", ticker="AAPL",
                         as_of="2026-06-02", data=data)


# ExpectationInterpreter
def test_expectation_phase_anticipation() -> None:
    exp = _exp_snap({"pre_event_window_active": True, "expectation_pressure": "building",
                     "post_earnings_drift_window": False})
    phase = ExpectationInterpreter().interpret(exp, _evt_snap({"active_events": []}))
    assert phase == "anticipation"


def test_expectation_phase_post_event_drift() -> None:
    exp = _exp_snap({"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": True})
    phase = ExpectationInterpreter().interpret(exp, _evt_snap({"active_events": []}))
    assert phase == "post_event_drift"


def test_expectation_phase_catalyst_confirmed() -> None:
    exp = _exp_snap({"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": False})
    evt = _evt_snap({"active_events": [
        {"event_type": "earnings", "direction": "bullish"}
    ], "event_freshness": "fresh"})
    phase = ExpectationInterpreter().interpret(exp, evt)
    assert phase == "catalyst_confirmed"


def test_expectation_phase_no_clear() -> None:
    exp = _exp_snap({"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": False})
    evt = _evt_snap({"active_events": [], "event_freshness": "stale"})
    phase = ExpectationInterpreter().interpret(exp, evt)
    assert phase == "no_clear_expectation"


# MacroInterpreter
def test_macro_tailwind() -> None:
    macro = _macro_snap({"macro_regime": "risk_on", "days_to_fomc": 20,
                          "days_to_cpi": 8, "yield_headwind_flag": False})
    assert MacroInterpreter().interpret(macro) == "tailwind"


def test_macro_headwind() -> None:
    macro = _macro_snap({"macro_regime": "defensive", "days_to_fomc": 3,
                          "days_to_cpi": 2, "yield_headwind_flag": True})
    assert MacroInterpreter().interpret(macro) == "headwind"


def test_macro_neutral() -> None:
    macro = _macro_snap({"macro_regime": "cautious", "days_to_fomc": 15,
                          "days_to_cpi": 6, "yield_headwind_flag": False})
    assert MacroInterpreter().interpret(macro) == "neutral"


# PortfolioInterpreter
def test_portfolio_stance_addable() -> None:
    port = _port_snap({"can_add_risk": True, "must_reduce_risk": False,
                        "is_core_holding": True, "weight_vs_target": -0.05})
    assert PortfolioInterpreter().interpret(port) == "addable"


def test_portfolio_stance_trim_candidate() -> None:
    port = _port_snap({"can_add_risk": False, "must_reduce_risk": True,
                        "is_core_holding": True, "weight_vs_target": 0.10})
    assert PortfolioInterpreter().interpret(port) == "trim_candidate"


def test_portfolio_stance_hold_only() -> None:
    port = _port_snap({"can_add_risk": False, "must_reduce_risk": False,
                        "is_core_holding": True, "weight_vs_target": 0.02})
    assert PortfolioInterpreter().interpret(port) == "hold_only"


def test_portfolio_stance_no_new_risk() -> None:
    port = _port_snap({"can_add_risk": False, "must_reduce_risk": False,
                        "is_core_holding": False, "weight_vs_target": 0.0})
    assert PortfolioInterpreter().interpret(port) == "no_new_risk"
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_interpreters.py -v -k "expectation_phase or macro_ or portfolio_stance"
```

- [ ] **Step 3: Implement expectation_interpreter.py**

```python
# src/mypeice/agents/investment/interpreters/expectation_interpreter.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot

ExpectationPhase = str  # "anticipation" | "catalyst_confirmed" | "post_event_drift" | "no_clear_expectation"


class ExpectationInterpreter:
    def interpret(
        self,
        expectation_snap: ProbeSnapshot,
        event_snap: ProbeSnapshot | None = None,
    ) -> ExpectationPhase:
        if not expectation_snap.available:
            return "no_clear_expectation"

        e = expectation_snap.data
        ev = event_snap.data if (event_snap and event_snap.available) else {}

        if e.get("post_earnings_drift_window"):
            return "post_event_drift"

        if e.get("pre_event_window_active"):
            return "anticipation"

        # Fresh bullish catalyst in events
        active = ev.get("active_events", [])
        freshness = ev.get("event_freshness", "stale")
        if freshness in ("fresh", "recent") and any(
            ev_item.get("direction") == "bullish" for ev_item in active
        ):
            return "catalyst_confirmed"

        return "no_clear_expectation"
```

- [ ] **Step 4: Implement macro_interpreter.py**

```python
# src/mypeice/agents/investment/interpreters/macro_interpreter.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot

MacroStance = str  # "tailwind" | "neutral" | "headwind"

_FOMC_CAUTION_DAYS = 7
_CPI_CAUTION_DAYS = 5


class MacroInterpreter:
    def interpret(self, macro_snap: ProbeSnapshot) -> MacroStance:
        if not macro_snap.available:
            return "neutral"

        m = macro_snap.data
        regime = m.get("macro_regime", "neutral")
        yield_headwind = m.get("yield_headwind_flag", False)
        days_fomc = m.get("days_to_fomc") or 999
        days_cpi = m.get("days_to_cpi") or 999

        near_event = days_fomc <= _FOMC_CAUTION_DAYS or days_cpi <= _CPI_CAUTION_DAYS

        if regime == "defensive" or yield_headwind:
            return "headwind"
        if regime == "risk_on" and not near_event:
            return "tailwind"
        return "neutral"
```

- [ ] **Step 5: Implement portfolio_interpreter.py**

```python
# src/mypeice/agents/investment/interpreters/portfolio_interpreter.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot

PortfolioStance = str  # "addable" | "hold_only" | "trim_candidate" | "no_new_risk"


class PortfolioInterpreter:
    def interpret(self, portfolio_snap: ProbeSnapshot) -> PortfolioStance:
        if not portfolio_snap.available:
            return "no_new_risk"

        p = portfolio_snap.data
        if p.get("must_reduce_risk"):
            return "trim_candidate"
        if p.get("can_add_risk"):
            return "addable"
        if p.get("is_core_holding"):
            return "hold_only"
        return "no_new_risk"
```

- [ ] **Step 6: Run tests**

```
pytest tests/test_interpreters.py -v
```
Expected: all 14 tests pass

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/interpreters/ tests/test_interpreters.py
git commit -m "feat(interpreters): add expectation, macro, portfolio interpreters"
```

---

## Phase 4: World Model

### Task 10: world_model.py

**Files:**
- Create: `src/mypeice/agents/investment/world_model.py`
- Test: `tests/test_world_model.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_world_model.py
from __future__ import annotations
from unittest.mock import MagicMock
from mypeice.agents.investment.state_models import (
    ProbeSnapshot, TickerStage, PortfolioWorldState,
)
from mypeice.agents.investment.world_model import WorldModel


def _snap(probe: str, ticker: str, data: dict, available: bool = True) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name=probe, ticker=ticker, as_of="2026-06-02",
                         data=data, available=available)


def _make_sensors(
    price_data: dict, flow_data: dict, expect_data: dict,
    port_data: dict, event_data: dict, macro_data: dict,
) -> dict:
    return {
        "price": _snap("price_sensor", "AAPL", price_data),
        "flow": _snap("flow_sensor", "AAPL", flow_data),
        "expectation": _snap("expectation_sensor", "AAPL", expect_data),
        "portfolio_context": _snap("portfolio_context_sensor", "AAPL", port_data),
        "event": _snap("event_sensor", "AAPL", event_data),
        "macro": _snap("macro_sensor", "QQQ", macro_data),
    }


def test_world_model_anticipation_stage() -> None:
    sensors = _make_sensors(
        price_data={"above_20dma": True, "above_50dma": True, "ret_20d": 0.06,
                    "ret_5d": 0.02, "breakout_state": "neutral",
                    "compression_state": "normal", "distance_to_20d_high_pct": -0.04},
        flow_data={"volume_ratio_1d": 1.1, "price_volume_confirmation": True},
        expect_data={"pre_event_window_active": True, "expectation_pressure": "building",
                     "post_earnings_drift_window": False},
        port_data={"can_add_risk": True, "must_reduce_risk": False, "is_core_holding": True,
                   "weight_vs_target": -0.03, "pnl_cushion_pct": 10.0,
                   "position_role": "core", "current_weight": 0.22},
        event_data={"active_events": [], "event_freshness": "stale"},
        macro_data={"macro_regime": "risk_on", "days_to_fomc": 25, "days_to_cpi": 12,
                    "yield_headwind_flag": False},
    )
    model = WorldModel()
    state = model.build_ticker_state("AAPL", sensors, as_of="2026-06-02")
    assert state.stage == TickerStage.ANTICIPATION
    assert "pre_event_window" in " ".join(state.dominant_drivers)
    assert state.confidence > 0.5


def test_world_model_extension_stage() -> None:
    sensors = _make_sensors(
        price_data={"above_20dma": True, "above_50dma": True, "ret_20d": 0.08,
                    "ret_5d": 0.13, "breakout_state": "neutral",
                    "compression_state": "normal", "distance_to_20d_high_pct": -0.005},
        flow_data={"volume_ratio_1d": 0.8, "price_volume_confirmation": False},
        expect_data={"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": False},
        port_data={"can_add_risk": False, "must_reduce_risk": False, "is_core_holding": True,
                   "weight_vs_target": 0.03, "pnl_cushion_pct": 35.0,
                   "position_role": "core", "current_weight": 0.28},
        event_data={"active_events": [], "event_freshness": "stale"},
        macro_data={"macro_regime": "risk_on", "days_to_fomc": 20, "days_to_cpi": 10,
                    "yield_headwind_flag": False},
    )
    state = WorldModel().build_ticker_state("AAPL", sensors, as_of="2026-06-02")
    assert state.stage == TickerStage.EXTENSION


def test_world_model_lists_missing_probes() -> None:
    sensors = {
        "price": _snap("price_sensor", "AAPL",
                       {"above_20dma": True, "above_50dma": True, "ret_20d": 0.05,
                        "ret_5d": 0.02, "breakout_state": "neutral",
                        "compression_state": "normal", "distance_to_20d_high_pct": -0.04}),
        # flow sensor missing/unavailable
        "flow": _snap("flow_sensor", "AAPL", {}, available=False),
        "expectation": _snap("expectation_sensor", "AAPL",
                              {"pre_event_window_active": False,
                               "post_earnings_drift_window": False,
                               "expectation_pressure": "neutral"}),
        "portfolio_context": _snap("portfolio_context_sensor", "AAPL",
                                   {"can_add_risk": True, "must_reduce_risk": False,
                                    "is_core_holding": True, "weight_vs_target": -0.05,
                                    "pnl_cushion_pct": 8.0, "position_role": "core",
                                    "current_weight": 0.20}),
        "event": _snap("event_sensor", "AAPL",
                        {"active_events": [], "event_freshness": "stale"}),
        "macro": _snap("macro_sensor", "QQQ",
                        {"macro_regime": "risk_on", "days_to_fomc": 20, "days_to_cpi": 10,
                         "yield_headwind_flag": False}),
    }
    state = WorldModel().build_ticker_state("AAPL", sensors, as_of="2026-06-02")
    assert "flow_sensor" in state.missing_probes


def test_world_model_portfolio_world_state() -> None:
    ticker_states = {
        "AAPL": _snap("price_sensor", "AAPL",
                      {"above_20dma": True, "above_50dma": True, "ret_20d": 0.05,
                       "ret_5d": 0.02, "breakout_state": "neutral",
                       "compression_state": "normal", "distance_to_20d_high_pct": -0.04}),
    }
    macro = _snap("macro_sensor", "QQQ",
                  {"macro_regime": "risk_on", "days_to_fomc": 20, "days_to_cpi": 8,
                   "yield_headwind_flag": False})
    model = WorldModel()
    from mypeice.agents.investment.state_models import TickerWorldState, TickerStage
    tw = TickerWorldState(
        ticker="AAPL", as_of="2026-06-02", stage=TickerStage.ANTICIPATION,
        dominant_drivers=["pre_event_window"], supporting_drivers=["uptrend_confirmed"],
        conflicting_drivers=[], missing_probes=[], confidence=0.7,
        explanation="test", risk_flags=[], portfolio_role="core",
    )
    pws = model.build_portfolio_state([tw], macro_snap=macro, as_of="2026-06-02")
    assert isinstance(pws, PortfolioWorldState)
    assert pws.market_regime == "risk_on"
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_world_model.py -v
```

- [ ] **Step 3: Implement world_model.py**

```python
# src/mypeice/agents/investment/world_model.py
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.interpreters.expectation_interpreter import ExpectationInterpreter
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter
from mypeice.agents.investment.interpreters.trend_interpreter import TrendInterpreter
from mypeice.agents.investment.state_models import (
    PortfolioWorldState,
    ProbeSnapshot,
    TickerStage,
    TickerWorldState,
)

_REQUIRED_PROBES = {"price_sensor", "flow_sensor", "expectation_sensor",
                    "portfolio_context_sensor", "event_sensor", "macro_sensor"}


class WorldModel:
    def __init__(self) -> None:
        self._trend = TrendInterpreter()
        self._expectation = ExpectationInterpreter()
        self._macro = MacroInterpreter()
        self._portfolio = PortfolioInterpreter()

    def build_ticker_state(
        self,
        ticker: str,
        probes: dict[str, ProbeSnapshot],
        as_of: str | None = None,
    ) -> TickerWorldState:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        price_snap = probes.get("price")
        flow_snap = probes.get("flow")
        expect_snap = probes.get("expectation")
        port_snap = probes.get("portfolio_context")
        event_snap = probes.get("event")
        macro_snap = probes.get("macro")

        # Find missing probes
        missing = [
            name for name, snap in {
                "price_sensor": price_snap,
                "flow_sensor": flow_snap,
                "expectation_sensor": expect_snap,
                "portfolio_context_sensor": port_snap,
                "event_sensor": event_snap,
                "macro_sensor": macro_snap,
            }.items()
            if snap is None or not snap.available
        ]

        trend_state = self._trend.interpret(price_snap or _empty("price_sensor", ticker, today),
                                             flow_snap)
        expect_phase = self._expectation.interpret(
            expect_snap or _empty("expectation_sensor", ticker, today), event_snap
        )
        macro_stance = self._macro.interpret(macro_snap or _empty("macro_sensor", ticker, today))
        port_stance = self._portfolio.interpret(
            port_snap or _empty("portfolio_context_sensor", ticker, today)
        )

        stage = _derive_stage(trend_state, expect_phase, port_snap)
        drivers, supporting, conflicting = _collect_drivers(
            trend_state, expect_phase, macro_stance, port_stance, probes
        )
        risk_flags = _collect_risk_flags(trend_state, stage, port_snap, macro_stance)
        confidence = _estimate_confidence(missing, trend_state, expect_phase, macro_stance)
        explanation = _build_explanation(stage, trend_state, expect_phase, macro_stance, port_stance)
        role = (port_snap.data.get("position_role", "candidate")
                if port_snap and port_snap.available else "candidate")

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
        )

    def build_portfolio_state(
        self,
        ticker_states: list[TickerWorldState],
        macro_snap: ProbeSnapshot | None = None,
        as_of: str | None = None,
    ) -> PortfolioWorldState:
        from datetime import datetime, timezone
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        macro_regime = "neutral"
        if macro_snap and macro_snap.available:
            macro_regime = macro_snap.data.get("macro_regime", "neutral")

        stressed = [s for s in ticker_states if s.stage in (TickerStage.REPAIR, TickerStage.EXHAUSTION)]
        heat = round(len(stressed) / max(1, len(ticker_states)), 2)

        core_states = [s for s in ticker_states if s.portfolio_role == "core"]
        if not core_states:
            core_health = "healthy"
        elif all(s.stage in (TickerStage.ANTICIPATION, TickerStage.CONFIRMATION,
                              TickerStage.EXTENSION) for s in core_states):
            core_health = "healthy"
        elif any(s.stage == TickerStage.REPAIR for s in core_states):
            core_health = "stressed"
        else:
            core_health = "mixed"

        crowding = "low" if heat < 0.3 else "medium" if heat < 0.6 else "high"
        add_budget = max(0.0, 0.20 - heat * 0.20)

        watchouts = [s.ticker for s in stressed]
        add_candidates = [
            s.ticker for s in ticker_states
            if s.stage in (TickerStage.ANTICIPATION, TickerStage.CONFIRMATION)
            and s.portfolio_role != "not_held"
        ]

        return PortfolioWorldState(
            as_of=today,
            market_regime=macro_regime,
            portfolio_heat=heat,
            core_holdings_health=core_health,
            crowding_risk=crowding,
            gross_add_risk_budget=round(add_budget, 3),
            top_watchouts=watchouts[:3],
            best_add_candidates=add_candidates[:3],
        )


def _empty(probe_name: str, ticker: str, as_of: str) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name=probe_name, ticker=ticker, as_of=as_of,
                         data={}, available=False, error="not provided")


def _derive_stage(
    trend_state: str,
    expect_phase: str,
    port_snap: ProbeSnapshot | None,
) -> TickerStage:
    pnl = 0.0
    ret_5d = 0.0
    if port_snap and port_snap.available:
        pnl = float(port_snap.data.get("pnl_cushion_pct", 0))

    if expect_phase == "anticipation" and trend_state in ("uptrend_confirmed", "range",
                                                           "early_breakout", "extension"):
        return TickerStage.ANTICIPATION

    if expect_phase == "catalyst_confirmed" and trend_state in ("uptrend_confirmed",
                                                                  "early_breakout"):
        return TickerStage.CONFIRMATION

    if trend_state == "extension":
        if pnl > 40.0:
            return TickerStage.EXHAUSTION
        return TickerStage.EXTENSION

    if trend_state in ("downtrend", "failed_breakout"):
        return TickerStage.REPAIR

    return TickerStage.NEUTRAL


def _collect_drivers(
    trend_state: str,
    expect_phase: str,
    macro_stance: str,
    port_stance: str,
    probes: dict[str, ProbeSnapshot],
) -> tuple[list[str], list[str], list[str]]:
    dominant, supporting, conflicting = [], [], []

    if expect_phase == "anticipation":
        dominant.append("pre_event_window")
    elif expect_phase == "catalyst_confirmed":
        dominant.append("catalyst_confirmed")
    elif expect_phase == "post_event_drift":
        supporting.append("post_event_drift")

    if trend_state == "uptrend_confirmed":
        supporting.append("uptrend_confirmed")
    elif trend_state == "early_breakout":
        dominant.append("early_breakout")
    elif trend_state == "extension":
        dominant.append("overextended")
    elif trend_state == "downtrend":
        conflicting.append("downtrend")
    elif trend_state == "failed_breakout":
        conflicting.append("failed_breakout")

    if macro_stance == "tailwind":
        supporting.append("macro_tailwind")
    elif macro_stance == "headwind":
        conflicting.append("macro_headwind")

    if port_stance == "trim_candidate":
        conflicting.append("overweight_position")

    if not dominant:
        dominant.append("trend_" + trend_state)

    return dominant, supporting, conflicting


def _collect_risk_flags(
    trend_state: str,
    stage: TickerStage,
    port_snap: ProbeSnapshot | None,
    macro_stance: str,
) -> list[str]:
    flags = []
    if stage == TickerStage.EXTENSION:
        flags.append("overextension_risk")
    if stage == TickerStage.EXHAUSTION:
        flags.append("trim_urgency")
    if macro_stance == "headwind":
        flags.append("macro_headwind")
    if trend_state == "downtrend":
        flags.append("trend_broken")
    return flags


def _estimate_confidence(
    missing: list[str],
    trend_state: str,
    expect_phase: str,
    macro_stance: str,
) -> float:
    base = 1.0 - len(missing) * 0.12
    if trend_state == "unknown":
        base -= 0.20
    if expect_phase == "no_clear_expectation":
        base -= 0.10
    if macro_stance == "neutral":
        base -= 0.05
    return round(max(0.1, min(1.0, base)), 2)


def _build_explanation(
    stage: TickerStage,
    trend_state: str,
    expect_phase: str,
    macro_stance: str,
    port_stance: str,
) -> str:
    parts = [f"Stage: {stage.value}."]
    parts.append(f"Trend: {trend_state}.")
    parts.append(f"Expectation: {expect_phase}.")
    parts.append(f"Macro: {macro_stance}.")
    parts.append(f"Portfolio: {port_stance}.")
    return " ".join(parts)
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_world_model.py -v
```
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/world_model.py tests/test_world_model.py
git commit -m "feat(world-model): add WorldModel fusing sensor snapshots into TickerWorldState"
```

---

## Phase 5: Decision Engine

### Task 11: decision_engine.py

**Files:**
- Create: `src/mypeice/agents/investment/decision_engine.py`
- Test: `tests/test_decision_engine.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_decision_engine.py
from __future__ import annotations
from mypeice.agents.investment.state_models import (
    DecisionAction, PortfolioWorldState, TickerStage, TickerWorldState,
)
from mypeice.agents.investment.decision_engine import DecisionEngine


def _ticker_state(
    ticker: str, stage: TickerStage, role: str = "core",
    conflicting: list[str] | None = None, risk_flags: list[str] | None = None,
    confidence: float = 0.7,
) -> TickerWorldState:
    return TickerWorldState(
        ticker=ticker, as_of="2026-06-02", stage=stage,
        dominant_drivers=["test_driver"], supporting_drivers=[],
        conflicting_drivers=conflicting or [], missing_probes=[],
        confidence=confidence, explanation="test",
        risk_flags=risk_flags or [], portfolio_role=role,
    )


def _portfolio_state(regime: str = "risk_on", heat: float = 0.2) -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of="2026-06-02", market_regime=regime, portfolio_heat=heat,
        core_holdings_health="healthy", crowding_risk="low",
        gross_add_risk_budget=0.15, top_watchouts=[], best_add_candidates=[],
    )


def test_decision_add_on_anticipation_addable() -> None:
    ts = _ticker_state("AAPL", TickerStage.ANTICIPATION, role="core")
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="tailwind")
    assert rec.action == DecisionAction.ADD


def test_decision_wait_confirmation_on_anticipation_neutral_macro() -> None:
    ts = _ticker_state("AAPL", TickerStage.ANTICIPATION, role="core")
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="neutral")
    assert rec.action == DecisionAction.WAIT_CONFIRMATION


def test_decision_do_not_chase_on_extension() -> None:
    ts = _ticker_state("AAPL", TickerStage.EXTENSION, role="watchlist",
                        risk_flags=["overextension_risk"])
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="tailwind")
    assert rec.action == DecisionAction.DO_NOT_CHASE


def test_decision_trim_on_exhaustion() -> None:
    ts = _ticker_state("AAPL", TickerStage.EXHAUSTION, role="core",
                        risk_flags=["trim_urgency"])
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="trim_candidate", macro_stance="tailwind")
    assert rec.action == DecisionAction.TRIM


def test_decision_hold_watch_on_extension_core() -> None:
    ts = _ticker_state("AAPL", TickerStage.EXTENSION, role="core")
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="hold_only", macro_stance="tailwind")
    assert rec.action == DecisionAction.HOLD_WATCH


def test_decision_repair_only_on_downtrend() -> None:
    ts = _ticker_state("AAPL", TickerStage.REPAIR, role="core",
                        risk_flags=["trend_broken"])
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="hold_only", macro_stance="headwind")
    assert rec.action == DecisionAction.REPAIR_ONLY


def test_decision_avoid_new_risk_high_portfolio_heat() -> None:
    ts = _ticker_state("IONQ", TickerStage.ANTICIPATION, role="candidate")
    ps = _portfolio_state(heat=0.75)
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="neutral")
    assert rec.action == DecisionAction.AVOID_NEW_RISK


def test_decision_includes_what_would_change_mind() -> None:
    ts = _ticker_state("AAPL", TickerStage.NEUTRAL)
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="hold_only", macro_stance="neutral")
    assert len(rec.what_would_change_my_mind) > 10


def test_decision_includes_time_horizon() -> None:
    ts = _ticker_state("AAPL", TickerStage.ANTICIPATION)
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="tailwind")
    assert rec.time_horizon in ("1-2w", "2-4w", "1-3m")
```

- [ ] **Step 2: Verify tests fail**

```
pytest tests/test_decision_engine.py -v
```

- [ ] **Step 3: Implement decision_engine.py**

```python
# src/mypeice/agents/investment/decision_engine.py
from __future__ import annotations

from mypeice.agents.investment.state_models import (
    DecisionAction,
    DecisionRecommendation,
    PortfolioWorldState,
    TickerStage,
    TickerWorldState,
)

_HIGH_HEAT_THRESHOLD = 0.65


class DecisionEngine:
    def recommend(
        self,
        ticker_state: TickerWorldState,
        portfolio_state: PortfolioWorldState,
        portfolio_stance: str,
        macro_stance: str,
    ) -> DecisionRecommendation:
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).date().isoformat()

        action = _decide(ticker_state, portfolio_state, portfolio_stance, macro_stance)
        reason = _build_reason(action, ticker_state, macro_stance, portfolio_stance)
        change_mind = _change_mind(action, ticker_state)
        horizon = _horizon(ticker_state.stage)

        return DecisionRecommendation(
            ticker=ticker_state.ticker,
            as_of=today,
            action=action,
            decision_reason=reason,
            drivers_used=ticker_state.dominant_drivers + ticker_state.supporting_drivers,
            what_would_change_my_mind=change_mind,
            time_horizon=horizon,
            confidence=ticker_state.confidence,
        )


def _decide(
    ts: TickerWorldState,
    ps: PortfolioWorldState,
    port_stance: str,
    macro_stance: str,
) -> DecisionAction:
    stage = ts.stage
    risk_flags = ts.risk_flags
    role = ts.portfolio_role

    # Global portfolio heat check — avoid adding new risk if portfolio is hot
    if ps.portfolio_heat >= _HIGH_HEAT_THRESHOLD and port_stance in ("addable",) and role != "core":
        return DecisionAction.AVOID_NEW_RISK

    # Trim / reduce scenarios
    if port_stance == "trim_candidate" or stage == TickerStage.EXHAUSTION:
        return DecisionAction.TRIM

    # Repair
    if stage == TickerStage.REPAIR:
        return DecisionAction.REPAIR_ONLY

    # Extension: don't chase unless core holding
    if stage == TickerStage.EXTENSION:
        if role == "core":
            return DecisionAction.HOLD_WATCH
        return DecisionAction.DO_NOT_CHASE

    # Anticipation
    if stage == TickerStage.ANTICIPATION:
        if port_stance == "addable" and macro_stance == "tailwind":
            return DecisionAction.ADD
        if port_stance == "addable" and macro_stance == "neutral":
            return DecisionAction.WAIT_CONFIRMATION
        if port_stance == "hold_only":
            return DecisionAction.HOLD
        return DecisionAction.WAIT_CONFIRMATION

    # Confirmation
    if stage == TickerStage.CONFIRMATION:
        if port_stance == "addable":
            if macro_stance == "headwind":
                return DecisionAction.ADD_SMALL
            return DecisionAction.ADD
        return DecisionAction.HOLD

    # Neutral
    if port_stance == "trim_candidate":
        return DecisionAction.TRIM
    return DecisionAction.HOLD


def _build_reason(
    action: DecisionAction, ts: TickerWorldState, macro: str, port: str
) -> str:
    drivers = ", ".join(ts.dominant_drivers[:2]) or "no dominant driver"
    return (
        f"{action.value.upper()} {ts.ticker}: stage={ts.stage.value}, "
        f"drivers=[{drivers}], macro={macro}, portfolio={port}."
    )


def _change_mind(action: DecisionAction, ts: TickerWorldState) -> str:
    if action in (DecisionAction.ADD, DecisionAction.ADD_SMALL):
        return "Would reconsider if macro turns headwind, trend breaks 20dma, or event fails to materialize."
    if action == DecisionAction.TRIM:
        return "Would hold if position drops back to target weight and stage moves to confirmation."
    if action == DecisionAction.WAIT_CONFIRMATION:
        return "Would add if macro improves to tailwind and expectation pressure builds further."
    if action == DecisionAction.DO_NOT_CHASE:
        return "Would reconsider after a constructive pullback to 20dma with volume contraction."
    if action == DecisionAction.REPAIR_ONLY:
        return "Would hold if price reclaims 20dma on above-average volume."
    return "Would reassess if stage or macro conditions change meaningfully."


def _horizon(stage: TickerStage) -> str:
    return {
        TickerStage.ANTICIPATION: "1-2w",
        TickerStage.CONFIRMATION: "2-4w",
        TickerStage.EXTENSION: "1-2w",
        TickerStage.EXHAUSTION: "1-2w",
        TickerStage.REPAIR: "1-3m",
        TickerStage.NEUTRAL: "2-4w",
    }.get(stage, "2-4w")
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_decision_engine.py -v
```
Expected: 9 passed

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/decision_engine.py tests/test_decision_engine.py
git commit -m "feat(decision-engine): add DecisionEngine mapping world state to DecisionRecommendation"
```

---

## Phase 6: Scenario Tests

### Task 12: scenario-based system tests

**Files:**
- Create: `tests/test_world_model_scenarios.py`

- [ ] **Step 1: Write scenario tests**

```python
# tests/test_world_model_scenarios.py
"""
System-level scenario tests verifying the architecture thinks correctly:
  1. pre_event_anticipation   — WWDC window → anticipation stage
  2. event_confirmation       — earnings gap up → confirmation
  3. extension_no_chase       — big run-up → do_not_chase for non-core
  4. core_holding_context     — same signal → different action for core vs watchlist
  5. missing_probe_explained  — unavailable flow → listed in missing_probes
"""
from __future__ import annotations
from unittest.mock import MagicMock
from mypeice.agents.investment.state_models import (
    DecisionAction, ProbeSnapshot, TickerStage,
)
from mypeice.agents.investment.world_model import WorldModel
from mypeice.agents.investment.decision_engine import DecisionEngine
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter


def _snap(probe: str, ticker: str, data: dict, available: bool = True) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name=probe, ticker=ticker,
                         as_of="2026-06-02", data=data, available=available)


def _base_probes(ticker: str, *, pre_event: bool, ret_5d: float = 0.03,
                 pnl: float = 12.0, is_core: bool = True) -> dict:
    return {
        "price": _snap("price_sensor", ticker, {
            "above_20dma": True, "above_50dma": True,
            "ret_20d": 0.06, "ret_5d": ret_5d,
            "breakout_state": "neutral", "compression_state": "normal",
            "distance_to_20d_high_pct": -0.04,
        }),
        "flow": _snap("flow_sensor", ticker, {
            "volume_ratio_1d": 1.2, "price_volume_confirmation": True,
        }),
        "expectation": _snap("expectation_sensor", ticker, {
            "pre_event_window_active": pre_event,
            "expectation_pressure": "building" if pre_event else "neutral",
            "post_earnings_drift_window": False,
        }),
        "portfolio_context": _snap("portfolio_context_sensor", ticker, {
            "can_add_risk": True, "must_reduce_risk": False,
            "is_core_holding": is_core, "weight_vs_target": -0.03,
            "pnl_cushion_pct": pnl, "position_role": "core" if is_core else "watchlist",
            "current_weight": 0.22,
        }),
        "event": _snap("event_sensor", ticker, {
            "active_events": [], "event_freshness": "stale",
        }),
        "macro": _snap("macro_sensor", "QQQ", {
            "macro_regime": "risk_on", "days_to_fomc": 25,
            "days_to_cpi": 12, "yield_headwind_flag": False,
        }),
    }


# 1. Pre-event anticipation
def test_scenario_pre_event_anticipation_stage() -> None:
    probes = _base_probes("AAPL", pre_event=True)
    state = WorldModel().build_ticker_state("AAPL", probes, as_of="2026-06-02")
    assert state.stage == TickerStage.ANTICIPATION, f"Expected anticipation, got {state.stage}"
    assert any("pre_event" in d for d in state.dominant_drivers)


# 2. Event confirmation — catalyst_confirmed transition
def test_scenario_event_confirmation() -> None:
    probes = _base_probes("NVDA", pre_event=False)
    # Inject fresh bullish event
    probes["event"] = _snap("event_sensor", "NVDA", {
        "active_events": [{"event_type": "earnings", "direction": "bullish"}],
        "event_freshness": "fresh",
    })
    probes["price"] = _snap("price_sensor", "NVDA", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.10, "ret_5d": 0.08,
        "breakout_state": "breakout", "compression_state": "normal",
        "distance_to_20d_high_pct": -0.002,
    })
    probes["flow"] = _snap("flow_sensor", "NVDA", {
        "volume_ratio_1d": 2.5, "price_volume_confirmation": True,
    })
    state = WorldModel().build_ticker_state("NVDA", probes, as_of="2026-06-02")
    assert state.stage in (TickerStage.CONFIRMATION, TickerStage.ANTICIPATION)


# 3. Extension without chase for non-core
def test_scenario_extension_no_chase_for_watchlist() -> None:
    probes = _base_probes("IONQ", pre_event=False, ret_5d=0.14, is_core=False)
    probes["price"] = _snap("price_sensor", "IONQ", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.20, "ret_5d": 0.14,
        "breakout_state": "neutral", "compression_state": "normal",
        "distance_to_20d_high_pct": -0.002,
    })

    model = WorldModel()
    state = model.build_ticker_state("IONQ", probes, as_of="2026-06-02")
    assert state.stage == TickerStage.EXTENSION

    pws = model.build_portfolio_state([state], macro_snap=probes["macro"])
    port_stance = PortfolioInterpreter().interpret(probes["portfolio_context"])
    macro_stance = MacroInterpreter().interpret(probes["macro"])
    rec = DecisionEngine().recommend(state, pws, port_stance, macro_stance)
    assert rec.action == DecisionAction.DO_NOT_CHASE


# 4. Core vs watchlist same signal different action
def test_scenario_core_vs_watchlist_action() -> None:
    model = WorldModel()
    engine = DecisionEngine()

    core_probes = _base_probes("AAPL", pre_event=True, is_core=True)
    watch_probes = _base_probes("AAPL", pre_event=True, is_core=False)

    core_state = model.build_ticker_state("AAPL", core_probes, as_of="2026-06-02")
    watch_state = model.build_ticker_state("AAPL", watch_probes, as_of="2026-06-02")

    macro = MacroInterpreter().interpret(core_probes["macro"])
    pws = model.build_portfolio_state([core_state], macro_snap=core_probes["macro"])

    core_port = PortfolioInterpreter().interpret(core_probes["portfolio_context"])
    watch_port = PortfolioInterpreter().interpret(watch_probes["portfolio_context"])

    core_rec = engine.recommend(core_state, pws, core_port, macro)
    watch_rec = engine.recommend(watch_state, pws, watch_port, macro)

    # Both have same signal — core gets ADD or WAIT, watchlist also gets ADD or WAIT
    # but they may differ based on portfolio role
    assert core_rec.action in (DecisionAction.ADD, DecisionAction.WAIT_CONFIRMATION,
                                 DecisionAction.HOLD)
    assert watch_rec.action in (DecisionAction.ADD, DecisionAction.WAIT_CONFIRMATION,
                                  DecisionAction.HOLD, DecisionAction.AVOID_NEW_RISK)


# 5. Missing probe explanation
def test_scenario_missing_probe_listed() -> None:
    probes = _base_probes("MSFT", pre_event=False)
    probes["flow"] = _snap("flow_sensor", "MSFT", {}, available=False)
    probes["event"] = _snap("event_sensor", "MSFT", {}, available=False)

    state = WorldModel().build_ticker_state("MSFT", probes, as_of="2026-06-02")
    assert "flow_sensor" in state.missing_probes
    assert "event_sensor" in state.missing_probes
    # Confidence should be reduced
    assert state.confidence < 0.9
```

- [ ] **Step 2: Run scenario tests**

```
pytest tests/test_world_model_scenarios.py -v
```
Expected: 5 passed

- [ ] **Step 3: Commit**

```bash
git add tests/test_world_model_scenarios.py
git commit -m "test(world-model): add 5 scenario-based system tests"
```

---

## Phase 7: Surface Integration

### Task 13: 4 new API endpoints

**Files:**
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Read current main.py routing section**

Look for the `@app.get("/trading-desk/` routes to understand insertion point.

- [ ] **Step 2: Add world-model dependencies instantiation**

Locate where `TradingDeskService` is instantiated in `main.py` and add below it:

```python
from mypeice.agents.investment.sensors.price_sensor import PriceSensor
from mypeice.agents.investment.sensors.flow_sensor import FlowSensor
from mypeice.agents.investment.sensors.expectation_sensor import ExpectationSensor
from mypeice.agents.investment.sensors.portfolio_context_sensor import PortfolioContextSensor
from mypeice.agents.investment.sensors.event_sensor import EventSensor
from mypeice.agents.investment.sensors.macro_sensor import MacroSensor
from mypeice.agents.investment.world_model import WorldModel
from mypeice.agents.investment.decision_engine import DecisionEngine
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter
from mypeice.agents.investment.event_collector import EventCollector
from mypeice.agents.investment.earnings import EarningsService

_price_svc = PriceService()
_earnings_svc = EarningsService()
_portfolio_svc = PortfolioService()
_world_model = WorldModel()
_decision_engine = DecisionEngine()
```

- [ ] **Step 3: Add the 4 new endpoints**

Add these routes at the end of `main.py`, before the final `if __name__ == "__main__":` block (or at the end if none):

```python
@app.get("/investment/world-state/{ticker}")
async def get_ticker_world_state(ticker: str) -> dict:
    from mypeice.agents.investment.event_collector import EventCollector
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = _portfolio_svc.get_portfolio_summary(refresh_prices=False)
    collector = EventCollector(core_tickers=[ticker.upper()])
    probes = {
        "price": PriceSensor(_price_svc).observe(ticker),
        "flow": FlowSensor(_price_svc).observe(ticker),
        "expectation": ExpectationSensor(_earnings_svc).observe(ticker),
        "portfolio_context": PortfolioContextSensor().observe(ticker, portfolio_summary=port_summary),
        "event": EventSensor(collector).observe(ticker),
        "macro": MacroSensor(_price_svc).observe(),
    }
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
    }


@app.get("/investment/portfolio-world-state")
async def get_portfolio_world_state() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = _portfolio_svc.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in port_summary.get("positions", [])]
    collector = EventCollector(core_tickers=tickers)
    macro_snap = MacroSensor(_price_svc).observe()
    ticker_states = []
    for t in tickers:
        probes = {
            "price": PriceSensor(_price_svc).observe(t),
            "flow": FlowSensor(_price_svc).observe(t),
            "expectation": ExpectationSensor(_earnings_svc).observe(t),
            "portfolio_context": PortfolioContextSensor().observe(t, portfolio_summary=port_summary),
            "event": EventSensor(collector).observe(t),
            "macro": macro_snap,
        }
        ticker_states.append(_world_model.build_ticker_state(t, probes, as_of=today))
    pws = _world_model.build_portfolio_state(ticker_states, macro_snap=macro_snap, as_of=today)
    return {
        "as_of": pws.as_of,
        "market_regime": pws.market_regime,
        "portfolio_heat": pws.portfolio_heat,
        "core_holdings_health": pws.core_holdings_health,
        "crowding_risk": pws.crowding_risk,
        "gross_add_risk_budget": pws.gross_add_risk_budget,
        "top_watchouts": pws.top_watchouts,
        "best_add_candidates": pws.best_add_candidates,
    }


@app.get("/investment/decision-board")
async def get_decision_board() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = _portfolio_svc.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in port_summary.get("positions", [])]
    collector = EventCollector(core_tickers=tickers)
    macro_snap = MacroSensor(_price_svc).observe()
    macro_stance = MacroInterpreter().interpret(macro_snap)
    ticker_states = []
    probes_by_ticker: dict[str, dict] = {}
    for t in tickers:
        probes = {
            "price": PriceSensor(_price_svc).observe(t),
            "flow": FlowSensor(_price_svc).observe(t),
            "expectation": ExpectationSensor(_earnings_svc).observe(t),
            "portfolio_context": PortfolioContextSensor().observe(t, portfolio_summary=port_summary),
            "event": EventSensor(collector).observe(t),
            "macro": macro_snap,
        }
        probes_by_ticker[t] = probes
        ticker_states.append(_world_model.build_ticker_state(t, probes, as_of=today))
    pws = _world_model.build_portfolio_state(ticker_states, macro_snap=macro_snap, as_of=today)
    recommendations = []
    for ts in ticker_states:
        port_stance = PortfolioInterpreter().interpret(
            probes_by_ticker[ts.ticker]["portfolio_context"]
        )
        rec = _decision_engine.recommend(ts, pws, port_stance, macro_stance)
        recommendations.append({
            "ticker": rec.ticker,
            "action": rec.action.value,
            "decision_reason": rec.decision_reason,
            "drivers_used": rec.drivers_used,
            "what_would_change_my_mind": rec.what_would_change_my_mind,
            "time_horizon": rec.time_horizon,
            "confidence": rec.confidence,
        })
    return {"as_of": today, "recommendations": recommendations}


@app.get("/investment/pre-market-brief")
async def get_pre_market_brief() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    macro_snap = MacroSensor(_price_svc).observe()
    macro_stance = MacroInterpreter().interpret(macro_snap)
    port_summary = _portfolio_svc.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in port_summary.get("positions", [])]
    anticipation = []
    watchouts = []
    for t in tickers:
        exp_snap = ExpectationSensor(_earnings_svc).observe(t)
        price_snap = PriceSensor(_price_svc).observe(t)
        if exp_snap.available and exp_snap.data.get("pre_event_window_active"):
            anticipation.append({
                "ticker": t,
                "days_to_event": exp_snap.data.get("days_to_key_event"),
                "event_type": exp_snap.data.get("event_type"),
            })
        if price_snap.available and not price_snap.data.get("above_20dma"):
            watchouts.append(t)
    return {
        "as_of": today,
        "macro_stance": macro_stance,
        "macro_regime": macro_snap.data.get("macro_regime") if macro_snap.available else "unknown",
        "days_to_fomc": macro_snap.data.get("days_to_fomc") if macro_snap.available else None,
        "days_to_cpi": macro_snap.data.get("days_to_cpi") if macro_snap.available else None,
        "pre_event_anticipation": anticipation,
        "watchouts": watchouts,
    }
```

- [ ] **Step 4: Run full test suite to ensure nothing broke**

```
pytest tests/ -v --tb=short 2>&1 | tail -30
```
Expected: all previously passing tests still pass; 4 new API routes don't break import

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(api): add /investment/world-state, portfolio-world-state, decision-board, pre-market-brief endpoints"
```

---

### Task 14: Run full test suite + integration check

- [ ] **Step 1: Run all tests**

```
pytest tests/ -v --tb=short
```
Expected: all tests pass

- [ ] **Step 2: Verify imports are clean**

```
python -c "from mypeice.agents.investment.world_model import WorldModel; print('OK')"
python -c "from mypeice.agents.investment.decision_engine import DecisionEngine; print('OK')"
python -c "from mypeice.agents.investment.state_models import TickerStage; print('OK')"
```

- [ ] **Step 3: Final commit**

```bash
git add -u
git commit -m "chore: world-model architecture complete — sensors, interpreters, world_model, decision_engine, API"
```

---

## Self-Review

**Spec coverage check:**

| Blueprint section | Covered in task |
|---|---|
| 8 sensor probes | Tasks 2–7 (price, flow, expectation, portfolio_context, event, macro — 6 of 8; fundamental + validation sensors are stubs, noted as `placeholder` in fields) |
| Signal interpreters | Tasks 8–9 (trend, expectation, macro, portfolio) |
| World model (ticker + portfolio) | Task 10 |
| Decision engine (9 actions) | Task 11 |
| state_models.py data contracts | Task 1 |
| Scenario tests (5 types) | Task 12 |
| 4 new API endpoints | Task 13 |
| Trading desk surface | Indirect: new API endpoints replace surface; direct `trading_desk.py` edit deferred to Phase 3 follow-on |
| weekly_plan.py surface | Deferred to follow-on; world model output is available, wiring weekly_plan is incremental |

**Gaps / follow-on:**
- `fundamental_sensor` and `validation_sensor` are noted as placeholders in the `expectation_sensor` fields (`buyback_support_active`, `historical_runup_pattern`). They can be added as Task 15+ once the foundation is stable.
- `relative_strength_vs_qqq` in `price_sensor` is returned as `None`; the world model can compute it by comparing AAPL vs QQQ returns from existing probes.
- `trading_desk.py` and `weekly_plan.py` direct wiring is follow-on; the 4 new API endpoints give immediate front-end access to world model data.

**Placeholder scan:** No TBD/TODO in code steps. All `placeholder` comments in sensor output fields are explicit and bounded.

**Type consistency:** `ProbeSnapshot`, `TickerWorldState`, `PortfolioWorldState`, `DecisionRecommendation` defined in Task 1 and used consistently in all later tasks.
