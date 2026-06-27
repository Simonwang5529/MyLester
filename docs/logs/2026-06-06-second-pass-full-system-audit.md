# MYPEICE Second-Pass Full-System Audit

Generated at: 2026-06-06 EDT

## Scope

This audit focused on whether the recently added engines are truly wired into the production workflow rather than only existing as isolated modules or dashboard payload fields.

Primary inspection targets:

- `src/mypeice/api/main.py`
- `src/mypeice/agents/investment/weekly_plan.py`
- `src/mypeice/agents/investment/factor_registry.py`
- `src/mypeice/agents/investment/regime_router.py`
- `src/mypeice/agents/investment/experience_replay.py`
- `src/mypeice/agents/investment/agent_advice_ledger.py`

## What Was Confirmed

The end-to-end production chain is now materially richer than the earlier architecture:

- `weekly_plan.generate(...)` does persist experience replay rows.
- active-profit opportunities do receive capital-flow, intraday, style-rotation, and relative-strength gating before ranking.
- `factor_registry`, `regime_router`, and `experience_replay` are all called from the active-profit path rather than living as disconnected utilities.
- `broker_sync_analysis` still remains the strongest complete loop because it includes broker state, weekly plan, entry timing, world-model recording, and advice-ledger recording.

## Findings

### Fixed in this pass

1. `/investment/weekly-plan` was recording itself as `daily_plan` instead of `weekly_plan`.

   Why it mattered:

   - source labels feed later audit, replay segmentation, and attribution slicing;
   - this made weekly-plan traffic indistinguishable from lightweight daily-plan traffic.

   Fix:

   - route source corrected in `src/mypeice/api/main.py`.

2. `broker_sync_analysis` was generating the plan with the default `weekly_plan` source even though downstream recorder and ledger rows were labeled `broker_sync_analysis`.

   Why it mattered:

   - the same run could end up split across multiple source buckets;
   - experience replay rows from sync-analysis would be misclassified.

   Fix:

   - `weekly_plan_service.generate(..., plan_source="broker_sync_analysis")` is now explicit.

3. `active_opportunity_factors()` was reading `experience_replay_probe["decision"]` as if it were a scalar.

   Why it mattered:

   - replay-aware factor snapshots silently degraded to a neutral `experience_score`;
   - the factor registry could show a cleaner integration than the underlying values actually supported.

   Fix:

   - factor extraction now derives replay influence from the decision payload or the replay-shadow score when present.

### Still important after this pass

1. `experience_replay` and `regime_router` remain mostly shadow layers, not true ranking owners.

   Evidence:

   - the weekly-plan loop computes `active_ranking_score`, then attaches replay shadow, then attaches router shadow;
   - final sorting still uses the pre-shadow `active_ranking_score`.

   Practical implication:

   - these engines are currently better described as audit/enrichment layers than as production ranking engines.

2. `weekly_plan.py` is still the dominant integration choke point.

   Evidence:

   - scoring, gating, shadow-learning attachment, factor persistence, candidate-funnel assembly, action construction, journal writes, and replay writes all still converge there.

   Practical implication:

   - future additions should continue to move logic into structured upstream services instead of making `weekly_plan` broader.

3. Repo-wide lint hygiene is still weak relative to the current architecture complexity.

   Evidence:

   - full `pytest` is healthy, but repo-wide `ruff check src tests` still reports a large historical backlog.

   Practical implication:

   - correctness is currently protected more by tests than by static hygiene;
   - that is workable, but it raises maintenance cost as the engine graph grows.

## Changes Made

- fixed source labeling for `/investment/weekly-plan`
- fixed source labeling propagation for `broker_sync_analysis`
- corrected replay-score extraction in factor snapshots
- added regression coverage in:
  - `tests/test_weekly_plan_api.py`
  - `tests/test_factor_registry.py`

## Validation

- targeted regression set passed
- full repo test suite passed after the fixes

## Recommended Next Audit

The next high-value check should be narrower and more ruthless:

1. decide whether `experience_replay` should stay shadow-only or actually change ranking,
2. decide whether `regime_router` is only an audit lens or a real deployment allocator,
3. make that decision explicit in both payload schema and dashboard labels,
4. avoid a half-state where the system appears learning-aware but still ranks almost entirely on pre-shadow scores.
