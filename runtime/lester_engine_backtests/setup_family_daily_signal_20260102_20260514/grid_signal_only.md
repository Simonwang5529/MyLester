# Phase13 Selection Edge Validation Grid

> Warning: attribution-only, promotes nothing.

## Evidence Grade

- grade: `hypothesis_generation_lowest_grade_daily_signal_only`
- promotion_status: `promotes_nothing_do_not_use_for_execution_weighting`
- source_contract: `signal_only_full_agent_replay_daily_panel_not_execution_replay`
- claim_scope: `adjacent_full_agent_replay_scorer_signal_probe_not_lester_phase13_selector_score_validation`
- limitations:
  - `not_same_pipeline_replay`
  - `no_30m_vwap_or_orb_execution_path`
  - `no_selected_vs_rejected_selection_trace`
  - `score_is_full_agent_replay_ranking_score_not_lester_selection_score_v2_or_short_horizon_score`
  - `per_family_readings_are_tail_risk_hypotheses_not_findings_and_must_be_read_with_effective_n`
  - `survivorship_pool74_2026_selected_pool_applied_to_jan_may_forward_returns`

## Verdict

- verdict: `DIRECTIONAL_SIGNAL_INSUFFICIENT_POWER`
- n_days: `92`
- effective_n: `4.181818`
- mean_rho_day: `0.060396`
- newey_west_p: `0.128077`
- quantile_monotone: `True`
- forward_coverage_sufficient: `True`
- forward_coverage_ratio: `1`

## Primary Cell

- predictor: `score`
- population: `full`
- horizon: `21`
- outcome: `fwd_21d_alpha_vs_qqq`
- snapshot_ic_count: `92`
- daily_ic_count: `92`
- newey_west_lag: `21`
- top_minus_bottom_median: `0.01231`
- monotonicity_rho: `0.4`

## Power

- hard_min_days: `10`
- min_effective_n: `20`
- power_lever: More trading days via longer same-pipeline tier1 windows; changing metrics does not fix low effective N.
- eligible_panel: evaluated

## Forward Coverage

| horizon | outcome | status | rows | computable rows | coverage | as-of days | computable days | truncated start | truncated end | panel end |
|---:|---|---|---:|---:|---:|---:|---:|---|---|---|
| 3 | fwd_3d_alpha_vs_qqq | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 3 | fwd_3d_return | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 5 | fwd_5d_alpha_vs_qqq | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 5 | fwd_5d_return | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 10 | fwd_10d_alpha_vs_qqq | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 10 | fwd_10d_return | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 21 | fwd_21d_alpha_vs_qqq | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |
| 21 | fwd_21d_return | evaluated | 3864 | 3864 | 1 | 92 | 92 |  |  | 2026-06-16 |

## Layer Panels

> Secondary descriptive screen over selector components; does not prove causal edge.
> Outcome: `fwd_21d_alpha_vs_qqq`.

### Categorical Layers

| feature | status | aggregation | ranking metric | best group | worst group | daily mean spread | eligible groups |
|---|---|---|---|---|---|---:|---:|
| first_cluster_flag | not_evaluated_min_group_n | daily_mean_by_as_of | daily_mean_outcome |  |  |  | 0 |
| entry_state | not_evaluated_min_group_n | daily_mean_by_as_of | daily_mean_outcome |  |  |  | 0 |
| risk_bucket | not_evaluated_min_group_n | daily_mean_by_as_of | daily_mean_outcome |  |  |  | 0 |
| setup_family | evaluated | daily_mean_by_as_of | daily_mean_outcome | theme_rotation | momentum_breakout | 0.146387 | 4 |
| raw_signal_source | not_evaluated_min_group_n | daily_mean_by_as_of | daily_mean_outcome |  |  |  | 0 |
| terminal_stage | not_evaluated_min_group_n | daily_mean_by_as_of | daily_mean_outcome |  |  |  | 0 |
| terminal_disposition | not_evaluated_min_group_n | daily_mean_by_as_of | daily_mean_outcome |  |  |  | 0 |

### Setup Family Groups

| family | rows | days | effective n | daily mean alpha | daily median alpha | pooled median alpha | hit rate |
|---|---:|---:|---:|---:|---:|---:|---:|
| extended_momentum_risk | 940 | 91 | 4.136364 | 0.014089 | 0.00027 | -0.02584 | 0.453191 |
| momentum_breakout | 105 | 51 | 2.318182 | -0.030934 | -0.086406 | -0.086406 | 0.304762 |
| theme_rotation | 100 | 59 | 2.681818 | 0.115453 | 0.035715 | 0.020409 | 0.57 |
| unclassified | 2719 | 92 | 4.181818 | -0.009108 | -0.000071 | -0.030506 | 0.420743 |

### Continuous Layers

| feature | eval population | status | daily ICs | mean rho | NW p | effective n | full zero rate |
|---|---|---|---:|---:|---:|---:|---:|
| setup_quality_score | classified_setup_family | evaluated | 57 | 0.078476 | 0.091988 | 2.590909 | 0.703675 |
| stop_distance_pct | full | not_evaluated_min_cross_section | 0 |  |  | 0 |  |
| correlated_open_position_count | full | not_evaluated_min_cross_section | 0 |  |  | 0 |  |
| same_day_correlated_selected_count | full | not_evaluated_min_cross_section | 0 |  |  | 0 |  |
| same_day_correlated_top_eligible_count | full | not_evaluated_min_cross_section | 0 |  |  | 0 |  |

## Matched Horizon Diagnostics

> Splits setup families into 10d full, 10d+21d matched, and 10d-only/no-21d slices. Directional patterns are hypotheses, not findings.
> Status: `evaluated`. Newey-West lag: `21`.

| family | segment | rows | days | as-of start | as-of end | 10d daily mean alpha | 21d daily mean alpha | effective n | flags |
|---|---|---:|---:|---|---|---:|---:|---:|---|
| extended_momentum_risk | 10d_full | 940 | 91 | 2026-01-02 | 2026-05-14 | 0.000406 |  | 4.136364 |  |
| extended_momentum_risk | 10d_21d_matched | 940 | 91 | 2026-01-02 | 2026-05-14 | 0.000406 | 0.014089 | 4.136364 | regime_confounded_early_subset, directional_hypothesis_not_finding |
| extended_momentum_risk | 10d_only_no21d | 0 | 0 |  |  |  |  | 0 |  |
| momentum_breakout | 10d_full | 105 | 51 | 2026-01-02 | 2026-05-14 | -0.040413 |  | 2.318182 |  |
| momentum_breakout | 10d_21d_matched | 105 | 51 | 2026-01-02 | 2026-05-14 | -0.040413 | -0.030934 | 2.318182 | regime_confounded_early_subset, directional_hypothesis_not_finding |
| momentum_breakout | 10d_only_no21d | 0 | 0 |  |  |  |  | 0 |  |
| theme_rotation | 10d_full | 100 | 59 | 2026-01-02 | 2026-05-12 | 0.027033 |  | 2.681818 |  |
| theme_rotation | 10d_21d_matched | 100 | 59 | 2026-01-02 | 2026-05-12 | 0.027033 | 0.115453 | 2.681818 | regime_confounded_early_subset, directional_hypothesis_not_finding |
| theme_rotation | 10d_only_no21d | 0 | 0 |  |  |  |  | 0 |  |
| unclassified | 10d_full | 2719 | 92 | 2026-01-02 | 2026-05-14 | -0.009292 |  | 4.181818 |  |
| unclassified | 10d_21d_matched | 2719 | 92 | 2026-01-02 | 2026-05-14 | -0.009292 | -0.009108 | 4.181818 | regime_confounded_early_subset, directional_hypothesis_not_finding |
| unclassified | 10d_only_no21d | 0 | 0 |  |  |  |  | 0 |  |

## Grid

| predictor | population | horizon | outcome | status | daily ICs | mean rho | NW p | effective n |
|---|---|---:|---|---|---:|---:|---:|---:|
| score | full | 3 | fwd_3d_alpha_vs_qqq | evaluated | 92 | 0.014317 | 0.598142 | 23 |
| score | full | 3 | fwd_3d_return | evaluated | 92 | 0.014317 | 0.598142 | 23 |
| score | full | 5 | fwd_5d_alpha_vs_qqq | evaluated | 92 | 0.002909 | 0.914715 | 15.333333 |
| score | full | 5 | fwd_5d_return | evaluated | 92 | 0.002909 | 0.914715 | 15.333333 |
| score | full | 10 | fwd_10d_alpha_vs_qqq | evaluated | 92 | 0.048222 | 0.213137 | 8.363636 |
| score | full | 10 | fwd_10d_return | evaluated | 92 | 0.048222 | 0.213137 | 8.363636 |
| score | full | 21 | fwd_21d_alpha_vs_qqq | evaluated | 92 | 0.060396 | 0.128077 | 4.181818 |
| score | full | 21 | fwd_21d_return | evaluated | 92 | 0.060396 | 0.128077 | 4.181818 |
| score | eligible | 3 | fwd_3d_alpha_vs_qqq | evaluated | 92 | 0.014317 | 0.598142 | 23 |
| score | eligible | 3 | fwd_3d_return | evaluated | 92 | 0.014317 | 0.598142 | 23 |
| score | eligible | 5 | fwd_5d_alpha_vs_qqq | evaluated | 92 | 0.002909 | 0.914715 | 15.333333 |
| score | eligible | 5 | fwd_5d_return | evaluated | 92 | 0.002909 | 0.914715 | 15.333333 |
| score | eligible | 10 | fwd_10d_alpha_vs_qqq | evaluated | 92 | 0.048222 | 0.213137 | 8.363636 |
| score | eligible | 10 | fwd_10d_return | evaluated | 92 | 0.048222 | 0.213137 | 8.363636 |
| score | eligible | 21 | fwd_21d_alpha_vs_qqq | evaluated | 92 | 0.060396 | 0.128077 | 4.181818 |
| score | eligible | 21 | fwd_21d_return | evaluated | 92 | 0.060396 | 0.128077 | 4.181818 |
| rank | full | 3 | fwd_3d_alpha_vs_qqq | evaluated | 92 | -0.014438 | 0.594748 | 23 |
| rank | full | 3 | fwd_3d_return | evaluated | 92 | -0.014438 | 0.594748 | 23 |
| rank | full | 5 | fwd_5d_alpha_vs_qqq | evaluated | 92 | -0.002952 | 0.913319 | 15.333333 |
| rank | full | 5 | fwd_5d_return | evaluated | 92 | -0.002952 | 0.913319 | 15.333333 |
| rank | full | 10 | fwd_10d_alpha_vs_qqq | evaluated | 92 | -0.048342 | 0.211255 | 8.363636 |
| rank | full | 10 | fwd_10d_return | evaluated | 92 | -0.048342 | 0.211255 | 8.363636 |
| rank | full | 21 | fwd_21d_alpha_vs_qqq | evaluated | 92 | -0.060578 | 0.126387 | 4.181818 |
| rank | full | 21 | fwd_21d_return | evaluated | 92 | -0.060578 | 0.126387 | 4.181818 |
| rank | eligible | 3 | fwd_3d_alpha_vs_qqq | evaluated | 92 | -0.014438 | 0.594748 | 23 |
| rank | eligible | 3 | fwd_3d_return | evaluated | 92 | -0.014438 | 0.594748 | 23 |
| rank | eligible | 5 | fwd_5d_alpha_vs_qqq | evaluated | 92 | -0.002952 | 0.913319 | 15.333333 |
| rank | eligible | 5 | fwd_5d_return | evaluated | 92 | -0.002952 | 0.913319 | 15.333333 |
| rank | eligible | 10 | fwd_10d_alpha_vs_qqq | evaluated | 92 | -0.048342 | 0.211255 | 8.363636 |
| rank | eligible | 10 | fwd_10d_return | evaluated | 92 | -0.048342 | 0.211255 | 8.363636 |
| rank | eligible | 21 | fwd_21d_alpha_vs_qqq | evaluated | 92 | -0.060578 | 0.126387 | 4.181818 |
| rank | eligible | 21 | fwd_21d_return | evaluated | 92 | -0.060578 | 0.126387 | 4.181818 |

Warning: attribution-only, promotes nothing.
