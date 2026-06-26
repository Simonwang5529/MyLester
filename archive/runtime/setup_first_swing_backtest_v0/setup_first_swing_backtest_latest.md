# Setup-First Lester Swing Backtest v0

Evidence grade: same-pool daily-price setup-policy backtest, not full Lester promotion evidence.

- panel: `/Users/simonwang/Desktop/MYPEICE/runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv`
- universe: `/Users/simonwang/Desktop/MYPEICE/runtime/universe/current_universe.json`
- window: `2024-01-02` -> `latest`
- tier filter: `all`
- holding days: `(5, 10, 21)`
- top_n: `3`

Honest limits: conditional on today's pool; daily price-only setup proxy; no event/news/thesis inputs; no intraday router state; no broker sizing.

## Daily Decision Schedule

- eligible_count: `33`; input_decision_days: `619`

| holding | scheduled_decisions | stride | overlap | arm | total_return | max_drawdown | avg_gross_exposure | verdict | n | mean_diff | raw_iid_verdict | raw_n |
|---|---:|---:|---|---|---:|---:|---:|---|---:|---:|---|---:|
| holding_5d | 619 | 1 | True | equal_weight_hold | 6.1825453636 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_5d | 619 | 1 | True | daily_momentum_topn | 3.1749016702 | -0.2434405833 | 0.440664 | overlapping_window_not_independent | 122 |  | powered_win | 614 |
| holding_5d | 619 | 1 | True | setup_first_topn | 3.093854417 | -0.1878076368 | 0.419119 | overlapping_window_not_independent | 122 |  | powered_win | 614 |
| holding_10d | 619 | 1 | True | equal_weight_hold | 6.1825453636 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_10d | 619 | 1 | True | daily_momentum_topn | 3.4249321554 | -0.2409872674 | 0.416359 | overlapping_window_not_independent | 60 |  | powered_win | 609 |
| holding_10d | 619 | 1 | True | setup_first_topn | 3.1454482875 | -0.1673823609 | 0.412553 | overlapping_window_not_independent | 60 |  | powered_win | 609 |
| holding_21d | 619 | 1 | True | equal_weight_hold | 6.1825453636 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_21d | 619 | 1 | True | daily_momentum_topn | 3.313737242 | -0.1826990857 | 0.419962 | overlapping_window_not_independent | 28 |  | powered_win | 598 |
| holding_21d | 619 | 1 | True | setup_first_topn | 3.4362688221 | -0.146828977 | 0.393888 | overlapping_window_not_independent | 28 |  | powered_win | 598 |

## True Weekly Decision Schedule

- eligible_count: `33`; input_decision_days: `619`

| holding | scheduled_decisions | stride | overlap | arm | total_return | max_drawdown | avg_gross_exposure | verdict | n | mean_diff | raw_iid_verdict | raw_n |
|---|---:|---:|---|---|---:|---:|---:|---|---:|---:|---|---:|
| holding_5d | 124 | 5 | False | equal_weight_hold | 5.8614337388 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_5d | 124 | 5 | False | daily_momentum_topn | 3.0090929095 | -0.2864481271 | 0.49365 | powered_no_edge | 123 | 0.0098434758 |  |  |
| holding_5d | 124 | 5 | False | setup_first_topn | 2.9773330007 | -0.1907214374 | 0.412683 | powered_no_edge | 123 | 0.0096013196 |  |  |
| holding_10d | 124 | 5 | True | equal_weight_hold | 5.8614337388 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_10d | 124 | 5 | True | daily_momentum_topn | 3.3691102053 | -0.250981798 | 0.415253 | overlapping_window_not_independent | 61 |  | powered_win | 122 |
| holding_10d | 124 | 5 | True | setup_first_topn | 3.4099095039 | -0.1500479101 | 0.376551 | overlapping_window_not_independent | 61 |  | powered_win | 122 |
| holding_21d | 124 | 5 | True | equal_weight_hold | 5.8614337388 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_21d | 124 | 5 | True | daily_momentum_topn | 3.3894774968 | -0.2019727026 | 0.419686 | overlapping_window_not_independent | 28 |  | powered_win | 120 |
| holding_21d | 124 | 5 | True | setup_first_topn | 4.0860986267 | -0.1365850393 | 0.344889 | overlapping_window_not_independent | 28 |  | powered_win | 120 |

## Non-Overlapping Decision Schedule

- eligible_count: `33`; input_decision_days: `619`

| holding | scheduled_decisions | stride | overlap | arm | total_return | max_drawdown | avg_gross_exposure | verdict | n | mean_diff | raw_iid_verdict | raw_n |
|---|---:|---:|---|---|---:|---:|---:|---|---:|---:|---|---:|
| holding_5d | 124 | 5 | False | equal_weight_hold | 5.8614337388 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_5d | 124 | 5 | False | daily_momentum_topn | 3.0090929095 | -0.2864481271 | 0.49365 | powered_no_edge | 123 | 0.0098434758 |  |  |
| holding_5d | 124 | 5 | False | setup_first_topn | 2.9773330007 | -0.1907214374 | 0.412683 | powered_no_edge | 123 | 0.0096013196 |  |  |
| holding_10d | 62 | 10 | False | equal_weight_hold | 5.545141379 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_10d | 62 | 10 | False | daily_momentum_topn | 3.0155243975 | -0.253329 | 0.478943 | powered_no_edge | 61 | 0.0186522282 |  |  |
| holding_10d | 62 | 10 | False | setup_first_topn | 4.6918107785 | -0.1210708471 | 0.331694 | powered_win | 61 | 0.0461323328 |  |  |
| holding_21d | 30 | 21 | False | equal_weight_hold | 5.7866100399 | -0.4150359639 |  | benchmark |  |  |  |  |
| holding_21d | 30 | 21 | False | daily_momentum_topn | 2.711007709 | -0.3100430295 | 0.506628 | underpowered | 29 |  |  |  |
| holding_21d | 30 | 21 | False | setup_first_topn | 1.8247306001 | -0.3253255252 | 0.63436 | underpowered | 29 |  |  |  |

