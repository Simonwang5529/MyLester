# Phase 8.2: Stage 0 Paper Trading Governance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the validated `live_safe` theme engine into a controlled paper-trading process with full risk governance, daily output artifacts, and a 30-day graduation verdict system — without connecting any broker execution.

**Architecture:** Six new modules hang off the existing `risk_engine` and `backtester` primitives. `paper_trading_state.py` owns all CSV schemas and I/O. `paper_trading_risk.py` owns all blocking logic. `paper_trading_engine.py` owns the daily orchestration loop (one day at a time, maintaining rolling state). `paper_trading_reports.py` owns weekly/monthly markdown and the graduation verdict. A top-level runner script wires everything together. All outputs are append-only CSV files; reports are regenerated each call.

**Tech Stack:** Python 3.11+, existing `risk_engine.py`, `data_loader.py` (yfinance), `dataclasses`, `csv`, `pathlib`, `yaml`, `pytest`

---

## File Map

| Action   | Path                                                                         | Responsibility                                        |
|----------|------------------------------------------------------------------------------|-------------------------------------------------------|
| Create   | `mypeice_theme_engine/reports/phase82_paper_trading_policy.md`               | Human-readable governance policy doc                  |
| Create   | `mypeice_theme_engine/config/phase82_paper_trading_config.yaml`              | All tunable parameters for Phase 8.2                  |
| Create   | `mypeice_theme_engine/src/paper_trading_state.py`                            | Dataclasses for all 4 CSV row types + write/read I/O  |
| Create   | `mypeice_theme_engine/src/paper_trading_risk.py`                             | Blocking checks, drawdown assessment, event emission  |
| Create   | `mypeice_theme_engine/src/paper_trading_engine.py`                           | `PaperTradingSession` state + `run_paper_day()`       |
| Create   | `mypeice_theme_engine/src/paper_trading_reports.py`                          | Weekly/monthly markdown + graduation verdict           |
| Create   | `mypeice_theme_engine/phase82_paper_trading_runner.py`                       | CLI entry point; loads config + runs days             |
| Create   | `mypeice_theme_engine/tests/test_paper_trading_state.py`                     | Tests for CSV schemas and I/O                         |
| Create   | `mypeice_theme_engine/tests/test_paper_trading_risk.py`                      | Tests for all blocking checks                         |
| Create   | `mypeice_theme_engine/tests/test_paper_trading_engine.py`                    | Tests for daily engine logic                          |
| Create   | `mypeice_theme_engine/tests/test_paper_trading_reports.py`                   | Tests for reports and graduation verdict              |

**Runtime outputs** (created/appended by runner, not committed):
- `mypeice_theme_engine/outputs/phase82_daily_paper_state.csv`
- `mypeice_theme_engine/outputs/phase82_daily_paper_orders.csv`
- `mypeice_theme_engine/outputs/phase82_daily_paper_pnl.csv`
- `mypeice_theme_engine/outputs/phase82_risk_event_log.csv`
- `mypeice_theme_engine/reports/phase82_weekly_review.md` (overwritten each call)
- `mypeice_theme_engine/reports/phase82_monthly_review.md` (overwritten each call)

---

## Task 1: Policy Document and Config YAML

**Files:**
- Create: `mypeice_theme_engine/reports/phase82_paper_trading_policy.md`
- Create: `mypeice_theme_engine/config/phase82_paper_trading_config.yaml`

No TDD needed — these are static artifacts.

- [x] **Step 1: Write policy document**

Create `mypeice_theme_engine/reports/phase82_paper_trading_policy.md`:

```markdown
# Phase 8.2: Stage 0 Paper Trading Governance Policy

**Status:** ACTIVE — Stage 0 Paper Trading  
**Approved:** 2026-06-09  
**Live trading:** DISABLED  
**Broker connection:** NONE  

---

## Strategy Roles

| Strategy                      | Role         | Paper Allocation |
|-------------------------------|--------------|-----------------|
| hybrid__vol20_basket50ma_dd10 | PRIMARY      | 100%            |
| hybrid__full_v2_aggressive    | SHADOW_ONLY  | 0%              |

The shadow strategy (`hybrid__full_v2_aggressive`) is observed for tracking purposes only.
It MUST NOT be promoted to primary. It MUST NOT receive paper capital.

---

## Paper Portfolio Parameters

- **Initial notional:** $10,000 (paper only — no real money)
- **Timing mode:** `live_safe` (t-1 signal, t+1 execution)
- **Rebalance:** Monthly (inherited from strategy config)
- **Basket:** `et_plus_energy` (24 tickers, frozen Phase 5.1)
- **Benchmarks:** QQQ, SPY, SMH, XLK, static_basket

---

## Return Expectation Labels

| Period    | Label       | Note                                                              |
|-----------|-------------|-------------------------------------------------------------------|
| 2024–2026 | EXCEPTIONAL | Must NOT be used as baseline expectation for live deployment      |
| Forward   | NORMAL      | Expected: 20–45% annualized, max drawdown -25% to -45%           |

---

## Daily Process

1. Pull latest close prices for all basket tickers and benchmarks.
2. Run `hybrid__vol20_basket50ma_dd10` in `live_safe` mode.
3. Compute: target_exposure, cash_weight, target_ticker_weights, shadow_orders, risk_state, trigger_reasons, constraints.
4. Run all risk checks — block if any hard condition fails.
5. Record next-day realized paper PnL (yesterday's executed exposure × today's basket return).
6. Compare NAV against: static_basket, QQQ, SPY, SMH, XLK.

---

## Risk Controls and Thresholds

| Condition                              | Threshold | Action                  |
|----------------------------------------|-----------|-------------------------|
| Shadow verdict invalid                 | Any       | BLOCK order generation  |
| Missing price (any basket ticker)      | Any       | BLOCK order generation  |
| Stale price (unchanged from prior day) | Any       | BLOCK order generation  |
| Target weight sum failure              | >1% error | BLOCK order generation  |
| Exposure jump                          | >25pp     | MANUAL_REVIEW_REQUIRED  |
| Estimated spread cost                  | >30 bps   | FLAG (no block)         |
| Portfolio drawdown                     | >10%      | Mark WARNING            |
| Portfolio drawdown                     | >15%      | Mark PAPER_RISK_REVIEW  |
| Portfolio drawdown                     | >20%      | Mark PAPER_STOP_CONDITION |

---

## Graduation Criteria (after ≥30 trading days)

1. No missing exposure decisions
2. No unexplained exposure changes
3. No target-weight sum failures
4. No repeated stale-price failures (≤3 events)
5. Paper drawdown < 15%
6. Realized behavior broadly matches live_safe backtest expectation
7. vol20 remains superior or comparable to static basket (risk-adjusted)
8. All risk events are explainable

### Graduation Verdicts

| Verdict                         | Meaning                                      |
|---------------------------------|----------------------------------------------|
| PAPER_TRADING_STABLE            | All criteria met                             |
| PAPER_TRADING_STABLE_WITH_WARNINGS | Criteria met with minor issues            |
| PAPER_TRADING_UNSTABLE          | Criteria failed but not hard-blocked         |
| PAPER_TRADING_BLOCKED           | Hard blocking condition active               |

---

## Immutable Constraints

- DO NOT enable live trading.
- DO NOT connect broker execution.
- DO NOT modify strategy parameters.
- DO NOT promote `hybrid__full_v2_aggressive` to primary.
- DO NOT treat 2024–2026 backtest returns as forward expectation.
```

- [x] **Step 2: Write config YAML**

Create `mypeice_theme_engine/config/phase82_paper_trading_config.yaml`:

```yaml
# Phase 8.2: Stage 0 Paper Trading Governance Config
# Do not modify strategy parameters here — frozen in strategy_rules.yaml

phase: "8.2"
stage: "stage_0_paper_trading"
timing_mode: "live_safe"

live_trading_enabled: false
broker_connection: none

primary_strategy:
  name: "hybrid__vol20_basket50ma_dd10"
  role: "PRIMARY"
  paper_allocation_pct: 100.0

shadow_strategy:
  name: "hybrid__full_v2_aggressive"
  role: "SHADOW_ONLY"
  paper_allocation_pct: 0.0

paper_portfolio:
  initial_notional: 10000.0
  currency: "USD"

basket: "et_plus_energy"

benchmarks:
  - QQQ
  - SPY
  - SMH
  - XLK

transaction_costs:
  tc_bps: 10
  slip_bps: 10
  spread_cost_flag_threshold_bps: 30.0

risk_controls:
  exposure_jump_threshold_pp: 0.25
  drawdown_warning_pct: -10.0
  drawdown_risk_review_pct: -15.0
  drawdown_stop_condition_pct: -20.0
  max_stale_price_events_before_block: 3
  weight_sum_tolerance: 0.01

data:
  warmup_days: 180

graduation_criteria:
  min_trading_days: 30
  max_allowed_drawdown_pct: -15.0
  max_stale_price_events: 3

performance_expectations:
  vol20_ann_return_normal_low: 0.20
  vol20_ann_return_normal_high: 0.45
  vol20_max_dd_normal_low: -0.25
  vol20_max_dd_normal_high: -0.45
  exceptional_period_start: "2024-01-01"
  exceptional_period_end: "2026-12-31"
  exceptional_period_label: "exceptional"

outputs:
  base_dir: "outputs"
  daily_paper_state: "outputs/phase82_daily_paper_state.csv"
  daily_paper_orders: "outputs/phase82_daily_paper_orders.csv"
  daily_paper_pnl: "outputs/phase82_daily_paper_pnl.csv"
  risk_event_log: "outputs/phase82_risk_event_log.csv"
  weekly_review: "reports/phase82_weekly_review.md"
  monthly_review: "reports/phase82_monthly_review.md"
```

- [x] **Step 3: Commit**

```bash
git add mypeice_theme_engine/reports/phase82_paper_trading_policy.md \
        mypeice_theme_engine/config/phase82_paper_trading_config.yaml
git commit -m "docs(phase82): add paper trading policy doc and config"
```

---

## Task 2: `paper_trading_state.py` — CSV Schemas and I/O

**Files:**
- Create: `mypeice_theme_engine/src/paper_trading_state.py`
- Create: `mypeice_theme_engine/tests/test_paper_trading_state.py`

- [x] **Step 1: Write failing tests**

Create `mypeice_theme_engine/tests/test_paper_trading_state.py`:

```python
import sys, os, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from paper_trading_state import (
    DailyPaperStateRow, DailyPaperOrderRow, DailyPaperPnLRow, RiskEventRow,
    write_csv, read_csv_rows,
)


def _state_row(date_str: str = "2026-06-09", day: int = 0) -> DailyPaperStateRow:
    return DailyPaperStateRow(
        date=date_str,
        trading_day_index=day,
        target_exposure=0.75,
        cash_weight=0.25,
        risk_state="REDUCED",
        trigger_reason="vol_target:20%",
        paper_nav=10050.0,
        paper_peak_nav=10050.0,
        paper_drawdown_pct=0.0,
        drawdown_level="OK",
        orders_blocked=False,
        block_reason="",
        manual_review_required=False,
        exposure_jump_pp=0.0,
        shadow_verdict="REDUCED",
    )


def test_daily_paper_state_row_fields():
    row = _state_row()
    assert row.date == "2026-06-09"
    assert row.trading_day_index == 0
    assert isinstance(row.orders_blocked, bool)
    assert isinstance(row.paper_nav, float)


def test_write_csv_creates_file_with_header(tmp_path):
    path = tmp_path / "state.csv"
    write_csv([_state_row()], path)
    assert path.exists()
    content = path.read_text()
    assert "date" in content
    assert "paper_nav" in content
    assert "2026-06-09" in content


def test_write_csv_appends_on_second_call(tmp_path):
    path = tmp_path / "state.csv"
    write_csv([_state_row("2026-06-09", 0)], path)
    write_csv([_state_row("2026-06-10", 1)], path)
    lines = path.read_text().strip().split("\n")
    # 1 header + 2 data rows
    assert len(lines) == 3


def test_write_csv_no_duplicate_header(tmp_path):
    path = tmp_path / "state.csv"
    write_csv([_state_row("2026-06-09")], path)
    write_csv([_state_row("2026-06-10")], path)
    content = path.read_text()
    assert content.count("trading_day_index") == 1  # header appears once


def test_read_csv_rows_roundtrip(tmp_path):
    path = tmp_path / "state.csv"
    original = _state_row("2026-06-09", 5)
    write_csv([original], path)
    rows = read_csv_rows(path, DailyPaperStateRow)
    assert len(rows) == 1
    assert rows[0].date == "2026-06-09"
    assert rows[0].trading_day_index == 5
    assert abs(rows[0].target_exposure - 0.75) < 1e-9
    assert rows[0].orders_blocked is False


def test_read_csv_rows_empty_file(tmp_path):
    path = tmp_path / "missing.csv"
    rows = read_csv_rows(path, DailyPaperStateRow)
    assert rows == []


def test_risk_event_row_fields():
    row = RiskEventRow(
        date="2026-06-09",
        event_type="MISSING_PRICE",
        severity="BLOCK",
        description="Missing prices for: ['SMCI']",
        blocked=True,
    )
    assert row.severity == "BLOCK"
    assert row.blocked is True


def test_pnl_row_has_benchmark_fields():
    row = DailyPaperPnLRow(
        date="2026-06-09",
        trading_day_index=1,
        paper_nav=10050.0,
        paper_daily_return_pct=0.5,
        paper_total_return_pct=0.5,
        paper_ann_return_pct=8.0,
        realized_max_dd_pct=0.0,
        static_basket_nav=100.4,
        qqq_nav=100.3,
        spy_nav=100.2,
        smh_nav=100.1,
        xlk_nav=100.0,
        daily_hit=True,
        tracking_vs_qqq_pct=0.2,
        tracking_vs_spy_pct=0.3,
        tracking_vs_smh_pct=0.4,
        tracking_vs_xlk_pct=0.5,
        estimated_tc_drag_bps=0.0,
    )
    assert row.qqq_nav == 100.3
    assert row.daily_hit is True


def test_order_row_fields():
    row = DailyPaperOrderRow(
        date="2026-06-09",
        strategy_name="hybrid__vol20_basket50ma_dd10",
        ticker="NVDA",
        target_weight=0.03125,
        shadow_action="BUY",
        blocked=False,
        block_reason="",
    )
    assert row.shadow_action == "BUY"
    assert abs(row.target_weight - 0.03125) < 1e-9
```

- [x] **Step 2: Run tests to verify they fail**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_state.py -v 2>&1 | head -20
```

Expected: `ModuleNotFoundError: No module named 'paper_trading_state'`

- [x] **Step 3: Implement `paper_trading_state.py`**

Create `mypeice_theme_engine/src/paper_trading_state.py`:

```python
from __future__ import annotations
import csv
import typing
from dataclasses import dataclass, fields, asdict
from pathlib import Path
from typing import Any, Type, TypeVar

T = TypeVar("T")


@dataclass
class DailyPaperStateRow:
    date: str
    trading_day_index: int
    target_exposure: float
    cash_weight: float
    risk_state: str
    trigger_reason: str
    paper_nav: float
    paper_peak_nav: float
    paper_drawdown_pct: float
    drawdown_level: str
    orders_blocked: bool
    block_reason: str
    manual_review_required: bool
    exposure_jump_pp: float
    shadow_verdict: str


@dataclass
class DailyPaperOrderRow:
    date: str
    strategy_name: str
    ticker: str
    target_weight: float
    shadow_action: str  # BUY | SELL | HOLD | BLOCKED
    blocked: bool
    block_reason: str


@dataclass
class DailyPaperPnLRow:
    date: str
    trading_day_index: int
    paper_nav: float
    paper_daily_return_pct: float
    paper_total_return_pct: float
    paper_ann_return_pct: float
    realized_max_dd_pct: float
    static_basket_nav: float
    qqq_nav: float
    spy_nav: float
    smh_nav: float
    xlk_nav: float
    daily_hit: bool
    tracking_vs_qqq_pct: float
    tracking_vs_spy_pct: float
    tracking_vs_smh_pct: float
    tracking_vs_xlk_pct: float
    estimated_tc_drag_bps: float


@dataclass
class RiskEventRow:
    date: str
    event_type: str
    severity: str  # INFO | WARNING | BLOCK | STOP
    description: str
    blocked: bool


def write_csv(rows: list[Any], path: Path) -> None:
    """Append rows to CSV. Creates file with header if it does not exist."""
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [f.name for f in fields(rows[0])]
    write_header = not path.exists()
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        if write_header:
            writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))


def read_csv_rows(path: Path, row_class: Type[T]) -> list[T]:
    """Read all rows from a CSV into dataclass instances. Returns [] if file missing."""
    if not path.exists():
        return []
    hints = typing.get_type_hints(row_class)
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        result: list[T] = []
        for raw in reader:
            kwargs: dict[str, Any] = {}
            for field_name, field_type in hints.items():
                val = raw.get(field_name, "")
                if field_type is float:
                    kwargs[field_name] = float(val) if val else 0.0
                elif field_type is int:
                    kwargs[field_name] = int(val) if val else 0
                elif field_type is bool:
                    kwargs[field_name] = val.lower() in ("true", "1", "yes")
                else:
                    kwargs[field_name] = val
            result.append(row_class(**kwargs))  # type: ignore[call-arg]
    return result
```

- [x] **Step 4: Run tests to verify they pass**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_state.py -v
```

Expected: all 10 tests PASS

- [x] **Step 5: Commit**

```bash
git add mypeice_theme_engine/src/paper_trading_state.py \
        mypeice_theme_engine/tests/test_paper_trading_state.py
git commit -m "feat(phase82): add paper_trading_state CSV schemas and I/O"
```

---

## Task 3: `paper_trading_risk.py` — Blocking Checks and Risk Events

**Files:**
- Create: `mypeice_theme_engine/src/paper_trading_risk.py`
- Create: `mypeice_theme_engine/tests/test_paper_trading_risk.py`

- [x] **Step 1: Write failing tests**

Create `mypeice_theme_engine/tests/test_paper_trading_risk.py`:

```python
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from paper_trading_risk import (
    assess_drawdown_level,
    check_shadow_verdict,
    check_price_validity,
    check_weight_sum,
    check_exposure_jump,
    check_drawdown_risk,
    run_all_risk_checks,
)


# --- assess_drawdown_level ---

def test_drawdown_level_ok():
    assert assess_drawdown_level(-9.9) == "OK"
    assert assess_drawdown_level(0.0) == "OK"

def test_drawdown_level_warning():
    assert assess_drawdown_level(-10.0) == "WARNING"
    assert assess_drawdown_level(-14.9) == "WARNING"

def test_drawdown_level_risk_review():
    assert assess_drawdown_level(-15.0) == "PAPER_RISK_REVIEW"
    assert assess_drawdown_level(-19.9) == "PAPER_RISK_REVIEW"

def test_drawdown_level_stop():
    assert assess_drawdown_level(-20.0) == "PAPER_STOP_CONDITION"
    assert assess_drawdown_level(-30.0) == "PAPER_STOP_CONDITION"


# --- check_shadow_verdict ---

def test_shadow_verdict_valid_states_not_blocked():
    for state in ("FULL", "REDUCED", "CASH", "REENTRY"):
        blocked, event = check_shadow_verdict(state, "2026-06-09")
        assert not blocked
        assert event is None

def test_shadow_verdict_invalid_state_blocks():
    blocked, event = check_shadow_verdict("UNKNOWN", "2026-06-09")
    assert blocked
    assert event is not None
    assert event.event_type == "INVALID_SHADOW_VERDICT"
    assert event.severity == "BLOCK"
    assert event.blocked is True


# --- check_price_validity ---

def test_price_validity_all_present_not_blocked():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09")
    assert not blocked
    assert events == []

def test_price_validity_missing_ticker_blocks():
    prices = {"NVDA": 150.0}
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09")
    assert blocked
    assert len(events) == 1
    assert events[0].event_type == "MISSING_PRICE"
    assert events[0].blocked is True

def test_price_validity_zero_price_blocks():
    prices = {"NVDA": 150.0, "AMD": 0.0}
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09")
    assert blocked

def test_price_validity_stale_price_blocks():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    prev = {"NVDA": 150.0, "AMD": 80.0}  # identical → stale
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09", prev_prices=prev)
    assert blocked
    assert any(e.event_type == "STALE_PRICE" for e in events)

def test_price_validity_no_stale_check_on_day_0():
    prices = {"NVDA": 150.0}
    blocked, events = check_price_validity(prices, ["NVDA"], "2026-06-09", prev_prices=None)
    assert not blocked


# --- check_weight_sum ---

def test_weight_sum_ok():
    weights = {"NVDA": 0.25, "AMD": 0.25, "AVGO": 0.25, "AAPL": 0.25}
    blocked, event = check_weight_sum(weights, 1.0, "2026-06-09")
    assert not blocked
    assert event is None

def test_weight_sum_failure_blocks():
    weights = {"NVDA": 0.25, "AMD": 0.25}  # sum=0.5 but target=1.0
    blocked, event = check_weight_sum(weights, 1.0, "2026-06-09", tolerance=0.01)
    assert blocked
    assert event is not None
    assert event.event_type == "WEIGHT_SUM_FAILURE"

def test_weight_sum_within_tolerance_ok():
    weights = {"NVDA": 0.500, "AMD": 0.501}  # sum=1.001, tolerance=0.01
    blocked, event = check_weight_sum(weights, 1.0, "2026-06-09", tolerance=0.01)
    assert not blocked


# --- check_exposure_jump ---

def test_exposure_jump_small_not_flagged():
    blocked, event = check_exposure_jump(1.0, 0.8, "2026-06-09", threshold_pp=0.25)
    assert not blocked  # 0.20 < 0.25
    assert event is None

def test_exposure_jump_large_flagged():
    blocked, event = check_exposure_jump(1.0, 0.5, "2026-06-09", threshold_pp=0.25)
    assert blocked  # 0.50 > 0.25
    assert event is not None
    assert event.event_type == "EXPOSURE_JUMP"

def test_exposure_jump_exactly_at_threshold_not_flagged():
    blocked, event = check_exposure_jump(1.0, 0.75, "2026-06-09", threshold_pp=0.25)
    assert not blocked  # exactly 0.25, not strictly greater


# --- check_drawdown_risk ---

def test_drawdown_risk_no_events_when_ok():
    events = check_drawdown_risk(-5.0, "2026-06-09")
    assert events == []

def test_drawdown_risk_warning_event():
    events = check_drawdown_risk(-10.0, "2026-06-09")
    assert len(events) == 1
    assert events[0].event_type == "DRAWDOWN_WARNING"
    assert events[0].blocked is False

def test_drawdown_risk_review_event():
    events = check_drawdown_risk(-15.0, "2026-06-09")
    assert len(events) == 1
    assert events[0].event_type == "DRAWDOWN_RISK_REVIEW"

def test_drawdown_stop_event():
    events = check_drawdown_risk(-20.0, "2026-06-09")
    assert len(events) == 1
    assert events[0].event_type == "DRAWDOWN_STOP"
    assert events[0].severity == "STOP"


# --- run_all_risk_checks ---

def test_run_all_checks_clean_day():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    weights = {"NVDA": 0.375, "AMD": 0.375}  # target_exposure=0.75
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="REDUCED",
        prices=prices,
        required_tickers=["NVDA", "AMD"],
        weights=weights,
        target_exposure=0.75,
        prev_exposure=0.75,
        paper_drawdown_pct=-5.0,
    )
    assert not blocked
    assert not manual_review
    assert events == []

def test_run_all_checks_missing_price_blocks():
    prices = {"NVDA": 150.0}  # AMD missing
    weights = {"NVDA": 0.375, "AMD": 0.375}
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="FULL",
        prices=prices,
        required_tickers=["NVDA", "AMD"],
        weights=weights,
        target_exposure=0.75,
        prev_exposure=0.75,
        paper_drawdown_pct=-5.0,
    )
    assert blocked
    assert any(e.event_type == "MISSING_PRICE" for e in events)

def test_run_all_checks_large_jump_manual_review():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    weights = {"NVDA": 0.0, "AMD": 0.0}  # target_exposure=0.0 (full exit)
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="CASH",
        prices=prices,
        required_tickers=["NVDA", "AMD"],
        weights=weights,
        target_exposure=0.0,
        prev_exposure=1.0,  # jump of 100pp
        paper_drawdown_pct=-5.0,
        exposure_jump_threshold_pp=0.25,
    )
    assert not blocked  # jump triggers manual review, not a hard block
    assert manual_review
    assert any(e.event_type == "EXPOSURE_JUMP" for e in events)

def test_run_all_checks_drawdown_risk_review_triggers_manual():
    prices = {"NVDA": 150.0}
    weights = {"NVDA": 1.0}
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="FULL",
        prices=prices,
        required_tickers=["NVDA"],
        weights=weights,
        target_exposure=1.0,
        prev_exposure=1.0,
        paper_drawdown_pct=-15.0,
    )
    assert not blocked
    assert manual_review
    assert any(e.event_type == "DRAWDOWN_RISK_REVIEW" for e in events)
```

- [x] **Step 2: Run tests to verify they fail**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_risk.py -v 2>&1 | head -10
```

Expected: `ModuleNotFoundError: No module named 'paper_trading_risk'`

- [x] **Step 3: Implement `paper_trading_risk.py`**

Create `mypeice_theme_engine/src/paper_trading_risk.py`:

```python
from __future__ import annotations

from paper_trading_state import RiskEventRow


def assess_drawdown_level(drawdown_pct: float) -> str:
    """drawdown_pct is negative (e.g. -12.5 means -12.5% drawdown)."""
    if drawdown_pct <= -20.0:
        return "PAPER_STOP_CONDITION"
    if drawdown_pct <= -15.0:
        return "PAPER_RISK_REVIEW"
    if drawdown_pct <= -10.0:
        return "WARNING"
    return "OK"


def check_shadow_verdict(
    risk_state: str, date_str: str
) -> tuple[bool, RiskEventRow | None]:
    """Block if risk_state is not a recognized actionable state."""
    valid = {"FULL", "REDUCED", "CASH", "REENTRY"}
    if risk_state not in valid:
        return True, RiskEventRow(
            date=date_str,
            event_type="INVALID_SHADOW_VERDICT",
            severity="BLOCK",
            description=f"risk_state={risk_state!r} not in {valid}",
            blocked=True,
        )
    return False, None


def check_price_validity(
    prices: dict[str, float],
    required_tickers: list[str],
    date_str: str,
    prev_prices: dict[str, float] | None = None,
) -> tuple[bool, list[RiskEventRow]]:
    """Block on missing prices or stale prices (all tickers unchanged)."""
    events: list[RiskEventRow] = []
    missing = [t for t in required_tickers if t not in prices or prices[t] <= 0]
    if missing:
        events.append(RiskEventRow(
            date=date_str,
            event_type="MISSING_PRICE",
            severity="BLOCK",
            description=f"Missing prices for: {missing}",
            blocked=True,
        ))
        return True, events

    if prev_prices is not None:
        stale = [
            t for t in required_tickers
            if t in prev_prices and prices.get(t) == prev_prices.get(t)
        ]
        if stale:
            events.append(RiskEventRow(
                date=date_str,
                event_type="STALE_PRICE",
                severity="BLOCK",
                description=f"Stale prices (unchanged from prior day): {stale}",
                blocked=True,
            ))
            return True, events

    return False, []


def check_weight_sum(
    weights: dict[str, float],
    target_exposure: float,
    date_str: str,
    tolerance: float = 0.01,
) -> tuple[bool, RiskEventRow | None]:
    """Block if sum(weights) diverges from target_exposure by more than tolerance."""
    total = sum(weights.values())
    if abs(total - target_exposure) > tolerance:
        return True, RiskEventRow(
            date=date_str,
            event_type="WEIGHT_SUM_FAILURE",
            severity="BLOCK",
            description=f"Weight sum={total:.4f} != target_exposure={target_exposure:.4f}",
            blocked=True,
        )
    return False, None


def check_exposure_jump(
    prev_exposure: float,
    new_exposure: float,
    date_str: str,
    threshold_pp: float = 0.25,
) -> tuple[bool, RiskEventRow | None]:
    """Flag (manual review) if exposure jumps by more than threshold_pp."""
    jump = abs(new_exposure - prev_exposure)
    if jump > threshold_pp:
        return True, RiskEventRow(
            date=date_str,
            event_type="EXPOSURE_JUMP",
            severity="WARNING",
            description=(
                f"Exposure jump={jump:.1%} > threshold={threshold_pp:.1%}; manual review required"
            ),
            blocked=False,
        )
    return False, None


def check_drawdown_risk(
    paper_drawdown_pct: float, date_str: str
) -> list[RiskEventRow]:
    """Emit informational/warning events based on drawdown level. Does not block."""
    level = assess_drawdown_level(paper_drawdown_pct)
    if level == "OK":
        return []
    if level == "WARNING":
        return [RiskEventRow(
            date=date_str,
            event_type="DRAWDOWN_WARNING",
            severity="WARNING",
            description=f"Paper drawdown={paper_drawdown_pct:.1f}% exceeds -10%",
            blocked=False,
        )]
    if level == "PAPER_RISK_REVIEW":
        return [RiskEventRow(
            date=date_str,
            event_type="DRAWDOWN_RISK_REVIEW",
            severity="WARNING",
            description=f"Paper drawdown={paper_drawdown_pct:.1f}% exceeds -15%; manual review",
            blocked=False,
        )]
    return [RiskEventRow(
        date=date_str,
        event_type="DRAWDOWN_STOP",
        severity="STOP",
        description=f"Paper drawdown={paper_drawdown_pct:.1f}% exceeds -20%; PAPER_STOP_CONDITION",
        blocked=False,
    )]


def run_all_risk_checks(
    date_str: str,
    risk_state: str,
    prices: dict[str, float],
    required_tickers: list[str],
    weights: dict[str, float],
    target_exposure: float,
    prev_exposure: float,
    paper_drawdown_pct: float,
    prev_prices: dict[str, float] | None = None,
    exposure_jump_threshold_pp: float = 0.25,
    weight_sum_tolerance: float = 0.01,
) -> tuple[bool, bool, list[RiskEventRow]]:
    """
    Run all checks. Returns (orders_blocked, manual_review_required, events).
    Hard blocks: invalid shadow verdict, missing/stale price, weight sum failure.
    Manual review: exposure jump > threshold, drawdown > 15%.
    """
    all_events: list[RiskEventRow] = []
    orders_blocked = False
    manual_review = False

    blocked, event = check_shadow_verdict(risk_state, date_str)
    if blocked and event:
        all_events.append(event)
        orders_blocked = True

    if not orders_blocked:
        blocked, events = check_price_validity(
            prices, required_tickers, date_str, prev_prices
        )
        all_events.extend(events)
        if blocked:
            orders_blocked = True

    if not orders_blocked:
        blocked, event = check_weight_sum(
            weights, target_exposure, date_str, weight_sum_tolerance
        )
        if blocked and event:
            all_events.append(event)
            orders_blocked = True

    flagged, event = check_exposure_jump(
        prev_exposure, target_exposure, date_str, exposure_jump_threshold_pp
    )
    if flagged and event:
        all_events.append(event)
        manual_review = True

    dd_events = check_drawdown_risk(paper_drawdown_pct, date_str)
    all_events.extend(dd_events)
    for e in dd_events:
        if e.event_type in ("DRAWDOWN_RISK_REVIEW", "DRAWDOWN_STOP"):
            manual_review = True

    return orders_blocked, manual_review, all_events
```

- [x] **Step 4: Run tests to verify they pass**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_risk.py -v
```

Expected: all 25 tests PASS

- [x] **Step 5: Commit**

```bash
git add mypeice_theme_engine/src/paper_trading_risk.py \
        mypeice_theme_engine/tests/test_paper_trading_risk.py
git commit -m "feat(phase82): add paper_trading_risk blocking checks and event emitters"
```

---

## Task 4: `paper_trading_engine.py` — Daily Orchestration

**Files:**
- Create: `mypeice_theme_engine/src/paper_trading_engine.py`
- Create: `mypeice_theme_engine/tests/test_paper_trading_engine.py`

### Design note
The engine maintains a `PaperTradingSession` that accumulates basket price history across days. Each call to `run_paper_day()` updates the session and returns one row for each output CSV. The paper PnL on day `t` reflects yesterday's executed exposure applied to today's basket return (live_safe timing: t-1 signal, t execution). The risk engine sees the full history accumulated so far.

- [x] **Step 1: Write failing tests**

Create `mypeice_theme_engine/tests/test_paper_trading_engine.py`:

```python
import sys, os
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from paper_trading_engine import (
    PaperTradingSession,
    compute_basket_return,
    compute_target_weights,
    estimate_tc_drag_bps,
    run_paper_day,
)


TICKERS = ["NVDA", "AMD"]
STRATEGY_RULES = {
    "vol_target": 0.20,
    "vol_window": 40,
    "trend_filter": "basket_gt_50ma",
    "on_fail_exposure": 0.00,
    "dd_reduce_threshold": -0.08,
    "dd_exit_threshold": -0.12,
    "dd_reduce_exposure": 0.50,
    "dd_exit_exposure": 0.00,
    "dd_reentry_days": 10,
    "dd_reentry_exposure": 0.75,
}
CONFIG = {
    "tc_bps": 10,
    "slip_bps": 10,
    "exposure_jump_threshold_pp": 0.25,
}

def _bm_prices(val: float = 100.0) -> dict[str, float]:
    return {"QQQ": val, "SPY": val, "SMH": val, "XLK": val}


def test_compute_basket_return_equal_weight():
    today = {"NVDA": 110.0, "AMD": 110.0}
    prev = {"NVDA": 100.0, "AMD": 100.0}
    ret = compute_basket_return(TICKERS, today, prev)
    assert ret is not None
    assert abs(ret - 0.10) < 1e-9


def test_compute_basket_return_partial_tickers():
    today = {"NVDA": 110.0}  # AMD missing
    prev = {"NVDA": 100.0, "AMD": 100.0}
    # Only 1 valid ticker — returns None
    ret = compute_basket_return(TICKERS, today, prev)
    assert ret is None


def test_compute_basket_return_mixed():
    today = {"NVDA": 120.0, "AMD": 100.0}
    prev = {"NVDA": 100.0, "AMD": 100.0}
    ret = compute_basket_return(TICKERS, today, prev)
    assert ret is not None
    assert abs(ret - 0.10) < 1e-9  # (0.20 + 0.00) / 2


def test_compute_target_weights_sum_to_exposure():
    tickers = ["A", "B", "C", "D"]
    prices = {"A": 10.0, "B": 20.0, "C": 30.0, "D": 40.0}
    weights = compute_target_weights(tickers, 0.80, prices)
    assert abs(sum(weights.values()) - 0.80) < 1e-9
    assert len(weights) == 4


def test_compute_target_weights_zero_exposure():
    tickers = ["A", "B"]
    prices = {"A": 10.0, "B": 20.0}
    weights = compute_target_weights(tickers, 0.0, prices)
    assert all(w == 0.0 for w in weights.values())


def test_estimate_tc_drag_no_change():
    drag = estimate_tc_drag_bps(0.75, 0.75, tc_bps=10, slip_bps=10)
    assert drag == 0.0


def test_estimate_tc_drag_full_exit():
    drag = estimate_tc_drag_bps(1.0, 0.0, tc_bps=10, slip_bps=10)
    assert drag == 20.0  # 100% turnover × 20 bps


def test_paper_session_day0_initializes(tmp_path):
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    today = date(2026, 6, 9)
    ticker_prices = {"NVDA": 100.0, "AMD": 80.0}
    bm_prices = _bm_prices(100.0)

    state, orders, pnl, events, session = run_paper_day(
        today=today,
        ticker_prices=ticker_prices,
        benchmark_prices=bm_prices,
        session=session,
        tickers=TICKERS,
        strategy_rules=STRATEGY_RULES,
        strategy_name="hybrid__vol20_basket50ma_dd10",
        config=CONFIG,
    )
    # Day 0: no return yet, NAV unchanged
    assert state.trading_day_index == 0
    assert abs(pnl.paper_nav - 10_000.0) < 1.0
    assert pnl.daily_hit is False  # 0% return is not a hit
    # Orders generated for all tickers
    assert len(orders) == len(TICKERS)
    # Benchmark NAVs initialized to 100.0
    assert abs(pnl.qqq_nav - 100.0) < 1e-6
    # Session advanced
    assert session.trading_day_index == 1


def test_paper_session_day1_updates_nav(tmp_path):
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    # Day 0: initialization
    d0 = date(2026, 6, 9)
    p0 = {"NVDA": 100.0, "AMD": 80.0}
    _, _, _, _, session = run_paper_day(
        today=d0, ticker_prices=p0, benchmark_prices=_bm_prices(100.0),
        session=session, tickers=TICKERS, strategy_rules=STRATEGY_RULES,
        strategy_name="s", config=CONFIG,
    )
    # Day 1: prices up 10% — NAV should increase by approx exposure×10%
    d1 = date(2026, 6, 10)
    p1 = {"NVDA": 110.0, "AMD": 88.0}
    state, orders, pnl, events, session = run_paper_day(
        today=d1, ticker_prices=p1, benchmark_prices=_bm_prices(110.0),
        session=session, tickers=TICKERS, strategy_rules=STRATEGY_RULES,
        strategy_name="s", config=CONFIG,
    )
    assert pnl.paper_daily_return_pct != 0.0 or state.target_exposure == 0.0
    assert pnl.paper_nav > 0
    assert state.trading_day_index == 1


def test_blocked_day_maintains_previous_exposure():
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    # Day 0 normal
    d0 = date(2026, 6, 9)
    _, _, _, _, session = run_paper_day(
        today=d0, ticker_prices={"NVDA": 100.0, "AMD": 80.0},
        benchmark_prices=_bm_prices(100.0), session=session, tickers=TICKERS,
        strategy_rules=STRATEGY_RULES, strategy_name="s", config=CONFIG,
    )
    prev_exposure = session.previous_signal_exposure
    # Day 1: AMD price missing → should block
    d1 = date(2026, 6, 10)
    state, orders, pnl, events, session = run_paper_day(
        today=d1, ticker_prices={"NVDA": 110.0},  # AMD missing
        benchmark_prices=_bm_prices(110.0), session=session, tickers=TICKERS,
        strategy_rules=STRATEGY_RULES, strategy_name="s", config=CONFIG,
    )
    assert state.orders_blocked is True
    assert all(o.shadow_action == "BLOCKED" for o in orders)
    assert any(e.event_type == "MISSING_PRICE" for e in events)


def test_drawdown_warning_emitted_when_nav_falls():
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)
    # Simulate a session that already has a peak of 10_000 and current nav of 8_900
    session.paper_nav = 8_900.0
    session.paper_peak_nav = 10_000.0

    d0 = date(2026, 6, 9)
    state, _, pnl, events, _ = run_paper_day(
        today=d0, ticker_prices={"NVDA": 100.0, "AMD": 80.0},
        benchmark_prices=_bm_prices(100.0), session=session, tickers=TICKERS,
        strategy_rules=STRATEGY_RULES, strategy_name="s", config=CONFIG,
    )
    assert state.drawdown_level in ("WARNING", "PAPER_RISK_REVIEW", "PAPER_STOP_CONDITION")
    assert any("DRAWDOWN" in e.event_type for e in events)
```

- [x] **Step 2: Run tests to verify they fail**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_engine.py -v 2>&1 | head -10
```

Expected: `ModuleNotFoundError: No module named 'paper_trading_engine'`

- [x] **Step 3: Implement `paper_trading_engine.py`**

Create `mypeice_theme_engine/src/paper_trading_engine.py`:

```python
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from risk_engine import compute_daily_risk_decisions
from paper_trading_state import (
    DailyPaperStateRow, DailyPaperOrderRow, DailyPaperPnLRow, RiskEventRow,
)
from paper_trading_risk import (
    run_all_risk_checks, assess_drawdown_level, check_drawdown_risk,
)

_BASKET_INDEX_INIT = 100.0


@dataclass
class PaperTradingSession:
    """All rolling state for an active paper trading session."""
    paper_nav: float
    paper_peak_nav: float
    initial_paper_nav: float
    previous_signal_exposure: float  # t-1 signal; executed today
    trading_day_index: int

    dates_history: list[date] = field(default_factory=list)
    basket_index: dict[date, float] = field(default_factory=dict)
    basket_returns: dict[date, float] = field(default_factory=dict)
    ticker_prev_prices: dict[str, float] = field(default_factory=dict)

    benchmark_navs: dict[str, float] = field(default_factory=dict)
    benchmark_prev_prices: dict[str, float] = field(default_factory=dict)

    static_basket_nav: float = _BASKET_INDEX_INIT
    static_basket_prev_prices: dict[str, float] = field(default_factory=dict)

    @classmethod
    def new(cls, initial_paper_nav: float = 10_000.0) -> "PaperTradingSession":
        return cls(
            paper_nav=initial_paper_nav,
            paper_peak_nav=initial_paper_nav,
            initial_paper_nav=initial_paper_nav,
            previous_signal_exposure=1.0,
            trading_day_index=0,
        )


def compute_basket_return(
    tickers: list[str],
    today_prices: dict[str, float],
    prev_prices: dict[str, float],
) -> float | None:
    """Equal-weight daily return. Returns None if fewer than 2 tickers have both prices."""
    valid = [
        today_prices[t] / prev_prices[t] - 1.0
        for t in tickers
        if t in today_prices and t in prev_prices and prev_prices[t] > 0
    ]
    if len(valid) < 2:
        return None
    return sum(valid) / len(valid)


def compute_target_weights(
    tickers: list[str],
    target_exposure: float,
    today_prices: dict[str, float],
) -> dict[str, float]:
    """Equal-weight allocation scaled to target_exposure."""
    available = [t for t in tickers if t in today_prices and today_prices[t] > 0]
    if not available or target_exposure == 0.0:
        return {t: 0.0 for t in tickers}
    per_ticker = target_exposure / len(available)
    return {t: (per_ticker if t in available else 0.0) for t in tickers}


def estimate_tc_drag_bps(
    prev_exposure: float,
    new_exposure: float,
    tc_bps: int = 10,
    slip_bps: int = 10,
) -> float:
    """One-way turnover × round-trip cost in bps."""
    return abs(new_exposure - prev_exposure) * (tc_bps + slip_bps)


def run_paper_day(
    today: date,
    ticker_prices: dict[str, float],
    benchmark_prices: dict[str, float],
    session: PaperTradingSession,
    tickers: list[str],
    strategy_rules: dict[str, Any],
    strategy_name: str,
    config: dict[str, Any],
) -> tuple[
    DailyPaperStateRow,
    list[DailyPaperOrderRow],
    DailyPaperPnLRow,
    list[RiskEventRow],
    PaperTradingSession,
]:
    """
    Run one paper trading day (live_safe: yesterday's signal executed today).
    Mutates session and returns all output rows. Does NOT write to disk.
    """
    date_str = today.isoformat()
    tc_bps = int(config.get("tc_bps", 10))
    slip_bps = int(config.get("slip_bps", 10))
    jump_threshold = float(config.get("exposure_jump_threshold_pp", 0.25))
    weight_tolerance = float(config.get("weight_sum_tolerance", 0.01))

    is_day0 = len(session.dates_history) == 0

    # --- 1. Update basket history ---
    if is_day0:
        basket_idx_today = _BASKET_INDEX_INIT
        for bm, price in benchmark_prices.items():
            session.benchmark_navs[bm] = _BASKET_INDEX_INIT
            session.benchmark_prev_prices[bm] = price
        session.static_basket_nav = _BASKET_INDEX_INIT
        for t in tickers:
            if t in ticker_prices:
                session.static_basket_prev_prices[t] = ticker_prices[t]
    else:
        bret = compute_basket_return(tickers, ticker_prices, session.ticker_prev_prices)
        bret = bret if bret is not None else 0.0
        prev_idx = session.basket_index[session.dates_history[-1]]
        basket_idx_today = prev_idx * (1.0 + bret)
        session.basket_returns[today] = bret

        for bm, price in benchmark_prices.items():
            if bm in session.benchmark_prev_prices and session.benchmark_prev_prices[bm] > 0:
                bm_ret = price / session.benchmark_prev_prices[bm] - 1.0
                session.benchmark_navs[bm] = session.benchmark_navs.get(bm, _BASKET_INDEX_INIT) * (1.0 + bm_ret)
            session.benchmark_prev_prices[bm] = price

        static_ret = compute_basket_return(tickers, ticker_prices, session.static_basket_prev_prices)
        if static_ret is not None:
            session.static_basket_nav = session.static_basket_nav * (1.0 + static_ret)
        for t in tickers:
            if t in ticker_prices:
                session.static_basket_prev_prices[t] = ticker_prices[t]

    session.basket_index[today] = basket_idx_today
    session.dates_history.append(today)

    # --- 2. Apply yesterday's signal → today's paper return (live_safe) ---
    executed_exposure_today = session.previous_signal_exposure
    if is_day0:
        paper_daily_ret = 0.0
    else:
        basket_ret_today = session.basket_returns.get(today, 0.0)
        paper_daily_ret = executed_exposure_today * basket_ret_today

    prev_nav = session.paper_nav
    session.paper_nav = prev_nav * (1.0 + paper_daily_ret)
    if session.paper_nav > session.paper_peak_nav:
        session.paper_peak_nav = session.paper_nav

    paper_dd_pct = (session.paper_nav / session.paper_peak_nav - 1.0) * 100.0

    # --- 3. Run risk engine → generate today's signal (executed tomorrow) ---
    decisions = compute_daily_risk_decisions(
        trading_dates=session.dates_history,
        basket_returns=session.basket_returns,
        basket_index=session.basket_index,
        rules=strategy_rules,
    )
    decision = decisions[-1]
    target_exposure = decision.target_exposure
    weights = compute_target_weights(tickers, target_exposure, ticker_prices)
    cash_weight = round(1.0 - target_exposure, 6)

    # --- 4. Risk checks on today's signal ---
    prev_prices_for_check = session.ticker_prev_prices if not is_day0 else None
    orders_blocked, manual_review, risk_events = run_all_risk_checks(
        date_str=date_str,
        risk_state=decision.risk_state,
        prices=ticker_prices,
        required_tickers=tickers,
        weights=weights,
        target_exposure=target_exposure,
        prev_exposure=session.previous_signal_exposure,
        paper_drawdown_pct=paper_dd_pct,
        prev_prices=prev_prices_for_check,
        exposure_jump_threshold_pp=jump_threshold,
        weight_sum_tolerance=weight_tolerance,
    )

    # Signal exposure used tomorrow = today's decision (or previous if blocked)
    signal_for_tomorrow = session.previous_signal_exposure if orders_blocked else target_exposure
    tc_drag = estimate_tc_drag_bps(
        session.previous_signal_exposure, signal_for_tomorrow, tc_bps, slip_bps
    )

    # --- 5. Build output rows ---
    block_reason = "; ".join(e.description for e in risk_events if e.blocked) or ""
    drawdown_level = assess_drawdown_level(paper_dd_pct)

    total_ret_pct = (session.paper_nav / session.initial_paper_nav - 1.0) * 100.0
    n_years = session.trading_day_index / 252.0
    ann_ret_pct = (
        ((session.paper_nav / session.initial_paper_nav) ** (1.0 / n_years) - 1.0) * 100.0
        if n_years > 0 else 0.0
    )

    bm_navs = session.benchmark_navs
    paper_total_ret = session.paper_nav / session.initial_paper_nav - 1.0

    def _tracking(bm: str) -> float:
        bm_nav = bm_navs.get(bm, _BASKET_INDEX_INIT)
        bm_total_ret = bm_nav / _BASKET_INDEX_INIT - 1.0
        return round((paper_total_ret - bm_total_ret) * 100.0, 4)

    state_row = DailyPaperStateRow(
        date=date_str,
        trading_day_index=session.trading_day_index,
        target_exposure=round(target_exposure, 6),
        cash_weight=round(cash_weight, 6),
        risk_state=decision.risk_state,
        trigger_reason=decision.trigger_reason,
        paper_nav=round(session.paper_nav, 4),
        paper_peak_nav=round(session.paper_peak_nav, 4),
        paper_drawdown_pct=round(paper_dd_pct, 4),
        drawdown_level=drawdown_level,
        orders_blocked=orders_blocked,
        block_reason=block_reason,
        manual_review_required=manual_review,
        exposure_jump_pp=round(abs(target_exposure - session.previous_signal_exposure), 4),
        shadow_verdict=decision.risk_state,
    )

    order_rows: list[DailyPaperOrderRow] = []
    for ticker in tickers:
        if orders_blocked:
            order_rows.append(DailyPaperOrderRow(
                date=date_str, strategy_name=strategy_name, ticker=ticker,
                target_weight=0.0, shadow_action="BLOCKED",
                blocked=True, block_reason=block_reason,
            ))
        else:
            tw = weights.get(ticker, 0.0)
            prev_tw = (
                session.previous_signal_exposure / max(1, len(tickers))
                if session.trading_day_index > 0 else 0.0
            )
            action = "BUY" if tw > prev_tw + 0.01 else ("SELL" if tw < prev_tw - 0.01 else "HOLD")
            order_rows.append(DailyPaperOrderRow(
                date=date_str, strategy_name=strategy_name, ticker=ticker,
                target_weight=round(tw, 6), shadow_action=action,
                blocked=False, block_reason="",
            ))

    pnl_row = DailyPaperPnLRow(
        date=date_str,
        trading_day_index=session.trading_day_index,
        paper_nav=round(session.paper_nav, 4),
        paper_daily_return_pct=round(paper_daily_ret * 100.0, 4),
        paper_total_return_pct=round(total_ret_pct, 4),
        paper_ann_return_pct=round(ann_ret_pct, 4),
        realized_max_dd_pct=round(paper_dd_pct, 4),
        static_basket_nav=round(session.static_basket_nav, 4),
        qqq_nav=round(bm_navs.get("QQQ", _BASKET_INDEX_INIT), 4),
        spy_nav=round(bm_navs.get("SPY", _BASKET_INDEX_INIT), 4),
        smh_nav=round(bm_navs.get("SMH", _BASKET_INDEX_INIT), 4),
        xlk_nav=round(bm_navs.get("XLK", _BASKET_INDEX_INIT), 4),
        daily_hit=paper_daily_ret > 0,
        tracking_vs_qqq_pct=_tracking("QQQ"),
        tracking_vs_spy_pct=_tracking("SPY"),
        tracking_vs_smh_pct=_tracking("SMH"),
        tracking_vs_xlk_pct=_tracking("XLK"),
        estimated_tc_drag_bps=round(tc_drag, 2),
    )

    # --- 6. Advance session state ---
    session.previous_signal_exposure = signal_for_tomorrow
    session.trading_day_index += 1
    for t in tickers:
        if t in ticker_prices:
            session.ticker_prev_prices[t] = ticker_prices[t]

    return state_row, order_rows, pnl_row, risk_events, session
```

- [x] **Step 4: Run tests to verify they pass**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_engine.py -v
```

Expected: all 11 tests PASS

- [x] **Step 5: Commit**

```bash
git add mypeice_theme_engine/src/paper_trading_engine.py \
        mypeice_theme_engine/tests/test_paper_trading_engine.py
git commit -m "feat(phase82): add paper_trading_engine daily orchestration loop"
```

---

## Task 5: `paper_trading_reports.py` — Reviews and Graduation Verdict

**Files:**
- Create: `mypeice_theme_engine/src/paper_trading_reports.py`
- Create: `mypeice_theme_engine/tests/test_paper_trading_reports.py`

- [x] **Step 1: Write failing tests**

Create `mypeice_theme_engine/tests/test_paper_trading_reports.py`:

```python
import sys, os
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from paper_trading_state import DailyPaperStateRow, DailyPaperPnLRow, RiskEventRow
from paper_trading_reports import (
    compute_graduation_verdict,
    generate_weekly_review,
    generate_monthly_review,
    compute_paper_metrics,
)


def _state(date_str: str, blocked: bool = False, dd_pct: float = 0.0) -> DailyPaperStateRow:
    return DailyPaperStateRow(
        date=date_str, trading_day_index=0,
        target_exposure=1.0, cash_weight=0.0,
        risk_state="FULL", trigger_reason="full_exposure",
        paper_nav=10000.0, paper_peak_nav=10000.0,
        paper_drawdown_pct=dd_pct, drawdown_level="OK",
        orders_blocked=blocked, block_reason="" if not blocked else "MISSING_PRICE",
        manual_review_required=False, exposure_jump_pp=0.0, shadow_verdict="FULL",
    )


def _pnl(date_str: str, nav: float = 10050.0, daily_ret_pct: float = 0.5) -> DailyPaperPnLRow:
    return DailyPaperPnLRow(
        date=date_str, trading_day_index=1,
        paper_nav=nav, paper_daily_return_pct=daily_ret_pct,
        paper_total_return_pct=0.5, paper_ann_return_pct=12.0,
        realized_max_dd_pct=0.0,
        static_basket_nav=100.3, qqq_nav=100.2, spy_nav=100.1,
        smh_nav=100.0, xlk_nav=99.9,
        daily_hit=daily_ret_pct > 0,
        tracking_vs_qqq_pct=0.3, tracking_vs_spy_pct=0.4,
        tracking_vs_smh_pct=0.5, tracking_vs_xlk_pct=0.6,
        estimated_tc_drag_bps=0.0,
    )


# --- compute_graduation_verdict ---

def test_graduation_blocked_insufficient_days():
    state_rows = [_state(f"2026-06-{i:02d}") for i in range(1, 20)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 20)]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, [], min_trading_days=30)
    assert verdict == "PAPER_TRADING_BLOCKED"


def test_graduation_blocked_weight_sum_failure():
    state_rows = [_state(f"2026-06-{i:02d}") for i in range(1, 32)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 32)]
    events = [RiskEventRow(
        date="2026-06-15", event_type="WEIGHT_SUM_FAILURE",
        severity="BLOCK", description="sum mismatch", blocked=True,
    )]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, events, min_trading_days=30)
    assert verdict == "PAPER_TRADING_BLOCKED"


def test_graduation_unstable_drawdown_exceeds_15pct():
    state_rows = [_state(f"2026-06-{i:02d}", dd_pct=-16.0) for i in range(1, 32)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 32)]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, [], min_trading_days=30)
    assert verdict == "PAPER_TRADING_UNSTABLE"


def test_graduation_stable_with_warnings_manual_reviews():
    state_rows = [_state(f"2026-06-{i:02d}") for i in range(1, 32)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 32)]
    events = [RiskEventRow(
        date="2026-06-15", event_type="EXPOSURE_JUMP",
        severity="WARNING", description="jump", blocked=False,
    )]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, events, min_trading_days=30)
    assert verdict == "PAPER_TRADING_STABLE_WITH_WARNINGS"


def test_graduation_stable_clean_run():
    state_rows = [_state(f"2026-0{i // 31 + 6}-{i % 31 + 1:02d}") for i in range(31)]
    # Fix date generation simply
    dates = [f"2026-07-{i+1:02d}" for i in range(31)]
    state_rows = [_state(d) for d in dates]
    pnl_rows = [_pnl(d) for d in dates]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, [], min_trading_days=30)
    assert verdict == "PAPER_TRADING_STABLE"


def test_graduation_blocked_repeated_stale_price():
    state_rows = [_state(f"2026-07-{i+1:02d}") for i in range(31)]
    pnl_rows = [_pnl(f"2026-07-{i+1:02d}") for i in range(31)]
    events = [
        RiskEventRow(date=f"2026-07-{i+1:02d}", event_type="STALE_PRICE",
                     severity="BLOCK", description="stale", blocked=True)
        for i in range(4)
    ]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, events, min_trading_days=30)
    assert verdict == "PAPER_TRADING_BLOCKED"


# --- compute_paper_metrics ---

def test_paper_metrics_keys():
    pnl_rows = [_pnl(f"2026-07-{i+1:02d}", nav=10000.0 + i * 10) for i in range(10)]
    state_rows = [_state(f"2026-07-{i+1:02d}") for i in range(10)]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    required = {
        "paper_total_return_pct", "paper_ann_return_pct", "realized_max_dd_pct",
        "daily_hit_rate", "average_cash_ratio", "n_blocked_days", "n_manual_review_days",
    }
    assert required.issubset(set(metrics.keys()))


def test_paper_metrics_blocked_day_count():
    state_rows = [_state(f"2026-07-{i+1:02d}", blocked=(i == 3)) for i in range(5)]
    pnl_rows = [_pnl(f"2026-07-{i+1:02d}") for i in range(5)]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    assert metrics["n_blocked_days"] == 1


def test_paper_metrics_daily_hit_rate():
    pnl_rows = [
        _pnl("2026-07-01", daily_ret_pct=0.5),
        _pnl("2026-07-02", daily_ret_pct=-0.3),
        _pnl("2026-07-03", daily_ret_pct=0.1),
        _pnl("2026-07-04", daily_ret_pct=0.0),
    ]
    state_rows = [_state(f"2026-07-0{i+1}") for i in range(4)]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    assert abs(metrics["daily_hit_rate"] - 0.5) < 1e-9  # 2 of 4 positive


# --- generate_weekly_review ---

def test_weekly_review_returns_markdown():
    state_rows = [_state(f"2026-07-{i+1:02d}") for i in range(5)]
    pnl_rows = [_pnl(f"2026-07-{i+1:02d}") for i in range(5)]
    md = generate_weekly_review(
        state_rows=state_rows, pnl_rows=pnl_rows, risk_events=[],
        week_start=date(2026, 7, 1), week_end=date(2026, 7, 7),
    )
    assert "# Phase 8.2 Weekly Review" in md
    assert "2026-07-01" in md
    assert "blocked" in md.lower() or "hit" in md.lower()


def test_monthly_review_returns_markdown():
    dates = [f"2026-07-{i+1:02d}" for i in range(20)]
    state_rows = [_state(d) for d in dates]
    pnl_rows = [_pnl(d) for d in dates]
    md = generate_monthly_review(
        state_rows=state_rows, pnl_rows=pnl_rows, risk_events=[],
        month=date(2026, 7, 1),
    )
    assert "# Phase 8.2 Monthly Review" in md
    assert "July" in md
    assert "graduation" in md.lower() or "verdict" in md.lower()
```

- [x] **Step 2: Run tests to verify they fail**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_reports.py -v 2>&1 | head -10
```

Expected: `ModuleNotFoundError: No module named 'paper_trading_reports'`

- [x] **Step 3: Implement `paper_trading_reports.py`**

Create `mypeice_theme_engine/src/paper_trading_reports.py`:

```python
from __future__ import annotations
from datetime import date
from typing import Any

from paper_trading_state import DailyPaperStateRow, DailyPaperPnLRow, RiskEventRow
from paper_trading_risk import assess_drawdown_level


def compute_paper_metrics(
    pnl_rows: list[DailyPaperPnLRow],
    state_rows: list[DailyPaperStateRow],
) -> dict[str, Any]:
    """Compute summary metrics from accumulated paper trading rows."""
    if not pnl_rows:
        return {}
    last_pnl = pnl_rows[-1]
    daily_returns = [r.paper_daily_return_pct for r in pnl_rows]
    hits = sum(1 for r in pnl_rows if r.daily_hit)
    daily_hit_rate = hits / len(pnl_rows) if pnl_rows else 0.0

    # Weekly hit rate: positive return in each rolling 5-day window
    weekly_hits, weekly_total = 0, 0
    for i in range(4, len(pnl_rows)):
        window_ret = sum(r.paper_daily_return_pct for r in pnl_rows[i - 4:i + 1])
        weekly_hits += 1 if window_ret > 0 else 0
        weekly_total += 1
    weekly_hit_rate = weekly_hits / weekly_total if weekly_total > 0 else 0.0

    avg_cash = sum(r.cash_weight for r in state_rows) / len(state_rows) if state_rows else 0.0
    exposures = [r.target_exposure for r in state_rows]
    exp_std = 0.0
    if len(exposures) > 1:
        mean_exp = sum(exposures) / len(exposures)
        exp_std = (sum((e - mean_exp) ** 2 for e in exposures) / (len(exposures) - 1)) ** 0.5

    n_blocked = sum(1 for r in state_rows if r.orders_blocked)
    n_manual = sum(1 for r in state_rows if r.manual_review_required)
    avg_tc = sum(r.estimated_tc_drag_bps for r in pnl_rows) / len(pnl_rows) if pnl_rows else 0.0
    realized_max_dd = min(r.realized_max_dd_pct for r in pnl_rows) if pnl_rows else 0.0

    return {
        "n_days": len(pnl_rows),
        "paper_total_return_pct": last_pnl.paper_total_return_pct,
        "paper_ann_return_pct": last_pnl.paper_ann_return_pct,
        "realized_max_dd_pct": realized_max_dd,
        "daily_hit_rate": round(daily_hit_rate, 4),
        "weekly_hit_rate": round(weekly_hit_rate, 4),
        "average_cash_ratio": round(avg_cash, 4),
        "exposure_stability_std": round(exp_std, 4),
        "avg_estimated_tc_drag_bps": round(avg_tc, 2),
        "n_blocked_days": n_blocked,
        "n_manual_review_days": n_manual,
        "tracking_vs_qqq_pct": last_pnl.tracking_vs_qqq_pct,
        "tracking_vs_spy_pct": last_pnl.tracking_vs_spy_pct,
        "tracking_vs_smh_pct": last_pnl.tracking_vs_smh_pct,
        "tracking_vs_xlk_pct": last_pnl.tracking_vs_xlk_pct,
    }


def compute_graduation_verdict(
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_events: list[RiskEventRow],
    min_trading_days: int = 30,
    max_allowed_drawdown_pct: float = -15.0,
    max_stale_price_events: int = 3,
) -> str:
    """
    Evaluate Stage 0 graduation criteria.
    Returns one of: PAPER_TRADING_STABLE | _WITH_WARNINGS | _UNSTABLE | _BLOCKED
    """
    if len(pnl_rows) < min_trading_days:
        return "PAPER_TRADING_BLOCKED"

    # Hard blocking conditions
    weight_failures = sum(1 for e in risk_events if e.event_type == "WEIGHT_SUM_FAILURE")
    if weight_failures > 0:
        return "PAPER_TRADING_BLOCKED"

    stale_events = sum(1 for e in risk_events if e.event_type == "STALE_PRICE")
    if stale_events > max_stale_price_events:
        return "PAPER_TRADING_BLOCKED"

    unexplained_blocks = sum(
        1 for r in state_rows if r.orders_blocked and not r.block_reason.strip()
    )
    if unexplained_blocks > 0:
        return "PAPER_TRADING_BLOCKED"

    # Instability conditions
    min_dd = min((r.paper_drawdown_pct for r in state_rows), default=0.0)
    if min_dd <= max_allowed_drawdown_pct:
        return "PAPER_TRADING_UNSTABLE"

    # Warning conditions
    warnings: list[str] = []
    jump_events = sum(1 for e in risk_events if e.event_type == "EXPOSURE_JUMP")
    if jump_events > 0:
        warnings.append("exposure_jump_manual_reviews")

    stop_events = sum(1 for e in risk_events if e.severity == "STOP")
    if stop_events > 0:
        warnings.append("stop_condition_events")

    manual_review_days = sum(1 for r in state_rows if r.manual_review_required)
    if manual_review_days > 0:
        warnings.append("manual_review_days")

    if warnings:
        return "PAPER_TRADING_STABLE_WITH_WARNINGS"

    return "PAPER_TRADING_STABLE"


def generate_weekly_review(
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_events: list[RiskEventRow],
    week_start: date,
    week_end: date,
) -> str:
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    last_pnl = pnl_rows[-1] if pnl_rows else None
    blocked_days = [r for r in state_rows if r.orders_blocked]
    event_summary = {}
    for e in risk_events:
        event_summary[e.event_type] = event_summary.get(e.event_type, 0) + 1

    lines = [
        f"# Phase 8.2 Weekly Review",
        f"**Period:** {week_start.isoformat()} to {week_end.isoformat()}",
        f"**Generated:** {date.today().isoformat()}",
        f"**Strategy:** hybrid__vol20_basket50ma_dd10 (PRIMARY) | live_safe timing",
        "",
        "## Performance Summary",
        f"| Metric | Value |",
        f"|--------|-------|",
        f"| Paper NAV | ${last_pnl.paper_nav:,.2f} |" if last_pnl else "| Paper NAV | N/A |",
        f"| Total Return | {metrics.get('paper_total_return_pct', 0):.2f}% |",
        f"| Ann. Return | {metrics.get('paper_ann_return_pct', 0):.2f}% |",
        f"| Realized Max DD | {metrics.get('realized_max_dd_pct', 0):.2f}% |",
        f"| Daily Hit Rate | {metrics.get('daily_hit_rate', 0):.1%} |",
        f"| Avg Cash Ratio | {metrics.get('average_cash_ratio', 0):.1%} |",
        "",
        "## Benchmark Tracking (total return delta)",
        f"| Benchmark | Tracking |",
        f"|-----------|---------|",
        f"| vs QQQ | {metrics.get('tracking_vs_qqq_pct', 0):+.2f}% |",
        f"| vs SPY | {metrics.get('tracking_vs_spy_pct', 0):+.2f}% |",
        f"| vs SMH | {metrics.get('tracking_vs_smh_pct', 0):+.2f}% |",
        f"| vs XLK | {metrics.get('tracking_vs_xlk_pct', 0):+.2f}% |",
        "",
        "## Risk Events This Week",
        f"- Blocked days: {metrics.get('n_blocked_days', 0)}",
        f"- Manual review days: {metrics.get('n_manual_review_days', 0)}",
    ]
    for etype, count in event_summary.items():
        lines.append(f"- {etype}: {count}")
    if blocked_days:
        lines.append("\n**Blocked Days Detail:**")
        for r in blocked_days:
            lines.append(f"- {r.date}: {r.block_reason}")

    lines += [
        "",
        "## Drawdown Status",
        f"- Current drawdown: {last_pnl.realized_max_dd_pct:.2f}%" if last_pnl else "",
        f"- Level: {state_rows[-1].drawdown_level if state_rows else 'N/A'}",
        "",
        "---",
        "_Live trading: DISABLED | Broker connection: NONE_",
    ]
    return "\n".join(lines)


def generate_monthly_review(
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_events: list[RiskEventRow],
    month: date,
) -> str:
    import calendar
    month_name = calendar.month_name[month.month]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    verdict = compute_graduation_verdict(state_rows, pnl_rows, risk_events)
    last_pnl = pnl_rows[-1] if pnl_rows else None

    lines = [
        f"# Phase 8.2 Monthly Review — {month_name} {month.year}",
        f"**Generated:** {date.today().isoformat()}",
        f"**Strategy:** hybrid__vol20_basket50ma_dd10 (PRIMARY) | live_safe timing",
        f"**Stage:** Stage 0 Paper Trading",
        "",
        "## Graduation Verdict",
        f"**Current Verdict: {verdict}**",
        "",
        "### Criteria Status",
        f"- Trading days observed: {metrics.get('n_days', 0)} / 30 required",
        f"- Realized max drawdown: {metrics.get('realized_max_dd_pct', 0):.2f}% (threshold: -15%)",
        f"- Weight sum failures: {sum(1 for e in risk_events if e.event_type == 'WEIGHT_SUM_FAILURE')}",
        f"- Stale price events: {sum(1 for e in risk_events if e.event_type == 'STALE_PRICE')} (max: 3)",
        f"- Blocked days: {metrics.get('n_blocked_days', 0)}",
        f"- Manual review days: {metrics.get('n_manual_review_days', 0)}",
        "",
        "## Monthly Performance",
        f"| Metric | Value |",
        f"|--------|-------|",
        f"| Paper NAV | ${last_pnl.paper_nav:,.2f} |" if last_pnl else "| Paper NAV | N/A |",
        f"| Total Return | {metrics.get('paper_total_return_pct', 0):.2f}% |",
        f"| Ann. Return | {metrics.get('paper_ann_return_pct', 0):.2f}% |",
        f"| Realized Max DD | {metrics.get('realized_max_dd_pct', 0):.2f}% |",
        f"| Daily Hit Rate | {metrics.get('daily_hit_rate', 0):.1%} |",
        f"| Weekly Hit Rate | {metrics.get('weekly_hit_rate', 0):.1%} |",
        f"| Avg Cash | {metrics.get('average_cash_ratio', 0):.1%} |",
        f"| Exposure Std Dev | {metrics.get('exposure_stability_std', 0):.4f} |",
        f"| Avg TC Drag | {metrics.get('avg_estimated_tc_drag_bps', 0):.1f} bps |",
        "",
        "## Benchmark Comparison",
        f"| Benchmark | Tracking (total return delta) |",
        f"|-----------|------------------------------|",
        f"| vs QQQ | {metrics.get('tracking_vs_qqq_pct', 0):+.2f}% |",
        f"| vs SPY | {metrics.get('tracking_vs_spy_pct', 0):+.2f}% |",
        f"| vs SMH | {metrics.get('tracking_vs_smh_pct', 0):+.2f}% |",
        f"| vs XLK | {metrics.get('tracking_vs_xlk_pct', 0):+.2f}% |",
        "",
        "## Performance Expectation Check",
        "Normal expected range for vol20: 20–45% annualized, max DD -25% to -45%.",
        "**2024–2026 returns are labeled EXCEPTIONAL and must not be used as forward baseline.**",
        "",
        "## Risk Event Log Summary",
    ]
    event_types = {}
    for e in risk_events:
        event_types[e.event_type] = event_types.get(e.event_type, 0) + 1
    if event_types:
        for etype, count in sorted(event_types.items()):
            lines.append(f"- {etype}: {count}")
    else:
        lines.append("- No risk events recorded.")

    lines += [
        "",
        "---",
        "_Live trading: DISABLED | Broker connection: NONE | full_v2_aggressive: SHADOW_ONLY_",
    ]
    return "\n".join(lines)
```

- [x] **Step 4: Run tests to verify they pass**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_reports.py -v
```

Expected: all 12 tests PASS

- [x] **Step 5: Commit**

```bash
git add mypeice_theme_engine/src/paper_trading_reports.py \
        mypeice_theme_engine/tests/test_paper_trading_reports.py
git commit -m "feat(phase82): add paper_trading_reports weekly/monthly reviews and graduation verdict"
```

---

## Task 6: `phase82_paper_trading_runner.py` — CLI Entry Point

**Files:**
- Create: `mypeice_theme_engine/phase82_paper_trading_runner.py`

This is the script an operator runs each day. It loads config, reads accumulated CSV state, fetches today's prices, runs `run_paper_day()`, appends to all four CSVs, and regenerates the weekly/monthly reports. No TDD needed for the CLI glue; it is covered by a basic smoke test.

- [x] **Step 1: Write the runner script**

Create `mypeice_theme_engine/phase82_paper_trading_runner.py`:

```python
#!/usr/bin/env python3
"""
Phase 8.2 Paper Trading Runner
Usage: python phase82_paper_trading_runner.py [--date YYYY-MM-DD] [--dry-run]

Runs one day of paper trading for hybrid__vol20_basket50ma_dd10.
Appends to CSV outputs. Regenerates weekly/monthly reports.
Live trading is DISABLED. No broker connection.
"""
from __future__ import annotations
import argparse
import sys
import os
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

import yaml
from paper_trading_state import (
    DailyPaperStateRow, DailyPaperOrderRow, DailyPaperPnLRow, RiskEventRow,
    write_csv, read_csv_rows,
)
from paper_trading_engine import PaperTradingSession, run_paper_day
from paper_trading_reports import (
    generate_weekly_review, generate_monthly_review, compute_graduation_verdict,
)


CONFIG_PATH = Path(__file__).parent / "config" / "phase82_paper_trading_config.yaml"
STRATEGY_RULES_PATH = Path(__file__).parent / "config" / "strategy_rules.yaml"
BASKET_PATH = Path(__file__).parent / "config" / "basket_definitions.yaml"
BASE_DIR = Path(__file__).parent


def load_config() -> dict:
    with CONFIG_PATH.open() as f:
        return yaml.safe_load(f)


def load_strategy_rules(strategy_name: str) -> dict:
    with STRATEGY_RULES_PATH.open() as f:
        data = yaml.safe_load(f)
    return data["strategies"][strategy_name]


def load_basket_tickers(basket_name: str) -> list[str]:
    with BASKET_PATH.open() as f:
        data = yaml.safe_load(f)
    return data["baskets"][basket_name]["tickers"]


def fetch_prices(
    tickers: list[str],
    benchmarks: list[str],
    target_date: date,
    warmup_days: int = 180,
) -> tuple[dict[str, dict[date, float]], dict[str, dict[date, float]]]:
    """Fetch price series via yfinance for basket tickers and benchmarks."""
    from data_loader import fetch_price_series
    warmup_start = target_date - timedelta(days=warmup_days)
    all_prices = fetch_price_series(tickers + benchmarks, warmup_start, target_date)
    ticker_prices = {t: all_prices.get(t, {}) for t in tickers}
    bm_prices = {b: all_prices.get(b, {}) for b in benchmarks}
    return ticker_prices, bm_prices


def rebuild_session_from_csv(
    state_path: Path,
    pnl_path: Path,
    config: dict,
    tickers: list[str],
    benchmarks: list[str],
    strategy_rules: dict,
    all_ticker_prices: dict[str, dict[date, float]],
    all_bm_prices: dict[str, dict[date, float]],
) -> PaperTradingSession:
    """
    Rebuild a PaperTradingSession by replaying all historical days from CSVs.
    This ensures the basket_index history is always correct.
    """
    state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    if not state_rows:
        return PaperTradingSession.new(
            initial_paper_nav=float(config["paper_portfolio"]["initial_notional"])
        )

    session = PaperTradingSession.new(
        initial_paper_nav=float(config["paper_portfolio"]["initial_notional"])
    )
    for row in state_rows:
        d = date.fromisoformat(row.date)
        t_prices = {t: all_ticker_prices[t][d] for t in tickers if d in all_ticker_prices.get(t, {})}
        bm_p = {b: all_bm_prices[b][d] for b in benchmarks if d in all_bm_prices.get(b, {})}
        if not t_prices:
            continue
        _, _, _, _, session = run_paper_day(
            today=d,
            ticker_prices=t_prices,
            benchmark_prices=bm_p,
            session=session,
            tickers=tickers,
            strategy_rules=strategy_rules,
            strategy_name=config["primary_strategy"]["name"],
            config={
                "tc_bps": config["transaction_costs"]["tc_bps"],
                "slip_bps": config["transaction_costs"]["slip_bps"],
                "exposure_jump_threshold_pp": config["risk_controls"]["exposure_jump_threshold_pp"],
                "weight_sum_tolerance": config["risk_controls"]["weight_sum_tolerance"],
            },
    )
    return session


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 8.2 Paper Trading Runner")
    parser.add_argument("--date", default=date.today().isoformat(),
                        help="Trading date (YYYY-MM-DD), default=today")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print outputs but do not write to disk")
    args = parser.parse_args()
    target_date = date.fromisoformat(args.date)

    print(f"[Phase 8.2] Paper Trading Runner — {target_date} | LIVE TRADING: DISABLED")

    config = load_config()
    assert not config.get("live_trading_enabled", False), "live_trading_enabled must be false"

    strategy_name = config["primary_strategy"]["name"]
    strategy_rules = load_strategy_rules(strategy_name)
    tickers = load_basket_tickers(config["basket"])
    benchmarks = config["benchmarks"]

    out_dir = BASE_DIR / config["outputs"]["base_dir"]
    state_path = BASE_DIR / config["outputs"]["daily_paper_state"]
    order_path = BASE_DIR / config["outputs"]["daily_paper_orders"]
    pnl_path = BASE_DIR / config["outputs"]["daily_paper_pnl"]
    risk_path = BASE_DIR / config["outputs"]["risk_event_log"]

    warmup_days = config.get("data", {}).get("warmup_days", 180)
    all_ticker_prices, all_bm_prices = fetch_prices(
        tickers, benchmarks, target_date, warmup_days
    )

    engine_config = {
        "tc_bps": config["transaction_costs"]["tc_bps"],
        "slip_bps": config["transaction_costs"]["slip_bps"],
        "exposure_jump_threshold_pp": config["risk_controls"]["exposure_jump_threshold_pp"],
        "weight_sum_tolerance": config["risk_controls"]["weight_sum_tolerance"],
    }

    session = rebuild_session_from_csv(
        state_path, pnl_path, config, tickers, benchmarks,
        strategy_rules, all_ticker_prices, all_bm_prices,
    )

    today_t_prices = {
        t: all_ticker_prices[t][target_date]
        for t in tickers if target_date in all_ticker_prices.get(t, {})
    }
    today_bm_prices = {
        b: all_bm_prices[b][target_date]
        for b in benchmarks if target_date in all_bm_prices.get(b, {})
    }

    state_row, order_rows, pnl_row, risk_events, session = run_paper_day(
        today=target_date,
        ticker_prices=today_t_prices,
        benchmark_prices=today_bm_prices,
        session=session,
        tickers=tickers,
        strategy_rules=strategy_rules,
        strategy_name=strategy_name,
        config=engine_config,
    )

    print(f"  risk_state={state_row.risk_state} | exposure={state_row.target_exposure:.2f} "
          f"| blocked={state_row.orders_blocked} | drawdown={state_row.paper_drawdown_pct:.2f}%")
    print(f"  paper_nav={pnl_row.paper_nav:.2f} | daily_ret={pnl_row.paper_daily_return_pct:.3f}%")
    if risk_events:
        print(f"  risk_events={[e.event_type for e in risk_events]}")

    if args.dry_run:
        print("[dry-run] No files written.")
        return

    write_csv([state_row], state_path)
    write_csv(order_rows, order_path)
    write_csv([pnl_row], pnl_path)
    if risk_events:
        write_csv(risk_events, risk_path)

    # Regenerate weekly/monthly reports from full CSV history
    all_state = read_csv_rows(state_path, DailyPaperStateRow)
    all_pnl = read_csv_rows(pnl_path, DailyPaperPnLRow)
    all_risk = read_csv_rows(risk_path, RiskEventRow)

    week_start = target_date - timedelta(days=target_date.weekday())
    week_end = week_start + timedelta(days=4)
    weekly_md = generate_weekly_review(all_state, all_pnl, all_risk, week_start, week_end)
    monthly_md = generate_monthly_review(all_state, all_pnl, all_risk, target_date.replace(day=1))

    weekly_path = BASE_DIR / config["outputs"]["weekly_review"]
    monthly_path = BASE_DIR / config["outputs"]["monthly_review"]
    weekly_path.parent.mkdir(parents=True, exist_ok=True)
    weekly_path.write_text(weekly_md)
    monthly_path.write_text(monthly_md)

    verdict = compute_graduation_verdict(all_state, all_pnl, all_risk)
    print(f"  Graduation verdict: {verdict} ({len(all_pnl)} trading days recorded)")
    print(f"  Wrote: {state_path.name}, {order_path.name}, {pnl_path.name}")


if __name__ == "__main__":
    main()
```

- [x] **Step 2: Verify the runner is importable (no syntax errors)**

```bash
cd mypeice_theme_engine && python -c "import phase82_paper_trading_runner; print('OK')"
```

Expected: `OK`

- [x] **Step 3: Run all tests to verify nothing regressed**

```bash
cd mypeice_theme_engine && python -m pytest tests/test_paper_trading_state.py \
  tests/test_paper_trading_risk.py tests/test_paper_trading_engine.py \
  tests/test_paper_trading_reports.py -v
```

Expected: all tests PASS

- [x] **Step 4: Run dry-run smoke test with synthetic prices (no network)**

```bash
cd mypeice_theme_engine && python - <<'EOF'
import sys, os
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from paper_trading_engine import PaperTradingSession, run_paper_day
from paper_trading_reports import compute_graduation_verdict

tickers = ["NVDA", "AMD"]
rules = {
    "vol_target": 0.20, "vol_window": 40,
    "trend_filter": "basket_gt_50ma", "on_fail_exposure": 0.00,
    "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
    "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.00,
    "dd_reentry_days": 10, "dd_reentry_exposure": 0.75,
}
config = {"tc_bps": 10, "slip_bps": 10, "exposure_jump_threshold_pp": 0.25}

session = PaperTradingSession.new(10_000.0)
all_state, all_pnl, all_events = [], [], []

base_prices = {"NVDA": 100.0, "AMD": 80.0}
bms = {"QQQ": 100.0, "SPY": 100.0, "SMH": 100.0, "XLK": 100.0}

for i in range(3):
    d = date(2026, 7, i + 1)
    ticker_p = {t: v * (1 + 0.005 * i) for t, v in base_prices.items()}
    bm_p = {b: v * (1 + 0.003 * i) for b, v in bms.items()}
    state, orders, pnl, events, session = run_paper_day(
        today=d, ticker_prices=ticker_p, benchmark_prices=bm_p,
        session=session, tickers=tickers, strategy_rules=rules,
        strategy_name="hybrid__vol20_basket50ma_dd10", config=config,
    )
    all_state.append(state)
    all_pnl.append(pnl)
    all_events.extend(events)
    print(f"  Day {i}: NAV={pnl.paper_nav:.2f} | exposure={state.target_exposure:.2f} | blocked={state.orders_blocked}")

verdict = compute_graduation_verdict(all_state, all_pnl, all_events, min_trading_days=3)
print(f"Verdict (3 days): {verdict}")
EOF
```

Expected output (example):
```
  Day 0: NAV=10000.00 | exposure=1.000000 | blocked=False
  Day 1: NAV=10004.xx | exposure=1.000000 | blocked=False
  Day 2: NAV=10008.xx | exposure=1.000000 | blocked=False
Verdict (3 days): PAPER_TRADING_STABLE
```

- [x] **Step 5: Commit**

```bash
git add mypeice_theme_engine/phase82_paper_trading_runner.py
git commit -m "feat(phase82): add paper trading CLI runner with rebuild-from-CSV session recovery"
```

---

## Self-Review: Spec Coverage

| Spec Requirement | Task Covering It |
|-----------------|-----------------|
| Policy doc (phase82_paper_trading_policy.md) | Task 1 |
| Config YAML (phase82_paper_trading_config.yaml) | Task 1 |
| Daily process: pull prices, run live_safe | Task 4 + Task 6 |
| daily_paper_state.csv | Task 2 (schema), Task 6 (writes) |
| daily_paper_orders.csv | Task 2 (schema), Task 4 (generates) |
| daily_paper_pnl.csv | Task 2 (schema), Task 4 (generates) |
| risk_event_log.csv | Task 2 (schema), Task 3 (emits) |
| weekly_review.md | Task 5 (generates) |
| monthly_review.md | Task 5 (generates) |
| Shadow verdict block | Task 3 (`check_shadow_verdict`) |
| Missing/stale price block | Task 3 (`check_price_validity`) |
| Weight sum failure block | Task 3 (`check_weight_sum`) |
| Exposure jump manual review | Task 3 (`check_exposure_jump`) |
| Drawdown WARNING / RISK_REVIEW / STOP | Task 3 (`check_drawdown_risk`, `assess_drawdown_level`) |
| 2024–2026 exceptional label | Task 1 (policy), Task 5 (monthly review) |
| Normal return expectations (20-45%) | Task 1 (policy), Task 5 (monthly review) |
| vol20 = PRIMARY, full_v2 = SHADOW_ONLY | Task 1 (config + policy) |
| All metrics (hit rate, tc drag, tracking...) | Task 5 (`compute_paper_metrics`) |
| Graduation criteria (4 verdicts) | Task 5 (`compute_graduation_verdict`) |
| No live trading assertion | Task 6 (runner asserts live_trading_enabled=false) |
| live_safe timing (t-1 signal, t execution) | Task 4 (`run_paper_day`) |
| Compare vs static basket + QQQ/SPY/SMH/XLK | Task 4 (pnl_row fields + tracking) |
| Rebuild session from CSV history | Task 6 (`rebuild_session_from_csv`) |

All requirements covered. No gaps found.
