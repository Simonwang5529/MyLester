# Phase 12D Rank Weighted Portfolio Audit

Final verdict: `RANK_INFORMATION_PARTIAL`

## Rank Calibration
| Rank | Count | 3D Alpha | Hit Rate | MAE | Tail p10 |
|---|---:|---:|---:|---:|---:|
| Rank1 | 160 | 0.036454 | 0.506250 | -0.063634 | -0.157592 |
| Rank2 | 141 | 0.015614 | 0.517730 | -0.060417 | -0.147906 |
| Rank3 | 121 | 0.003378 | 0.471074 | -0.063527 | -0.148187 |
| Rank4+ | 382 | 0.006570 | 0.489529 | -0.045727 | -0.117808 |

## Weight Models
| Model | Return | CAGR | Sharpe | Max DD | Profit Factor | Turnover |
|---|---:|---:|---:|---:|---:|---:|
| equal_weight_top3 | 16.028814 | 3.429674 | 3.443487 | -0.114407 | 2.128803 | 0.652229 |
| rank_50_30_20 | 26.096893 | 4.653049 | 3.203684 | -0.130368 | 2.105613 | 0.673525 |
| rank_3_2_1 | 27.287086 | 4.782076 | 3.209356 | -0.127783 | 2.098358 | 0.681677 |
| fixed_7500_5000_2500 | 0.551527 | 0.259356 | 3.143169 | -0.015315 | 2.969395 | 0.078223 |
| top1_only | 64.196167 | 7.963272 | 2.508047 | -0.238866 | 1.966934 | 0.811375 |

No Momentum/RS/Flow/Recovery scoring or Phase 10/11 protocol logic was modified.