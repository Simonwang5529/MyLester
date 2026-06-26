# Hard Stop Cohort Entry Attribution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a replay-only attribution dataset and report that explains what hard-stop loser cohorts looked like at entry, using expanded but provenance-labeled Phase13/Lester artifact data.

**Architecture:** Add a pure attribution module that reads existing Phase13 artifact replay reports, normalizes BUY trades into entry-feature rows, links exits back to entry trades, and compares hard-stop losers against winners and non-hard-stop losers. Add a CLI script that can ingest multiple replay reports and output JSON/CSV/Markdown artifacts under `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution/`.

**Tech Stack:** Python, pytest, existing Phase13 artifact replay reports, existing `entry_risk_sizing.py`, pandas-free core logic where practical, JSON/CSV/Markdown artifacts.

## Global Constraints

- Preserve broker safety: no Schwab order endpoints, no autonomous live-trading behavior, no account mutation.
- This is analysis-only. Do not add or promote a live/shadow execution gate.
- Keep baseline as the executable control until same-pipeline replay evidence proves otherwise.
- Expanded data must be labeled by source and compatibility; do not pool incompatible datasets into one promotion verdict.
- Prior challenger reports may be used for diagnostics, but only live-profile baseline reports can support a future promotion claim.
- Do not overwrite unrelated generated artifacts or user work in the dirty tree.

---

## File Structure

- Create `src/mypeice/agents/investment/shadow_live/hard_stop_cohort_attribution.py`
  - Pure functions for report loading, trade linking, entry feature extraction, cohort summarization, and candidate split diagnostics.
- Create `scripts/build_hard_stop_cohort_entry_attribution.py`
  - CLI wrapper that reads one or more replay report JSON files and writes JSON/CSV/Markdown outputs.
- Create `tests/test_hard_stop_cohort_attribution.py`
  - Unit tests for trade linking, feature extraction, provenance labeling, and cohort summaries.
- Output `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution/hard_stop_cohort_entry_attribution.json`
- Output `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution/hard_stop_cohort_entry_attribution.csv`
- Output `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution/hard_stop_cohort_entry_attribution.md`

## Data Expansion Design

Use three explicit source tiers:

- `tier1_live_profile_baseline`: strict Lester live-profile baseline replay reports. This is the only tier allowed to support a future promotion claim.
- `tier2_live_profile_sensitivity`: same candidate artifacts with live-profile-compatible flags but different trade starts or observation-only layers. This tier can test robustness, not promotion.
- `tier3_diagnostic_legacy_or_challenger`: old default-gate, richinputs, challenger, or non-live-profile reports. This tier is for pattern discovery only.

Every normalized row must include:

- `source_tier`
- `source_report`
- `runtime_dir`
- `source_contract`
- `profile_compatible`
- `entry_window_mode`
- `trade_start`
- `entry_risk_policy`
- `exit_policy`
- `buyday_entry_engine`
- `time_stop_days`

## Outcome Labels

For each BUY trade:

- `entry_trade_id`: BUY `paper_trade_id`
- `ticker`
- `entry_date`
- `entry_timestamp`
- `entry_price`
- `initial_position_pct`
- `target_notional`
- `rank`
- `score`
- `entry_state`
- `setup_maturity_label`
- `universe_tier`
- `first_cluster_flag`
- `cluster_id`
- `liquidity_score`
- `stop_price`
- `stop_distance_pct`
- `entry_risk_atr_pct`
- `entry_risk_high_volatility`
- `realized_pnl`
- `realized_return`
- `exit_trigger`
- `exit_date`
- `holding_days`
- `outcome_bucket`

Outcome bucket rules:

- `hard_stop_loser`: linked SELL has `exit_trigger == "hard_stop"` and realized PnL < 0.
- `winner`: linked SELL realized PnL > 0, or open position has positive mark-to-market if no SELL exists.
- `non_hard_stop_loser`: linked SELL realized PnL < 0 and trigger is not `hard_stop`.
- `open_unknown`: no linked SELL and no reliable mark-to-market outcome.

## Task 1: Pure Trade-Linking And Feature Module

**Files:**
- Create: `src/mypeice/agents/investment/shadow_live/hard_stop_cohort_attribution.py`
- Test: `tests/test_hard_stop_cohort_attribution.py`

**Interfaces:**
- Produces: `link_entry_exit_trades(trades: list[dict[str, Any]]) -> dict[str, dict[str, Any]]`
- Produces: `entry_feature_row(report: dict[str, Any], buy: dict[str, Any], exit_by_entry_id: dict[str, dict[str, Any]], *, source_report: str, source_tier: str) -> dict[str, Any]`
- Produces: `build_entry_feature_rows(reports: list[tuple[str, str, dict[str, Any]]]) -> list[dict[str, Any]]`

- [ ] **Step 1: Write failing tests for trade linking**

Create synthetic trades:

```python
buy = {
    "paper_trade_id": "buy-asts",
    "ticker": "ASTS",
    "side": "BUY",
    "entry_date": "2026-05-22",
    "timestamp": "2026-05-22T19:30:00+00:00",
    "simulated_fill_price": 123.35,
    "stop_price": 101.30,
    "initial_position_pct": 0.20,
    "target_notional": 2000.0,
    "rank": 1,
    "score": 72.0,
}
sell = {
    "paper_trade_id": "sell-asts",
    "ticker": "ASTS",
    "side": "SELL",
    "exit_date": "2026-06-05",
    "matched_entry_trade_id": "buy-asts",
    "exit_trigger": "hard_stop",
    "realized_pnl": -352.71,
    "realized_return": -0.18,
}
```

Assert `link_entry_exit_trades([buy, sell])["buy-asts"] == sell`.

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_hard_stop_cohort_attribution.py::test_link_entry_exit_trades_matches_sell_to_buy -q
```

Expected before implementation: import failure for `hard_stop_cohort_attribution`.

- [ ] **Step 2: Implement `link_entry_exit_trades()`**

Rules:

- Only SELL rows can be linked.
- Prefer `matched_entry_trade_id`.
- If multiple SELL rows match the same entry, keep the latest by `timestamp` or `exit_date`.
- Ignore SELL rows without an entry id.

- [ ] **Step 3: Write failing tests for entry feature row**

Use the synthetic BUY/SELL above inside a minimal report:

```python
report = {
    "runtime_dir": "runtime/example",
    "source_contract": {"execution": "simulate_shadow_run"},
    "entry_window_mode": "per_ticker_3d",
    "trade_start": "2026-05-22",
    "buyday_entry_engine": "vwap_only",
    "time_stop_days": 21,
    "exit_policy": "baseline",
    "entry_risk_policy": "baseline",
}
```

Assert row fields:

- `outcome_bucket == "hard_stop_loser"`
- `stop_distance_pct == 0.178355`
- `source_tier == "tier1_live_profile_baseline"`
- `profile_compatible is True`

- [ ] **Step 4: Implement `entry_feature_row()` and `build_entry_feature_rows()`**

Rules:

- Include only BUY rows.
- Compute `stop_distance_pct` from BUY `entry_price` or `simulated_fill_price` and `stop_price`.
- Copy existing `entry_risk_*` fields when present.
- If `buyday_entry_engine == "vwap_only"` and `time_stop_days == 21`, set `profile_compatible=True`; otherwise false.
- Keep `source_contract` as a compact dict, not a string blob.

- [ ] **Step 5: Verify Task 1**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_hard_stop_cohort_attribution.py -q
```

Expected: all Task 1 tests pass.

## Task 2: Cohort Summary And Feature Split Diagnostics

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/hard_stop_cohort_attribution.py`
- Test: `tests/test_hard_stop_cohort_attribution.py`

**Interfaces:**
- Produces: `summarize_outcome_cohorts(rows: list[dict[str, Any]]) -> dict[str, Any]`
- Produces: `feature_split_diagnostics(rows: list[dict[str, Any]]) -> list[dict[str, Any]]`

- [ ] **Step 1: Write failing tests for cohort summary**

Create three rows:

- one `hard_stop_loser` with `stop_distance_pct=0.18`, `entry_risk_atr_pct=0.08`, `realized_pnl=-350`
- one `winner` with `stop_distance_pct=0.08`, `entry_risk_atr_pct=0.04`, `realized_pnl=500`
- one `non_hard_stop_loser` with `stop_distance_pct=0.12`, `entry_risk_atr_pct=0.05`, `realized_pnl=-100`

Assert summary includes:

- `bucket_counts.hard_stop_loser == 1`
- `bucket_counts.winner == 1`
- `cohorts.hard_stop_loser.avg_stop_distance_pct == 0.18`
- `cohorts.winner.avg_stop_distance_pct == 0.08`
- `cohorts.hard_stop_loser.total_realized_pnl == -350`

- [ ] **Step 2: Implement `summarize_outcome_cohorts()`**

For each bucket compute:

- count
- total realized PnL
- average realized return
- average stop distance
- average ATR proxy
- average initial position pct
- top tickers by absolute PnL

- [ ] **Step 3: Write failing tests for feature split diagnostics**

Use a small row set where `stop_distance_pct >= 0.15` captures the hard-stop loser but excludes the winner.

Assert a diagnostic row exists:

```python
{
    "feature": "stop_distance_pct",
    "operator": ">=",
    "threshold": 0.15,
    "hard_stop_capture_rate": 1.0,
    "winner_collision_rate": 0.0,
}
```

- [ ] **Step 4: Implement `feature_split_diagnostics()`**

Evaluate fixed thresholds only:

- `stop_distance_pct >= 0.10`
- `stop_distance_pct >= 0.15`
- `entry_risk_atr_pct >= 0.06`
- `initial_position_pct >= 0.15`
- `score < 60`
- `rank > 3`
- `setup_maturity_label == "EARLY"`

For each split compute:

- hard-stop capture rate
- winner collision rate
- net PnL inside split
- net PnL outside split
- sample sizes

- [ ] **Step 5: Verify Task 2**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_hard_stop_cohort_attribution.py -q
```

Expected: all Task 1 and Task 2 tests pass.

## Task 3: CLI Artifact Builder

**Files:**
- Create: `scripts/build_hard_stop_cohort_entry_attribution.py`
- Test: `tests/test_hard_stop_cohort_attribution.py`

**Interfaces:**
- CLI args:
  - `--report SOURCE_TIER=PATH`, repeatable.
  - `--output-dir`, default `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution`.
  - `--min-profile-compatible-only`, default false.
- Produces JSON, CSV, and Markdown outputs.

- [ ] **Step 1: Write failing CLI test**

Create a temporary replay report JSON with one BUY and one linked hard-stop SELL. Run:

```bash
PYTHONPATH=.:src .venv/bin/python scripts/build_hard_stop_cohort_entry_attribution.py \
  --report tier1_live_profile_baseline=/tmp/report.json \
  --output-dir /tmp/hard_stop_out
```

Assert:

- `/tmp/hard_stop_out/hard_stop_cohort_entry_attribution.json` exists.
- `/tmp/hard_stop_out/hard_stop_cohort_entry_attribution.csv` exists.
- `/tmp/hard_stop_out/hard_stop_cohort_entry_attribution.md` exists.
- JSON `summary.bucket_counts.hard_stop_loser == 1`.

- [ ] **Step 2: Implement CLI parsing**

Rules:

- `--report` values must contain exactly one `=`.
- Left side is `source_tier`; right side is a JSON path.
- Invalid or missing paths raise `SystemExit` with a clear message.

- [ ] **Step 3: Implement artifact writing**

JSON shape:

```json
{
  "artifact": "hard_stop_cohort_entry_attribution",
  "source_reports": [],
  "coverage": {},
  "summary": {},
  "feature_split_diagnostics": [],
  "rows": []
}
```

CSV includes one row per BUY entry feature row.

Markdown includes:

- source coverage table
- outcome bucket table
- feature split diagnostics table
- top hard-stop rows table
- explicit promotion warning: "This artifact is attribution-only and does not promote an execution gate."

- [ ] **Step 4: Verify Task 3**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_hard_stop_cohort_attribution.py -q
```

Expected: all tests pass.

## Task 4: Expanded Data Run

**Files:**
- No code changes after Task 3.
- Output: `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution/`

**Interfaces:**
- Consumes existing replay reports.
- Produces expanded attribution artifacts.

- [ ] **Step 1: Run tier1 baseline sources**

Run:

```bash
PYTHONPATH=.:src .venv/bin/python scripts/build_hard_stop_cohort_entry_attribution.py \
  --report tier1_live_profile_baseline=runtime/phase13_entry_risk_policy_ab/full_baseline/phase13_artifact_shadow_replay_report.json \
  --report tier1_live_profile_baseline=runtime/phase13_entry_risk_policy_ab/cold_2026_05_22_baseline/phase13_artifact_shadow_replay_report.json \
  --output-dir runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution
```

Expected:

- JSON/CSV/Markdown outputs are written.
- Coverage shows at least the known full and cold-start baseline BUY rows.

- [ ] **Step 2: Run expanded tier2/tier3 diagnostic sources**

Add these report families only if the files exist:

- `tier2_live_profile_sensitivity`: `runtime/phase13_exit_policy_ab/current_cluster_refreshed_full_lester_live_profile/baseline/phase13_artifact_shadow_replay_report.json`
- `tier2_live_profile_sensitivity`: `runtime/phase13_exit_policy_ab/current_cluster_refreshed_ts0522_lester_live_profile/baseline/phase13_artifact_shadow_replay_report.json`
- `tier3_diagnostic_legacy_or_challenger`: `runtime/shadow_live/phase13_historical_capture_60d/artifact_shadow_replay/phase13_artifact_shadow_replay_report.json`
- `tier3_diagnostic_legacy_or_challenger`: `runtime/lester_engine_backtests/momentum_52w_challenger_noleak/baseline_off/phase13_artifact_shadow_replay_report.json`

Expected:

- Report separates tier-level summaries.
- Markdown clearly labels tier3 as diagnostic only.

- [ ] **Step 3: Verify the expanded artifact does not pool incompatible evidence**

Read the Markdown and confirm:

- Tier1 has its own bucket summary.
- Combined summary exists but is labeled exploratory.
- Promotion language is absent.

## Task 5: Decision Criteria For A Future Admission Rule

**Files:**
- Modify: `runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution/hard_stop_cohort_entry_attribution.md`

**Interfaces:**
- Consumes the expanded attribution report.
- Produces a final section named `Admission Rule Research Verdict`.

- [ ] **Step 1: Add verdict section**

Use only these verdict values:

- `NO_SEPARABLE_COHORT`
- `WEAK_DIAGNOSTIC_PATTERN`
- `REPLAY_ONLY_RULE_CANDIDATE`

- [ ] **Step 2: Apply objective thresholds**

`REPLAY_ONLY_RULE_CANDIDATE` requires all of:

- A split captures at least 50% of hard-stop loser PnL.
- Winner collision rate is below 25%.
- Tier1 sample includes at least 5 hard-stop loser entries or the report explicitly says sample is too small.
- The split is interpretable using entry-time fields only.

Otherwise choose `WEAK_DIAGNOSTIC_PATTERN` or `NO_SEPARABLE_COHORT`.

- [ ] **Step 3: Verify outputs**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_hard_stop_cohort_attribution.py -q
```

Expected: tests pass.

## Task 6: Final Verification

**Files:**
- No code changes.

- [ ] **Step 1: Run targeted tests**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_hard_stop_cohort_attribution.py tests/test_entry_risk_sizing.py tests/test_phase13_artifact_shadow_replay.py -q
```

Expected: pass.

- [ ] **Step 2: Check dirty tree scope**

Run:

```bash
git status --short src/mypeice/agents/investment/shadow_live/hard_stop_cohort_attribution.py scripts/build_hard_stop_cohort_entry_attribution.py tests/test_hard_stop_cohort_attribution.py runtime/lester_engine_backtests/hard_stop_cohort_entry_attribution docs/superpowers/plans/2026-06-22-hard-stop-cohort-entry-attribution.md
```

Expected: only files from this plan are listed.

## Non-Goals

- Do not add an execution gate.
- Do not tune a new scalar risk budget.
- Do not claim hard-stop avoidance unless winner collision is measured.
- Do not mix current-cluster baseline, challenger, and legacy reports into one promotion verdict.
- Do not recompute a new trading strategy in this task.

## Self-Review

- Spec coverage: The plan covers hard-stop cohort attribution, expanded data, provenance labels, profile compatibility, output artifacts, tests, and future admission-rule criteria.
- Placeholder scan: The plan contains no unresolved placeholder steps.
- Type consistency: Function names, output paths, outcome buckets, and source tiers are consistent across tasks.
