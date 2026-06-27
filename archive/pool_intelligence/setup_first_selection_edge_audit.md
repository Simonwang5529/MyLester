# Setup-First Selection Edge Audit

- audit_verdict: `no_powered_selection_edge_detected`
- claim_scope: `selection_only_top3_vs_same_day_active_pool_forward_returns`
- promotion_status: `promotes_nothing_without_forward_powered_same_pipeline_evidence`

| Mode | Horizon | Daily HAC verdict | HAC mean diff | HAC n | Non-overlap verdict | Non-overlap n | Selected avg | Pool avg |
|---|---:|---|---:|---:|---|---:|---:|---:|
| price_listed | 5d | hac_powered_no_edge | 0.61% | 112 | underpowered | 23 | 1.95% | 1.34% |
| price_listed | 10d | hac_powered_no_edge | -0.06% | 107 | underpowered | 11 | 2.45% | 2.51% |
| price_listed | 21d | hac_powered_no_edge | 2.41% | 96 | underpowered | 5 | 8.63% | 6.22% |
| pit_confirmed | 5d | hac_powered_no_edge | 2.30% | 30 | underpowered | 6 | 4.92% | 2.62% |
| pit_confirmed | 10d | underpowered | 2.50% | 25 | underpowered | 3 | 6.92% | 4.42% |
| pit_confirmed | 21d | underpowered | 17.52% | 14 | underpowered | 1 | 29.59% | 12.07% |

## Honest Limits

- price_listed uses current-pool reconstruction and keeps survivorship/hindsight risk
- pit_confirmed is cleaner local membership evidence but too short for most horizons
- this removes Phase13 execution, sizing, stops, and exits; it is selection-only attribution
- daily overlapping labels use Newey-West/HAC standard errors; non-overlap remains the cleaner but lower-power check
