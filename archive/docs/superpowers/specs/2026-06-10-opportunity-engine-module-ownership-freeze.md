# Opportunity Engine Module Ownership Freeze

**Date:** 2026-06-10  
**Status:** Architecture frozen for integration implementation  
**Scope:** Freeze field ownership and write permissions before building the adapter layer

---

## Goal

Stop treating the current Opportunity Engine problem as an engine-quality problem.

The main integration problem is that current orchestration and scoring code still mixes:

- `Discovery`
- `Context`
- `Unified Scoring`
- `Risk Qualification`
- `Execution Qualification`

This document freezes the target ownership model so implementation can begin without redesigning `Flow`, `Recovery`, or adding new alpha logic.

---

## Frozen Layer Chain

The Opportunity Engine integration path is now frozen as:

`Discovery -> Context -> Unified Score -> Risk Qualification -> Execution Qualification`

### Hard rules

- `Flow` is discovery only.
- `Recovery V4` is `STABLE_FOR_DISCOVERY` only.
- `Event / Macro / Catalyst / Thesis` are context only.
- `OpportunityGrader` is the current `Unified Scoring Kernel`.
- `Risk Qualification` answers `can we touch this setup at all?`
- `Execution Qualification` answers `how and when can we act on it now?`

### Explicit non-goals

- Do not redesign `Flow`.
- Do not redesign `Recovery`.
- Do not add `Level2`.
- Do not add `Order Flow`.
- Do not add new alpha factors.

---

## Layer Ownership Summary

| Layer | Core question | Owns | Must not own |
|---|---|---|---|
| `Discovery` | Why was this candidate surfaced? | candidate nomination, discovery provenance, discovery state | grade, action, sizing, execution timing |
| `Context` | Why is this candidate supported or opposed? | event/macro/catalyst/thesis interpretation, support or opposition flags | candidate nomination authority, action, sizing |
| `Unified Score` | What is the integrated quality of this opportunity? | ranking score, grade, factor contribution, score explanation | execution timing, final block/allow, tranche sizing |
| `Risk Qualification` | Is this opportunity safe enough to touch? | touch / avoid / capped / restricted semantics, risk reasons | discovery truth, candidate validity, entry timing path |
| `Execution Qualification` | Can it be acted on now, and if not why not? | actionable-now status, entry path, entry block reason, tranche plan | discovery truth, context truth, unified quality truth |

---

## Discovery Field Whitelist

`DiscoveryPayload` fields are frozen to nomination-only semantics.

### Allowed fields

- `ticker`
- `as_of`
- `discovery_family`
- `candidate_source`
- `discovery_engine`
- `discovery_engine_status`
- `discovery_state`
- `discovery_confidence`
- `discovery_rank_within_engine`
- `discovery_reasons`
- `discovery_metrics`
- `source_provenance`

### Notes

- `discovery_family` examples: `flow_stable`, `recovery`
- `candidate_source` examples: `alpha_radar`, `price_only`, `world_model_repair`, `macro_recovery`
- `Recovery V4` must always be represented as:
  - `discovery_engine = recovery_v4`
  - `discovery_engine_status = STABLE_FOR_DISCOVERY`
  - role = `stop_falling_candidate_discovery_only`

### Forbidden writes

Discovery modules must not write:

- `grade`
- `ranking_score`
- `factor_contribution`
- `risk_verdict`
- `risk_block_reason`
- `action`
- `target_position_pct`
- `planned_amount`
- `entry_status`
- `entry_block_reason`
- `actionable_today`

---

## Context Field Whitelist

`ContextPayload` fields are frozen to explanation and support semantics.

### Allowed fields

- `ticker`
- `as_of`
- `catalyst_present`
- `catalyst_type`
- `catalyst_score`
- `catalyst_freshness_hours`
- `event_ids`
- `event_support_level`
- `event_alignment`
- `event_recency_days`
- `market_regime`
- `regime_support`
- `macro_context_flags`
- `thesis_score`
- `thesis_confidence`
- `thesis_recommendation`
- `context_flags`
- `support_reasons`
- `opposition_reasons`

### Notes

- `Event / Macro / Catalyst / Thesis` provide support, contradiction, or uncertainty.
- They do not create opportunity validity on their own.
- `news explains opportunity` is allowed.
- `news directly manufactures trade score` is not allowed at this layer.

### Forbidden writes

Context modules must not write:

- `grade`
- `ranking_score`
- `risk_verdict`
- `action`
- `target_position_pct`
- `planned_amount`
- `entry_status`
- `actionable_today`

---

## Unified Score Field Whitelist

`UnifiedScoringInput` is the first layer allowed to make integrated quality judgments.

### Required inputs

- `ticker`
- `as_of`
- `discovery_payload`
- `context_payload`
- `selection_features`

### Allowed selection features

- `rs_rank`
- `rs_score`
- `adjusted_rs_score`
- `sector_flow_score`
- `sector_relative_strength`
- `industry_relative_strength`
- `liquidity_score`
- `volatility_score`
- `alpha_score`
- `alpha_fallback_score`
- `entry_state`
- `session_state`

### Kernel-owned outputs

- `ranking_score`
- `factor_contribution`
- `grade`
- `score_reasons`
- `score_constraints`
- `score_missing_evidence`

### Notes

- `OpportunityGrader` is the current frozen kernel placement.
- The kernel may read context and selection features.
- The kernel may not own final execution timing.

### Forbidden writes

Unified scoring must not write:

- `risk_verdict`
- `risk_block_reason`
- `actionable_today`
- `same_day_plan`
- `planned_amount`
- `first_tranche_amount`
- `entry_status`
- `entry_block_reason`

---

## Risk Qualification Field Whitelist

`RiskQualificationOutput` is the first layer allowed to say whether the opportunity is safe enough to touch.

### Allowed outputs

- `ticker`
- `as_of`
- `risk_verdict`
- `risk_touchability`
- `risk_cap_mode`
- `risk_exposure_cap`
- `risk_blocked`
- `risk_block_reason`
- `risk_review_required`
- `risk_reasons`

### Risk domains allowed here

- `macro_risk`
- `earnings_risk`
- `liquidity_risk`
- `portfolio_concentration_risk`
- `extension_risk`
- `session_risk`

### Notes

- `Risk Qualification` answers `can we touch it?`
- It does not answer `how do we enter it intraday?`
- It may downgrade a good opportunity to `restricted` or `blocked`.
- It may not rewrite discovery truth.

### Forbidden writes

Risk qualification must not write:

- `discovery_state`
- `candidate_source`
- `catalyst_score`
- `ranking_score`
- `factor_contribution`
- `entry_zone`
- `same_day_plan`
- `today_action`

---

## Execution Qualification Field Whitelist

`ExecutionQualificationOutput` is the only layer allowed to answer whether the system can act now.

### Allowed outputs

- `ticker`
- `as_of`
- `execution_status`
- `actionable_today`
- `next_execution_window`
- `entry_status`
- `entry_blocked`
- `entry_block_reason`
- `same_day_plan`
- `entry_zone`
- `planned_amount`
- `allocation_planned_amount`
- `first_tranche_pct`
- `first_tranche_amount`
- `execution_reasons`
- `invalidation`

### Notes

- `Execution Qualification` answers `how do we touch it now?`
- `WATCH_ONLY` is a valid execution output for a real opportunity.
- `not actionable now` must never be interpreted as `not a real discovery`.

### Forbidden writes

Execution qualification must not write:

- `discovery_state`
- `candidate_source`
- `event_support_level`
- `market_regime`
- `ranking_score`
- `factor_contribution`
- `grade`

---

## Module Ownership Freeze

| Module | Frozen target responsibility | Ownership fields | Forbidden writes |
|---|---|---|---|
| `candidate_universe_builder` | `Discovery` nomination assembly | `ticker`, `sources`, source reasons, source confidence | any score, grade, risk, action, sizing |
| `alpha_radar` | `Discovery` producer | discovery rank/score, candidate nomination context, raw intraday evidence | `esm_action`, `esm_deployment_limit`, any final action/sizing ownership |
| `flow_intelligence` | `Discovery` producer | flow discovery explanation, structure/flow/RS discovery evidence | unified score ownership, risk verdict, action, sizing |
| `recovery_engine_v4` | `Discovery` producer | stop-falling state, damage, decline_reason, RS recovery context | alpha semantics, confirmed-recovery backfill, action, sizing |
| `world_model_store` + `event_interpreter` | `Context` provider | interpreted event support/opposition context | score, risk verdict, action |
| `macro_event_engine` | `Context` provider | macro support, macro opposition, validation gate metadata | alpha/final score ownership, action |
| `thesis_engine` | `Context` provider | thesis support fields only | replacing unified score or execution |
| `OpportunityEvidence` | adapter carrier only | normalized cross-layer transport fields | grade, risk verdict, execution verdict |
| `OpportunityGrader` | `Unified Scoring Kernel` | `ranking_score`, `factor_contribution`, `grade` | final risk block/allow, entry timing, tranche sizing |
| `portfolio_construction` | `Risk Qualification` plus sizing preparation | touchability under caps, budget-aware amount planning | discovery truth, context truth, opportunity quality truth |
| `entry_timing` | `Execution Qualification` | actionable-now verdict, entry path, entry block reason, tranche timing | discovery truth, context truth, unified score truth |

---

## Adapter Responsibilities

The adapter layer is frozen to translation only.

### Adapter is allowed to do

- normalize field names
- carry provenance forward
- merge parallel discovery producers into a common `DiscoveryPayload`
- merge parallel context producers into a common `ContextPayload`
- supply defaults for absent optional fields
- preserve raw source rows under namespaced debug fields

### Adapter is not allowed to do

- invent new alpha logic
- silently score context into ranking output
- silently translate discovery state into action
- silently translate risk block into discovery invalidation
- silently translate execution block into score downgrade

---

## Explicit Permissions By Question

| Question | Owner |
|---|---|
| Why was it discovered? | `Discovery` |
| Why is it supported or opposed? | `Context` |
| What is its unified quality? | `Unified Score` |
| Can it be touched at all? | `Risk Qualification` |
| Can it be acted on now? | `Execution Qualification` |

---

## Current Problem Modules

These are the modules that currently need boundary tightening before integration is trustworthy:

1. `src/mypeice/api/main.py`
   It currently assembles discovery, context, and pre-score feature translation in one place.

2. `src/mypeice/agents/investment/opportunity_evidence.py`
   It currently carries mixed semantics from discovery, context, and execution-adjacent fields.

3. `src/mypeice/agents/investment/opportunity_grader.py`
   It currently mixes unified quality with execution-adjacent outputs like `action`, `target_position_pct`, and `portfolio_actions`.

These are the first refactor targets for implementation.

---

## Implementation Order Freeze

The implementation order is frozen as:

1. `A2` Module Ownership Freeze
2. `B1` Adapter Layer
3. `C1` Unified Opportunity Contract
4. `D1` Risk Qualification Layer
5. `E1` Execution Qualification Layer

No new engine logic should be introduced before those steps land.
