# Phase13 PIT Universe Feasibility Audit

> Observation-only inventory. This does not measure alpha and does not promote an execution rule.

## Verdict

- status: `PIT_SOURCE_AVAILABLE_BUT_NOT_POWERED`
- recommended_next_step: `do_not_run_powered_null_yet`
- reason: Best PIT source has 32 unique days, below the shortest required horizon gate of 120 days.

## Best Source

- source_root: `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/20260505_around10_to_20260616_30m_vwap_only_richinputs/daily_selector_artifacts`
- unique_day_count: `32`
- snapshot_count: `448`
- date_range: `2026-05-01` -> `2026-06-16`
- avg_candidate_count: `72.06`
- active_factor_value_row_rate: `1.0`
- leader_filter_status_row_rate: `0.0`

## Horizon Gates

| horizon | required PIT days | min effective n |
|---:|---:|---:|
| 5 | 120 | 20.0 |
| 10 | 220 | 20.0 |
| 21 | 440 | 20.0 |

## Source Groups

| days | snapshots | date range | avg candidates | active factor rate | source |
|---:|---:|---|---:|---:|---|
| 32 | 448 | 2026-05-01 -> 2026-06-16 | 72.06 | 1.0 | `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/20260505_around10_to_20260616_30m_vwap_only_richinputs/daily_selector_artifacts` |
| 32 | 417 | 2026-05-01 -> 2026-06-16 | 72.15 | 0.004487 | `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/inputs/phase13_dense_to_20260616/daily_selector_artifacts` |
| 32 | 32 | 2026-05-01 -> 2026-06-16 | 72.16 | 0.004331 | `/Users/simonwang/Desktop/MYPEICE/runtime/shadow_live/phase13_combined_20260501_20260616/daily_selector_artifacts` |
| 30 | 420 | 2026-05-01 -> 2026-06-12 | 72.02 | 0.0 | `/Users/simonwang/Desktop/MYPEICE/runtime/shadow_live/phase13_current_cluster_backfill_20260501_20260612_refreshed/daily_selector_artifacts` |
| 10 | 201 | 2026-06-12 -> 2026-06-22 | 72.57 | 0.070616 | `/Users/simonwang/Desktop/MYPEICE/runtime/shadow_live/phase13/daily_selector_artifacts` |

## Evidence Grade

- grade: `feasibility_only_not_edge_evidence`
- promotion_status: `promotes_nothing`
- source_contract: `point_in_time_candidate_snapshot_inventory`
- limitations:
  - `does_not_measure_forward_alpha`
  - `does_not_use_current_pool_as_historical_universe`
  - `derived_attribution_datasets_are_rejected_as_universe_sources`
  - `requires separate forward-return panel after PIT universe is chosen`
