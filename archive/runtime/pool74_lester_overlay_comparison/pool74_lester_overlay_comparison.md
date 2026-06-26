# Lester Overlay vs Pool Buy-Hold

- window: `2026-04-30` -> `2026-06-16`
- common days: `33`

| strategy | total_return | max_drawdown | return_over_maxdd | annualized_vol | worst_1d | worst_5d | exposure_day_pct |
|---|---:|---:|---:|---:|---:|---:|---:|
| pool_equal_weight_buy_hold | 0.1665960183 | -0.1805568737 | 0.9226789036 | 0.6393874929 | -0.0971617462 | -0.15890426719449657 | 1.0 |
| lester_current_baseline | 0.0786337944 | -0.0891136837 | 0.8823986525 | 0.3687006286 | -0.059648416 | -0.05271812989486957 | 0.9090909091 |

## Lester Minus Buy-Hold

| metric | delta |
|---|---:|
| total_return | -0.0879622239 |
| max_drawdown | 0.09144319 |
| return_over_maxdd | -0.0402802511 |
| annualized_vol | -0.2706868643 |
| worst_1d | 0.0375133302 |
| worst_5d | 0.1061861373 |
| exposure_day_pct | -0.0909090909 |

## Guardrail

Conditional comparison on the declared AI infrastructure pool and existing Lester replay. Use for timing/risk-overlay evidence, not unbiased broad-market alpha claims.
