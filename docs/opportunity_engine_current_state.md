# Opportunity Engine Current State

> Current-state note, not a redesign proposal.

**Purpose:** document the actual opportunity engine as it exists today, how the layers map to code, what the Core / Extended universe split means, and what the current validation artifacts say about profitability.

## 1. What the engine is

The opportunity engine is still a layered system, not a single model or a single score.

Current high-level flow:

```text
Universe Coverage
→ Flow / Recovery / Catalyst / Macro / Event discovery
→ Opportunity aggregation / ranking
→ Core eligibility gate
→ Risk protocol
→ Execution protocol
→ Shadow-live paper trades
→ 1D / 3D forward validation
```

The important rule remains:

- The full engine should be judged by realized trading return.
- Individual sub-engines should first be judged by whether they do their own job correctly.

That keeps discovery separate from monetization. A discovery layer should not be rejected just because a later risk or execution layer failed to monetize it.

## 2. How the current code maps to the engine

### Discovery and synthesis

- `Flow Engine` lives in [`src/mypeice/agents/investment/flow_intelligence.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/flow_intelligence.py).
- `CapitalFlowEngine` is the daily flow backbone in [`src/mypeice/agents/investment/capital_flow_engine.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/capital_flow_engine.py).
- `Recovery` enters through the discovery adapter in [`src/mypeice/agents/investment/opportunity_adapter.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/opportunity_adapter.py).
- `Catalyst` and `Event` are currently context-support layers, not standalone execution engines.
- `Macro` enters through `market_regime` and related context fields.

### Aggregation and ranking

- `Unified Score` lives in [`src/mypeice/agents/investment/unified_opportunity_contract.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/unified_opportunity_contract.py).
- `OpportunityGrader` lives in [`src/mypeice/agents/investment/opportunity_grader.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/opportunity_grader.py).
- `Opportunity Tier` lives in [`src/mypeice/agents/investment/opportunity_tier.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/opportunity_tier.py).

### Risk and execution

- `Risk Engine` lives in [`src/mypeice/agents/investment/risk_qualification.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/risk_qualification.py).
- `Execution Engine` lives in [`src/mypeice/agents/investment/execution_qualification.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/execution_qualification.py).

### Shadow and validation

- The current layered shadow snapshot is built by [`src/mypeice/agents/investment/layered_opportunity_shadow.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/layered_opportunity_shadow.py).
- The production API still calls that snapshot builder in [`src/mypeice/api/main.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/api/main.py#L4277).

## 3. Current universe split

The current system is no longer just “one universe.”

- `Extended Universe` is used for discovery, watchlists, coverage, and promotion evidence.
- `Core Universe` is used for Top3, ACTIONABLE, and paper-trade eligibility.

That means the universe layer is now part of the engine, not just a pre-filter.

Practical effect:

- Discovery can stay broad.
- Execution can stay narrow.
- The same idea can be useful as discovery evidence even if it is not yet execution-eligible.

## 4. What the current shadow chain actually outputs

The current shadow pipeline does not output a new `DecisionRecord` contract.

It outputs layered payloads per candidate:

- `discovery_payload`
- `context_payload`
- `unified_score_payload`
- `risk_qualification_payload`
- `execution_qualification_payload`
- `decision_provenance`

That is the actual bridge between discovery and execution today.

Reference:
- [`src/mypeice/agents/investment/layered_opportunity_shadow.py`](/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/layered_opportunity_shadow.py)

## 5. Validation contract

The engine should be validated in two different ways:

### Sub-engine validation

Each sub-engine should be checked against its own job:

- `Flow` should be checked for discovery, lead time, recall, and promotion value.
- `Recovery` should be checked for repair/rebound detection.
- `Catalyst` and `Event` should be checked for explanatory value.
- `Macro` should be checked for regime filtering utility.
- `Risk` should be checked for false-positive suppression and blocked-good-opportunity rate.
- `Execution` should be checked for entry quality and slippage-sensitive performance.

### Full-engine validation

Only the full chain should be judged primarily by realized trading return.

Current validation artifacts used for that include:

- [`outputs/reports/phase8_short_horizon_replay_report.json`](/Users/simonwang/Desktop/MYPEICE/outputs/reports/phase8_short_horizon_replay_report.json)
- [`outputs/reports/phase10_risk_policy_report.json`](/Users/simonwang/Desktop/MYPEICE/outputs/reports/phase10_risk_policy_report.json)
- [`outputs/reports/phase11_protocol_integration_report.json`](/Users/simonwang/Desktop/MYPEICE/outputs/reports/phase11_protocol_integration_report.json)
- [`outputs/reports/phase12e_percent_sizing_report.json`](/Users/simonwang/Desktop/MYPEICE/outputs/reports/phase12e_percent_sizing_report.json)
- [`outputs/reports/phase75_ranking_causality_audit.json`](/Users/simonwang/Desktop/MYPEICE/outputs/reports/phase75_ranking_causality_audit.json)

## 6. What the current evidence says

### Positive signals

- Phase 8 top1 / top3 / top5 all show positive 3D alpha in the current report set.
- Phase 12E shows positive compounding for Top3 sizing variants.
- Phase 10 and Phase 11 protocol layers reduce tail loss and MAE relative to baseline.
- Phase 75 selected-vs-nonselected is positive.

Examples from current reports:

- Phase 8 top1 3D alpha: `0.026821`
- Phase 8 top3 3D alpha: `0.015739`
- Phase 12E top3_2pct total return: `0.259599`
- Phase 12E top3_2pct CAGR: `0.028089`
- Phase 75 selected-vs-nonselected 20D alpha spread: `0.108688`

### Negative / cautionary signals

- Phase 75 overall ranking causality verdict is still `FAIL`.
- Mean rank IC remains negative at 5D / 10D / 20D.
- The current selected set does not beat the full daily rank shuffle benchmark at the required significance threshold.

This means the engine is not yet cleanly proven as deployable alpha just because some layers show positive returns.

## 7. What to trust right now

Trust:

- Discovery layers as discovery.
- Risk and execution layers as control layers.
- Phase 10 / Phase 11 as evidence that the protocol can improve loss profile.
- Phase 12E as evidence that sizing assumptions materially matter.

Do not over-trust yet:

- Any single positive return metric in isolation.
- Any claim that the ranking layer has fully deployable cross-sectional predictive value.
- Any claim that positive returns automatically mean the full engine is robust across regime and sample changes.

## 8. Current working conclusion

The current system is still the same layered opportunity engine at the top level, with an added Core / Extended universe split and extra realism gates around eligibility and execution.

But the profitability question is still open:

- there is evidence of edge,
- there is evidence that risk / protocol layers matter,
- but ranking causality is not yet clean enough to call the whole thing proven alpha.

That is the right basis for the next audit: validate profitability, sample integrity, regime dependence, and rank contribution without changing the engine.
