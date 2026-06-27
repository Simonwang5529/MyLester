# MYPEICE Project Workflow Flowchart Log

Generated at: 2026-06-04 22:46 EDT

## Executive Summary

MYPEICE started as a natural-language data finder, but the active project shape is now an investment-agent system built around portfolio state, persistent world-model memory, weekly planning, entry timing, trading-desk monitoring, and recommendation attribution.

The most important architectural point is that the system should not be treated as a simple recommendation generator. Its strongest design is the closed loop:

Market data -> candidate generation -> advice ledger -> execution or paper outcome -> outcome ledger -> performance attribution -> future world-model context.

This is the part that can make the agent improve over time. If a module gives event-aware advice without persisting the event context into the world-model database, that advice is structurally weaker because it cannot be audited or reused later.

## System Flowchart

```mermaid
flowchart TD
    U["User / Dashboard / CLI"] --> API["FastAPI API Layer<br/>src/mypeice/api/main.py"]

    API --> DF["Data Finder<br/>natural-language dataset search"]
    API --> INV["Investment Agent Core"]

    INV --> BROKER["Broker Sync Layer<br/>Schwab or MockBroker<br/>read-only"]
    INV --> PORT["Portfolio Store<br/>positions, cash, P&L<br/>InvestmentStore SQLite"]
    INV --> PRICE["Market Data Layer<br/>yfinance, Schwab market data,<br/>Alpha Vantage, price ranges"]
    INV --> RESEARCH["Research + Event Layer<br/>news, earnings, market story,<br/>small-cap/gem research"]

    BROKER --> PORT
    PRICE --> PORT
    RESEARCH --> WMDB["World Model Database<br/>interpreted_events, raw_observations,<br/>price bars, analysis journal, outcomes"]

    WMDB --> WMCTX["WorldModelContextProvider<br/>compact ticker memory"]
    WMCTX --> WEEKLY["WeeklyPlanService<br/>core review + active profit plan"]
    PORT --> WEEKLY
    PRICE --> WEEKLY
    RESEARCH --> WEEKLY

    WEEKLY --> ENTRY["EntryTimingService<br/>single source of truth for entry timing"]
    ENTRY --> WEEKLY

    WEEKLY --> PLAN["Weekly Plan Output<br/>Core Book Review<br/>Active Profit Plan<br/>candidate funnel<br/>actions"]
    ENTRY --> TIMING["Entry Timing Snapshot<br/>buy_now / buy_pullback / watch_only"]

    PLAN --> RECORDER["WorldModelAnalysisRecorder<br/>persist reasoning snapshot"]
    TIMING --> RECORDER
    RECORDER --> WMDB

    PLAN --> LEDGER["AgentAdviceLedger<br/>advice + opportunities"]
    TIMING --> LEDGER
    LEDGER --> ATTR["Outcome / Expectancy / Attribution<br/>selected vs not_selected<br/>max_gain / drawdown"]

    WMDB --> EVAL["StageOutcomeEvaluator<br/>checks whether prior reasoning worked"]
    EVAL --> WMDB

    PLAN --> DASH["Dashboard Rendering<br/>src/mypeice/web/static/dashboard.js"]
    TIMING --> DASH
    LEDGER --> DASH
    WMDB --> DASH

    INV --> TD["TradingDeskService<br/>live positions, alerts,<br/>intraday radar, AI feed"]
    WMCTX --> TD
    PORT --> TD
    PRICE --> TD
    TD --> DASH
```

## 1. User and API Entry Layer

Primary file:

- `src/mypeice/api/main.py`

The FastAPI layer is the main integration surface. It exposes both the older data-finder interface and the newer investment-agent routes. In practice, the investment routes now carry most of the project complexity.

Important routes:

- `/investment/broker/sync-analysis`: full broker sync, reconcile, weekly plan, entry timing, world-model recording, and advice-ledger recording.
- `/investment/weekly-plan`: generates the weekly strategy plan and persists advice/analysis records.
- `/investment/entry-timing/refresh`: refreshes near-term entry timing and stores entry-timing snapshots.
- `/investment/agent-advice/latest`: reads recent advice rows.
- `/investment/agent-advice/opportunities`: reads selected and not-selected opportunity snapshots.
- `/investment/agent-advice/expectancy`: evaluates forward-return expectancy.
- `/investment/agent-advice/attribution`: groups performance by theme, source, action, or other fields.
- `/investment/market-story/generate`: creates market-story artifacts and persists interpreted events into the world-model path.

Objective assessment: this file is doing a lot of orchestration. That is convenient, but it creates risk that future endpoints may forget to call the recorder or ledger. Any new analysis endpoint should explicitly answer: does this need world-model persistence, advice-ledger persistence, or both?

## 2. Portfolio, Broker, and Market Data Layer

The broker integration is intentionally read-only. It syncs positions, balances, and broker state, but does not place trades.

Main responsibilities:

- Broker layer reads Schwab or mock data.
- Portfolio service stores reconciled positions and portfolio state.
- Price providers supply current quotes and historical ranges.
- Allocation service uses portfolio state and available cash to build initial buy-plan math.

This layer answers:

- What do I own?
- How much cash is available?
- What is the current P&L and exposure?
- What price data is available for technical and outcome checks?

The rest of the agent should not make serious recommendations without this layer being fresh enough for the decision horizon.

## 3. Research, Event, and World-Model Memory Layer

Primary files:

- `src/mypeice/agents/investment/world_model_store.py`
- `src/mypeice/agents/investment/world_model_context.py`
- `src/mypeice/agents/investment/world_model_analysis_recorder.py`
- `src/mypeice/agents/investment/market_story.py`
- `src/mypeice/agents/investment/market_interpretation_engine.py`

The world-model database is the durable memory for interpreted facts and analysis history. It stores:

- `interpreted_events`: event-aware market facts, affected tickers, direction, confidence, time horizon, money type, expected mechanism, invalidators, lifecycle status, and event taxonomy.
- `raw_observations`: raw source observations such as news and event items.
- `price_bars_cache` and `price_bars_30m`: cached intraday price data.
- analysis records: ticker-level judgments made by the system.
- outcome records: later evaluation of whether prior judgments worked.

`WorldModelContextProvider` converts the database into compact ticker context:

- recent events
- recent observations
- event track record
- recent failed patterns
- memory signal

This is the system's shared fact layer. Weekly planning, entry timing, and trading desk should consume this context rather than each inventing a separate market story.

Hard rule: downstream recommendations should not claim event-aware reasoning unless relevant event context is persisted in `interpreted_events` and visible through `WorldModelContextProvider`.

## 4. Weekly Planning Layer

Primary file:

- `src/mypeice/agents/investment/weekly_plan.py`

`WeeklyPlanService` builds the main plan shown on the dashboard. It combines:

- broker cash and portfolio state
- dynamic universe construction
- core and satellite target weights
- market regime
- style rotation
- relative strength
- allocation math
- world-model context
- market interpretation
- gem candidates
- exit plans
- candidate funnel
- actions and daily playbook

The weekly plan splits the account into two conceptual books:

- Core Book: long-term anchors and multi-month holding logic.
- Active Profit Book: shorter-horizon, opportunity-driven capital.

This split matters. Treating the whole account as one blended conservative portfolio would make the agent less aligned with the actual objective.

Current design strength:

- `weekly_plan` defers entry gating to `EntryTimingService`.
- It back-propagates entry-timing decisions into allocation rows and dashboard-facing verdicts.
- It builds a candidate funnel, including rejected or not-selected candidates, which is important for later attribution.

Current design risk:

- `WeeklyPlanService` is large and combines many responsibilities. That is manageable while tests stay strong, but future feature additions should be careful not to hide new decision rules inside presentation helpers.

## 5. Entry Timing Layer

Primary file:

- `src/mypeice/agents/investment/entry_timing.py`

`EntryTimingService` turns allocation candidates into near-term execution verdicts. It uses:

- allocation rows
- current and historical prices
- technical levels
- earnings calendar
- macro events
- recent world-model events
- planned capital amount

It outputs:

- action
- confidence
- entry status
- entry block reason
- same-day plan
- entry zone
- first tranche amount
- invalidation logic
- earnings and macro risk context

Important statuses:

- `buy_now`: entry is currently allowed.
- `buy_pullback`: candidate is valid but needs a better entry zone.
- `watch_only`: no capital should be deployed now.

This module should remain the single source of truth for entry timing. Weekly plan can rank and explain opportunities, but it should not override entry timing with a separate execution rule.

## 6. Sync and Analyze Full Loop

The most complete operational loop is `/investment/broker/sync-analysis`.

```mermaid
flowchart LR
    A["broker_agent.sync_all"] --> B["reconcile_to_portfolio"]
    B --> C["weekly_plan_service.generate"]
    C --> D["entry_timing_service.refresh"]
    D --> E["WorldModelAnalysisRecorder.record_weekly_plan"]
    D --> F["AgentAdviceLedger.record_weekly_plan"]
    E --> G["future outcome evaluation"]
    F --> H["expectancy / attribution"]
```

This route does more than produce a report. It preserves the decision state for future audit:

- broker sync result
- reconciled portfolio
- cash available
- weekly plan
- entry timing
- world-model analysis record
- agent advice record

That is the right pattern. Future "analysis" actions should follow this model unless there is a clear reason not to persist.

## 7. Advice Ledger and Attribution Layer

Primary file:

- `src/mypeice/agents/investment/agent_advice_ledger.py`

The advice ledger is intentionally separate from the world-model database.

World model stores:

- interpreted facts
- observations
- analysis memory
- outcome memory

Advice ledger stores:

- what the agent recommended
- ticker
- action
- rank
- planned amount
- confidence
- theme
- regime
- evidence JSON
- features JSON
- event IDs
- selected and not-selected opportunity snapshots
- path-style outcome metrics

This separation is good architecture. If these concerns are mixed, the system cannot cleanly distinguish "what the world looked like" from "what the agent chose to do."

The most important attribution idea is to record both selected and not-selected candidates. If only filled recommendations are tracked, the system cannot know whether rejected candidates later outperformed selected ones.

## 8. Trading Desk Layer

Primary file:

- `src/mypeice/agents/investment/trading_desk.py`

The trading desk is a real-time or intraday companion to the weekly plan. It handles:

- live positions
- trend snapshots
- P&L-aware position verdicts
- volume status
- intraday signal classification
- alerts
- AI commentary feed
- world-model-aware position context

The difference between weekly plan and trading desk:

- Weekly plan: strategy and allocation for the current week.
- Entry timing: whether an entry is allowed now.
- Trading desk: live monitoring, alerts, and intraday decision support.

These should stay distinct. If trading desk starts making long-horizon allocation decisions, or weekly plan starts making intraday scalping calls, the architecture will become harder to trust.

## 9. Dashboard Layer

Primary files:

- `src/mypeice/web/index.html`
- `src/mypeice/web/static/dashboard.js`
- `src/mypeice/web/static/dashboard.css`

The dashboard renders:

- weekly plan
- entry timing
- world memory
- agent advice
- trading desk panels
- broker sync status
- candidate and opportunity views

The dashboard should be treated as the presentation surface, not the decision authority. If decision logic appears only in JavaScript rendering, it becomes hard to test and hard to audit.

## 10. Recommended Mental Model

The most reasonable way to understand the project is:

```mermaid
flowchart TD
    A["Observe<br/>prices, broker, news, earnings, events"] --> B["Interpret<br/>world model + market interpretation"]
    B --> C["Plan<br/>Core Book + Active Profit Book"]
    C --> D["Gate<br/>entry timing and risk controls"]
    D --> E["Present<br/>dashboard and trading desk"]
    E --> F["Record<br/>world-model analysis + advice ledger"]
    F --> G["Evaluate<br/>outcomes, expectancy, attribution"]
    G --> B
```

In one sentence:

MYPEICE is becoming a persistent investment decision system that observes the market, interprets events, separates long-term core holdings from active-profit trades, gates entries through execution logic, records every meaningful recommendation, and uses later outcomes to improve future reasoning.

## 11. Objective Architecture Notes

Strengths:

- The system is moving beyond one-off LLM advice into persistent, auditable reasoning.
- World-model memory and advice ledger are separated correctly.
- Entry timing has the right role as the execution gate.
- Core Book and Active Profit Book separation matches the actual portfolio objective better than generic wealth-management framing.
- Selected and not-selected opportunity tracking creates the basis for real attribution.

Risks:

- `api/main.py` is a heavy orchestration file, so new endpoints may accidentally skip persistence.
- `WeeklyPlanService` is large and should be protected by focused tests when new logic is added.
- README no longer reflects the true center of gravity of the project.
- Some design strength depends on discipline: no event-aware claim should bypass persisted event context.
- Dashboard rendering should not become a hidden decision layer.

Practical rule for future work:

Every new investment-analysis feature should explicitly define:

1. What data it observes.
2. What state it persists.
3. Which module owns the decision.
4. Whether the output is a fact, a recommendation, or a presentation view.
5. How the result can be evaluated later.
