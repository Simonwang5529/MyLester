# Setup-First Edge Audit

- audit_verdict: `positive_capital_efficiency_observation_not_promotion_grade`
- claim_scope: `same_pool_membership_sensitivity_capital_efficiency_vs_buy_hold_baselines`
- promotion_status: `promotes_nothing_without_out_of_sample_powered_evidence`

| Mode | Evidence | Window | Days | Active tickers | Setup ret | Gross-matched B/H ret | Return diff | Setup DD | Gross-matched DD | DD diff | Read |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| price_listed | current_pool_price_listed_reconstruction | 2026-01-02->2026-06-22 | 117 | 73 | 29.12% | 18.41% | 10.72% | -11.35% | -8.92% | -2.43% | positive_reconstruction_capital_efficiency_not_pit_edge |
| pit_confirmed | local_pit_membership_confirmed_short_window | 2026-05-01->2026-06-22 | 35 | 72 | 17.15% | 8.39% | 8.77% | -6.54% | -7.35% | 0.81% | positive_pit_capital_efficiency_not_powered |

## Honest Limits

- price_listed is a current-pool reconstruction and keeps survivorship/hindsight risk
- pit_confirmed is cleaner local membership evidence but only covers the local PIT artifact window
- Phase13 execution replay is one path, not a powered statistical test
- gross-matched buy-hold is an exposure-scaled capital-efficiency comparator, not proof of risk improvement
- same-exposure drawdown must be read separately from return; return/maxDD can improve because return rises while drawdown does not
