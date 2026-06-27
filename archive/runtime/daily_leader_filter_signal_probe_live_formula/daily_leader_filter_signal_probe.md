# Daily Leader Filter Signal Probe

> Signal-only daily OHLCV probe. This is not Lester same-pipeline execution evidence.

## Verdict

- primary_verdict: `INSUFFICIENT_POWER`
- primary_horizon: `21`
- row_count: `8285`
- start_date: `2026-01-02`
- end_date: ``

## Evidence Grade

- grade: `low_grade_hypothesis_generation`
- promotion_status: `promotes_nothing`
- source_contract: `daily_ohlcv_live_formula_signal_only_panel`
- claim_scope: `daily_close_leader_filter_formula_probe_not_lester_execution_alpha`
- limitations:
  - `not_same_pipeline_as_lester_30m_shadow`
  - `no_orb_vwap_or_selection_trace`
  - `current_pool_survivorship_possible`
  - `daily_close_signal_assumes_features_known_at_as_of_close`
  - `uses_daily_close_quote_proxy_not_intraday_snapshot_quote`
  - `uses_raw_relative_strength_score_not_api_adjusted_rs_percentile`
  - `requires same-pipeline forward capture before execution promotion`

## Instrumentation

- pass_fail_row_count: `8285`
- status_counts: `{'fail': 7475, 'pass': 810}`

## Horizon Summary

| horizon | verdict | coverage | pass-fail spread | score IC | topN spread | effective n |
|---:|---|---:|---:|---:|---:|---:|
| 5 | INSUFFICIENT_POWER | 0.955944 | -0.006240 | 0.011295 | -0.005203 | 17.166667 |
| 10 | INSUFFICIENT_POWER | 0.911889 | 0.000923 | 0.032929 | -0.005149 | 8.909091 |
| 21 | INSUFFICIENT_POWER | 0.814967 | 0.004363 | 0.060113 | -0.005534 | 3.954545 |
