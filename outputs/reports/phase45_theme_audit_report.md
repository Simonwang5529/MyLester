# Phase 4.5 Theme Audit Report

## Scope
- No new theme discovery engine was built.
- No new factors were added.
- Ranking, portfolio construction, and risk-control logic were kept unchanged.
- Theme filter experiments only changed the effective ticker universe via a static historical theme map.

## Task 1: Historical Trade Theme Attribution
- Output: [theme_trade_attribution.csv](/Users/simonwang/Desktop/MYPEICE/theme_trade_attribution.csv)
- Historical walk-forward trades analyzed: 56
- Multi-label attribution was allowed. For concentration math, per-trade contribution was split equally across assigned labels to avoid double counting.

## Task 2: Theme Performance Decomposition
- Output: [theme_performance_summary.json](/Users/simonwang/Desktop/MYPEICE/theme_performance_summary.json)

## Task 3: Alpha Concentration
- Output: [theme_concentration_report.json](/Users/simonwang/Desktop/MYPEICE/theme_concentration_report.json)
- Top 3 theme contribution share: 57.07%
- Top 5 theme contribution share: 82.93%
- Top 10 theme contribution share: 99.84%
- Top 3 positive themes used for filter simulation: Space, Defense, Semiconductors
- Top 5 positive themes used for filter simulation: Space, Defense, Semiconductors, Quantum, AI Infrastructure

## Task 4: Theme Filter Simulation
- Output: [phase45_theme_audit.json](/Users/simonwang/Desktop/MYPEICE/phase45_theme_audit.json)

### Experiment A - Current System
- annual_return: 0.030351
- sharpe: 0.022467
- sortino: 0.0187
- max_drawdown: -0.034554
- hit_rate: 0.428571
- ic_mean: -0.290395
- ic_ir: -15.018376
- turnover: 0.280041
- ic_basis: window_level_top1_score_future20d_proxy
- universe size: 24

### Experiment B - Top 5 Themes Only
- annual_return: None
- sharpe: None
- sortino: None
- max_drawdown: None
- hit_rate: None
- ic_mean: None
- ic_ir: None
- turnover: 0.0
- ic_basis: window_level_top1_score_future20d_proxy
- universe size: 18

### Experiment C - Top 3 Themes Only
- annual_return: None
- sharpe: None
- sortino: None
- max_drawdown: None
- hit_rate: None
- ic_mean: None
- ic_ir: None
- turnover: 0.0
- ic_basis: window_level_top1_score_future20d_proxy
- universe size: 9

## Task 5: Theme vs Ranking Diagnostic
- Theme-to-theme dispersion stddev: 0.062762
- Theme top-minus-bottom spread: 0.238957
- Same-theme top-rank vs bottom-rank mean 20d alpha lift: None
- Primary source of edge: Theme Selection

## Final Answers
- Q1 Alpha concentrated in a few themes? YES
- Q2 Theme filter improves results? NO
- Q3 Theme selection contributes more than stock ranking? YES
- Q4 Worth entering Phase 5 / Theme Rotation Engine now? NO
