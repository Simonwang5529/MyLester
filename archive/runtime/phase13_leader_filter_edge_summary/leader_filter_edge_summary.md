# Phase13 Leader Filter Edge Summary

> Warning: observation-only research artifact; promotes no execution rule.

## Verdict

- primary_horizon: `21`
- primary_verdict: `NOT_EVALUATED_FORWARD_COVERAGE`
- row_count: `30086`
- top_n: `5`

## Evidence Grade

- grade: `observation_only_same_artifact_diagnostic`
- promotion_status: `promotes_nothing`
- source_contract: `phase13_selection_attribution_candidate_dataset`
- claim_scope: `leader_filter_edge_diagnostic_not_execution_alpha`
- limitations:
  - `no_execution_rule_change`
  - `requires_forward_coverage_and_effective_n_gates`
  - `requires same-pipeline forward shadow accumulation before promotion`

## Leader Filter Instrumentation

- rows_with_status: `30086`
- rows_with_status_rate: `1.000000`
- rows_with_score: `30086`
- rows_with_score_rate: `1.000000`
- pass_fail_row_count: `135`
- interpretation: leader pass/fail rows need forward coverage before edge can be evaluated; insufficient_features is a separate instrumentation state, not a fail bucket

| status | rows | days |
|---|---:|---:|
| fail | 37 | 2 |
| insufficient_features | 29951 | 32 |
| pass | 98 | 2 |

| horizon | pass/fail rows | covered pass/fail rows | coverage | pass/fail days | covered days |
|---:|---:|---:|---:|---:|---:|
| 5 | 135 | 0 | 0.000000 | 2 | 0 |
| 10 | 135 | 0 | 0.000000 | 2 | 0 |
| 21 | 135 | 0 | 0.000000 | 2 | 0 |

## Horizon Summary

| horizon | verdict | coverage | pass-fail spread | score IC | topN spread | effective n |
|---:|---|---:|---:|---:|---:|---:|
| 5 | INSUFFICIENT_POWER | 0.824869 |  | 0.015005 |  | 0.000000 |
| 10 | NOT_EVALUATED_FORWARD_COVERAGE | 0.669315 |  | 0.060103 |  | 0.000000 |
| 21 | NOT_EVALUATED_FORWARD_COVERAGE | 0.327096 |  | 0.128829 |  | 0.000000 |

## Setup Family x Leader Filter

| horizon | setup family | leader status | rows | coverage | effective n | daily mean alpha | edge status |
|---:|---|---|---:|---:|---:|---:|---|
| 5 | extended_momentum_risk | insufficient_features | 361 | 0.958449 | 3.333333 | 0.032818 | not_evaluated_low_power |
| 5 | momentum_breakout | pass | 59 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 5 | theme_rotation | insufficient_features | 936 | 0.978632 | 2.333333 | 0.012473 | not_evaluated_low_power |
| 5 | theme_rotation | pass | 39 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 5 | unclassified | fail | 37 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 5 | unclassified | insufficient_features | 28654 | 0.822049 | 4.500000 | 0.012472 | not_evaluated_low_power |
| 10 | extended_momentum_risk | insufficient_features | 361 | 0.955679 | 1.727273 | 0.064687 | not_evaluated_low_power |
| 10 | momentum_breakout | pass | 59 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 10 | theme_rotation | insufficient_features | 936 | 0.946581 | 1.181818 | 0.011972 | not_evaluated_low_power |
| 10 | theme_rotation | pass | 39 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 10 | unclassified | fail | 37 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 10 | unclassified | insufficient_features | 28654 | 0.659803 | 2.000000 | 0.034419 | not_evaluated_forward_coverage |
| 21 | extended_momentum_risk | insufficient_features | 361 | 0.360111 | 0.363636 | -0.025584 | not_evaluated_forward_coverage |
| 21 | momentum_breakout | pass | 59 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 21 | theme_rotation | insufficient_features | 936 | 0.019231 | 0.181818 | 0.216374 | not_evaluated_forward_coverage |
| 21 | theme_rotation | pass | 39 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 21 | unclassified | fail | 37 | 0.000000 | 0.000000 |  | not_evaluated_forward_coverage |
| 21 | unclassified | insufficient_features | 28654 | 0.338277 | 0.500000 | 0.078545 | not_evaluated_forward_coverage |

## TopN Challenger

Leader-filtered TopN is signal-only. It does not change live selection.
