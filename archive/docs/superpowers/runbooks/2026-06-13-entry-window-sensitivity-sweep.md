# Entry-Window Start-Date Sensitivity Sweep — Acceptance Runbook

**Date:** 2026-06-13
**Feature:** per-ticker 3D entry window (`--entry-window-mode per_ticker_3d`)
**Spec:** `docs/superpowers/specs/2026-06-13-per-ticker-3d-entry-window-design.md`
**Plan:** `docs/superpowers/plans/2026-06-13-per-ticker-3d-entry-window.md`

Goal: prove the per-ticker window removes the start-date phase artifact that the old
global `--entry-rebalance-days` modulo introduced. The buy decisions must not swing
with the boot/start date.

---

## How start-date sensitivity is exercised

`run_phase13_artifact_shadow_replay.py` has **no `--start-date` flag** — it replays
**every** snapshot found under `--runtime-dir`. So a "start date" = a backfill whose
snapshot set begins on that date. Run the sweep by pointing `--runtime-dir` at
per-start-date backfills (build them with the existing
`scripts/build_phase13_*` candidate-window backfill tooling), one per start date:

```
2026-04-29, 2026-04-30, 2026-05-01, 2026-05-04, 2026-05-05
```

No `--entry-rebalance-days` and no `--entry-rebalance-anchor-date` are passed — the
point is to confirm start-date safety WITHOUT any global anchor.

---

## ⚠️ Prerequisite: regenerate artifacts with `scan_selected_today`

Backfills produced before this feature do **not** carry the `scan_selected_today`
field. Against those, the replay falls back to the legacy `rank <= 15` episode
derivation — **audit-only**, acceptable for a smoke check but NOT for formal sign-off.

For a **formal** sweep, regenerate the per-start-date backfills with the updated
producer (`candidates.py` now emits `scan_selected_symbols`, and
`daily_selector_artifact.py` persists `raw_scan_hit_today` / `scan_selected_today`)
so each snapshot row carries the explicit episode signal. Confirm with:

```bash
grep -l scan_selected_today <runtime-dir>/daily_selector_artifacts/snapshots/*.json | head
```

---

## Command (per start date)

```bash
.venv/bin/python scripts/run_phase13_artifact_shadow_replay.py \
  --runtime-dir runtime/shadow_live/<backfill_for_START_DATE> \
  --output-dir runtime/outputs/entry_window_sweep/<START_DATE> \
  --entry-window-mode per_ticker_3d \
  --buyday-entry-engine orb_vwap \
  --use-default-execution-gate
```

Read each report at
`runtime/outputs/entry_window_sweep/<START_DATE>/phase13_artifact_shadow_replay_report.json`.

---

## Formal sweep results

Executed after regenerating the five backfills with explicit `raw_scan_hit_today`
and `scan_selected_today` fields. Replay command used
`--entry-window-mode per_ticker_3d`, `--buyday-entry-engine orb_vwap`, and
`--use-default-execution-gate`; it did **not** pass `--entry-rebalance-days` or an
anchor date.

| start_date | return % | PF | portfolio max DD | paper_trades_opened | candidate_window_expired_blocked | win rate | final equity |
|------------|----------|----|------------------|---------------------|----------------------------------|----------|--------------|
| 2026-04-29 | +2.33% | 7.09 | -7.79% | 16 | 29 | 75.76% | $10,232.60 |
| 2026-04-30 | -4.60% | 5.08 | -8.32% | 17 | 29 | 68.75% | $9,539.62 |
| 2026-05-01 | +3.21% | 5.75 | -6.65% | 14 | 29 | 72.00% | $10,321.18 |
| 2026-05-04 | +4.97% | 6.95 | -6.54% | 13 | 29 | 75.00% | $10,497.37 |
| 2026-05-05 | +2.67% | 8.23 | -7.77% | 13 | 29 | 76.00% | $10,266.90 |

PF / max DD / return live under the report's `metrics` block; `paper_trades_opened`
and `candidate_window_expired_blocked` are top-level report fields.

> ⚠️ **The `PF` column above is the legacy `profit_factor` — do not cite it.** It is
> computed on per-SELL-row *percentage* returns, so partial-trim winners are each
> counted and it inflates to 5–8 even when the dollar result is a loss. The honest
> **position-level PF** (partial trims aggregated per opened position, dollar basis)
> is: 04-29 **1.18**, 04-30 **0.67**, 05-01 **1.14**, 05-04 **1.41**, 05-05 **1.29** —
> these track returns exactly (04-30 PF 0.67 ↔ −4.60%). See `position_profit_factor`
> / `dollar_profit_factor` in the report `metrics` (added 2026-06-13, commit `de10262`).

Summary:

- Return range: **-4.60% to +4.97%**; median **+2.67%**.
- Honest position-PF range: **0.67 to 1.41** (legacy 5–8 PF is miscomputed — see note above).
- Portfolio max DD range: **-8.32% to -6.54%**; median **-7.77%**.
- Opened-trade range: **13 to 17**.
- All five regenerated backfills had explicit scan fields in every snapshot:
  `416/416`, `403/403`, `390/390`, `377/377`, and `364/364`.

---

## Analysis (2026-06-13): the spread is not a clean start-date measurement

Cross-run trade-ledger analysis (see `2026-06-13-entry-window-formal-trade-ledger.md`)
shows the return spread mixes two effects, only one of which is the algorithm:

1. **Candidate-layer reproducibility is bounded by warmup, not clean.** Across the 28
   shared trading days (05-05…06-12), the five formal backfills produce an **identical
   top15 on 24/28 days**. The 4 disagreement days — **05-08, 05-11, 05-12, 05-13** —
   are all inside the first week after the latest start (05-05). Later-starting
   backfills have a short trailing-feature warmup, so boundary tickers (AMD, ARM, MU…)
   rank differently until ~7 sessions of history accumulate; from 05-14 on the
   candidate layer is fully reproducible. So early trades are contaminated by a
   **start-date warmup artifact** (e.g. AMD entry 05-08).

2. **Post-warmup divergence is legitimate portfolio path-dependence.** For trades after
   the warmup window the candidate set AND the per-ticker window signal
   (`scan_selected_today`, episode age) are **identical across all five backfills**
   (verified for RBRK entry 05-29), yet the executed trade still differs — because each
   run holds a different portfolio by then, so the execution gate admits different new
   entries. This is expected and is not a signal artifact.

**Signal layer is start-date-safe** (24/28 → 100% after warmup); **executed trades are
not expected to match** (path-dependence) and the first week is additionally
warmup-contaminated. The −15% global-anchor collapse is gone, but the headline return
spread cannot be read as a clean start-date-robust-alpha measurement until the warmup
confound is removed (see next section).

---

## Acceptance checklist (from spec)

- [x] No `-15%`-style anchor collapse on any start date.
- [x] PF not propped up by a single start date.
- [x] DD stays in an explainable range.
- [x] `paper_trades_opened` does not swing wildly by start date.
- [x] 2026-05-01 +14% kept ONLY as an optimistic run; formal docs use the
      sensitivity **median/range**, not the best single start.

Verdict: **PASS for global-anchor removal; formal portfolio sensitivity still
warmup-contaminated.** The old `entry_rebalance_days` global-anchor fragility (the
−15%-style collapse) is gone, and the per-ticker window signal is start-date-safe
(identical 24/28 days, 100% after warmup). But this run is **not** a clean start-date
sensitivity measurement: the first-week candidate layer differs by start date due to a
trailing-feature **warmup artifact**, and the legacy PF metric overstated edge (honest
position PF is 0.67–1.41, with 04-30 negative). Not a production profitability proof.
A clean measurement requires the shared-warmup rerun below.

---

## Next: clean rerun via canonical full-history artifact + `trade_start`

The five-separate-backfills design re-introduces a warmup confound: each backfill
starts at its own date, so trailing features differ for ~1 week. The clean design:

1. Generate **one canonical full-history artifact** (e.g. `2026-04-14 → 2026-06-12`) so
   candidate/window/episode state is computed once from a single, identical history.
2. Replay it five times with a **`trade_start`** cutoff (04-29, 04-30, 05-01, 05-04,
   05-05) that truncates only **trade execution and PnL** — never the candidate/window
   reconstruction, which always sees the full canonical history.

This makes the only difference between runs the trade-start date, so any remaining
spread is genuine portfolio path-dependence, not warmup drift. (Implementation TODO:
add `--trade-start` to `run_phase13_artifact_shadow_replay.py`.)

---

## Smoke check (legacy fallback, this session)

A non-formal smoke run was executed to prove the mode runs end-to-end on real
artifacts (legacy `rank<=15` fallback, single backfill
`phase13_top15_candidate_window_backfill_sensitivity_20260430_20260612`):

- command: as above, output `/tmp/perticker_smoke`
- result (2026-06-13, legacy `rank<=15` fallback — artifacts predate the producer field):
  - `entry_window_mode`: `per_ticker_3d`
  - `candidate_window_expired_blocked`: **729** (gate actively expiring stale candidates)
  - `snapshot_count`: 403, `unique_ticker_count`: 73
  - `paper_trades_opened`: 14, `paper_trades_closed`: 28, `paper_trades_total`: 42
  - `buyday_entry_engine_confirmed`: 1303, `buyday_entry_engine_blocked`: 1134
  - exit code 0

This verifies execution + report wiring + that the window gate fires on real
artifacts. It is a SINGLE backfill via legacy fallback — NOT the acceptance gate.
The formal 5-start-date sweep above is the acceptance result.

---

## Clean trade_start sweep + execution-frontier study (2026-06-13)

`--trade-start` against a single canonical artifact
(`phase13_top15_candidate_window_backfill_formal_20260429_20260612`, 5 starts:
04-29/04-30/05-01/05-04/05-05) removes the warmup confound (candidate/window state is
identical across runs; only the trade-start date differs). All configs keep
`per_ticker_3d` + `orb_vwap` + `--time-stop-days 14`.

| config | mean | worst | best | spread | posPF | dd | mean/dd |
|--------|-----:|------:|-----:|-------:|------:|---:|--------:|
| **ts14** cap3 / size20% / gross0.45 (default gate) | **+5.54%** | +0.14% | +10.8% | 10.7pp | 1.38 | -7.09% | **0.78** |
| D1 cap6 / size10% / gross0.45 | +2.91% | +0.82% | +3.9% | 3.1pp | 1.24 | -6.21% | 0.47 |
| D2 cap6 / size12.5% / gross0.75 | +3.40% | +0.14% | +4.4% | 4.3pp | 1.24 | -7.24% | 0.47 |
| ts14 + score(short_horizon) | +5.54% (== ts14, no-op) | | | | 1.38 | -7.09% | |
| ts14 + score + slot_replacement | +3.88% | +1.23% | +1.5% | 7.6pp | 1.39 | -7.89% | |

**Findings (all execution/allocation levers land on one risk/return frontier):**
- The strategy edge is concentrated in a few **unpredictable** winners (MRVL +$698).
  No entry-time feature separates winners from losers: CLS had the highest
  short_horizon (86.86) and LOST; MRVL (85.08) won. corr(short_horizon, realized PnL)
  = +0.42 (n=19, weak); corr(rank, PnL) = -0.15. rank1-3 had the WORST win rate
  (36% vs 75% for rank4-8).
- **Concentrated (ts14, cap3)**: highest mean and best risk-adjusted return, but
  start-date-noisy (you hold 3 names and bet they're the winners).
- **Diversified (D1/D2, cap6)**: the extra slots are a **hedge** — they DILUTE when the
  cap3 core already caught the winners (05-04/05-05: extra names -$317/-$238) but
  RESCUE when the core missed them (04-30/05-01: extra names +$399/+$288). This
  hedge is the source of the low spread, and the reason mean/risk-adjusted return drops.
- You cannot "admit extras only when the core is wrong" because you cannot tell at entry
  whether the core caught the winners — same unpredictability wall.
- `score` priority (even fixed to short_horizon) is a **no-op** (within-snapshot
  reordering rarely binds); `slot_replacement` catches the crowded-out winner but is a
  **net loss** (churn deepens dd, destroys the best phase).

**Decision (2026-06-13): shadow base = `ts14`** — best risk-adjusted return; the
start-date noise is accepted as the cost of selectivity. D1 kept as the robust
alternative; the only way to get high mean AND low start-date sensitivity is a
genuinely winner-predictive entry feature (selector-layer work, "C").

### Shadow base config
```
--entry-window-mode per_ticker_3d --buyday-entry-engine orb_vwap \
  --time-stop-days 14 --use-default-execution-gate
```
(default gate = max_concurrent 3, max_new_buys/day 1, gross 0.45, core size ~20%)

### Observe (user triad), and expect noise
`paper_trades_opened`, `position_profit_factor`, `portfolio_max_drawdown` stable /
same-direction. NOTE: ts14 is start-date-noisy by design — a single live boot is one
draw from a roughly +0.1%..+10.8% band; a low draw is expected variance, not failure.
Use `position_profit_factor` / `dollar_profit_factor`, NOT the legacy `profit_factor`.

### Extra-slot attribution (all 5 starts, D1 minus cap3 baseline)

The D1 (cap6) set can be decomposed as:
`cap6_extras = (D1 opened trades) - (ts14 core opened trades)`.

| start | ts14 core realized PnL | ts14 core win rate | D1 extra slots | D1 extras realized PnL |
|---|---:|---:|---:|---:|
| 04-29 | +$468 | 54% | 16 | -$16 |
| 04-30 | -$219 | 43% | 14 | +$399 |
| 05-01 | -$219 | 43% | 14 | +$288 |
| 05-04 | +$849 | 55% | 13 | -$317 |
| 05-05 | +$726 | 55% | 12 | -$238 |

This makes the mechanism explicit:

- when core is **good**, extras mostly dilute alpha;
- when core is **bad**, extras often salvage return.
- you do not currently observe a reliable in-sample rule to pre-admit only those “rescue”
  slots. So slot-width remains a frontier tradeoff, not a free lunch.

---

## C retention signal — trend_persistence sweep (2026-06-14)

**Signal:** `compute_trend_persistence_score` — since-entry price trend (50% price_return +
30% day-close consistency + 20% recent 2d slope), scored 0–100, exit if < 50 at 3-day review.
**Plug-in:** `_lifecycle_review_exit_candidates` with `--retention-signal trend_persistence`.
**Artifact:** same canonical `phase13_top15_candidate_window_backfill_formal_20260429_20260612`,
5 starts (04-29 / 04-30 / 05-01 / 05-04 / 05-05). Identical 30m histories pre-fetched once,
passed to both runs to eliminate live-data non-determinism.

| config | mean | worst | best | spread | posPF | avg_hold |
|--------|-----:|------:|-----:|-------:|------:|---------:|
| **ts14 baseline** (same-data control) | +2.17% | −1.07% | +5.79% | 6.86pp | 0.85–2.02 | 9.7–10.3d |
| **C trend_persistence** | **+5.21%** | **+3.89%** | **+6.24%** | **2.35pp** | **1.86–2.61** | 8.0–8.8d |

**Positions exited early by C (scores below 50 threshold):**

| ticker | score | exit |
|--------|------:|------|
| CLS | 36.3 | retention_review_trend_persistence_exit |
| SDGR | 37.5 | retention_review_trend_persistence_exit |
| GLW | 41.0–41.7 | retention_review_trend_persistence_exit |
| AMD | 47.6 | retention_review_trend_persistence_exit |
| RBRK | 26.2 | retention_review_trend_persistence_exit |
| DELL | 24.8 | retention_review_trend_persistence_exit |

**Findings:**
- Spread collapsed from 6.86pp → **2.35pp** ✅ (primary acceptance criterion met).
- All 5 starts positive with C; baseline had two negative starts (−1.07%).
- Mean +5.21% vs +2.17% baseline (+3.04pp lift).
- C exits losing positions 1–2 days earlier (avg hold 8.4d vs 9.9d), freeing slots.
- Mechanism confirmed: since-entry trend (day-3–5 data) separates losers from runners;
  CLS/RBRK/DELL scored ≤37 — they were the drag. MRVL/winners scored >50 and were kept.
- **In-sample only (n≈19 trades, one ~6-week window)**. Must validate OOS per spec §4 before
  shipping C to shadow. Current result passes the primary signal check; OOS is the remaining gate.

**Provisional verdict: C PASSES in-sample.** OOS validation required before promoting to shadow.

