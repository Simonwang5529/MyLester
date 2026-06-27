# Tier Attribution Summary

Final verdict: `TIER_DEFINITION_NOT_IDENTIFIABLE`
TIER_1 sample count: 568
Inferred required components: flow, rs, momentum, event
Component identifiable: False

## Remove-One Audit
| Variant | N | 3D alpha | Hit rate | MFE | MAE | Alpha delta |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 568 | 0.23% | 41.48% | 9.99% | -8.41% |  |
| without_flow | 592 | 0.05% | 41.39% | 9.70% | -8.35% | -0.17% |
| without_rs | 562 | 0.27% | 41.99% | 9.86% | -8.21% | 0.04% |
| without_momentum | 681 | 0.37% | 43.03% | 9.56% | -7.76% | 0.14% |
| without_event | 2212 | 1.31% | 49.23% | 11.72% | -7.80% | 1.08% |
| without_catalyst | 542 | 0.24% | 41.51% | 10.00% | -8.39% | 0.01% |

## Rebuild Hypothesis
- Rename current TIER_1 to `TIER_1_CONFLUENCE`.
- Negative/noise components: event
- Positive required components: none

This audit explains why TIER_1 underperformed TIER_2; it does not tune thresholds.
