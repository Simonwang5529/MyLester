# Phase13 Candidate Forward Attribution

- available: `True`
- candidate_count: `2221`
- priced_candidate_count: `2095`
- coverage_rate: `0.943269`
- benchmark: `QQQ`
- interpretation: `chosen candidates outperformed rejected candidates on the primary forward horizon`

## Selected vs Rejected

| horizon | chosen avg | rejected avg | spread | chosen n | rejected n |
|---|---:|---:|---:|---:|---:|
| 1d | 0.015517 | -0.000422 | 0.015939 | 96 | 1999 |
| 3d | 0.038562 | 0.008402 | 0.03016 | 86 | 1878 |
| 5d | 0.060129 | 0.023392 | 0.036737 | 80 | 1753 |
| 10d | 0.095473 | -0.009526 | 0.104999 | 66 | 1498 |

## momentum_52w_signal

| bucket | count | avg 3d | avg 5d | avg alpha 5d | win 5d |
|---|---:|---:|---:|---:|---:|
| junk | 774 | 0.011977 | 0.013126 | -0.006345 | 0.510417 |
| neutral | 683 | 0.012672 | 0.028131 | 0.020456 | 0.525876 |
| strong_momentum | 638 | 0.003489 | 0.035844 | 0.03147 | 0.532028 |

## momentum_52w_adjustment

| bucket | count | avg 3d | avg 5d | avg alpha 5d | win 5d |
|---|---:|---:|---:|---:|---:|
| penalty_negative | 774 | 0.011977 | 0.013126 | -0.006345 | 0.510417 |
| neutral_0 | 665 | 0.010221 | 0.027461 | 0.020369 | 0.521515 |
| boost_positive | 656 | 0.006392 | 0.036276 | 0.031215 | 0.536207 |

## gate_outcome

| bucket | count | avg 3d | avg 5d | avg alpha 5d | win 5d |
|---|---:|---:|---:|---:|---:|
| blocked | 1999 | 0.008402 | 0.023392 | 0.012724 | 0.516258 |
| chosen | 96 | 0.038562 | 0.060129 | 0.042132 | 0.65 |

## block_reason

| bucket | count | avg 3d | avg 5d | avg alpha 5d | win 5d |
|---|---:|---:|---:|---:|---:|
| daily_new_buy_cap | 1161 | 0.000354 | 0.001549 | -0.008833 | 0.511401 |
| max_gross_exposure | 609 | 0.012938 | 0.033709 | 0.025467 | 0.512438 |
| max_concurrent_positions | 229 | 0.032891 | 0.084071 | 0.065866 | 0.545852 |
| none | 96 | 0.038562 | 0.060129 | 0.042132 | 0.65 |

## chosen

| bucket | count | avg 3d | avg 5d | avg alpha 5d | win 5d |
|---|---:|---:|---:|---:|---:|
| not_chosen | 1999 | 0.008402 | 0.023392 | 0.012724 | 0.516258 |
| chosen | 96 | 0.038562 | 0.060129 | 0.042132 | 0.65 |
