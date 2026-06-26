# Phase 6 Event Alpha Audit Report

## Scope
- No ranking, factor-registry, portfolio-construction, risk-control, or deployment logic was modified.
- No theme engine, rotation engine, or discovery subsystem was added.
- This phase is attribution and audit only.

## Task 1: Historical Trade Event Attribution
- Output: [event_trade_attribution.csv](/Users/simonwang/Desktop/MYPEICE/event_trade_attribution.csv)
- Historical trades attributed: 56
- Direct interpreted-event matches: 0
- Coarse replay-event mappings: 56

## Task 2: Event Performance Summary
- Output: [event_performance_summary.json](/Users/simonwang/Desktop/MYPEICE/event_performance_summary.json)

## Task 3: Alpha Concentration by Event
- Output: [event_concentration_report.json](/Users/simonwang/Desktop/MYPEICE/event_concentration_report.json)
- Top 3 contribution share: 66.2526
- Top 5 contribution share: 96.1074
- Top 3 positive events used for replay: None, Large Customer Win, Partnership
- Top 5 positive events used for replay: None, Large Customer Win, Partnership

## Task 4: Event Filter Replay
### Current
- annual_return: 0.030351
- sharpe: 0.022467
- sortino: 0.0187
- drawdown: -0.034554
- trade_count: 56

### Top5 Events
- annual_return: 0.04868
- sharpe: 0.010633
- sortino: 0.19025
- drawdown: -0.021691
- trade_count: 31

### Top3 Events
- annual_return: 0.04868
- sharpe: 0.010633
- sortino: 0.19025
- drawdown: -0.021691
- trade_count: 31

## Task 5: Event Persistence Test
- Output: [event_persistence_report.json](/Users/simonwang/Desktop/MYPEICE/event_persistence_report.json)
- Train Top3: ['Partnership', 'Large Customer Win', 'None']
- Train Top5: ['Partnership', 'Large Customer Win', 'None', 'Sector Momentum', 'Earnings Beat']
- Current test return_proxy=-0.001788 sharpe=None sortino=None drawdown=-0.001788 trade_count=5
- Train Top3 test return_proxy=0 sharpe=None sortino=None drawdown=0.0 trade_count=0
- Train Top5 test return_proxy=-0.001788 sharpe=None sortino=None drawdown=-0.001788 trade_count=5

## Task 6: Random Event Benchmark
- Output: [event_random_benchmark.json](/Users/simonwang/Desktop/MYPEICE/event_random_benchmark.json)
- Top3 random benchmark: p_value=0.523 percentile_rank=1.0
- Top5 random benchmark: p_value=1.0 percentile_rank=0.805

## Final Answers
- Q1 Alpha concentrated in a few events? YES
- Q2 Event filter improves returns? NO
- Q3 Event shows OOS persistence? NO
- Q4 Event filter significantly better than random? NO
- Q5 Event has predictive value? NO

## Interpretation
- Task 4 is based on true controlled reruns with an audit-only event-label filter.
- Task 5 and Task 6 use a frozen walk-forward materialization to keep the train/test boundary explicit.
- If coarse replay-event mappings dominate over direct interpreted-event matches, the result should be treated as an event-audit conclusion, not as proof of fine-grained headline-type causality.
