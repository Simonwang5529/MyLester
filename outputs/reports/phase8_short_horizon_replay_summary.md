# Phase 8 Short-Horizon Replay Audit

Final verdict: `PHASE8_SHORT_HORIZON_PARTIAL`
Input rows: 10371
Labeled rows: 9870

## State Buckets
| State | N | 1D alpha | 3D alpha | 1D hit | 3D hit | MFE | MAE | Tail p10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| IGNORE | 5504 | 0.001581 | 0.005181 | 0.498910 | 0.496548 | 0.051617 | -0.042612 | -0.106022 |
| WATCH | 988 | 0.001618 | 0.008106 | 0.495951 | 0.511134 | 0.053423 | -0.039418 | -0.099508 |
| TRADE_CANDIDATE | 963 | 0.000696 | 0.005262 | 0.503634 | 0.510903 | 0.053708 | -0.044452 | -0.107383 |
| ACTIONABLE_SMALL_TRADE | 2415 | 0.004732 | 0.011419 | 0.490269 | 0.491097 | 0.076669 | -0.055386 | -0.139172 |
| ADD_ALLOWED | 1184 | 0.041780 | 0.053303 | 1.000000 | 0.706926 | 0.118767 | -0.026912 | -0.077600 |

## TopN
Preferred daily mode: `top1`
| TopN | N | 1D alpha | 3D alpha | 3D hit | MAE | Turnover proxy |
|---|---:|---:|---:|---:|---:|---:|
| top1 | 496 | 0.013534 | 0.026821 | 0.493952 | -0.065188 | 1.000000 |
| top3 | 1359 | 0.005777 | 0.015739 | 0.487859 | -0.064376 | 2.739919 |
| top5 | 2063 | 0.004522 | 0.011800 | 0.488124 | -0.060731 | 4.159274 |

## Risk And Follow-Through
- Small trade 3D alpha: `0.011419`
- Small trade tail loss p10: `-0.139172`
- Follow-through verdict: `ADD_ALLOWED_STRONGER`
- Follow-through interpretation: `conditional_observation_only_not_same_day_size_permission`
- Context block worse than unblocked: `False`
- Context block verdict: `CONTEXT_BLOCK_SAMPLE_LIMITED`