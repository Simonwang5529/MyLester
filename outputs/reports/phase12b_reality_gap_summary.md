# Phase 12B Reality Gap Audit

Final verdict: `PHASE12B_REALITY_GAP_PASS`

## Transaction Cost Stress
| Version | 0bps | 5bps | 10bps | 20bps | 50bps |
|---|---:|---:|---:|---:|---:|
| top1_only | 6419.61% | 5903.26% | 5435.75% | 3748.92% | 1781.62% |
| top3_equal_weight | 1602.88% | 1460.36% | 1346.54% | 1065.86% | 472.01% |

## Entry Delay
| Scenario | Top1 Return | Top3 Return |
|---|---:|---:|
| same_day_close | 6419.61% | 1602.88% |
| t1_open | 17192.20% | 1876.06% |
| t1_close | 822.17% | 246.90% |

## Lookahead
- ADD_ALLOWED verdict: `ADD_ALLOWED_POINT_IN_TIME_PASS`
- Same-day add violations: `0`

Shadow-live log initialized only. No broker connection and no automatic trading.