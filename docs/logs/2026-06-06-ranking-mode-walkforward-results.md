# 2026-06-06 Ranking Mode Walk-Forward Results

## Purpose

Evaluate whether `ranking_mode` changes decision ownership in replay and whether
that ownership improves outcome quality.

Modes compared:

- `LEGACY`
- `HYBRID`
- `NEXTGEN`

Primary metric:

- `Top1 Alpha`

Secondary metrics:

- `Portfolio Return`
- `Max Drawdown`
- `Positive Window Rate`

## Replay Setup

- script: `scripts/run_production_workflow_replay.py`
- profile: `agent_v1_candidate`
- benchmark: `QQQ`
- rebalance: daily
- initial cash: `100000`
- max position pct: `0.02`
- news fetch: enabled
- universe: first 24 names from `DEFAULT_ALPHA_UNIVERSE`
- end date: `2026-06-05`

## Walk-Forward Window Assumption

The repo did not already define a fixed `3M / 6M / 12M / 18M` walk-forward
matrix for ranking-mode comparison, so this run used one explicit and consistent
 rule set:

- `3M`: `train=2M`, `test=1M`, `step=1M`
- `6M`: `train=3M`, `test=1M`, `step=1M`
- `12M`: `train=6M`, `test=3M`, `step=3M`
- `18M`: `train=12M`, `test=3M`, `step=3M`

This should be treated as a first ranking-ownership comparison, not the final
production validation protocol.

## Summary Table

| Window | Mode | Top1 Alpha | Portfolio Return | Max Drawdown | Positive Window Rate |
| --- | --- | ---: | ---: | ---: | ---: |
| 3M | LEGACY | 0.143458 | 0.000000 | 0.000000 | 0.00 |
| 3M | HYBRID | 0.186460 | 0.000000 | 0.000000 | 0.00 |
| 3M | NEXTGEN | 0.186460 | 0.000000 | 0.000000 | 0.00 |
| 6M | LEGACY | 0.004207 | -0.002326 | -0.009256 | 0.00 |
| 6M | HYBRID | 0.254133 | -0.002326 | -0.009256 | 0.00 |
| 6M | NEXTGEN | 0.254133 | -0.002326 | -0.009256 | 0.00 |
| 12M | LEGACY | 0.043194 | -0.005026 | -0.010432 | 0.00 |
| 12M | HYBRID | 0.066806 | -0.005823 | -0.010432 | 0.00 |
| 12M | NEXTGEN | 0.073267 | -0.002975 | -0.008356 | 0.50 |
| 18M | LEGACY | 0.043194 | -0.005026 | -0.010432 | 0.00 |
| 18M | HYBRID | 0.066806 | -0.005823 | -0.010432 | 0.00 |
| 18M | NEXTGEN | 0.051112 | 0.002854 | -0.011728 | 0.50 |

## Main Read

1. `Top1 Alpha` did improve after new layers were allowed to influence ranking.
   - strongest effect showed up in `6M`, where `HYBRID` and `NEXTGEN` materially beat `LEGACY`
   - `3M` also improved, but sample size was too small to treat as decisive

2. `Portfolio Return` did not improve uniformly.
   - `6M` portfolio outcomes were unchanged across all modes because deployment outcomes were effectively the same
   - `12M` favored `NEXTGEN`
   - `18M` favored `NEXTGEN`, which was the only mode with positive mean return in this run

3. `NEXTGEN` is the first mode that appears to improve both ranking quality and deployment-level behavior at the same time.
   - `12M`: better return, better drawdown, better positive-window rate than `LEGACY`
   - `18M`: positive return, but slightly worse worst drawdown than `LEGACY`

4. `HYBRID` improves ranking quality more reliably than portfolio quality.
   - this suggests the replay/router layers are informative
   - but the deployment gate and rank-cap path still constrain how much that signal reaches realized portfolio PnL

## Important Caveats

- `3M` had only one test window.
- `6M` had three windows, but two had zero deployments, so the main benefit showed up in `Top1 Alpha` rather than realized portfolio returns.
- `12M` and `18M` currently share the same test-period endpoints under this walk-forward setup, so they should not be treated as fully independent evidence sets.
- This run proves `ranking_mode` now changes actual replay ranking outcomes; it does not yet prove the weight mix is final.

## Practical Conclusion

If a production candidate had to be chosen today:

- do not stay on `LEGACY`
- keep `HYBRID` as a safer transition baseline
- prioritize `NEXTGEN` for the next round of weight tuning and replay validation

## Artifacts

- summary: `tmp/ranking_mode_walkforward_2026-06-06/summary.json`
- full reports:
  - `tmp/ranking_mode_walkforward_2026-06-06/3m_legacy.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/3m_hybrid.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/3m_nextgen.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/6m_legacy.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/6m_hybrid.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/6m_nextgen.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/12m_legacy.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/12m_hybrid.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/12m_nextgen.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/18m_legacy.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/18m_hybrid.json`
  - `tmp/ranking_mode_walkforward_2026-06-06/18m_nextgen.json`
