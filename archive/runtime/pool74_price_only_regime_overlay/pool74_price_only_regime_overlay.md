# Price-Only Regime Overlay vs Pool Buy-Hold

- window: `2024-01-02` -> `2026-06-16`
- common days: `616`

| strategy | total_return | max_drawdown | return_over_maxdd | annualized_vol | worst_1d | worst_5d | exposure_day_pct |
|---|---:|---:|---:|---:|---:|---:|---:|
| pool_equal_weight_buy_hold | 4.3091302784 | -0.4247260295 | 10.1456703352 | 0.5263446241 | -0.1360342369 | -0.22617033913956763 | 1.0 |
| price_only_regime_cash_overlay | 2.8705958159 | -0.3623161019 | 7.9229043402 | 0.4750924548 | -0.1360342369 | -0.22617033913956763 | 0.9074675325 |

## Overlay Minus Buy-Hold

| metric | delta |
|---|---:|
| total_return | -1.4385344625 |
| max_drawdown | 0.0624099276 |
| return_over_maxdd | -2.222765995 |
| annualized_vol | -0.0512521693 |
| worst_1d | 0.0 |
| worst_5d | 0.0 |
| exposure_day_pct | -0.0925324675 |

## Cash Timing Attribution

- applied_cash_days: `57`
- buy_hold_return_while_overlay_in_cash: `0.3716571119`
- overlay_return_while_in_cash: `0.0`
- interpretation: `cash_missed_upside`

## Regime Conditional Attribution

| applied_regime | periods | buy_hold_return | overlay_return | overlay_minus_buy_hold |
|---|---:|---:|---:|---:|
| risk_on | 359 | 1.2191741039 | 1.2191741039 | 0.0 |
| risk_off | 57 | 0.3716571119 | 0.0 | -0.3716571119 |
| warming_up | 199 | 0.7441605005 | 0.7441605005 | 0.0 |

## Insurance Summary

- up_regime_premium: `0.0`
- down_regime_payout: `-0.3716571119`
- interpretation: `negative_payout_in_down_regime`

## Guardrail

This is price-only regime/cash timing evidence, not full Lester selection evidence.
