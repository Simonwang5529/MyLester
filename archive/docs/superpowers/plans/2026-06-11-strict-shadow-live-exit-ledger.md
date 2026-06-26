# Strict Shadow-Live Exit Ledger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace forward-3D-bar performance as the primary shadow-live backtest result with strict shadow-live closed-trade ledger returns, and force live/backtest candidate inputs onto the same execution-ready contract.

**Architecture:** Keep `simulate_shadow_run()` as the shared execution engine, but add a replay layer that generates BUY and SELL events across timestamps and computes realized PnL only when positions actually close. Introduce one shared candidate-normalization path so both realtime shadow-live and historical replay feed the simulator the same field contract.

**Tech Stack:** Python, pytest, pandas, existing shadow-live modules under `src/mypeice/agents/investment/shadow_live`, replay scripts under `scripts/`.

---

### Task 1: Pin down the execution-ready candidate contract in tests

**Files:**
- Modify: `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13_schwab_shadow_live.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13b_universe_bridge.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/candidates.py`

- [ ] **Step 1: Write the failing contract test for live candidate generation**

```python
def test_phase13_candidate_builder_emits_execution_ready_contract(...):
    result = build_phase13_candidates(...)
    row = result["candidates"][0]
    required = {
        "ticker",
        "rank",
        "signal_state",
        "protocol_name",
        "execution_tier",
        "raw_signal_source",
        "short_horizon_score",
        "entry_price",
        "stop_price",
        "liquidity_score",
        "initial_probe_eligible",
        "initial_probe_block_reason",
        "followthrough_add_eligible",
        "deployment_class",
        "deployment_block_reason",
    }
    assert required.issubset(row)
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_phase13b_universe_bridge.py -k execution_ready_contract -q`
Expected: FAIL because there is no explicit shared execution-ready contract enforcement yet.

- [ ] **Step 3: Add a shared normalization/helper path**

```python
def build_execution_ready_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticker": ...,
        "rank": ...,
        "signal_state": ...,
        "protocol_name": ...,
        "execution_tier": ...,
        ...
    }
```

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_phase13b_universe_bridge.py -k execution_ready_contract -q`
Expected: PASS

### Task 2: Write failing tests for closed-trade ledger metrics

**Files:**
- Modify: `/Users/simonwang/Desktop/MYPEICE/tests/test_shadow_live_paper_execution.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/scripts/last_week_shadowlive_30m_backtest.py`

- [ ] **Step 1: Write a failing test that opens then closes a position and expects realized metrics**

```python
def test_execution_metrics_use_closed_trade_ledger_return() -> None:
    trades = [
        {"ticker": "AAA", "side": "BUY", "timestamp": "...", "simulated_fill_price": 100.0, "quantity": 10, "paper_trade_id": "buy-1"},
        {"ticker": "AAA", "side": "SELL", "timestamp": "...", "simulated_fill_price": 110.0, "quantity": 10, "paper_trade_id": "sell-1"},
    ]
    metrics = _execution_metrics_from_trade_ledger(trades)
    assert metrics["closed_trade_count"] == 1
    assert metrics["win_rate"] == pytest.approx(1.0)
    assert metrics["profit_factor"] == "inf"
    assert metrics["net_realized_return"] == pytest.approx(0.10)
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py -k closed_trade_ledger_return -q`
Expected: FAIL because the replay metrics still come from forward bar evaluation.

- [ ] **Step 3: Add minimal ledger-metrics implementation**

```python
def _execution_metrics_from_trade_ledger(trades: list[dict[str, Any]]) -> dict[str, Any]:
    closed = pair_round_trip_trades(trades)
    returns = [row["realized_return"] for row in closed if row.get("realized_return") is not None]
    return {...}
```

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py -k closed_trade_ledger_return -q`
Expected: PASS

### Task 3: Teach the simulator/replay to record realized exit data

**Files:**
- Modify: `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/paper_execution_simulator.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/shadow_position_ledger.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/scripts/phase13_schwab_shadow_live.py`

- [ ] **Step 1: Write the failing test for realized PnL on SELL**

```python
def test_sell_trade_records_realized_pnl_from_open_position() -> None:
    ...
    assert sell_trade["realized_pnl"] == pytest.approx(expected_pnl)
    assert sell_trade["realized_return"] == pytest.approx(expected_return)
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py -k realized_pnl_on_sell -q`
Expected: FAIL because SELL trades currently do not record realized PnL or realized return.

- [ ] **Step 3: Implement minimal sell-side realization**

```python
open_position = ledger.open_positions.get(row["ticker"], {})
entry_price = float(open_position.get("entry_price") or 0.0)
realized_pnl = (fill - entry_price) * quantity
realized_return = (fill / entry_price - 1.0) if entry_price else None
```

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py -k realized_pnl_on_sell -q`
Expected: PASS

### Task 4: Replace backtest primary metrics with strict exit-ledger metrics

**Files:**
- Modify: `/Users/simonwang/Desktop/MYPEICE/scripts/last_week_shadowlive_30m_backtest.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/scripts/phase12e_supply_reconstruction_audit.py`

- [ ] **Step 1: Write the failing test for report fields**

```python
def test_backtest_report_prefers_closed_trade_metrics_over_forward_returns() -> None:
    metrics = _execution_metrics(...)
    assert "closed_trade_count" in metrics
    assert "net_realized_return" in metrics
    assert metrics["primary_pnl_basis"] == "strict_exit_ledger"
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py -k strict_exit_ledger -q`
Expected: FAIL because `_execution_metrics()` still reports forward-3D performance only.

- [ ] **Step 3: Update report generation while preserving forward alpha as diagnostics**

```python
return {
    "primary_pnl_basis": "strict_exit_ledger",
    "closed_trade_count": ...,
    "net_realized_return": ...,
    "profit_factor": ...,
    "forward_1d_alpha": ...,
    "forward_3d_alpha": ...,
}
```

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py -k strict_exit_ledger -q`
Expected: PASS

### Task 5: Run end-to-end verification on strict shadow-live replay

**Files:**
- Modify: `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13_schwab_shadow_live.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/tests/test_shadow_live_paper_execution.py`
- Modify: `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13b_universe_bridge.py`

- [ ] **Step 1: Run the targeted shadow-live suites**

Run: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_shadow_live_paper_execution.py tests/test_phase13_schwab_shadow_live.py tests/test_phase13b_universe_bridge.py -q`
Expected: PASS with 0 failures

- [ ] **Step 2: Run the strict replay script on the requested recent window**

Run: `PYTHONPATH=src .venv/bin/python scripts/phase12e_supply_reconstruction_audit.py --start 2026-04-13 --end 2026-06-11 --selector-model top3_15pct --max-initial-position-pct 0.15 --output-dir runtime/shadow_live/phase12e_bridge_validation_60d_exit_ledger`
Expected: exit 0 and fresh artifacts under `runtime/shadow_live/phase12e_bridge_validation_60d_exit_ledger`

- [ ] **Step 3: Inspect the produced report for strict-ledger fields**

Run: `python - <<'PY'\nimport json\nfrom pathlib import Path\np = Path('runtime/shadow_live/phase12e_bridge_validation_60d_exit_ledger/phase12e_supply_reconstruction_audit.json')\nreport = json.loads(p.read_text())\nprint(report['e3_metrics'])\nPY`
Expected: output contains `primary_pnl_basis`, `closed_trade_count`, `net_realized_return`, and keeps `forward_1d_alpha` / `forward_3d_alpha` as diagnostics.
