# Phase 10 Risk-Control Policy Replay

Final verdict: `PHASE10_RISK_POLICY_PASS`
Actionable rows: 2415

## Baseline
- Weighted 3D alpha: `0.011412`
- MAE: `-0.055386`
- Tail loss p10: `-0.139172`
- Stop-hit rate: `0.484058`

## Policy Comparison
| Policy | Trades | Alpha retention | Tail improvement | MAE improvement | Stop hit |
|---|---:|---:|---:|---:|---:|
| baseline | 2415 |  |  |  | 0.484058 |
| volatility_scaled_first_tranche | 2415 | 0.207764 | 0.539699 | 0.473928 | 0.484058 |
| followthrough_only_add | 2415 | 1.342885 | 0.539678 | 0.490268 | 0.484058 |
| risky_bucket_followthrough_protocol | 2415 | 1.175342 | 0.682256 | 0.669953 | 0.368116 |

## Stop Policies
| fixed_stop_2pct | 2415 | 0.690676 | 0.856293 | 0.758242 | 0.679917 |
| fixed_stop_3pct | 2415 | 0.650193 | 0.784439 | 0.645019 | 0.571014 |
| fixed_stop_5pct | 2415 | 0.652997 | 0.640732 | 0.469288 | 0.412008 |
| atr_like_proxy_stop | 2415 | 0.840694 | 0.497025 | 0.491424 | 0.539545 |
| time_stop_1d_no_followthrough | 2415 | 0.909131 | -0.000647 | -0.007060 | 0.509731 |

No Momentum/RS/Flow scoring was changed. No hard filter was applied to very_high volatility or Small Cap.