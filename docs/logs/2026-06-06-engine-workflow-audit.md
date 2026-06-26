# MYPEICE Engine Workflow Audit

Generated at: 2026-06-06 EDT

## Executive Summary

The current MYPEICE investment stack is no longer a single planner plus dashboard. It is an end-to-end decision system with nine distinct responsibilities:

1. observe the market and portfolio,
2. persist reusable world state,
3. score dynamic opportunities,
4. route ideas by regime,
5. build the portfolio plan,
6. gate entries and deployment,
7. present the state to the user,
8. record what the agent decided,
9. replay outcomes back into future decisions.

The strongest architectural improvement since the prior flowchart is that the system now has clearer shadow-learning layers around the main opportunity engine:

- `factor_registry.py` records normalized factor snapshots,
- `regime_router.py` scores the same opportunity set through regime-specific pipelines,
- `experience_replay.py` records plan decisions and extracts learned pattern context,
- the weekly plan still remains the primary planner, but it is no longer the only place where the system learns.

The main architectural risk is still concentration of orchestration inside `src/mypeice/api/main.py` and `src/mypeice/agents/investment/weekly_plan.py`. The stack is richer now, but discipline is still required so new features do not bypass persistence, attribution, or replay.

## Updated End-to-End Flowchart

```mermaid
flowchart TD
    U["User / Dashboard / CLI"] --> API["FastAPI Orchestration Layer<br/>src/mypeice/api/main.py"]

    API --> SRC["Observe Layer<br/>broker, prices, news, earnings,<br/>research, sensors, event collectors"]
    API --> LIVE["Presentation Layer<br/>dashboard + trading desk"]

    SRC --> PORT["Portfolio State<br/>PortfolioService + broker sync"]
    SRC --> WM["World Model Memory<br/>WorldModelStore + WorldModelCollector"]
    SRC --> ROT["Market Structure Engines<br/>StyleRotation + RelativeStrength + CapitalFlow"]

    WM --> WMCTX["WorldModelContextProvider<br/>persisted facts and event memory"]
    ROT --> OPP["Opportunity Engine<br/>OpportunityGrader + scorecard store"]
    PORT --> OPP
    WMCTX --> OPP

    OPP --> FACT["Factor Registry<br/>normalized factor snapshots"]
    OPP --> ROUTER["Regime Router<br/>growth / balanced / defense shadow routing"]
    OPP --> REPLAY["Experience Replay<br/>pattern memory and shadow expectation"]

    WMCTX --> PLAN["WeeklyPlanService<br/>Core Book + Active Profit Book"]
    PORT --> PLAN
    OPP --> PLAN
    ROUTER --> PLAN
    REPLAY --> PLAN

    PLAN --> GATE["EntryTimingService<br/>execution gate and tranche logic"]
    GATE --> LIVE
    PLAN --> LIVE
    WMCTX --> LIVE

    PLAN --> REC["WorldModelAnalysisRecorder<br/>persist analysis memory"]
    PLAN --> LEDGER["AgentAdviceLedger<br/>recommendations + selected and rejected ideas"]
    GATE --> REC
    GATE --> LEDGER

    LEDGER --> ATTR["Expectancy / Attribution / Outcomes"]
    REC --> EVAL["StageOutcomeEvaluator"]
    ATTR --> REPLAY
    EVAL --> WM
    FACT --> REPLAY
```

## Operating Model

```mermaid
flowchart LR
    A["Observe"] --> B["Persist"]
    B --> C["Score"]
    C --> D["Route"]
    D --> E["Plan"]
    E --> F["Gate"]
    F --> G["Present"]
    G --> H["Record"]
    H --> I["Replay / Audit"]
    I --> C
    I --> E
```

## Responsibility Register

| Stage | Primary owner | Main files | What it is for | Should persist? |
| --- | --- | --- | --- | --- |
| Observe | Source collectors and sensors | `main.py`, `PriceService`, `EventCollector`, `world_model_collector.py`, `sensors/*` | Pull current market, portfolio, and event inputs into the system | Raw observations and source-derived events should persist when they affect reasoning |
| Persist | World-model memory | `world_model_store.py`, `world_model_context.py`, `world_model_analysis_recorder.py` | Store interpreted events, observations, analysis memory, and reusable context | Yes |
| Score | Opportunity engine | `opportunity_grader.py`, `opportunity_scorecard_store.py`, `style_rotation.py`, `capital_flow_engine.py` | Turn a dynamic universe into ranked, explainable candidates and deployment queues | Scorecard and candidate history should persist |
| Route | Regime-aware shadow pipeline | `regime_router.py` | Re-score opportunities under risk-on, neutral, and risk-off deployment rules | Yes, as audit output |
| Factorize | Feature registry | `factor_registry.py` | Keep normalized feature snapshots so ranking changes can be audited later | Yes |
| Replay | Experience learning | `experience_replay.py` | Compare prior contexts to later outcomes and produce pattern memory | Yes |
| Plan | Weekly strategy layer | `weekly_plan.py` | Combine core book, active profit book, regime, cash, evidence, and opportunity set into an actionable plan | Yes |
| Gate | Execution timing | `entry_timing.py` | Decide whether a valid idea is buy-now, buy-pullback, validate-first, or watch-only | Yes |
| Present | UI and monitoring | `dashboard.js`, `index.html`, `trading_desk.py` | Surface the current plan, deployment queue, world context, and intraday monitoring | No new decision logic should live only here |
| Record | Recommendation history | `agent_advice_ledger.py` | Store what the agent chose, including selected and not-selected opportunities | Yes |
| Audit | Outcome evaluation | `agent_advice_ledger.py`, `StageOutcomeEvaluator`, replay outputs | Measure expectancy, attribution, failure patterns, and strategy drift | Yes |

## Subsystem Notes

### 1. Observe Layer

Purpose:

- gather broker balances and holdings,
- refresh price and range data,
- collect news, earnings, event, and flow inputs,
- provide the raw material for both world memory and opportunity scoring.

Important modules:

- `src/mypeice/api/main.py`
- `src/mypeice/agents/investment/world_model_collector.py`
- `src/mypeice/agents/investment/sensors/`
- `src/mypeice/agents/investment/event_collector.py`

Objective note:

Observation should stay broader than a fixed watchlist. The dynamic candidate-universe rule remains the correct design direction.

### 2. World Model Memory

Purpose:

- preserve interpreted events and reusable market facts,
- expose compact recent context for downstream decision engines,
- prevent event-aware claims from being made without durable evidence.

Important modules:

- `world_model_store.py`
- `world_model_context.py`
- `world_model_analysis_recorder.py`
- `market_interpretation_engine.py`
- `market_story.py`

Objective note:

This is still the hard boundary for truthful event-aware reasoning. If a downstream recommendation uses world-event logic without persisted context, the claim is weaker and less auditable.

### 3. Market Structure and Opportunity Scoring

Purpose:

- translate market leadership, style rotation, flow, and setup quality into a ranked opportunity universe,
- turn candidate discovery into deployment-aware outputs instead of only a score list.

Important modules:

- `style_rotation.py`
- `relative_strength.py`
- `capital_flow_engine.py`
- `opportunity_grader.py`
- `opportunity_scorecard_store.py`

Objective note:

This layer answers both:

- which names rank best, and
- where active cash should go now.

That is stronger than a watchlist-style dashboard.

### 4. Factor Registry

Purpose:

- normalize factor values into a stable schema,
- preserve the evidence profile behind a candidate at the time of scoring,
- support later audits of why a rank changed.

Important modules:

- `factor_registry.py`
- routes under `/factors/*`

Objective note:

This is one of the most useful recent additions because it separates "feature state" from "final decision". That makes later replay more honest.

### 5. Regime Router

Purpose:

- evaluate the same opportunity set through multiple deployment postures,
- show how ranking changes under `growth_pipeline`, `balanced_pipeline`, and `defense_pipeline`,
- provide a shadow audit instead of silently hardcoding one regime-specific worldview.

Important modules:

- `regime_router.py`
- `/investment/regime-router/latest`

Objective note:

This is smart architecture because it makes regime sensitivity inspectable. It should remain shadow or advisory until replay evidence proves it improves outcomes.

### 6. Experience Replay

Purpose:

- record plan decisions with their context key,
- learn which recurring setups later outperformed or failed,
- provide pattern-informed expectations back to the opportunity and routing layers.

Important modules:

- `experience_replay.py`
- `/investment/experience/*`

Objective note:

This is the clearest path toward learning from outcomes without pretending the system already has a full self-improving policy loop.

### 7. Weekly Planning

Purpose:

- merge portfolio state, world context, scoring outputs, cash, and book policy into one current plan,
- keep long-horizon core logic separate from shorter-horizon active-profit logic.

Important modules:

- `weekly_plan.py`

Objective note:

This remains the center of gravity, but it is already broad. The reasonable way to extend it is to add structured upstream services, not keep absorbing raw logic into one planner.

### 8. Entry Timing

Purpose:

- own the final execution gate,
- convert plan candidates into `buy_now`, `buy_pullback`, `validate_first`, `watch_only`, or similar timing states,
- prevent ranking logic from pretending it is the same as execution permission.

Important modules:

- `entry_timing.py`

Objective note:

This separation should not be collapsed. Planning and execution gating are related, but not the same responsibility.

### 9. Dashboard and Trading Desk

Purpose:

- show the daily command center,
- expose the opportunity queue, world memory, hypotheses, and learning surfaces,
- monitor intraday state without turning the UI into the hidden decision maker.

Important modules:

- `src/mypeice/web/index.html`
- `src/mypeice/web/static/dashboard.js`
- `src/mypeice/web/static/dashboard.css`
- `trading_desk.py`

Objective note:

The dashboard should explain decisions, not secretly make them. If logic exists only in frontend rendering, trust drops quickly.

### 10. Advice Ledger and Outcome Audit

Purpose:

- record what the agent recommended,
- compare selected versus rejected opportunities,
- measure expectancy, attribution, and failure modes.

Important modules:

- `agent_advice_ledger.py`
- `StageOutcomeEvaluator`
- advice and outcome routes in `main.py`

Objective note:

This remains the key closed-loop layer for judging whether the system is actually getting smarter or only producing better-looking narratives.

## Current Recommended Mental Model

MYPEICE should be understood as:

an auditable investment workflow that observes live market and portfolio state, persists reusable world evidence, scores a dynamic opportunity universe, routes ideas by regime, gates execution separately from ranking, records every meaningful recommendation, and feeds outcome evidence back into future scoring and planning.

## Full-Stack Audit Checklist

When adding or reviewing a new engine, verify all six questions:

1. What exact inputs does it observe?
2. What state does it persist?
3. Is it producing facts, scores, recommendations, or presentation?
4. Which upstream module owns the evidence it depends on?
5. Which downstream module is allowed to act on it?
6. How will later attribution or replay judge whether it helped?
