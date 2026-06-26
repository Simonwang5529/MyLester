# Lester Overlay Readiness Gate

- source_contract: `lester_overlay_readiness_gate_v1`
- status: `NOT_POWERED_FOR_FULL_LESTER_OVERLAY`
- one_line: Full Lester overlay is PIT-blocked; price-only regime overlay is allowed.

## Claim Gates

| claim | provenance | allowed | usable_days | window |
|---|---|---:|---:|---|
| full_lester_overlay | replay_ready | False | 32 | 2026-05-01 -> 2026-06-16 |
| price_only_regime_overlay | price_only | True | 616 | 2024-01-02 -> 2026-06-16 |
| signal_only_state_research | signal_only | True | 92 | 2026-01-02 -> 2026-05-14 |
| current_pool_as_historical_supply | hindsight_risk | False | 0 | None -> None |

## Reasons

- `full_lester_overlay`: Best PIT source has 32 days below the 120-day shortest gate.
- `price_only_regime_overlay`: Uses only adjusted index and pool prices; does not validate within-pool Lester selection.
- `signal_only_state_research`: May study opportunity-state behavior, but cannot be used as full Lester replay evidence.
- `current_pool_as_historical_supply`: Current declared pool cannot impersonate historical PIT candidate supply.
