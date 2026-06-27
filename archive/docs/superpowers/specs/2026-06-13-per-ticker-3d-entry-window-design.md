# Per-Ticker 3D Entry Window — Design Spec

**Date:** 2026-06-13
**Status:** Approved for planning
**Scope:** Entry cadence only. Exit engine, portfolio gate, ledger unchanged.

## Problem

Current strong replay results depend on `entry_rebalance_days = 3`, a **global**
day-modulo cadence anchored to the replay start date
(`run_phase13_artifact_shadow_replay.py:_entry_rebalance_days`, `idx % N == 0`,
`idx=0` = first trading day in the replay window). Different start dates produce
different buy-day phases → this is a **replay/start-date artifact, not alpha**.

A live system must not change its buy phase based on which day it boots. The buy
decision on any given day must not depend on "day 0 = start".

## Goal

Replace the global 3D modulo with a **per-ticker 3-trading-day entry window**:

- Global selector cadence stays daily.
- Each ticker gets its own 3-trading-day review window, anchored to the day it
  **first enters the daily top15 scan**.
- Within that window, ORB/VWAP is checked every 30m bar; first confirmation → buy.
- Window expires after 3 trading days (`age_days >= 3`). An expired ticker is a
  **stale candidate**: observation/attribution only, **no entry**, not fed to ORB/VWAP.
- Exit is never decided by the selector after entry — `ExitEngine` owns it (unchanged).

## What already exists (do not rebuild)

- `buyday_entry_engine="orb_vwap"` path in `run_phase13_artifact_shadow_replay.py`
  (`_apply_buyday_entry_engine`, `_orb_vwap_entry_confirmed`) already does per-snapshot,
  per-30m-bar ORB/VWAP confirmation **with no global modulo**. The control flow at
  lines 188-199 already branches `entry_rebalance_days` vs `buyday_entry_engine`.
- Exit-side per-ticker 3D window already exists:
  `_lifecycle_review_exit_candidates(review_days=3)` using each position's `entry_date`
  and `_trading_days_elapsed`. The entry side will be made symmetric to it.

## The only genuinely new piece

An **entry-side per-ticker candidate window** with explicit metadata and hard expiry.
Today the ORB/VWAP path retries any in-top15 ticker every day forever — there is no
3D expiry and no `selected_at` tracking.

## Definitions (locked)

```
raw_scan_hit_today = ticker is in TODAY's raw daily top15 scan, before retained
                     candidate-window merge
scan_selected_today = ticker STARTS a new candidate-window episode today:
                      raw_scan_hit_today is true AND the ticker was not a raw
                      top15 scan hit on the previous trading day. This is NOT a
                      retained/active state and NOT inferred from rows membership.
selected_at  = as_of of the current top15 scan episode's first scan_selected_today,
               computed by scanning the FULL persisted artifact history (not the
               replay window's first snapshot)
age_days     = trading_days_elapsed(selected_at, as_of)   # same day = 0
review_days  = 3
is_new       = age_days == 0
active       = age_days < 3        # entry allowed on day 0, 1, 2 only
expired      = age_days >= 3       # day 3 onward: no entry, stale only
```

`active = age_days < 3` is deliberate — `<= 3` would be a 4-day window and soften the
"3D review" to "4D". Hard expiry chosen over soft window (user decision 2026-06-13):
strict throttling preferred even at the cost of refusing a late-breakout entry.

### Why `selected_at` must use full artifact history (start-date safety)

If `selected_at` were derived from the replay window's first snapshot, a ticker that
first entered the current top15 episode on 05-02 would be mislabeled `is_new=true` when
replay starts 05-05 (left-censoring) — itself a start-date artifact. Sourcing the
current episode's `selected_at` from the full persisted artifact history means: replay
starting 05-05 sees that ticker at `age_days=3` → already expired → no entry. Same
ticker, same verdict, regardless of boot day.

If a ticker leaves the raw top15 scan and later re-enters, that later re-entry starts a
new candidate-window episode. This avoids permanently banning a ticker for the rest of
history while still preventing a continuous top15 stay from resetting the 3D clock.

### Why not `daily_selected` or `rows` membership

- `rows` may carry the whole candidate pool / universe, not top15.
- `daily_selected` in candidate-window mode can mean "active retained candidate", not
  "newly scanned into top15 today".
- The window anchor must be a **fresh daily scan hit**, so a dedicated
  `scan_selected_today` field is required at the artifact source.

## Components

### 1. Artifact producer — write `scan_selected_today`

- `src/mypeice/agents/investment/shadow_live/daily_selector_artifact.py`
  - Add `scan_selected_today` to the `_selector_row` allow-list (currently lines 84-105).
- `src/mypeice/agents/investment/shadow_live/candidates.py`
  - Compute `raw_scan_hit_today` and `scan_selected_today` from the daily scan symbol
    set before retained candidate-window merge. Do not compute these fields by looking
    at a retained row's `rank`, `daily_selected`, or rows membership.
  - `scan_selected_today` must be `True` only on the first day of a contiguous raw-top15
    scan episode, independent of retained state.
- Backfill scripts that emit `daily_selector_artifacts` snapshots
  (`build_phase13_*`, `build_phase12e_*`) must populate the field for new captures.
  For `phase12e_topn_candidate_window`, preserve an existing ticker's `selected_at`
  while it remains in the same episode; do not overwrite `selected_at` every day it is
  still in `today_symbols`.

### 2. Legacy artifact fallback (audit only)

- For old snapshots lacking `scan_selected_today`, audit/derivation may infer
  `raw_scan_hit_today` from the day's first snapshot `rank <= 15`, then derive
  `scan_selected_today` as the first day of each contiguous raw-top15 episode. This is
  **audit-only** — the formal live/backfill path must write the field explicitly, never
  hard-guess from `daily_selected`.

### 3. Replay engine — `entry_window_mode`

`scripts/run_phase13_artifact_shadow_replay.py`:

- New param `entry_window_mode: str | None` (value `per_ticker_3d`); CLI `--entry-window-mode`.
- Before replay loop: scan **all** snapshots in `daily_selector_artifacts/snapshots/`
  (not just the replay range) to build current episode metadata from
  `scan_selected_today` (fallback: contiguous first-snapshot `rank <= 15` episodes for
  legacy).
- New window gate runs **before** `_apply_buyday_entry_engine`. For each entry-candidate row:
  - `ticker in ledger.open_positions` → drop (duplicate-entry guard).
  - `expired (age_days >= 3)` → drop: `signal_state=WATCH`,
    `mapping_block_reason=candidate_window_expired`, mark `stale_candidate=true`,
    do **not** pass to ORB/VWAP.
  - `active` → pass through to existing ORB/VWAP confirmation.
- `--entry-rebalance-days` marked **deprecated** (kept only for legacy reconciliation;
  documented as no longer the formal rule).

### 4. Artifact metadata on candidate rows

Each active candidate row carries:
```
candidate_window_selected_at
candidate_window_age_days
candidate_window_review_days   (= 3)
candidate_window_is_new
candidate_window_expires_at
```
Report top-level adds: `entry_window_mode`, `candidate_window_expired_blocked` (count).

### 5. Unchanged

ExitEngine, portfolio execution gate, `ShadowPositionLedger`,
`_lifecycle_review_exit_candidates` (already per-ticker 3D, now symmetric with entry).

## Testing

- Unit: current-episode `selected_at` from full history beats left-censored replay window.
- Unit: a continuous raw-top15 stay does not reset the 3D clock; leaving and later
  re-entering raw top15 starts a new episode.
- Unit: `active = age_days < 3` boundary — day 0/1/2 eligible, day 3 blocked.
- Unit: expired ticker never reaches ORB/VWAP; `candidate_window_expired_blocked` counts it.
- Unit: duplicate-entry guard (open position → not a candidate).
- Unit: `scan_selected_today` is True only on fresh scan day, not retained days.
- Mirror existing `tests/test_phase13_artifact_shadow_replay.py` and
  `tests/test_audit_top15_candidate_window_attribution.py` patterns.

## Acceptance

Run start-date sensitivity sweep: `04-29, 04-30, 05-01, 05-04, 05-05`, no global anchor.

- No `-15%`-style anchor collapse on any start date.
- PF not propped up by a single start date.
- DD stays in an explainable range.
- `paper_trades_opened` does not swing wildly by start date.
- 05-01 +14% kept only as an optimistic run; formal docs use sensitivity median/range.

Only after this passes does the structure qualify for formal shadow-live observation.
