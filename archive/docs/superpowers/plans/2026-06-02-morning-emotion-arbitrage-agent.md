# Morning Emotion Arbitrage Agent Plan

## Goal

Build a pre-market and early-session decision layer that helps identify whether there is a clean morning emotion-arbitrage setup, which ticker is the best candidate, and when the system should explicitly say `do not trade today`.

This should reduce process and behavior mistakes, not pretend to eliminate market risk.

## Product stance

- The agent is a `risk filter` and `opportunity ranker`, not an auto-buy engine.
- The first output is `should we trade today?`, not `what should we buy?`
- The default should be conservative:
  - no forced daily trade
  - no overnight assumption
  - no recommendation without defined invalidation

## Reuse existing architecture

Use the world-model stack that already exists instead of building a parallel pipeline.

- Data contracts: `src/mypeice/agents/investment/state_models.py`
- Sensors:
  - `src/mypeice/agents/investment/sensors/price_sensor.py`
  - `src/mypeice/agents/investment/sensors/flow_sensor.py`
  - `src/mypeice/agents/investment/sensors/expectation_sensor.py`
  - `src/mypeice/agents/investment/sensors/portfolio_context_sensor.py`
  - `src/mypeice/agents/investment/sensors/event_sensor.py`
  - `src/mypeice/agents/investment/sensors/macro_sensor.py`
- Interpreters:
  - `src/mypeice/agents/investment/interpreters/trend_interpreter.py`
  - `src/mypeice/agents/investment/interpreters/expectation_interpreter.py`
  - `src/mypeice/agents/investment/interpreters/macro_interpreter.py`
  - `src/mypeice/agents/investment/interpreters/portfolio_interpreter.py`
- Fusion and decision:
  - `src/mypeice/agents/investment/world_model.py`
  - `src/mypeice/agents/investment/decision_engine.py`
- API surfaces:
  - `src/mypeice/api/main.py`

## Proposed extension

Add one thin layer on top of the world model for intraday opportunity selection:

- New service: `src/mypeice/agents/investment/morning_trade_planner.py`
- Responsibility:
  - collect a candidate universe
  - score setup cleanliness
  - block low-quality or crowded setups
  - output a small ranked list plus a no-trade verdict when appropriate

## Candidate universe

Keep the universe intentionally narrow.

- Portfolio names already tracked by the system
- Existing watchlist names
- Earnings / event names inside pre-event windows
- Optional discovery slice from current alpha-radar universe

Do not let the first version scan the whole market.

## Decision flow

1. Build sensor snapshots before open and again near `09:40-09:50 ET`.
2. Use `WorldModel.build_ticker_state()` for each candidate.
3. Use `WorldModel.build_portfolio_state()` for global risk context.
4. Use a new planner score to classify each ticker:
   - `long_candidate`
   - `watch_only`
   - `avoid`
5. Return one of three day-level outcomes:
   - `trade_candidate_available`
   - `watch_only_day`
   - `no_trade_day`

## Morning setup score

Score should be transparent and mostly rule-based.

Suggested components:

- Catalyst clarity
  - earnings day
  - pre-event anticipation
  - fresh event confirmation
- Trend quality
  - `confirmation` better than `anticipation`
  - `extension` should be penalized
  - `repair` should block fresh longs
- Liquidity / tradability
  - strong dollar volume
  - price-volume confirmation
  - avoid thin names
- Expectation risk
  - crowded pre-earnings names should be penalized
  - obvious gap-and-chase conditions should be penalized
- Macro tape
  - macro headwind reduces aggressiveness or blocks trades
- Portfolio context
  - if portfolio heat is elevated, reduce or block new risk

## Hard risk gates

Planner should output `avoid` immediately when any of these are true:

- stage is `repair`
- stage is `exhaustion`
- missing critical probes
- macro stance is severe headwind and trade is non-core
- extension risk is high without fresh confirmation
- low liquidity / weak volume confirmation

This matters more than fine-tuning the ranking formula.

## Output contract

Add a compact output model, either as a new dataclass or a new API response shape.

Suggested fields:

- `ticker`
- `day_status`
- `setup_label`
- `entry_bias`
- `invalidates_if`
- `why_now`
- `why_not_now`
- `confidence`
- `risk_level`
- `needs_market_open_confirmation`

## API plan

Add one route instead of many:

- `GET /investment/morning-trade-board`

Response should include:

- day-level verdict
- ranked candidates
- blocked candidates with reasons
- macro context
- portfolio heat
- missing probes summary

## Testing plan

Keep tests scenario-heavy.

- `tests/test_morning_trade_planner.py`
  - no-trade day on macro headwind
  - confirmation beats anticipation
  - extension gets blocked
  - repair gets blocked
  - low-liquidity setup gets blocked
  - portfolio heat suppresses new risk
- API tests
  - route returns stable schema
  - route can return empty candidate list with explicit no-trade verdict

## Rollout plan

Phase 1:

- use only current sensors and interpreters
- no new external data vendors
- portfolio + watchlist + earnings-window universe only

Phase 2:

- optionally reuse alpha-radar discovery names
- add intraday open confirmation logic
- add journaling for setup quality versus realized outcome

## Success criteria

This feature is useful only if it improves selectivity.

Measure:

- fewer low-quality forced trades
- explicit no-trade days
- ranked outputs with reasons that are auditable
- post-trade review shows blocked setups were genuinely lower quality

## Important non-goal

This system should not claim it lowers market risk in the absolute sense.
It only lowers:

- emotional impulse risk
- inconsistency risk
- missing-information risk

It does not remove:

- gap risk
- crowded-trade unwind risk
- execution/slippage risk
- bad-model risk
