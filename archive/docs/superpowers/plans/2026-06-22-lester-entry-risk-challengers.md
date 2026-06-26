# Lester Entry Risk Challengers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build replay-only entry cohort risk controls for Lester Phase13 so high-volatility cold-start cohorts can be evaluated without changing live shadow execution.

**Architecture:** Add an entry-risk annotation and sizing layer before the existing `apply_portfolio_execution_gate()` call in `scripts/run_phase13_artifact_shadow_replay.py`. Keep the live Lester profile unchanged; materialized behavior exists only behind explicit replay policy flags and is reported in the artifact replay JSON/Markdown.

**Tech Stack:** Python, pytest, existing Phase13 artifact replay, existing `ShadowLiveConfig`, existing `PortfolioExecutionGate`, existing 30m historical bars.

## Global Constraints

- Preserve broker safety: no Schwab order endpoints, no autonomous live-trading behavior, no account mutation.
- Preserve current live-profile baseline: `--use-lester-live-profile` remains 30m cadence, `first_cluster`, 20% core, 15% extended, max 1 new buy/day, max 3 concurrent positions, max gross 45%, `vwap_only`, TS21.
- New behavior must default to off and must be replay-only unless explicitly promoted later by a separate reviewed change.
- Evidence must compare exact windows on the same artifact replay path: full current-cluster and `--trade-start 2026-05-22`.
- Do not promote ATR proxy, pp-conditioned, combo, or any entry-risk challenger from signal-only evidence.

---

## File Structure

- Create `src/mypeice/agents/investment/shadow_live/entry_risk_sizing.py`
  - Owns reusable calculations for stop-distance sizing, 30m-bar ATR proxy, high-volatility labels, cold-start state, and report summaries.
- Modify `src/mypeice/agents/investment/shadow_live/paper_execution_simulator.py`
  - Honors a replay-provided `entry_risk_position_pct` override when present, capped by the current deployment class cap.
- Modify `scripts/run_phase13_artifact_shadow_replay.py`
  - Adds CLI flags, calls the annotation/policy layer before portfolio gate, applies dynamic cold-start gate in replay, and reports summary artifacts.
- Test `tests/test_entry_risk_sizing.py`
  - Focused unit tests for math and labels.
- Modify `tests/test_shadow_live_paper_execution.py`
  - Verifies the candidate sizing override affects target notional and cannot exceed live profile caps.
- Modify `tests/test_phase13_artifact_shadow_replay.py`
  - Verifies observe mode preserves baseline trades; replay policies alter only explicit replay output.

## Promotion Bar

The first implementation is not eligible for live shadow execution. Promotion requires all of the following on the same replay pipeline:

- Full current-cluster return is not materially worse than baseline.
- `2026-05-22 -> 2026-06-12` cold-start max drawdown improves versus baseline.
- Hard-stop realized PnL dollars improve, especially ASTS/ARM/ALAB-like cohorts.
- Trade count reduction does not simply delete most winners.
- Selected-vs-rejected attribution does not show that the policy blocks the system's actual edge.
- Full test suite passes with `PYTHONPATH=src .venv/bin/pytest`.

## Task 1: Entry Risk Sizing Module

**Files:**
- Create: `src/mypeice/agents/investment/shadow_live/entry_risk_sizing.py`
- Test: `tests/test_entry_risk_sizing.py`

**Interfaces:**
- Produces: `stop_distance_pct(candidate: dict[str, Any]) -> float | None`
- Produces: `risk_sized_position_pct(base_pct: float, stop_distance: float | None, risk_budget_pct: float, min_position_pct: float = 0.02) -> float`
- Produces: `annotate_entry_risk_rows(rows: list[dict[str, Any]], *, histories: dict[str, pandas.DataFrame], as_of: str, base_core_pct: float, base_extended_pct: float, risk_budget_pct: float, high_vol_stop_distance_pct: float, high_vol_atr_pct: float, materialize_sizing: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]`

- [ ] **Step 1: Write failing tests for stop-distance sizing**

Run: `PYTHONPATH=src .venv/bin/pytest tests/test_entry_risk_sizing.py -q`

Expected before implementation: import failure for `entry_risk_sizing`.

Test cases:
- Entry 100, stop 90 gives stop distance `0.10`.
- Base 0.20, stop distance 0.10, risk budget 0.006 gives position pct `0.06`.
- Base 0.15, stop distance 0.03, risk budget 0.006 remains capped at `0.15`.
- Missing stop returns base pct when sizing cannot be computed, with `entry_risk_missing_stop=True`.

- [ ] **Step 2: Implement stop-distance sizing**

Implementation rules:
- Use entry price from `entry_price`, falling back to no sizing if absent.
- Use stop price from `stop_price`, falling back to no sizing if absent.
- For longs only: stop distance is `(entry_price - stop_price) / entry_price`.
- If stop is invalid, above entry, or distance is zero, return `None`.
- Position sizing formula is `min(base_pct, risk_budget_pct / stop_distance)`.
- Clamp materialized position to at least `min_position_pct` only when the computed value is positive and below the minimum.

- [ ] **Step 3: Add high-volatility labels**

High-volatility criteria:
- `stop_distance_pct >= 0.10`, or
- `atr_pct >= 0.06`, using the latest completed trading-day true range proxy from the 30m history, or
- `entry_gap_pct >= 0.04` when available.

Each annotated row gets:
- `entry_risk_observed=True`
- `entry_risk_stop_distance_pct`
- `entry_risk_atr_pct`
- `entry_risk_high_volatility`
- `entry_risk_position_pct_observed`
- `entry_risk_position_pct_materialized` only when sizing is materialized
- `entry_risk_reasons`, a list of concrete reason strings.

- [ ] **Step 4: Verify unit tests**

Run: `PYTHONPATH=src .venv/bin/pytest tests/test_entry_risk_sizing.py -q`

Expected: all new unit tests pass.

## Task 2: Honor Replay Sizing Override

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/paper_execution_simulator.py`
- Test: `tests/test_shadow_live_paper_execution.py`

**Interfaces:**
- Consumes: candidate field `entry_risk_position_pct`.
- Produces: existing trade fields `initial_position_pct`, `position_cap_pct`, and `target_notional` reflect the override when present.

- [ ] **Step 1: Write failing test**

Add a test where a core deployable candidate has:
- `entry_risk_position_pct=0.06`
- config `initial_position_pct=0.20`
- config `core_position_cap_pct=0.20`
- account notional `100000`

Expected BUY trade:
- `initial_position_pct == 0.06`
- `position_cap_pct == 0.06`
- `target_notional == 6000`

- [ ] **Step 2: Implement minimal override**

Change `_deployment_initial_position_pct()` so it checks `candidate.get("entry_risk_position_pct")`.

Rules:
- If override is missing, preserve current behavior exactly.
- If override is present for `CORE_DEPLOYABLE`, cap by `cfg.core_position_cap_pct`.
- If override is present for `EXTENDED_ALPHA_QUALIFIED`, cap by `cfg.extended_position_cap_pct`.
- Never allow negative values.

- [ ] **Step 3: Verify existing behavior still passes**

Run:
- `PYTHONPATH=src .venv/bin/pytest tests/test_shadow_live_paper_execution.py -q`
- `PYTHONPATH=src .venv/bin/pytest tests/test_risk_off_entry_pause.py -q`

Expected: both files pass.

## Task 3: Replay CLI And Report Wiring

**Files:**
- Modify: `scripts/run_phase13_artifact_shadow_replay.py`
- Test: `tests/test_phase13_artifact_shadow_replay.py`

**Interfaces:**
- Adds CLI flag `--entry-risk-challenger off|observe`.
- Adds CLI flag `--entry-risk-policy baseline|risk_sizing|cold_start|risk_sizing_cold_start`.
- Adds CLI flag `--entry-risk-per-trade-budget-pct`, default `0.006`.
- Adds CLI flag `--cold-start-trading-days`, default `5`.
- Adds CLI flag `--cold-start-max-gross-exposure-pct`, default `0.30`.
- Adds report fields `entry_risk_challenger`, `entry_risk_policy`, `entry_risk_challenger_summary`, `entry_risk_rows`.

- [ ] **Step 1: Write failing parser/main test**

Patch `run_artifact_shadow_replay()` in the existing CLI test and assert:
- `entry_risk_challenger == "observe"`
- `entry_risk_policy == "risk_sizing_cold_start"`
- `entry_risk_per_trade_budget_pct == 0.006`
- live profile config and Lester execution gate are still used when `--use-lester-live-profile` is present.

- [ ] **Step 2: Wire observe mode before portfolio gate**

In `run_artifact_shadow_replay()`, call `annotate_entry_risk_rows()` after existing entry filters/challengers and before `apply_portfolio_execution_gate()`.

Materialization rules:
- `baseline`: annotate only.
- `risk_sizing`: annotate and set `entry_risk_position_pct`.
- `cold_start`: annotate and apply dynamic cold-start gross cap only.
- `risk_sizing_cold_start`: apply both sizing and dynamic cold-start gross cap.

- [ ] **Step 3: Add report summary**

Summary should include:
- observed candidate count
- high-volatility candidate count
- materialized sizing count
- average observed position pct
- average materialized position pct
- missing stop count
- blocked or capped cold-start rows
- top reason counts
- first 200 `entry_risk_rows`

- [ ] **Step 4: Verify artifact tests**

Run: `PYTHONPATH=src .venv/bin/pytest tests/test_phase13_artifact_shadow_replay.py -q`

Expected: existing artifact tests plus new entry-risk tests pass.

## Task 4: Cold-Start Dynamic Gate

**Files:**
- Modify: `scripts/run_phase13_artifact_shadow_replay.py`
- Test: `tests/test_phase13_artifact_shadow_replay.py`

**Interfaces:**
- Consumes: `execution_days`, `execution_gate`, `cold_start_trading_days`, `cold_start_max_gross_exposure_pct`.
- Produces: per-snapshot dynamic gate passed to `apply_portfolio_execution_gate()`.

- [ ] **Step 1: Write failing replay test**

Create a fixture with:
- two trading days,
- multiple actionable candidates,
- config position pct `0.20`,
- execution gate max gross `0.45`,
- cold-start gross cap `0.30`.

Expected:
- First cold-start period cannot exceed 30% projected gross.
- Report records `cold_start_gate_active_days`.
- Baseline policy with the same fixture preserves current gross gate behavior.

- [ ] **Step 2: Implement dynamic gate helper**

Helper behavior:
- If policy is not `cold_start` or `risk_sizing_cold_start`, return the original gate.
- If current execution day index is below `cold_start_trading_days`, return a `PortfolioExecutionGate` copy with `max_gross_exposure_pct=min(existing_max_gross, cold_start_max_gross_exposure_pct)`.
- Preserve `max_new_buys_per_day`, `max_concurrent_positions`, and `min_cash_buffer_pct`.

- [ ] **Step 3: Verify no live path changed**

Run:
- `PYTHONPATH=src .venv/bin/pytest tests/test_phase13_schwab_shadow_live.py -q`
- `PYTHONPATH=src .venv/bin/pytest tests/test_phase13_artifact_shadow_replay.py -q`

Expected: tests pass, and `scripts/phase13_schwab_shadow_live.py` remains unmodified by this task.

## Task 5: Same-Pipeline Replay Matrix

**Files:**
- No code changes required if Tasks 1-4 are complete.
- Output: `runtime/phase13_entry_risk_policy_ab/`

**Interfaces:**
- Consumes current daily selector artifacts and historical 30m bars.
- Produces comparable JSON/Markdown reports.

- [ ] **Step 1: Run full-window baseline**

Run:
```bash
PYTHONPATH=src .venv/bin/python scripts/run_phase13_artifact_shadow_replay.py \
  --use-lester-live-profile \
  --entry-window-mode per_ticker_3d \
  --entry-risk-challenger observe \
  --entry-risk-policy baseline \
  --output-dir runtime/phase13_entry_risk_policy_ab/full_baseline
```

- [ ] **Step 2: Run full-window challengers**

Run the same command with these output dirs and policies:
- `full_risk_sizing`: `--entry-risk-policy risk_sizing`
- `full_cold_start`: `--entry-risk-policy cold_start`
- `full_risk_sizing_cold_start`: `--entry-risk-policy risk_sizing_cold_start`

- [ ] **Step 3: Run cold-start window**

Repeat baseline and challenger commands with:
```bash
--trade-start 2026-05-22
```

Use output dirs:
- `cold_2026_05_22_baseline`
- `cold_2026_05_22_risk_sizing`
- `cold_2026_05_22_cold_start`
- `cold_2026_05_22_risk_sizing_cold_start`

- [ ] **Step 4: Compare results**

Build a compact comparison table from each report's:
- `metrics.total_return`
- `metrics.max_drawdown`
- hard-stop realized PnL
- trade count
- high-volatility trade count
- missed winner count from entry-risk blocked/capped rows
- ASTS/ARM/ALAB trade impact if present

## Task 6: Final Decision Report

**Files:**
- Modify or create: `runtime/phase13_entry_risk_policy_ab/entry_risk_policy_summary.md`

**Interfaces:**
- Consumes the replay matrix reports from Task 5.
- Produces a promotion verdict.

- [ ] **Step 1: Write summary with explicit evidence labels**

Sections:
- Tested windows
- Exact commands
- Baseline table
- Challenger table
- Hard-stop cohort attribution
- Selected-vs-rejected / missed-winner caveat
- Promotion verdict

- [ ] **Step 2: Apply promotion bar**

Allowed verdicts:
- `KEEP_BASELINE`: no materialized entry-risk challenger qualifies.
- `OBSERVE_MORE`: observation useful, but sample too small or trade-off unclear.
- `REPLAY_ONLY_CANDIDATE`: qualifies for more replay windows only, not live.
- `SHADOW_EXECUTION_CANDIDATE`: only if all promotion-bar checks pass and a separate reviewed implementation plan is written.

- [ ] **Step 3: Run full test suite**

Run:
```bash
PYTHONPATH=src .venv/bin/pytest
```

Expected: full suite passes.

## Non-Goals

- Do not change Schwab live order behavior.
- Do not change `lester_shadow_live_config()` defaults.
- Do not make ATR proxy, pp-conditioned, combo, or entry-risk policies active in live shadow execution.
- Do not use calendar-day comparisons when trading-day start behavior matters.
- Do not call a challenger useful unless same-pipeline replay shows the improvement and the missed-winner cost.

## Self-Review

- Spec coverage: The plan addresses entry cohort risk, stop distance, high volatility sizing, cold-start protection, replay matrix, and promotion criteria.
- Placeholder scan: The plan has no open-ended implementation placeholders.
- Type consistency: `entry_risk_position_pct`, `entry_risk_challenger_summary`, `entry_risk_policy`, and CLI names are consistent across tasks.
