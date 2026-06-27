# Eligible Top3 Equal Weight v1 — Design

## Goal

Replace rank-position sizing (lanes, 50/30/20-style lane weights, confidence-band
multipliers) with a single allocation policy: **trade the eligible cluster only,
Top3 equal weight within it**.

Evidence basis: Phase 7.5 ranking causality FAIL (negative rank IC, non-monotonic
score decay), PIT same-universe control (rank1 degraded post-repair), while
selected-vs-nonselected spread stays positive — the deployable unit is the
eligible set, not the order within it.

## Policy

- `allocation_policy = "eligible_top3_equal_weight_v1"`
- `sizing_basis = "equal_weight_after_eligibility"`
- `score_used_for = "eligibility_ordering_only"`

## Rules

1. `_is_deployable` is preserved unchanged as the eligibility/cluster gate
   (deploy decisions, capital status, validate-first thresholds).
2. Eligible candidates are built with existing deployability rules and
   thresholds; score is used only to order candidates for truncation.
3. Select at most the first 3 eligible candidates.
4. Equal target per selected name: `target = min(risk_budget / n, per_position_cap)`
   with `n = len(selected)`; `risk_budget` = min(cash, equity × monthly_deploy_pct).
   `min_alloc_dollars` dust guard retained. Empty cluster → no positions.
5. Removed from active use: `_construction_lane`, `lane_weights`,
   `lane_budget_multiplier`, `_blended_weights`, confidence sizing multipliers
   (`_compute_sizing_confidence` bands), and all 50/30/20 allocation logic.
6. Output contract stays stable for dashboard/API (`lane` reports `"top3"`,
   `lane_budget_multiplier` reports `1.0`, per-row payload keys unchanged), with
   the three audit fields above added at top level and in `allocation_profile`.
7. `paper_execution_simulator.py` drops `diagnostic_50_30_20_weight` /
   `diagnostic_allocation_policy`; active policy label aligned to
   `eligible_top3_equal_weight_v1`.
8. `constructive_small_probe` plumbing kept, off by default; probe appendees are
   observation-sized (`constructive_probe_multiplier × equal share`), never
   conviction-sized.

## Non-goals

- No new module; public interfaces (`build_active_portfolio_construction`,
  `construction_candidate_pool_size`) unchanged.
- Replay scripts (phase12e etc.) untouched — historical audits stay comparable.

## Tests

- Unequal scores among selected names → equal targets.
- Changing confidence inputs (flow/evidence) → unchanged targets.
- Changing risk bucket → unchanged targets unless deployability changes.
- 50/30/20 fields absent from shadow simulator output.
- Empty eligible set → no positions.
- 1/2/3 eligible names → `risk_budget / n` each (subject to caps).
