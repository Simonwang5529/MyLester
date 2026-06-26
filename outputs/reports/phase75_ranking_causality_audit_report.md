# Phase 7.5 - Ranking Causality Audit

## Objective
- Audit whether the ranking order itself contains predictive information.
- Separate cross-sectional ranking signal from deployable execution signal.

## Methodology
- Built a frozen candidate-level ranking panel from the existing 24m replay artifact.
- Derived forward labels point-in-time safely for audit outputs only.
- Tested bucket spread, score decay, rank IC, selected-vs-nonselected, random shuffle, and Top-K sensitivity.

## Key Findings
- Status: FAIL
- Cross-sectional signal: NO
- Execution-layer survival: NO
- Full-shuffle p-value (return): 0.0
- Mean Rank IC 20d: -0.058513

## Final Questions
### Q1: Ranking 是否具有预测价值？ NO
### Q2: Top-ranked candidates 是否显著优于 bottom-ranked candidates？ NO
### Q3: Current ranking 是否显著优于 random ranking？ NO
### Q4: Ranking effect 是否通过 Top-K sensitivity？ YES
### Q5: Final score 是否呈现 score-decay alpha curve？ NO
### Q6: Selected trades 是否优于 non-selected candidates？ YES
### Q7: Ranking alpha 是否可以进入下一阶段 Regime Audit？ NO

## Warnings
- Current selected set does not beat full daily rank shuffle at the required significance threshold.
