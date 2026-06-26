# Opportunity State Snapshot v0

- as_of: `2026-06-16`
- source_contract: `opportunity_state_snapshot_v0`
- success_guardrail: `forward_attribution_is_sanity_check_not_success_gate`
- execution_guardrail: `observation_only_no_ranking_gate_sizing_or_broker_use`
- claim_scope: `decision_support_and_opportunity_state_routing_not_alpha_selection`

## Coverage

- ticker_count: `73`
- missing_theme_family_count: `0`
- theme_family_coverage_rate: `1.0`
- review_required_theme_metadata_count: `73`

## Input Coverage

| field | present | total | coverage_rate |
|---|---:|---:|---:|
| event_quality | 73 | 73 | 1.0 |
| extension_penalty | 73 | 73 | 1.0 |
| extension_score | 73 | 73 | 1.0 |
| momentum | 73 | 73 | 1.0 |
| rotation_alignment | 0 | 73 | 0.0 |
| rs_score | 73 | 73 | 1.0 |
| setup_maturity_label | 73 | 73 | 1.0 |
| setup_maturity_stage | 73 | 73 | 1.0 |

## Router Queues

| queue | count |
|---|---:|
| extended_do_not_chase | 36 |
| no_current_edge | 24 |
| structural_pullback_watch | 13 |

## Theme Queue Summary

| theme_family | queue | count |
|---|---|---:|
| ai-applications-review | extended_do_not_chase | 1 |
| ai-applications-review | no_current_edge | 1 |
| bio-healthcare-ai | extended_do_not_chase | 2 |
| bio-healthcare-ai | no_current_edge | 1 |
| bio-healthcare-review | extended_do_not_chase | 1 |
| bio-healthcare-review | no_current_edge | 5 |
| bio-healthcare-review | structural_pullback_watch | 1 |
| cloud-data-platform | extended_do_not_chase | 1 |
| compute | extended_do_not_chase | 3 |
| compute | structural_pullback_watch | 2 |
| consumer-growth-review | no_current_edge | 2 |
| data-center-hardware | extended_do_not_chase | 1 |
| data-center-hardware | no_current_edge | 1 |
| data-center-hardware | structural_pullback_watch | 1 |
| fintech-crypto-ai-beta | extended_do_not_chase | 5 |
| memory-storage | extended_do_not_chase | 2 |
| networking-interconnect | extended_do_not_chase | 3 |
| networking-interconnect | no_current_edge | 1 |
| networking-interconnect | structural_pullback_watch | 2 |
| optics | extended_do_not_chase | 1 |
| optics | no_current_edge | 1 |
| optics | structural_pullback_watch | 1 |
| power-cooling-energy | extended_do_not_chase | 11 |
| power-cooling-energy | structural_pullback_watch | 3 |
| quantum-compute | extended_do_not_chase | 2 |
| quantum-compute | no_current_edge | 1 |
| quantum-compute | structural_pullback_watch | 1 |
| security-infra | no_current_edge | 3 |
| semicap-equipment | extended_do_not_chase | 2 |
| software-infra | no_current_edge | 5 |
| space-defense-review | extended_do_not_chase | 1 |
| space-defense-review | no_current_edge | 3 |
| space-defense-review | structural_pullback_watch | 2 |
