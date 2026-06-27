# Dynamic Top15 3D Review Selector Design

## Objective

Replace the over-narrow dynamic `current_cluster` selection rule with a new opt-in selector mode that uses top15 ranked daily discovery plus per-ticker 3 trading day review windows.

The goal is to improve selector recall without changing scoring, catalyst weighting, execution capacity, ExitEngine behavior, liquidity hard gates, or production defaults.

## Background And Evidence

The accepted benchmark is original Phase12E `top3_15pct` over `2026-04-14 -> 2026-06-05`:

- 13 selector periods
- +16.07% total return
- 2.1332 profit factor
- -3.85% max drawdown
- 82.5% peak capital used

The current dynamic `current_cluster` lane is high precision but under-deployed:

- 6 `top3_15pct` mapped trades
- +3.20% total return
- 3.28 profit factor
- -1.40% max drawdown
- 19.95% peak capital used

Coverage attribution showed the bottleneck is not liquidity. Missed winners such as CRWD, PANW, FSLR, and QUBT were present in the dynamic pool and commonly had `liquidity_score` near 100, but were rejected as `not_current_cluster_eligible`.

The C audit established `top15 + 3D review` as the primary design point:

- `top15` alone recovers 7 of 13 missed positive winners.
- `top15 + 3D review` recovers 10 of 13.
- `top20 + 3D review` recovers no additional winners versus top15.
- `top30 + 3D review` recovers one additional outlier, but that belongs to a scoring/catalyst follow-up rather than the primary selector rule.

## Current Behavior

Current dynamic backfill selection uses `current_cluster`:

```text
first_cluster_cutoff = max(58.0, top_score - 4.0)
selected = rows where short_horizon_score >= first_cluster_cutoff
```

This selects only the hottest same-day cluster. It is too narrow for the Opportunity System's discovery layer.

The live Phase12E-style selector path already has per-candidate review window infrastructure:

- `PHASE12E_SELECTOR_MODES`
- `_phase12e_top3_ordered_symbols(...)`
- `_phase12e_3d_top3_ordered_symbols(...)`
- `_resolve_phase12e_selector_lock(...)`
- `_candidate_lock_windows(...)`
- `candidate_window_merge`

The backfill research script also has candidate-window mechanics:

- `scripts/build_phase13_current_cluster_backfill.py`
- selector mode `phase12e_original_candidate_window`

## Proposed Behavior

Add a new opt-in selector mode:

```text
phase12e_topn_candidate_window
```

This mode uses:

```text
discovery_top_n = 15
review_window_trading_days = 3
```

Daily discovery selects the top15 ranked rows by the same sorted row order used by Phase12E ranking. It intentionally does not require `ACTIONABLE_SMALL_TRADE`, because this selector mode builds candidate supply; downstream execution remains responsible for entry/actionability checks.

Per-ticker review state then merges:

```text
active_candidates =
  today's top15 ranked symbols
  union retained symbols whose 3 trading day review windows have not expired
```

This means `top15` is candidate supply, not the trade basket. Execution remains responsible for entry checks, duplicate protection, cooldowns, gross exposure, sizing, and exit handling.

## Code Design

### Live Candidate Builder

Modify `src/mypeice/agents/investment/shadow_live/candidates.py`.

Add constant:

```python
PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR = "phase12e_topn_candidate_window"
PHASE12E_TOPN_CANDIDATE_WINDOW_N = 15
```

Add the mode to `PHASE12E_SELECTOR_MODES`. Do not make it the default.

Add a generalized ordered-symbol helper:

```python
def _phase12e_3d_topn_ordered_symbols(rows: list[dict[str, Any]], *, n: int) -> list[str]:
    ...
```

It must preserve ranked candidate order and require a usable score:

```text
short_horizon_score is not None
```

It must not require `short_horizon_state == ACTIONABLE_SMALL_TRADE`. Ranked WATCH candidates are valid selector-supply candidates; they still have to pass execution entry checks before any trade can open.

Update `_phase12e_top3_ordered_symbols(...)` to route the new mode to the topN helper. Keep legacy top3 behavior on the existing ACTIONABLE helper so the new broad candidate-supply mode does not mutate old Phase12E semantics.

`_resolve_phase12e_selector_lock(...)` should continue using `candidate_window_merge`. No separate lock algorithm is needed.

### Backfill Research Script

Modify `scripts/build_phase13_current_cluster_backfill.py`.

Add selector mode:

```text
phase12e_topn_candidate_window
```

The mode should reuse the existing candidate-window flow, but the daily window symbols should come from top15 ranked rows instead of top3. The behavior should be parameterized internally with `TOPN_CANDIDATE_WINDOW_N = 15` so tests can assert the design clearly.

The script should emit distinct provenance:

```text
source = backfilled_phase12e_topn_candidate_window
selector_model = phase12e_top15_candidate_window_backfill
mapping_rule = backfilled_phase12e_topn_candidate_window_to_initial_probe
```

### Audit Outputs

The implementation should support A/B replay without changing production defaults:

- current `current_cluster`
- new `phase12e_topn_candidate_window`
- original Phase12E `top3_15pct` benchmark

Existing audit scripts can be reused:

- `scripts/audit_dynamic_selector_coverage.py`
- `scripts/compare_phase12e_dynamic_percent_sizing.py`
- `scripts/run_phase13_artifact_shadow_replay.py`

## Non-Goals

This design does not change:

- scoring or catalyst weighting
- `short_horizon_score`
- liquidity hard gates
- gross exposure limits
- max concurrent position limits
- cooldown or duplicate-position policy
- ExitEngine behavior
- default production selector mode

Top30 is diagnostic only. It should not become the primary selector mode in this phase.

## Expected Outcomes

The new mode should improve recall versus `current_cluster`:

```text
current_cluster positive original-winner recall: 2 / 15
expected top15 + 3D review recall upper bound: about 10 / 13 missed positive winners from the C audit
```

The exact realized return may be lower than the recall upper bound because execution capacity, portfolio gates, and label mapping still constrain deployment.

## Acceptance Criteria

1. A new `phase12e_topn_candidate_window` selector mode exists in live candidate-building code and is opt-in.
2. The new mode selects top15 ranked rows for daily discovery and retains symbols for 3 trading days through the existing candidate-window lock path.
3. The backfill script can generate selector artifacts for `phase12e_topn_candidate_window`.
4. Tests prove top15 selection includes ranked WATCH candidates as candidate supply without changing legacy top3 ACTIONABLE behavior.
5. Tests prove retained symbols remain active inside the 3 trading day window.
6. Coverage audit is rerun for the new mode and reports improved missed-positive recall versus `current_cluster`.
7. Percent-sizing comparison is rerun using the same `top3_15pct` model and reports the new mode against original Phase12E and current dynamic.
8. Production defaults remain unchanged.

## Open Follow-Up

Scoring/catalyst work is a separate phase. Rank-43/rank-63 outliers that never enter top15 within the 3 trading day window must be recorded as scoring misses, not solved by widening the primary selector net.
