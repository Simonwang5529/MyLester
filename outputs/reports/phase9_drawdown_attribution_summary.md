# Phase 9 Drawdown Attribution Audit

Final verdict: `PHASE9_DRAWDOWN_FACTORS_FOUND`
Actionable rows: 2415

## Baseline
- 3D alpha: `0.011415`
- MAE: `-0.055386`
- Tail loss p10: `-0.139172`
- Stop-hit rate: `0.484058`

## Candidate Factors
| Dimension | Bucket | Count | Alpha retention | Excl tail p10 | Excl MAE | Excl stop hit |
|---|---|---:|---:|---:|---:|---:|
| macro_regime | Neutral | 1382 | 1.360140 | -0.125871 | -0.050173 | 0.457890 |
| macro_regime | Risk Off | 237 | 1.104950 | -0.135717 | -0.054795 | 0.478880 |
| sector | Semis | 117 | 1.104512 | -0.135801 | -0.054266 | 0.476501 |
| sector | Healthcare | 140 | 1.043714 | -0.134542 | -0.053720 | 0.471209 |
| event_conflict_bucket | event_conflict | 1848 | 1.764871 | -0.140783 | -0.054704 | 0.476190 |
| volatility_bucket | high | 549 | 1.515900 | -0.147186 | -0.051878 | 0.429796 |

No production filters were changed.