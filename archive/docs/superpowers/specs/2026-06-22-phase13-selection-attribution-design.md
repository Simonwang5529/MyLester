# Phase13 Selection Attribution v1 — Design Spec

**Date:** 2026-06-22
**Status:** Approved design. Analysis-only research. No trading-rule, gate, or execution-behavior change.

## Goal

Answer one question with evidence, not by changing rules:

> Before a BUY happens, why did the system select the tickers that later hard-stopped? How do those differ from selected winners, and from candidates that were eligible but **not** bought yet later performed well?

This is **selection** attribution, not trade attribution. It must compare three groups together, because A-vs-B alone ("both high score, both high rank") cannot reveal whether `score`/`rank` carry real selection edge.

## Groups

| Group | Meaning |
|---|---|
| A. Selected winners | bought; strong realized outcome |
| B. Selected hard-stop losers | bought; exited on `hard_stop` with realized PnL < 0 |
| C. Rejected near-miss winners | **eligible but not bought**, later performed well |

Group C must be restricted to genuinely **eligible-but-not-bought** candidates, not every non-selected row, or unbuyable junk pollutes the comparison.

## Scope

Grounded in what the artifacts actually contain (verified across 28,088 candidate-rows):

**In v1 (available or derivable):**
- Selection fields: `rank`, `score`, `risk_bucket` (`very_high_momentum`/`normal`/`watch`), `first_cluster_flag`, `entry_state`, `daily_selected`, eligibility flags.
- Price structure (derived): `stop_distance_pct`, `entry_risk_atr_pct` (from 30m histories, reusing `entry_risk_sizing`), forward 3d/5d/10d returns, RS / distance-from-52w-high (from the pool74 daily panel).
- Regime: QQQ trend only (QQQ is in the daily panel; SPY/VIX/breadth are not).
- Theme/basket: **return-correlation basket**, point-in-time (no semantic sector field exists).

**Out of v1 → v2 backlog (no data):**
- News / catalyst (zero fields in any artifact).
- Market regime beyond QQQ (no SPY/VIX/breadth).
- Semantic sector/theme labels (`cluster_id` is a process label; `theme_cluster_score` is null in all 28,088 rows).

## Outcome Labels (approved refinements applied)

For each candidate-day row (one row per `(date, ticker)`):

**Bought (executed BUY linked by ticker + entry_date to a tier1 baseline replay trade):**
- `hard_stop_loser`: `exit_trigger == "hard_stop"` and realized PnL < 0.
- `selected_big_winner`: realized_return ≥ +0.15 **or** realized PnL in the top quartile of selected trades.
- `selected_positive`: realized PnL > 0 (not big-winner).
- `non_hard_stop_loser`: realized PnL < 0, trigger ≠ hard_stop.

**Not bought:**
- `rejected_winner`: `fwd_10d_return ≥ +0.15` **OR** `fwd_10d_alpha_vs_QQQ ≥ +0.08`. Report both raw-return and QQQ-alpha cuts.
- `rejected_other`: otherwise.

**Primary A-vs-B comparison uses `selected_big_winner` vs `hard_stop_loser`** (so weak winners do not dilute Group A). Forward returns (3d/5d/10d, raw and QQQ-alpha) are computed for every candidate-day, bought or not, from the daily panel.

## Rejection-Stage Layering (drives Group C precision)

Group C requires knowing the **furthest stage each candidate reached**. The saved replay report persists only executed trades + aggregate counts — per-candidate window/VWAP/gate outcomes are computed during replay and discarded. So v1 adds a replay-side, observation-only **selection-trace emitter**.

### `--emit-selection-trace` (replay-side, instrumentation only, default OFF)

Strict boundaries (enforced and tested):
- Reads loop state into a sidecar only.
- Does **not** reorder candidates, alter the portfolio gate, trade creation, or the ledger.
- Output: `selection_trace.json` in the report's output dir.

Updated **in-place after each stage runs** (never inferred post-hoc):

| Replay stage (existing) | Trace fields set | terminal_disposition if it stops here |
|---|---|---|
| `_apply_setup_maturity_soft_block` / raw eligibility | `signal_state`, `watch_only` | `watch_only_or_ineligible` |
| `_apply_entry_window_gate` (`candidate_window_tier`) | `entry_window_status` | `blocked_entry_window` |
| `_apply_buyday_entry_engine` (vwap_only) | `buyday_entry_status` | `blocked_buyday_vwap` |
| `apply_portfolio_execution_gate` (`gate_blocks`) | `portfolio_gate_status`, `execution_gate_block_reason` | `blocked_execution_gate` / `not_selected_by_priority` |
| `simulate_shadow_run` result + ledger | `executed_buy`, `already_open`, `same_day_duplicate` | `executed_buy` / `blocked_simulator_eligibility` / `already_open` / `missing_quote` |

**Trace row schema (exact fields):**

```
as_of, timestamp, ticker, rank, score, daily_selected,
initial_probe_eligible, watch_only, signal_state,
entry_window_status, buyday_entry_status, portfolio_gate_status,
execution_gate_block_reason, terminal_stage, terminal_disposition,
executed_buy, already_open, same_day_duplicate
```

**terminal_disposition enum:**

```
executed_buy
blocked_entry_window
blocked_buyday_vwap
blocked_execution_gate
blocked_simulator_eligibility
not_selected_by_priority
watch_only_or_ineligible
already_open
missing_quote
unknown
```

**No-op guard test:** a baseline tier1 run with `--emit-selection-trace` ON must produce byte-identical `trades` and `execution_gate` state vs OFF.

## Components

1. **`src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`** (pure):
   - `build_candidate_dataset(snapshots, trace_rows, replay_report, daily_panel) -> list[row]`
   - `winner_vs_loser_summary(rows)` — `selected_big_winner` vs `hard_stop_loser` on entry features.
   - `selected_vs_rejected_summary(rows)` — executed winners vs `rejected_winner` (raw + QQQ-alpha cuts); does rank/score separate them?
   - `pit_correlation_basket(buy, peers, panel, as_of)` — lookback 20 trading days, fallback 10, `corr ≥ 0.60`, `basket_insufficient_history` when short. Computed vs (already-open positions, same-day selected, same-day top-eligible).
   - `theme_exposure_attribution(rows, panel)` — basket concentration; share of hard-stop PnL explained by correlated co-holdings.
   - `selection_attribution_verdict(...)` — three values below.

2. **`scripts/build_phase13_selection_attribution.py`** (CLI): reads tier1 snapshots + `selection_trace.json` + replay report(s) + daily panel; writes the artifacts.

3. **Replay-side trace block** in `scripts/run_phase13_artifact_shadow_replay.py` gated by `--emit-selection-trace`.

## Data Flow

```
raw daily_selector snapshots (72 candidates/day)
  + selection_trace.json (per-candidate stage + disposition, tier1 baseline run)
  + tier1 baseline replay report trades (executed BUYs + outcomes)
  + pool74 daily panel (fwd returns, RS, 52w, QQQ regime)
        ↓ build_candidate_dataset
  candidate-day dataset (one row per (date,ticker), staged + outcome-labeled)
        ↓
  A-vs-B  |  Selected-vs-Rejected  |  PIT correlation-basket concentration
        ↓
  verdict + artifacts
```

## Verdicts (objective, tier1 only)

| Verdict | Criteria |
|---|---|
| `SCORE_HAS_SELECTION_EDGE` | `selected_big_winner` avg score/rank materially separates from `hard_stop_loser`, AND among `entry_window_pass`-eligible names executed winners out-rank rejected-winners (score monotone with forward outcome). |
| `SCORE_EDGE_WEAK_THEME_RISK_DOMINATES` | single-name score weak, BUT PIT correlation basket explains the drawdown: co-held `hard_stop_loser` names have avg pairwise corr ≥ 0.60 and concentration captures ≥ 50% of hard-stop PnL. |
| `NO_CLEAR_SELECTION_EDGE` | none of the above; score/rank don't separate any group and basket doesn't explain drawdown. |

Thresholds are explicit constants and may be revisited at spec review.

## Output Artifacts

`runtime/lester_engine_backtests/phase13_selection_attribution/`:
- `candidate_selection_dataset.csv`
- `winner_vs_loser_summary.json`
- `selected_vs_rejected_summary.json`
- `theme_exposure_attribution.json`
- `phase13_selection_attribution.md` (ends with the verdict and an explicit "attribution-only, promotes nothing" warning)

Bulky raw artifacts follow repo convention (regenerable; not committed). Only code, tests, plan/spec docs are committed.

## Testing

TDD red→green (same discipline as entry-risk and hard-stop-attribution projects):
- Pure-function unit tests: dataset build + linking; `selected_big_winner`/`hard_stop_loser` split; raw + QQQ-alpha `rejected_winner`; PIT basket incl. `basket_insufficient_history` fallback; verdict thresholds (all three values).
- Trace no-op guard test: trace ON vs OFF → identical `trades` + `execution_gate`.
- CLI artifact test: writes all five outputs; JSON verdict present.
- Full targeted suite green before completion.

## Non-Goals

- No execution gate, no admission rule, no `score`/`rank` retuning in v1.
- No ATR / cold-start / risk-budget changes.
- No mixing of tier2/tier3 (sensitivity/legacy/challenger) reports into the verdict — tier1 live-profile baseline only.
- No complex/learned model — fixed splits and PIT correlation only.
- No news/sector/VIX ingestion in v1 (v2 backlog).

## Success Criterion

A tier1-internal, reproducible answer to whether selection edge exists, with the missed-winner cost measured: either hard-stop losers differ at entry, or executed-vs-rejected winners reveal a ranking problem, or correlated-basket concentration explains most of the drawdown.
