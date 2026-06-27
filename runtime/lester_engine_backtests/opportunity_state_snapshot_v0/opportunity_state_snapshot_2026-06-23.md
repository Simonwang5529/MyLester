# Opportunity State Snapshot v0

- as_of: `2026-06-23`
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
| event_quality | 74 | 74 | 1.0 |
| extension_penalty | 74 | 74 | 1.0 |
| extension_score | 74 | 74 | 1.0 |
| momentum | 74 | 74 | 1.0 |
| rotation_alignment | 74 | 74 | 1.0 |
| rs_score | 74 | 74 | 1.0 |
| setup_maturity_label | 74 | 74 | 1.0 |
| setup_maturity_stage | 74 | 74 | 1.0 |

## Extension Feature Sources

- selector_count: `0`
- panel_fallback_count: `74`
- missing_count: `0`
- total_count: `74`

## Router Queues

| queue | count |
|---|---:|
| entry_ready_pullback | 2 |
| extended_do_not_chase | 29 |
| no_current_edge | 31 |
| structural_pullback_watch | 12 |

## Theme Queue Summary

| theme_family | queue | count |
|---|---|---:|
| ai-applications-review | no_current_edge | 2 |
| bio-healthcare-ai | extended_do_not_chase | 1 |
| bio-healthcare-ai | no_current_edge | 2 |
| bio-healthcare-review | extended_do_not_chase | 3 |
| bio-healthcare-review | no_current_edge | 4 |
| cloud-data-platform | extended_do_not_chase | 1 |
| compute | extended_do_not_chase | 3 |
| compute | structural_pullback_watch | 2 |
| consumer-growth-review | no_current_edge | 2 |
| data-center-hardware | extended_do_not_chase | 2 |
| data-center-hardware | structural_pullback_watch | 1 |
| fintech-crypto-ai-beta | no_current_edge | 5 |
| memory-storage | extended_do_not_chase | 2 |
| memory-storage | no_current_edge | 1 |
| networking-interconnect | extended_do_not_chase | 4 |
| networking-interconnect | structural_pullback_watch | 2 |
| optics | extended_do_not_chase | 2 |
| optics | no_current_edge | 1 |
| power-cooling-energy | entry_ready_pullback | 2 |
| power-cooling-energy | extended_do_not_chase | 2 |
| power-cooling-energy | no_current_edge | 5 |
| power-cooling-energy | structural_pullback_watch | 5 |
| quantum-compute | extended_do_not_chase | 1 |
| quantum-compute | no_current_edge | 2 |
| quantum-compute | structural_pullback_watch | 1 |
| security-infra | extended_do_not_chase | 2 |
| security-infra | no_current_edge | 1 |
| semicap-equipment | extended_do_not_chase | 2 |
| software-infra | extended_do_not_chase | 1 |
| software-infra | no_current_edge | 4 |
| space-defense-review | extended_do_not_chase | 3 |
| space-defense-review | no_current_edge | 2 |
| space-defense-review | structural_pullback_watch | 1 |
