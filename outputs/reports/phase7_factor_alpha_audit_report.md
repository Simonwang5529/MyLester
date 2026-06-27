# Phase 7 Factor Alpha Attribution Audit

## Scope
- No ranking framework, factor formula, portfolio construction, risk control, or deployment logic was modified.
- Registry factor is the main conclusion track.
- Layer analysis is only a consistency cross-check track.

## Task 1: Factor Registry Snapshot
- Output: [factor_registry_snapshot.json](/Users/simonwang/Desktop/MYPEICE/factor_registry_snapshot.json)

## Task 2: Factor Usage Audit
- Output: [factor_usage_audit.json](/Users/simonwang/Desktop/MYPEICE/factor_usage_audit.json)
- capital_flow_score: avg_contribution=10.990737 top_rank_frequency=144 top_rank_dominance_frequency=102
- predictive_signal_score: avg_contribution=9.007899 top_rank_frequency=144 top_rank_dominance_frequency=42
- thesis_score: avg_contribution=6.133511 top_rank_frequency=144 top_rank_dominance_frequency=0
- profit_quality_score: avg_contribution=5.0 top_rank_frequency=144 top_rank_dominance_frequency=0
- thesis_directness_score: avg_contribution=4.5 top_rank_frequency=144 top_rank_dominance_frequency=0

## Task 3: Knockout Test
- Output: [factor_knockout_report.json](/Users/simonwang/Desktop/MYPEICE/factor_knockout_report.json)
- remove predictive_signal_score: alpha_delta=-0.029323 sharpe_delta=-1.534183 return_delta=-0.030046 drawdown_delta=0.015307
- remove capital_flow_score: alpha_delta=-0.016179 sharpe_delta=-0.748166 return_delta=-0.015962 drawdown_delta=-0.001256
- remove thesis_score: alpha_delta=-0.004567 sharpe_delta=-0.061745 return_delta=-0.003981 drawdown_delta=-0.000761
- remove thesis_directness_score: alpha_delta=0.0 sharpe_delta=0.0 return_delta=0.0 drawdown_delta=0.0
- remove confirmation_score: alpha_delta=0.0 sharpe_delta=0.0 return_delta=0.0 drawdown_delta=0.0

## Task 4: Factor Only Test
- Output: [factor_only_report.json](/Users/simonwang/Desktop/MYPEICE/factor_only_report.json)
- predictive_signal_score: alpha=0.046103 return=0.062889 sharpe=3.25506 trade_count=127
- capital_flow_score: alpha=0.027526 return=0.042809 sharpe=2.083982 trade_count=130
- failure_memory_score: alpha=0.024099 return=0.040241 sharpe=2.636279 trade_count=114
- thesis_score: alpha=0.006832 return=0.023084 sharpe=1.205755 trade_count=124
- thesis_directness_score: alpha=-0.007182 return=0.006205 sharpe=1.588544 trade_count=144

## Task 5: Factor Synergy Matrix
- Output: [factor_synergy_matrix.json](/Users/simonwang/Desktop/MYPEICE/factor_synergy_matrix.json)

## Task 6: Concentration Analysis
- Output: [factor_concentration_report.json](/Users/simonwang/Desktop/MYPEICE/factor_concentration_report.json)
- top1_share=24.4016
- top3_share=62.462
- top5_share=77.411

## Task 7: Walkforward Persistence
- Output: [factor_persistence_report.json](/Users/simonwang/Desktop/MYPEICE/factor_persistence_report.json)
- best_train_factor=predictive_signal_score
- train_alpha=0.075087 test_alpha=-0.154975 current_test_alpha=-0.117682

## Task 8: Random Factor Benchmark
- Output: [factor_random_benchmark.json](/Users/simonwang/Desktop/MYPEICE/factor_random_benchmark.json)
- p_value=0.518 percentile_rank=0.493

## Rank Correlation Audit
- Output: [factor_rank_correlation_audit.json](/Users/simonwang/Desktop/MYPEICE/factor_rank_correlation_audit.json)

## Final Answers
- Q1 Alpha concentrated in a few factors? YES
- Q2 True positive contributors: predictive_signal_score, capital_flow_score, thesis_score
- Q3 Negative contributors: failure_memory_score
- Q4 Removable factors: failure_memory_score
- Q5 Factor OOS persistence? NO
- Q6 Factor significantly better than random? NO
- Q7 Current alpha mainly comes from: capital_flow_score, predictive_signal_score, thesis_score
