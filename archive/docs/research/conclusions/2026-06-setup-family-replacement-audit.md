# Setup-Family Replacement Audit

Date: 2026-06-24

## Verdict

Do not replace Lester's old selection/execution logic with the new setup-family layer yet.

Use the new setup-family layer to replace the old product/research framing in the dashboard and reports. Keep it observation-only / decision-support. Keep Phase13 as the execution base and keep score/rank as auxiliary context until a same-pipeline, powered selector audit exists.

## Current Dashboard State

Current `/ai-infra-monitor` payload confirms the dashboard is now showing the right evidence split:

- `product_positioning.primary_interface`: `ai_infra_setup_first_swing_trader`
- `product_positioning.execution_base`: `phase13_current_logic_preserved`
- `product_positioning.score_rank_role`: `auxiliary_tiebreaker_and_warning_only`
- `setup_research.status`: `measurement_only`
- `setup_research.interpretation`: `observation_only_not_execution_rule`
- `setup_first_replay.edge_audit_verdict`: `positive_capital_efficiency_observation_not_promotion_grade`
- `setup_first_replay.selection_audit_verdict`: `no_powered_selection_edge_detected`

This is the right shape: the page can talk in setup-family language, but the evidence panel must continue to say that execution promotion is not proven.

## Evidence Reviewed

### Membership / PIT Evidence

Source: `runtime/pool_intelligence/pool74_membership_timeline.json`

- Requested window: 2026-01-02 to 2026-06-22
- Current universe count: 74
- `price_listed` active on first trading day: 73
- `pit_confirmed` active on first trading day: 0
- `pit_confirmed` active on last trading day: 73

Interpretation:

- `price_listed` proves the stocks traded historically, not that they were in Lester's pool historically.
- `pit_confirmed` proves only locally persisted selector-artifact membership. It is cleaner but starts around 2026-05-01.

### Capital Efficiency Audit

Source: `runtime/pool_intelligence/setup_first_edge_audit.json`

Claim scope: same-pool membership sensitivity, setup-first Phase13 execution replay vs buy-hold baselines.

Verdict: `positive_capital_efficiency_observation_not_promotion_grade`

| Mode | Window | Setup return | Gross-matched pool return | Return diff | Setup maxDD | Gross-matched pool maxDD | MaxDD diff |
|---|---|---:|---:|---:|---:|---:|---:|
| `price_listed` | 2026-01-02 to 2026-06-22 | 29.12% | 18.41% | +10.72pp | -11.35% | -8.92% | -2.43pp |
| `pit_confirmed` | 2026-05-01 to 2026-06-22 | 17.15% | 8.39% | +8.77pp | -6.54% | -7.35% | +0.81pp |

Interpretation:

- Positive on capital efficiency: setup-first/Phase13 path produced more return per matched gross exposure.
- Not positive on broad risk: in the longer `price_listed` window, same-exposure drawdown is worse.
- The PIT drawdown improvement is small and short-window, so no risk-improvement claim is allowed.

### Selection-Only Audit

Source: `runtime/pool_intelligence/setup_first_selection_edge_audit.json`

Claim scope: setup-first top3 vs same-day active pool forward returns, with Phase13 execution removed.

Verdict: `no_powered_selection_edge_detected`

| Mode | Horizon | HAC verdict | HAC mean diff | Non-overlap verdict |
|---|---:|---|---:|---|
| `price_listed` | 5d | `hac_powered_no_edge` | +0.61pp | underpowered |
| `price_listed` | 10d | `hac_powered_no_edge` | -0.06pp | underpowered |
| `price_listed` | 21d | `hac_powered_no_edge` | +2.41pp | underpowered |
| `pit_confirmed` | 5d | `hac_powered_no_edge` | +2.30pp | underpowered |
| `pit_confirmed` | 10d | underpowered | +2.50pp | underpowered |
| `pit_confirmed` | 21d | underpowered | +17.52pp | underpowered |

Interpretation:

- Setup-first top3 selection alone is not currently proven to beat the same-day active pool.
- The capital-efficiency observation cannot honestly be attributed to selector edge yet.
- The next causal suspect is the interaction between selected names and Phase13 entry/exit/holding path.

## Replacement Decision

### Replace Old Product Framing: Yes

The dashboard and reports should use setup-family-first language because it better matches the user's actual workflow:

- AI-infra pool first
- setup family / trade plan second
- score/rank as auxiliary context
- Phase13 execution base preserved

This replacement is UX/product framing, not alpha promotion.

### Replace Old Research Organization: Yes

Use setup family as the primary attribution and research grouping:

- `theme_rotation`
- `stage2_pullback`
- `momentum_breakout`
- `extended_momentum_risk`
- `no_current_edge`

This is useful because it makes failed vs successful cases interpretable by setup type, not just by opaque score rank.

### Replace Old Selector / Execution Logic: No

The evidence does not support replacing the current Phase13 selector/execution core.

Reasons:

- PIT membership history is short.
- Selection-only audit does not show powered edge.
- Capital efficiency is positive, but selection-vs-execution causality is unresolved.
- Same-exposure drawdown is not reliably better.
- Existing dashboard already states `measurement_only` and `observation_only_not_execution_rule`.

## Next Audit

The next useful audit is not another setup-family forward-return test. It should isolate where the capital-efficiency observation came from:

1. Same selected names, no Phase13 execution path: buy next close/open and hold fixed 5/10/21d.
2. Same selected names with Phase13 entry only, no exit/stop logic.
3. Same selected names with full Phase13 entry/exit/stop logic.
4. Compare each step against gross-matched active-pool buy-hold.

This will separate:

- selection contribution
- entry contribution
- exit/stop contribution
- concentration / exposure contribution

Until that is done, the correct position is:

`setup_family_replaces_dashboard_and_research_language_only; selector_execution_replacement_blocked`

