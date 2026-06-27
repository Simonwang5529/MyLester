# 2026-06-07 Factor Registry Unification Pass

## Objective

Reduce the number of parallel ranking inputs by making downstream ranking read a
single canonical factor snapshot instead of re-implementing fallback logic from:

- `active_factor_values`
- `pattern_expectation`
- `regime_router_shadow`
- `evidence_profile`
- `capital_flow`

## What Changed

- Added `canonical_active_factor_values(...)` in
  `src/mypeice/agents/investment/factor_registry.py`
- Canonicalization now:
  - starts from `active_opportunity_factors(...)`
  - overlays existing `active_factor_values`
  - folds shadow fields like `pattern_expectation_score`,
    `pattern_confidence`, and `regime_fit_score` into the same map
  - fills standard factor names for confirmation / predictive / liquidity /
    event-quality style fields

- Updated `score_active_opportunity(...)` to use the canonical factor map.
- Updated `weekly_plan` ranking layers to read canonical factors first instead
  of maintaining their own row-level fallback trees.

## Validation

- `PYTHONPATH=src .venv/bin/pytest tests/test_factor_registry.py tests/test_weekly_plan.py tests/test_portfolio_construction.py tests/test_weekly_plan_api.py -q`
  - `66 passed`
- `PYTHONPATH=src:scripts .venv/bin/pytest tests/test_production_workflow_replay_policy.py -q`
  - `37 passed`
- `py_compile`
  - passed

## Status

This pass meaningfully improved unification, but it is not the final state yet.

### Improved

- ranking layers now consume a single canonical factor snapshot
- scoring logic no longer duplicates as much fallback logic across modules
- replay rows already benefit because ranking reads the same canonicalized map

### Remaining gaps

- pattern/context fields still exist as first-class side payloads for audit
- some non-ranking logic still reads raw row fields directly for diagnostics
- storage/history is unified at the snapshot level, but not every diagnostic consumer has been migrated to read only registry snapshots

## Conclusion

This pass moved the system from "half unified" to "ranking and replay both build
their factor inputs through the same factor-registry module". The remaining work
is mostly around diagnostic consumers and reducing leftover raw-field reads, not
the main ranking path anymore.
