# Setup-First Lester Validation Snapshot

- generated_at: `2026-06-24T00:27:02+00:00`
- view_as_of: `2026-06-23`
- guardrail: `observation_only_decision_support_not_trade_instructions`
- primary_interface: `ai_infra_setup_first_swing_trader`
- execution_base: `phase13_current_logic_preserved`
- score_rank_role: `auxiliary_tiebreaker_and_warning_only`

## Current Queue Counts

- actionable_now: 0
- entry_ready_pullback: 2
- structural_pullback_watch: 12
- extended_do_not_chase: 29
- no_current_edge: 31

## Playbook Preview

- ETN | entry_ready_pullback | stage2_pullback | trigger=Wait for pullback/reclaim confirmation; do not chase the current print. | invalidation=Invalid if reclaim fails or the row moves to no_current_edge / extended_do_not_chase.
- VRT | entry_ready_pullback | stage2_pullback | trigger=Wait for pullback/reclaim confirmation; do not chase the current print. | invalidation=Invalid if reclaim fails or the row moves to no_current_edge / extended_do_not_chase.
- NVDA | structural_pullback_watch | stage2_pullback | trigger=Needs cleaner structure before it can become a trade candidate. | invalidation=Invalid if structure breaks or relative strength keeps fading.
- TSM | structural_pullback_watch | stage2_pullback | trigger=Needs cleaner structure before it can become a trade candidate. | invalidation=Invalid if structure breaks or relative strength keeps fading.
- CLS | structural_pullback_watch | stage2_pullback | trigger=Needs cleaner structure before it can become a trade candidate. | invalidation=Invalid if structure breaks or relative strength keeps fading.
- AVGO | structural_pullback_watch | stage2_pullback | trigger=Needs cleaner structure before it can become a trade candidate. | invalidation=Invalid if structure breaks or relative strength keeps fading.
- NET | structural_pullback_watch | stage2_pullback | trigger=Needs cleaner structure before it can become a trade candidate. | invalidation=Invalid if structure breaks or relative strength keeps fading.
- ENPH | structural_pullback_watch | stage2_pullback | trigger=Needs cleaner structure before it can become a trade candidate. | invalidation=Invalid if structure breaks or relative strength keeps fading.

## Setup-Family Forward Baseline

| setup_family | days | candidates | selected | rejected_winners | hard_stop_losers | 5d alpha | 10d alpha |
|---|---:|---:|---:|---:|---:|---:|---:|
| unclassified | 32 | 28691 | 6 | 21 | 1 | +1.25% | +3.44% |
| extended_momentum_risk | 22 | 361 | 5 | 55 | 2 | +3.28% | +6.47% |
| theme_rotation | 16 | 975 | 0 | 0 | 0 | +1.25% | +1.20% |
| momentum_breakout | 2 | 59 | 0 | 0 | 0 | -- | -- |

## First Verdict

- Dashboard/product validation: PASS. The surface is setup-first and keeps Phase13 as the execution base.
- Promotion validation: NOT READY. Setup-family remains measurement-only and must not drive selector/buy rules yet.
- Key risk signal: extended_momentum_risk currently contains many rejected winners, so it cannot be treated as a simple avoid rule.
- Next validation: accumulate same-pipeline 10d/21d forward labels by setup family and revisit effective sample size and coverage.
