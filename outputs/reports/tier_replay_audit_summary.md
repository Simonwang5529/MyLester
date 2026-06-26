# Tier Replay Audit Summary

Final verdict: `TIER_POLICY_FAIL`
Input rows: 10371
Labeled rows: 10371

## Gate Results
- Tier monotonicity passed metrics: 0 / 3
- Permission tail loss non-degrading: False

## Tier Buckets
| Tier | N | 3D alpha | Hit rate | MFE | MAE |
|---|---:|---:|---:|---:|---:|
| TIER_4_NOISE | 6305 | 0.50% | 49.45% | 6.99% | -5.62% |
| TIER_2_DAILY_TRADE | 3036 | 1.10% | 51.48% | 9.69% | -6.53% |
| TIER_1_SIGNIFICANT | 568 | 0.23% | 42.08% | 10.05% | -8.38% |
| TIER_0_SYSTEMIC_PULLBACK | 462 | 2.30% | 59.96% | 12.16% | -6.15% |

## Permission Buckets
| Permission | N | 3D alpha | Hit rate | Tail loss p10 | Worst return |
|---|---:|---:|---:|---:|---:|
| MICRO | 357 | 1.78% | 56.58% | -18.25% | -21.26% |
| SMALL | 3036 | 1.10% | 51.48% | -16.13% | -65.23% |
| NORMAL | 562 | 0.92% | 46.98% | -18.88% | -29.06% |
| LARGE | 111 | 0.36% | 45.05% | -11.70% | -15.00% |

## Mode Separation
| Mode | N | 3D alpha | Hit rate | MFE | MAE |
|---|---:|---:|---:|---:|---:|
| DAILY_ACTIVE_PROFIT | 9341 | 0.69% | 50.11% | 7.86% | -5.91% |
| SIGNIFICANT_OPPORTUNITY | 568 | 0.23% | 42.08% | 10.05% | -8.38% |
| SYSTEMIC_PULLBACK | 462 | 2.30% | 59.96% | 12.16% | -6.15% |

## TopN Dilution
| Mode | Top1 3D | Top3 3D | Top5 3D | Top1 beats Top3 |
|---|---:|---:|---:|---:|
| DAILY_ACTIVE_PROFIT | 0.95% | 1.13% | 1.12% | False |
| SIGNIFICANT_OPPORTUNITY | 1.48% | 1.00% | 0.51% | True |
| SYSTEMIC_PULLBACK | 8.87% | 3.21% | 2.44% | True |

This audit validates capital allocation policy, not stock selection quality.
