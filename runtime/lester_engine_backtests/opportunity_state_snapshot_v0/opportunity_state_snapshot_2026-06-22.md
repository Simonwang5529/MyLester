# Opportunity State Snapshot v0

- as_of: `2026-06-22`
- source_contract: `opportunity_state_snapshot_v0`
- success_guardrail: `forward_attribution_is_sanity_check_not_success_gate`
- execution_guardrail: `observation_only_no_ranking_gate_sizing_or_broker_use`
- claim_scope: `decision_support_and_opportunity_state_routing_not_alpha_selection`

## Coverage

- ticker_count: `74`
- missing_theme_family_count: `0`
- theme_family_coverage_rate: `1.0`
- review_required_theme_metadata_count: `74`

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

## Router Queues

| queue | count |
|---|---:|
| actionable_now | 4 |
| entry_ready_pullback | 1 |
| no_current_edge | 48 |
| structural_pullback_watch | 21 |

## Theme Queue Summary

| theme_family | queue | count |
|---|---|---:|
| ai-applications-review | no_current_edge | 2 |
| bio-healthcare-ai | no_current_edge | 3 |
| bio-healthcare-review | actionable_now | 1 |
| bio-healthcare-review | no_current_edge | 5 |
| bio-healthcare-review | structural_pullback_watch | 1 |
| cloud-data-platform | no_current_edge | 1 |
| compute | no_current_edge | 2 |
| compute | structural_pullback_watch | 3 |
| consumer-growth-review | no_current_edge | 2 |
| data-center-hardware | no_current_edge | 2 |
| data-center-hardware | structural_pullback_watch | 1 |
| fintech-crypto-ai-beta | no_current_edge | 5 |
| memory-storage | no_current_edge | 3 |
| networking-interconnect | actionable_now | 2 |
| networking-interconnect | no_current_edge | 1 |
| networking-interconnect | structural_pullback_watch | 3 |
| optics | entry_ready_pullback | 1 |
| optics | no_current_edge | 1 |
| optics | structural_pullback_watch | 1 |
| power-cooling-energy | actionable_now | 1 |
| power-cooling-energy | no_current_edge | 5 |
| power-cooling-energy | structural_pullback_watch | 8 |
| quantum-compute | no_current_edge | 3 |
| quantum-compute | structural_pullback_watch | 1 |
| security-infra | no_current_edge | 3 |
| semicap-equipment | no_current_edge | 1 |
| semicap-equipment | structural_pullback_watch | 1 |
| software-infra | no_current_edge | 5 |
| space-defense-review | no_current_edge | 4 |
| space-defense-review | structural_pullback_watch | 2 |
