# Phase13 Selection Attribution

> Warning: attribution-only, promotes nothing.

## Coverage

- snapshot_count: `417`
- snapshot_candidate_count: `30086`
- selection_trace_count: `28088`
- daily_panel_row_count: `45283`
- candidate_dataset_row_count: `30086`
- selected_for_buy_count: `11`
- eligible_but_not_bought_count: `335`
- basket_insufficient_history_count: `0`

## Outcome Buckets

| bucket | count |
|---|---:|
| hard_stop_loser | 3 |
| rejected_other | 29999 |
| rejected_winner | 76 |
| selected_big_winner | 2 |
| selected_open_unknown | 2 |
| selected_positive | 4 |

## Winner vs Loser

| metric | value |
|---|---:|
| selected_big_winner_count | 2 |
| hard_stop_loser_count | 3 |
| selected_big_winner_avg_score | 100 |
| hard_stop_loser_avg_score | 84.468467 |
| selected_big_winner_avg_rank | 1 |
| hard_stop_loser_avg_rank | 2.333333 |
| score_spread_big_winner_minus_hard_stop | 15.531533 |
| rank_spread_big_winner_minus_hard_stop | 1.333333 |

## Selected vs Rejected

| metric | value |
|---|---:|
| executed_winner_count | 2 |
| eligible_rejected_count | 335 |
| rejected_winner_count | 76 |
| raw_rejected_winner_count | 75 |
| alpha_rejected_winner_count | 76 |
| executed_winner_avg_score | 100 |
| rejected_winner_avg_score | 92.790012 |
| executed_winner_avg_rank | 1 |
| rejected_winner_avg_rank | 1.710526 |
| executed_winners_outrank_rejected_winners | true |

## Setup Family

- interpretation: `observation_only_not_execution_rule`

| family | candidates | selected | eligible rejected | hard stops | rejected winners | avg 10d QQQ alpha | avg stop distance |
|---|---:|---:|---:|---:|---:|---:|---:|
| extended_momentum_risk | 361 | 5 | 168 | 2 | 55 | 0.064687 | 0.188453 |
| momentum_breakout | 59 | 0 | 0 | 0 | 0 |  | 0.045 |
| theme_rotation | 975 | 0 | 0 | 0 | 0 | 0.011972 | 0.078445 |
| unclassified | 28691 | 6 | 167 | 1 | 21 | 0.034419 | 0.064075 |

## Correlation Basket

- correlated_selected_rows: `0`
- correlated_hard_stop_count: `0`
- avg_pairwise_corr_hard_stop_basket: ``
- hard_stop_pnl_capture_rate: `0`
- theme_risk_dominates: `False`
- basket_insufficient_history_count: `0`

## Final Verdict

- verdict: `INSUFFICIENT_SAMPLE`
- sample_sufficient: `False`
- selected_big_winner_count: `2`
- hard_stop_loser_count: `3`
- min_selected_big_winner_count: `5`
- min_hard_stop_loser_count: `5`
- has_material_winner_loser_edge: `True`
- executed_winners_outrank_rejected_winners: `True`
- theme_risk_dominates: `False`

Warning: attribution-only, promotes nothing.
