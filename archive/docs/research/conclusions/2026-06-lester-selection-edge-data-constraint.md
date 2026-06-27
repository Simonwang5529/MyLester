# 2026-06 Lester Selection Edge Data Constraint

## Purpose
- Decide whether more historical probes are likely to validate Lester selector score/setup-family edge, or whether the bottleneck is now forward same-pipeline data generation.

## Conclusion
- Stop adding historical selection-edge probes for this question.
- The current instrumentation is adequate for observation-only research, but no existing dataset satisfies all requirements for a promotion-grade selector-edge verdict.
- The blocking issue is structural data availability, not another missing diagnostic.

## Promotion-Grade Requirements

| requirement | needed for |
|---|---|
| Same Lester pipeline | Avoid mixing different selector, scorer, entry, and trace semantics. |
| Effective n >= 20 | Avoid treating overlapping 10d/21d labels and short windows as powered evidence. |
| Complete 21d forward coverage | Match the TS21 holding horizon and avoid early-window coverage bias. |
| No survivorship-selected pool | Avoid using a later-known winning universe to score earlier forward returns. |
| Lester score semantics | Test `selection_score_v2` / `short_horizon_score`, not a different research-agent scorer. |

## Existing Evidence Matrix

| data source | same pipeline | eff_n >= 20 | 21d complete | no survivorship | Lester score | status |
|---|:---:|:---:|:---:|:---:|:---:|---|
| 2026-05 to 2026-06 tier1 backfill | yes | no | no | partial | yes, but sparse factors | Underpowered; 21d not fully evaluable. |
| 2026-05 to 2026-06 richinputs | no | no | no | partial | no | Useful for feature plumbing, not promotion evidence. |
| 2026-01 to 2026-05 daily signal probe | no | no | yes | no | no | Hypothesis generation only; score is `full_agent_replay` `ranking_score`. |
| Historical Lester 30m replay to 2026-01 | unavailable | unavailable | unavailable | unavailable | unavailable | Missing historical intraday/cache inputs; yfinance intraday history is insufficient. |

## Current Artifact Status
- The setup-family/edge-grid instrumentation is observation-only and promotes nothing.
- The Jan-May daily artifact has explicit `evidence_grade` labels:
  - `not_same_pipeline_replay`
  - `no_30m_vwap_or_orb_execution_path`
  - `no_selected_vs_rejected_selection_trace`
  - `score_is_full_agent_replay_ranking_score_not_lester_selection_score_v2_or_short_horizon_score`
  - `per_family_readings_are_tail_risk_hypotheses_not_findings_and_must_be_read_with_effective_n`
  - `survivorship_pool74_2026_selected_pool_applied_to_jan_may_forward_returns`
- `theme_rotation` is a hypothesis worth carrying forward, not a finding or execution rule.

## Decision
- Do not promote score, setup-family, or setup-quality into execution sizing/risk rules from these probes.
- Do not spend more effort on historical probes unless a true point-in-time Lester 30m input cache or equivalent provider becomes available.
- Use the existing edge-grid, setup-family, and selection-trace instrumentation as the forward measurement system.

## Forward Path
- Keep the real Lester 30m shadow pipeline persistently capturing:
  - score fields with exact Lester semantics
  - active factor values used by setup-family classification
  - selected and rejected candidate trace
  - forward labels with QQQ-adjusted 10d and 21d outcomes
- Treat 2026-07-13 as a coverage checkpoint for the May-June window, not a powered verdict date.
- A powered verdict requires continued forward accumulation beyond that checkpoint until effective n is high enough.

