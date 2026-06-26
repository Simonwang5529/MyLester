# Phase 4.7 Controlled Theme Filter Replay

## Scope
- Only the universe definition changes across Current / Top5 / Top3.
- No ranking, factor, portfolio, risk, deployment, or execution logic was modified.
- No live Yahoo refetch was used for this phase.

## Shared Data Source
- Coverage source for all three experiments: `materialized_baseline_replay_artifact`
- The repo does not contain a reusable local daily-bar replay cache for a fresh end-to-end rerun.
- Therefore this phase uses a controlled subset projection over the same successful baseline materialization: frozen coverage, frozen scorecards, frozen deployments, and frozen realized trades.
- Return / Sharpe / Sortino / Drawdown are reported as window-level realized-trade proxies, applied identically across all three experiments.

## Experiment Results
- Current: annual_return=0.010462, sharpe=0.289062, sortino=0.554444, max_drawdown=-0.016474, hit_rate=0.428571, trade_count=56, deployment_count=83, candidate_count=3392
- Top5: annual_return=0.016809, sharpe=0.514232, sortino=1.209415, max_drawdown=-0.010938, hit_rate=0.4375, trade_count=48, deployment_count=67, candidate_count=2528
- Top3: annual_return=0.016714, sharpe=0.560366, sortino=1.253006, max_drawdown=-0.010146, hit_rate=0.5, trade_count=30, deployment_count=41, candidate_count=1232

## Window Diagnostics
- Current window returns proxy: [0.024717, -0.014712, -0.001788]
- Top5 window returns proxy: [0.023779, -0.010609, -0.000333]
- Top3 window returns proxy: [0.021538, -0.010146, 0.001321]
- Window-level row diagnostics are exported in `phase47_window_diagnostics.csv`.

## Pairwise Comparison
- Current vs Top5: return_delta=0.006347, sharpe_delta=0.22517, sortino_delta=0.654971, drawdown_delta=0.005536, trade_count_delta=-8
- Current vs Top3: return_delta=0.006252, sharpe_delta=0.271304, sortino_delta=0.698562, drawdown_delta=0.006328, trade_count_delta=-26
- Top5 vs Top3: return_delta=-9.5e-05, sharpe_delta=0.046134, sortino_delta=0.043591, drawdown_delta=0.000792, trade_count_delta=-18

## Interpretation
- Under the shared frozen baseline materialization, both Top5 and Top3 improve realized-return proxy, Sharpe proxy, Sortino proxy, and drawdown proxy versus Current.
- The improvement is accompanied by lower trade count and smaller candidate set, which is consistent with theme concentration acting as a filter rather than as a broad-universe expansion benefit.
- However, this is still not a fresh end-to-end local-bar rerun. It is a stronger result than Phase 4.5 because the experiment is no longer invalidated by Yahoo rate limits, but it remains a projection over already-materialized baseline outcomes.
- Because the approval gate for Phase 5 is high, this result should be treated as positive evidence for theme-filter usefulness, not as sufficient standalone proof for launching Theme Rotation Engine work.

## Final Answers
- Q1 Top5 better than Current? YES
- Q2 Top3 better than Current? YES
- Q3 Theme Filter improves Return or Sharpe? YES
- Q4 Theme Concentration translates to usable alpha? YES
- Q5 Approve Phase 5 / Universe Discovery V2 / Theme Rotation Engine? NO
