# Phase 5A - Out-of-Sample Theme Persistence Test

## Scope
- No ranking, factor, portfolio, risk, deployment, or execution logic was changed.
- No theme engine, theme scoring, rotation, or discovery layer was added.
- This phase only tests whether historically strong themes persist out-of-sample.

## Method
- Coverage source: `materialized_baseline_replay_artifact`
- Train/Test split uses the frozen baseline walk-forward windows: Train = windows 1-2, Test = window 3.
- Theme ranking in Train is ordered by `theme_return`, with `theme_sharpe`, `theme_profit_factor`, `theme_win_rate`, and `trade_count` used only as tie-break context.
- Test-period replay is an execution-preserving subset projection over the same successful baseline materialization, not a fresh end-to-end bar replay.

## Experiment 1 - Train Selection
- Train Top3: ['Defense', 'Energy', 'Nuclear']
- Train Top5: ['Defense', 'Energy', 'Nuclear', 'Semiconductors', 'Quantum']

## Experiment 2 - OOS Test
- Current test return_proxy=-0.001788, sharpe_proxy=None, sortino_proxy=None, max_drawdown_proxy=-0.001788, trade_count=5, hit_rate=0.4
- Train Top3 test return_proxy=-0.000401, sharpe_proxy=None, sortino_proxy=None, max_drawdown_proxy=-0.000401, trade_count=2, hit_rate=0.5
- Train Top5 test return_proxy=-0.003649, sharpe_proxy=None, sortino_proxy=None, max_drawdown_proxy=-0.003649, trade_count=4, hit_rate=0.25

## Experiment 3 - Rolling Theme Persistence
- Persistence rate: 0.666667
- Selected occurrences: 6
- Survived occurrences: 4
- Random persistence benchmark: mean=0.482667, p_value=0.061, percentile_rank=0.939

## Experiment 4 - Random Theme Benchmark
- Top3 random benchmark: p_value=0.405, percentile_rank=0.646, random_mean_return=-0.000799
- Top5 random benchmark: p_value=0.914, percentile_rank=0.122, random_mean_return=-0.001304

## Interpretation
- The OOS result is mixed: Train Top3 beats Current in the test slice, but Train Top5 does not.
- Rolling persistence exists in a descriptive sense, but the observed persistence rate is not strong enough versus random to support a durable predictive claim.
- Random-theme benchmarking is the hardest gate here, and the observed theme selections do not clear it convincingly.

## Final Answers
- Q1 Train Top3 better than Current in Test? YES
- Q2 Train Top5 better than Current in Test? NO
- Q3 Theme Persistence Rate: 0.666667
- Q4 Theme alpha significantly better than random theme selection? NO
- Q5 Theme has out-of-sample predictive value? NO

## Decision
- Do not approve Phase 5B from this evidence alone. Under the stated decision rule, Theme Filter still looks closer to historical attribution plus partial persistence than to a robust predictive layer.
