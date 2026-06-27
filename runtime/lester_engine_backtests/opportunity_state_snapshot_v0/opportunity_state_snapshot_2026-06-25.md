# Opportunity State Snapshot v0

- as_of: `2026-06-25`
- source_contract: `opportunity_state_snapshot_v0`
- success_guardrail: `forward_attribution_is_sanity_check_not_success_gate`
- execution_guardrail: `observation_only_no_ranking_gate_sizing_or_broker_use`
- claim_scope: `decision_support_and_opportunity_state_routing_not_alpha_selection`

## Coverage

- ticker_count: `74`
- missing_theme_family_count: `74`
- theme_family_coverage_rate: `0.0`
- review_required_theme_metadata_count: `0`

## Input Coverage

| field | present | total | coverage_rate |
|---|---:|---:|---:|
| event_quality | 5 | 74 | 0.067568 |
| extension_penalty | 0 | 74 | 0.0 |
| extension_score | 0 | 74 | 0.0 |
| momentum | 5 | 74 | 0.067568 |
| rotation_alignment | 0 | 74 | 0.0 |
| rs_score | 5 | 74 | 0.067568 |
| setup_maturity_label | 74 | 74 | 1.0 |
| setup_maturity_stage | 74 | 74 | 1.0 |

## Extension Feature Sources

- selector_count: `74`
- panel_fallback_count: `0`
- missing_count: `0`
- total_count: `74`

## Router Queues

| queue | count |
|---|---:|
| actionable_now | 3 |
| entry_ready_pullback | 1 |
| no_current_edge | 49 |
| structural_pullback_watch | 21 |

## Theme Queue Summary

| theme_family | queue | count |
|---|---|---:|
| unclassified | actionable_now | 3 |
| unclassified | entry_ready_pullback | 1 |
| unclassified | no_current_edge | 49 |
| unclassified | structural_pullback_watch | 21 |
