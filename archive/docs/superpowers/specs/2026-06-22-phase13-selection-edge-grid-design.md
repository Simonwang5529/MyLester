# Phase13 Selection Edge Validation Grid — Design Spec

**Date:** 2026-06-22
**Status:** Approved design. Analysis-only. No selector, replay, gate, or execution-behavior change.

## Goal

Produce a stable, reproducible, statistically honest read on whether the Phase13 selector's `score`/`rank` carry real selection edge — i.e. whether higher-scored / better-ranked candidates earn higher forward, market-adjusted returns. The grid must resist the failure mode of the prior selection-attribution verdict, which read `SCORE_HAS_SELECTION_EDGE` off 2 winners vs 3 losers. Edge claims must come from a rank-based, overlap-aware, sample-guarded cross-sectional test, not from a handful of executed trades.

## Non-Goals

- Do not change the selector (`score`/`rank` logic), the replay, any gate, or execution behavior.
- Do not tune exit/risk knobs.
- Do not claim edge from the execution-level (winner/loser) sample — it is structurally sparse and stays a guarded secondary panel.
- No new data ingestion (news, sector, SPY/VIX). Uses the existing candidate dataset + pool74 daily panel.

## Inputs

- The candidate-day dataset from `phase13_selection_attribution.build_candidate_dataset` (already computes per-candidate `score`, `rank`, `fwd_3d/5d/10d_return`, `fwd_10d_alpha_vs_qqq`, eligibility/trace fields). Built from a tier1 live-profile replay + its `selection_trace.json` + the pool74 daily panel.
- The pool74 daily price panel (`runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv`), which contains QQQ for the market adjustment.

## Critical Sample-Unit Rule (the heart of this design)

The dataset is **30-minute cadence**: ~390 snapshots × ~72 candidates ≈ 28,088 rows, i.e. **72 per snapshot, ~13 snapshots per trading day**, NOT 72 per day. Grouping by calendar `date` would pool ~13 intraday snapshots of the same ticker — whose 10-day forward outcomes are nearly identical — into one cross-section, inflating both n and significance (pseudo-replication at intraday grain).

Rule:

1. **Raw IC unit = snapshot-level.** For each `(as_of, timestamp)` instant, compute one `rho_snapshot = spearman(predictor, outcome)` over that instant's cross-section of candidates.
2. **Primary report = daily-aggregated IC.** For each trading day, take the **median** of that day's `rho_snapshot` values → one `rho_day`. Run Fama-MacBeth + Newey-West over the ~30 `rho_day` series. Effective N is honestly ~30 days, not ~390 snapshots and not 28,088 rows.
3. The snapshot-level `rho_snapshot` series is emitted only as a **diagnostic** (intraday consistency); it does NOT feed the primary significance test, because same-day snapshots are highly correlated.
4. **Dedup guard:** assert exactly one `rho_day` per `(day, predictor, population, horizon, outcome)` cell before the time-series test. Snapshots whose cross-section size `n_snapshot < MIN_CROSS_SECTION` (default 8) are skipped and counted.

## Statistical Core (pure functions)

New module `src/mypeice/agents/investment/shadow_live/phase13_selection_edge_grid.py`:

1. `snapshot_rank_ics(rows, *, predictor, outcome, population, min_cross_section=8) -> list[dict]` — group rows by `(as_of, timestamp)`; per snapshot compute Spearman rank correlation between `predictor` and `outcome` over candidates that have both values and pass the population filter; skip snapshots with fewer than `min_cross_section`; return `[{as_of, timestamp, rho, n}]`.
2. `daily_aggregate_ics(snapshot_ics) -> list[dict]` — group snapshot ICs by `as_of`; `rho_day = median(rho_snapshot)`; return `[{as_of, rho_day, snapshot_count}]`.
3. `fama_macbeth(daily_rhos, *, newey_west_lag) -> dict` — mean of `rho_day`, Newey-West standard error with the given lag, t-stat, two-sided p-value, `n_days`, and an `effective_n` estimate (`n_days / (newey_west_lag + 1)`).
4. `quantile_monotonicity(rows, *, predictor, outcome, n_buckets=4) -> dict` — bucket candidates by `predictor` quantile (pooled, for interpretability only), per-bucket median outcome + hit-rate, top−bottom spread, and a monotonicity coefficient (Spearman of bucket index vs bucket median). Clearly labeled as descriptive (pooled, not significance-tested).

Spearman is implemented over ranks (ties → average ranks); no scipy dependency required (small pure implementation or an already-available dependency — implementer picks, but it must be rank-based and tie-aware).

## Grid Matrix

Each cell = one `daily_aggregate_ics → fama_macbeth` result plus the descriptive `quantile_monotonicity`.

| Dimension | Values |
|---|---|
| predictor | `score`, `rank` (rank: lower is better → expect negative rho vs return, or negate) |
| population | **full pool (primary)**, eligible/competitive subset (secondary, sanity only) |
| horizon | **10d (primary)**, 3d, 5d (secondary) |
| outcome | **`fwd_10d_alpha_vs_qqq` (primary)**, raw `fwd_10d_return` (secondary) |

The **primary cell** is `predictor=score × full pool × horizon=10d × outcome=fwd_10d_alpha_vs_qqq`. Newey-West lag for a horizon of H trading days defaults to `H` (so 10 for the 10d primary). Only the primary cell drives the verdict; all other cells are robustness display and are NOT independently promoted to conclusions.

## Verdict (conservative by default)

Constants (explicit, tunable at review): `EDGE_P_THRESHOLD = 0.05`, `MIN_EFFECTIVE_N = 20` days, `HARD_MIN_DAYS = 10`.

- `SELECTION_EDGE_CONFIRMED` — primary cell: Fama-MacBeth mean `rho_day` has the correct sign, Newey-West p < `EDGE_P_THRESHOLD`, quantile monotonicity holds (top bucket median alpha > bottom, monotone trend), AND `effective_n >= MIN_EFFECTIVE_N`.
- `DIRECTIONAL_SIGNAL_INSUFFICIENT_POWER` — mean `rho_day` points the right way but NW is not significant OR `effective_n < MIN_EFFECTIVE_N`. (Given ~30 trading days with 10d overlap → effective_n ≈ 3, the current data almost certainly lands here. This is the honest read and is itself a useful result.)
- `NO_SELECTION_EDGE` — enough days but mean `rho_day` near zero / wrong sign / non-monotone.
- `INSUFFICIENT_SAMPLE` — usable days below `HARD_MIN_DAYS`.

The verdict object always reports `n_days`, `effective_n`, `mean_rho_day`, `newey_west_p`, and the monotonicity summary, so the directional signal is never lost even when power is insufficient.

## Secondary Panels (all guarded, none drive the primary verdict)

- Eligible/competitive-subset cross-sectional IC (sanity check).
- Execution-level winner/loser summary — reuse `phase13_selection_attribution` with its existing `INSUFFICIENT_SAMPLE` guard.
- PIT correlation-basket concentration — reuse existing `theme_exposure_attribution`.
- Rejected near-miss panel — eligible-but-not-bought candidates' forward alpha vs executed.

## Power Lever (explicit recommendation in output)

The binding constraint is the ~30 trading days, not the cross-section width. The report must state that the ONLY way to raise power is more trading days (a longer tier1 live-profile window or stitched same-pipeline baselines), not a different metric. The grid is designed so that re-running it on an expanded-window dataset requires no code change.

## Components & Data Flow

```
tier1 replay report + selection_trace.json + pool74 daily panel
        │  (existing) build_candidate_dataset
        ▼
candidate-day dataset (30m cadence, with fwd returns + qqq alpha)
        │  snapshot_rank_ics  → daily_aggregate_ics → fama_macbeth   (per grid cell)
        │  quantile_monotonicity (descriptive)
        ▼
grid cells + secondary panels + verdict
        ▼  build_phase13_selection_edge_grid.py (CLI)
runtime/lester_engine_backtests/phase13_selection_edge_grid/
  grid.json, grid.md (verdict headline + "attribution-only, promotes nothing"), daily_ic.csv
```

New CLI: `scripts/build_phase13_selection_edge_grid.py` (args: `--candidate-dataset` or `--runtime-dir`/`--replay-report`/`--selection-trace`/`--daily-panel`, `--output-dir`). It may either consume a pre-built dataset JSON/CSV or rebuild it via the existing module.

## Testing (TDD)

- `snapshot_rank_ics`: synthetic snapshot with a known monotone score→outcome relation → rho≈1; reversed → rho≈-1; ties handled; sub-`min_cross_section` snapshot skipped.
- `daily_aggregate_ics`: multiple snapshots per day collapse to one median `rho_day`; assert one row per day.
- `fama_macbeth`: hand-checked mean / NW SE / t / p on a small series; `effective_n` math; NW lag handling.
- `quantile_monotonicity`: monotone fixture → positive monotonicity + positive top−bottom spread; flat fixture → ~0.
- Verdict: fixtures hitting all four values, especially `DIRECTIONAL_SIGNAL_INSUFFICIENT_POWER` (right sign, low effective_n) and `INSUFFICIENT_SAMPLE` (below hard min).
- CLI artifact test: writes `grid.json`/`grid.md`/`daily_ic.csv`; md contains the verdict and the promotion warning.
- Pseudo-replication guard test: a dataset with 13 identical intraday snapshots per day must NOT inflate `n_days` — `daily_aggregate_ics` collapses them to one `rho_day` per day.

## Success Criterion

A reproducible grid whose primary verdict is sample-honest: it either confirms a sign-correct, significant, monotone cross-sectional score→forward-alpha relationship at sufficient power, or — more likely on current data — reports `DIRECTIONAL_SIGNAL_INSUFFICIENT_POWER` with the directional read and an explicit "need more trading days" lever, never an edge claim built on pseudo-replicated or execution-sparse samples.
