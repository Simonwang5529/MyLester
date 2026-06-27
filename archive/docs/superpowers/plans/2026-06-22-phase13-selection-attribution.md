# Phase13 Selection Attribution v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an analysis-only Phase13 selection attribution pipeline that determines whether score/rank have selection edge, or whether point-in-time return-correlation basket concentration explains hard-stop drawdowns.

**Architecture:** First add a default-off replay-side `--emit-selection-trace` sidecar so candidate rejection stages are observed during replay instead of inferred after the fact. Then build a pure attribution module and CLI that combine tier1 snapshots, selection trace, replay trades, and the daily price panel into candidate-day artifacts and objective verdicts.

**Tech Stack:** Python, pytest, existing Phase13 artifact replay, existing 30m histories, existing pool74 daily panel CSV, JSON/CSV/Markdown artifacts.

## Global Constraints

- Analysis-only. Do not add an execution gate, admission rule, score retune, broker call, order endpoint, account mutation, or live/shadow execution behavior change.
- `--emit-selection-trace` must default off and be instrumentation-only.
- Trace ON vs OFF must preserve byte-identical `trades` and `execution_gate` state.
- Verdict uses tier1 live-profile baseline only. Tier2/tier3 data may not drive the verdict.
- Candidate near-miss winners must be restricted to eligible-but-not-bought candidates using replay-stage trace, not inferred from raw `initial_probe_eligible` alone.
- Correlation basket must be point-in-time: use returns visible before the candidate date, 20 trading-day lookback, 10 trading-day fallback, threshold `corr >= 0.60`.
- Bulky generated runtime artifacts are regenerable; commit code/tests/spec/plan only unless explicitly requested.

---

## File Structure

- Modify `scripts/run_phase13_artifact_shadow_replay.py`
  - Adds `--emit-selection-trace`, trace helpers, sidecar write, and compact report count.
- Modify `tests/test_phase13_artifact_shadow_replay.py`
  - Adds no-op guard and trace-stage tests.
- Create `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
  - Pure dataset, outcome, correlation basket, summary, and verdict logic.
- Create `tests/test_phase13_selection_attribution.py`
  - Unit tests for all pure attribution functions and CLI.
- Create `scripts/build_phase13_selection_attribution.py`
  - CLI to build JSON/CSV/Markdown outputs.
- Output under `runtime/lester_engine_backtests/phase13_selection_attribution/`
  - `candidate_selection_dataset.csv`
  - `winner_vs_loser_summary.json`
  - `selected_vs_rejected_summary.json`
  - `theme_exposure_attribution.json`
  - `phase13_selection_attribution.md`

## Task 1: Replay Selection Trace Emitter

**Files:**
- Modify: `scripts/run_phase13_artifact_shadow_replay.py`
- Test: `tests/test_phase13_artifact_shadow_replay.py`

**Interfaces:**
- Adds CLI flag: `--emit-selection-trace`
- Adds function parameter: `emit_selection_trace: bool = False`
- Produces sidecar: `<output_dir>/selection_trace.json`
- Report includes: `selection_trace_count`

Trace row fields:

```python
TRACE_FIELDS = (
    "as_of", "timestamp", "ticker", "rank", "score", "daily_selected",
    "initial_probe_eligible", "watch_only", "signal_state",
    "entry_window_status", "buyday_entry_status", "portfolio_gate_status",
    "execution_gate_block_reason", "terminal_stage", "terminal_disposition",
    "executed_buy", "already_open", "same_day_duplicate",
)
```

Terminal disposition enum:

```python
TRACE_DISPOSITIONS = {
    "executed_buy",
    "blocked_entry_window",
    "blocked_buyday_vwap",
    "blocked_execution_gate",
    "blocked_simulator_eligibility",
    "not_selected_by_priority",
    "watch_only_or_ineligible",
    "already_open",
    "missing_quote",
    "unknown",
}
```

- [ ] **Step 1: Write failing no-op guard test**

Add a test to `tests/test_phase13_artifact_shadow_replay.py` using the existing small fixture pattern:

```python
def test_selection_trace_noop_preserves_trades_and_gate(tmp_path: Path) -> None:
    runtime_dir, histories = _write_replay_fixture(tmp_path)
    common = dict(
        runtime_dir=runtime_dir,
        histories=histories,
        config=artifact_replay.ShadowLiveConfig(
            cadence="30m",
            timestamp_bucket_minutes=30,
            trade_judgment_bucket_minutes=30,
        ),
        execution_gate=artifact_replay.PortfolioExecutionGate(max_new_buys_per_day=1),
        buyday_entry_engine="vwap_only",
        entry_window_mode="per_ticker_3d",
    )
    off = artifact_replay.run_artifact_shadow_replay(
        output_dir=tmp_path / "off",
        emit_selection_trace=False,
        **common,
    )
    on = artifact_replay.run_artifact_shadow_replay(
        output_dir=tmp_path / "on",
        emit_selection_trace=True,
        **common,
    )
    assert json.dumps(on["trades"], sort_keys=True) == json.dumps(off["trades"], sort_keys=True)
    assert json.dumps(on["execution_gate"], sort_keys=True) == json.dumps(off["execution_gate"], sort_keys=True)
    assert (tmp_path / "on" / "selection_trace.json").exists()
    assert on["selection_trace_count"] > 0
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_artifact_shadow_replay.py::test_selection_trace_noop_preserves_trades_and_gate -q
```

Expected before implementation: fail because `emit_selection_trace` is unknown.

- [ ] **Step 2: Add CLI flag and parameter pass-through**

In `main()` add:

```python
parser.add_argument(
    "--emit-selection-trace",
    action="store_true",
    help="Instrumentation-only: write per-candidate replay-stage selection_trace.json sidecar. No behavior change.",
)
```

Pass `emit_selection_trace=args.emit_selection_trace` into `run_artifact_shadow_replay()`.

- [ ] **Step 3: Add trace helper functions**

Add helpers near `_entry_priority_trace()`:

```python
def _trace_base_rows(rows: list[dict[str, Any]], *, as_of: str, timestamp: str) -> dict[str, dict[str, Any]]:
    ...

def _trace_key(row: dict[str, Any]) -> str:
    return str(row.get("ticker") or "").upper()

def _trace_update_from_rows(trace: dict[str, dict[str, Any]], rows: list[dict[str, Any]], *, stage: str) -> None:
    ...

def _trace_update_gate_blocks(trace: dict[str, dict[str, Any]], gate_blocks: list[dict[str, Any]]) -> None:
    ...

def _trace_finalize_after_simulation(
    trace: dict[str, dict[str, Any]],
    *,
    signal_rows: list[dict[str, Any]],
    paper_trades: list[dict[str, Any]],
) -> None:
    ...
```

Required stage mapping:

- raw/setup stage: `watch_only_or_ineligible` when row is not an entry candidate due to watch/ineligible.
- entry window: `blocked_entry_window` when `candidate_window_tier == "expired_blocked"` or block reason starts with `candidate_window_`.
- buyday VWAP: `blocked_buyday_vwap` when `initial_probe_block_reason` or `mapping_block_reason` indicates buyday/vwap not confirmed.
- execution gate: `blocked_execution_gate` for gate block rows; use `not_selected_by_priority` only when block reason is daily cap/concurrent cap after higher-priority rows consumed capacity.
- simulation: `executed_buy` when a BUY paper trade is created; otherwise map signal row `blocked_reason` to `missing_quote`, `already_open`, `blocked_simulator_eligibility`, or `same_day_duplicate`.

- [ ] **Step 4: Wire trace updates in the replay loop**

Inside the per-snapshot loop:

1. Initialize trace after `rows_for_entry = snapshot["rows"]` when `emit_selection_trace`.
2. Update after `_apply_setup_maturity_soft_block`.
3. Update after `_apply_entry_window_gate` / `_apply_setup_confirmed_entry_window_gate`.
4. Update after `_apply_buyday_entry_engine`.
5. Update after `apply_portfolio_execution_gate`.
6. Update after `simulate_shadow_run`.

The trace must read current row state only; do not mutate `rows_for_entry`, `gated_rows`, `ledger`, or `trades`.

- [ ] **Step 5: Write sidecar and report count**

After report construction:

```python
if emit_selection_trace:
    (output_dir / "selection_trace.json").write_text(
        json.dumps(selection_trace_rows, indent=2, sort_keys=True),
        encoding="utf-8",
    )
report["selection_trace_count"] = len(selection_trace_rows)
report["selection_trace_path"] = str(output_dir / "selection_trace.json") if emit_selection_trace else None
```

- [ ] **Step 6: Add disposition coverage test**

Add a test with one blocked entry-window candidate and one executed candidate. Assert trace includes:

```python
assert dispositions["BLOCKED"] == "blocked_entry_window"
assert dispositions["EXECUTED"] == "executed_buy"
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_artifact_shadow_replay.py::test_selection_trace_records_entry_window_and_executed_buy -q
```

Expected: pass.

## Task 2: Candidate Dataset And Outcome Labels

**Files:**
- Create: `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Test: `tests/test_phase13_selection_attribution.py`

**Interfaces:**
- Produces: `link_buys_by_ticker_date(replay_report: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]`
- Produces: `outcome_label_for_candidate(candidate: dict[str, Any], buy: dict[str, Any] | None, qqq_alpha_10d: float | None) -> str`
- Produces: `build_candidate_dataset(snapshots: list[dict[str, Any]], trace_rows: list[dict[str, Any]], replay_report: dict[str, Any], daily_panel_rows: list[dict[str, Any]]) -> list[dict[str, Any]]`

- [ ] **Step 1: Write failing outcome-label tests**

Create test rows for:

- selected hard-stop loser
- selected big winner by `realized_return >= 0.15`
- selected big winner by top quartile PnL
- selected positive but not big winner
- rejected winner by raw `fwd_10d_return >= 0.15`
- rejected winner by `fwd_10d_alpha_vs_QQQ >= 0.08`
- rejected other

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py::test_outcome_labels_cover_selected_and_rejected_groups -q
```

Expected before implementation: import failure.

- [ ] **Step 2: Implement trade linking**

Rules:

- BUY key is `(entry_date, ticker)`.
- Use `entry_date` and `ticker` from BUY trades.
- Link SELL to BUY through `matched_entry_trade_id`.
- Attach the latest SELL outcome to the BUY row as `linked_sell`.
- Compute top-quartile selected-trade PnL before labeling.

- [ ] **Step 3: Implement forward return and QQQ alpha helpers**

Add:

```python
def forward_return(panel: dict[str, list[dict[str, Any]]], ticker: str, as_of: str, horizon_days: int) -> float | None: ...
def qqq_alpha(panel: dict[str, list[dict[str, Any]]], ticker: str, as_of: str, horizon_days: int) -> float | None: ...
```

Use the next available close on or after `as_of` and the close `horizon_days` trading rows later. If either side is missing, return `None`.

- [ ] **Step 4: Implement dataset builder**

For every snapshot row, emit one dataset row with:

```python
{
    "as_of": as_of,
    "ticker": ticker,
    "rank": row.get("rank"),
    "score": row.get("score"),
    "risk_bucket": row.get("risk_bucket"),
    "first_cluster_flag": row.get("first_cluster_flag"),
    "entry_state": row.get("entry_state"),
    "daily_selected": row.get("daily_selected"),
    "selected_for_buy": buy is not None,
    "terminal_stage": trace.get("terminal_stage"),
    "terminal_disposition": trace.get("terminal_disposition"),
    "eligible_but_not_bought": terminal_disposition in {"blocked_execution_gate", "not_selected_by_priority"},
    "fwd_3d_return": ...,
    "fwd_5d_return": ...,
    "fwd_10d_return": ...,
    "fwd_10d_alpha_vs_qqq": ...,
    "outcome_bucket": ...,
}
```

- [ ] **Step 5: Verify Task 2**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Expected: Task 2 tests pass.

## Task 3: Point-In-Time Correlation Basket

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Test: `tests/test_phase13_selection_attribution.py`

**Interfaces:**
- Produces: `pit_correlation_basket(candidate: dict[str, Any], peers: list[dict[str, Any]], panel_by_ticker: dict[str, list[dict[str, Any]]], as_of: str, *, threshold: float = 0.60) -> dict[str, Any]`
- Produces: `annotate_correlation_baskets(rows: list[dict[str, Any]], panel_rows: list[dict[str, Any]]) -> list[dict[str, Any]]`

- [ ] **Step 1: Write failing PIT basket tests**

Create panel data for `AAA`, `BBB`, `CCC`, `QQQ` with 25 pre-entry closes. Make `AAA` and `BBB` correlated at `>= 0.60`; make `CCC` uncorrelated. Assert:

```python
result["max_pair_corr_to_peers"] >= 0.60
result["correlated_peer_count"] == 1
result["basket_insufficient_history"] is False
```

Also create 8 pre-entry rows and assert fallback:

```python
result["basket_insufficient_history"] is True
```

- [ ] **Step 2: Implement PIT returns**

Rules:

- Only use closes strictly before `as_of`.
- Use 20 trading rows when available.
- Fall back to 10 trading rows when 20 unavailable.
- If fewer than 10 aligned return observations exist, set `basket_insufficient_history=True`.

- [ ] **Step 3: Annotate candidate rows**

For selected BUY rows, compute correlation against:

- already-open positions before the candidate date.
- same-day selected candidates.
- same-day top eligible candidates.

Initial v1 implementation may compute same-day selected/top-eligible directly from dataset rows. Already-open positions can be inferred from selected BUY rows whose exit date is absent or after `as_of`.

Add fields:

```python
"correlated_open_position_count"
"max_pair_corr_to_open_positions"
"avg_pair_corr_to_open_positions"
"same_day_correlated_selected_count"
"same_day_correlated_top_eligible_count"
"correlation_basket_id"
"basket_insufficient_history"
```

- [ ] **Step 4: Verify Task 3**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Expected: Task 2 and Task 3 tests pass.

## Task 4: Attribution Summaries And Verdict

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Test: `tests/test_phase13_selection_attribution.py`

**Interfaces:**
- Produces: `winner_vs_loser_summary(rows: list[dict[str, Any]]) -> dict[str, Any]`
- Produces: `selected_vs_rejected_summary(rows: list[dict[str, Any]]) -> dict[str, Any]`
- Produces: `theme_exposure_attribution(rows: list[dict[str, Any]]) -> dict[str, Any]`
- Produces: `selection_attribution_verdict(winner_loser: dict[str, Any], selected_rejected: dict[str, Any], theme: dict[str, Any]) -> dict[str, Any]`

- [ ] **Step 1: Write failing winner-vs-loser summary test**

Fixture:

- two `selected_big_winner` rows with avg score 90 and avg rank 1.5.
- two `hard_stop_loser` rows with avg score 70 and avg rank 4.

Assert score/rank separation metrics are positive and summary records bucket counts.

- [ ] **Step 2: Implement winner-vs-loser summary**

Compute:

- counts
- avg score
- avg rank
- avg stop distance
- avg forward 10d return
- avg QQQ alpha
- `score_spread_big_winner_minus_hard_stop`
- `rank_spread_big_winner_minus_hard_stop`

- [ ] **Step 3: Write failing selected-vs-rejected summary test**

Fixture:

- one executed `selected_big_winner`
- one `rejected_winner` with better score
- one `rejected_other`

Assert:

- `rejected_winner_count == 1`
- `executed_winner_avg_score < rejected_winner_avg_score`
- verdict input flags ranking weakness.

- [ ] **Step 4: Implement selected-vs-rejected summary**

Only include rejected candidates where:

```python
eligible_but_not_bought is True
```

Compute raw and alpha rejected-winner counts separately.

- [ ] **Step 5: Write failing verdict tests for all three verdicts**

Create summary dictionaries that trigger:

- `SCORE_HAS_SELECTION_EDGE`
- `SCORE_EDGE_WEAK_THEME_RISK_DOMINATES`
- `NO_CLEAR_SELECTION_EDGE`

Use constants:

```python
SCORE_SEPARATION_THRESHOLD = 10.0
RANK_SEPARATION_THRESHOLD = 1.0
BASKET_CORR_THRESHOLD = 0.60
BASKET_HARD_STOP_PNL_CAPTURE_THRESHOLD = 0.50
```

- [ ] **Step 6: Implement theme exposure and verdict**

Theme exposure criteria:

- `avg_pairwise_corr_hard_stop_basket >= 0.60`
- correlated co-held basket captures `>= 50%` of hard-stop PnL.

Verdict rules:

1. `SCORE_HAS_SELECTION_EDGE` if big winners materially beat hard-stop losers on score/rank and executed winners out-rank rejected winners among eligible names.
2. `SCORE_EDGE_WEAK_THEME_RISK_DOMINATES` if score edge is weak but basket concentration explains drawdown.
3. Else `NO_CLEAR_SELECTION_EDGE`.

- [ ] **Step 7: Verify Task 4**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Expected: all pure attribution tests pass.

## Task 5: CLI Artifact Builder

**Files:**
- Create: `scripts/build_phase13_selection_attribution.py`
- Test: `tests/test_phase13_selection_attribution.py`

**Interfaces:**
- CLI args:
  - `--runtime-dir`
  - `--replay-report`
  - `--selection-trace`
  - `--daily-panel`, default `runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv`
  - `--output-dir`, default `runtime/lester_engine_backtests/phase13_selection_attribution`
- Writes five artifacts named in the spec.

- [ ] **Step 1: Write failing CLI test**

Create temp snapshots, trace JSON, replay report, and daily panel CSV. Run:

```bash
PYTHONPATH=.:src .venv/bin/python scripts/build_phase13_selection_attribution.py \
  --runtime-dir /tmp/runtime \
  --replay-report /tmp/report.json \
  --selection-trace /tmp/selection_trace.json \
  --daily-panel /tmp/panel.csv \
  --output-dir /tmp/phase13_selection
```

Assert all five output files exist and Markdown contains:

```text
attribution-only, promotes nothing
```

- [ ] **Step 2: Implement CLI loaders**

Load:

- snapshots from `<runtime-dir>/daily_selector_artifacts/snapshots/daily_selector_*.json`, falling back to `<runtime-dir>/daily_selector_artifacts/daily_selector_*.json`.
- replay report JSON.
- selection trace JSON.
- daily panel CSV with `ticker,date,open,high,low,close,volume`.

- [ ] **Step 3: Implement artifact writers**

JSON outputs:

- `winner_vs_loser_summary.json`
- `selected_vs_rejected_summary.json`
- `theme_exposure_attribution.json`

CSV output:

- `candidate_selection_dataset.csv`

Markdown output:

- coverage section
- outcome bucket table
- winner-vs-loser table
- selected-vs-rejected table
- correlation-basket section
- final verdict
- explicit warning: attribution-only, promotes nothing.

- [ ] **Step 4: Verify Task 5**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Expected: all tests pass.

## Task 6: Generate Tier1 Selection Attribution Artifacts

**Files:**
- No code changes after Task 5.
- Output: `runtime/lester_engine_backtests/phase13_selection_attribution/`

- [ ] **Step 1: Rerun tier1 baseline with selection trace**

Run:

```bash
PYTHONPATH=src .venv/bin/python scripts/run_phase13_artifact_shadow_replay.py \
  --runtime-dir runtime/shadow_live/phase13_current_cluster_backfill_20260501_20260612_refreshed \
  --use-lester-live-profile \
  --entry-window-mode per_ticker_3d \
  --emit-selection-trace \
  --output-dir runtime/lester_engine_backtests/phase13_selection_attribution/tier1_full_baseline
```

Expected:

- `selection_trace.json` exists.
- `phase13_artifact_shadow_replay_report.json` exists.
- Report `selection_trace_count > 0`.

- [ ] **Step 2: Build selection attribution**

Run:

```bash
PYTHONPATH=.:src .venv/bin/python scripts/build_phase13_selection_attribution.py \
  --runtime-dir runtime/shadow_live/phase13_current_cluster_backfill_20260501_20260612_refreshed \
  --replay-report runtime/lester_engine_backtests/phase13_selection_attribution/tier1_full_baseline/phase13_artifact_shadow_replay_report.json \
  --selection-trace runtime/lester_engine_backtests/phase13_selection_attribution/tier1_full_baseline/selection_trace.json \
  --daily-panel runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv \
  --output-dir runtime/lester_engine_backtests/phase13_selection_attribution
```

Expected:

- all five artifacts exist.
- Markdown final verdict is one of the three approved verdicts.

- [ ] **Step 3: Read the Markdown for obvious data-quality failures**

Check:

- candidate row count is nonzero.
- rejected near-miss winner count is shown.
- basket insufficient-history count is shown.
- final warning says attribution-only and promotes nothing.

## Task 7: Final Verification

**Files:**
- No code changes.

- [ ] **Step 1: Run targeted tests**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest \
  tests/test_phase13_selection_attribution.py \
  tests/test_phase13_artifact_shadow_replay.py \
  tests/test_entry_risk_sizing.py \
  tests/test_hard_stop_cohort_attribution.py \
  -q
```

Expected: pass.

- [ ] **Step 2: Confirm no live execution file changed**

Run:

```bash
git diff -- scripts/phase13_schwab_shadow_live.py src/mypeice/agents/investment/shadow_live/lester_engine_profile.py
```

Expected: no diff.

- [ ] **Step 3: Check scoped dirty files**

Run:

```bash
git status --short \
  docs/superpowers/specs/2026-06-22-phase13-selection-attribution-design.md \
  docs/superpowers/plans/2026-06-22-phase13-selection-attribution.md \
  scripts/run_phase13_artifact_shadow_replay.py \
  scripts/build_phase13_selection_attribution.py \
  src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py \
  tests/test_phase13_selection_attribution.py \
  tests/test_phase13_artifact_shadow_replay.py \
  runtime/lester_engine_backtests/phase13_selection_attribution
```

Expected: only files from this plan plus prior approved entry-risk/hard-stop-attribution files are dirty.

## Non-Goals

- Do not add any execution gate or candidate admission rule.
- Do not retune score/rank.
- Do not train a model.
- Do not ingest news, semantic themes, SPY, VIX, or breadth in v1.
- Do not use tier2/tier3 data for the verdict.
- Do not change Schwab shadow live execution.

## Self-Review

- Spec coverage: The plan covers the default-off trace emitter, no-op guard, candidate dataset, approved outcome labels, rejected-winner raw and QQQ-alpha cuts, eligibility-stage layering, point-in-time correlation basket, CLI artifacts, tier1 artifact generation, and final verification.
- Placeholder scan: The plan has no unresolved placeholder steps.
- Type consistency: Function names, CLI arguments, output paths, trace fields, disposition enum values, outcome buckets, and verdict values are consistent across tasks.
