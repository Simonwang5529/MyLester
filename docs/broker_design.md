# Broker Design

## Purpose

The broker layer exists to provide account, position, quote, and freshness context to the research and dashboard system while preserving a hard safety boundary around live execution.

## Current Boundary

Default broker behavior should be:

- Read-only account status.
- Read-only balance and position sync.
- Read-only quote / market-data access.
- Paper-trade and shadow-live execution ledgers.
- Freshness reporting in dashboard and status endpoints.

Default broker behavior should not be:

- Autonomous live order placement.
- Silent account mutation.
- Implicit order submission from dashboard actions.
- Hidden promotion from paper trading to live trading.

## Integration Areas

- `src/mypeice/agents/investment/brokers/` - broker client and provider surfaces.
- `src/mypeice/api/main.py` - broker status, sync, and dashboard wiring.
- `src/mypeice/agents/investment/dashboard_v2.py` - broker freshness and read-only broker context in dashboard artifacts.
- `runtime/` - runtime ledgers and shadow-live state.

## Freshness Rules

- Dashboard refresh should expose broker sync freshness.
- A recent generated artifact does not prove broker data is fresh.
- Stale broker data should downgrade confidence and be visible to the operator.

## Execution Review Rule

Any change that adds or modifies broker order placement, order cancellation, live execution routing, credential scope, or account mutation requires explicit review before implementation.

## Phase13 Rule

Phase13 remains shadow-only unless explicitly promoted through reviewed evidence and safety gates:

- no live orders
- no Schwab order endpoints
- no real position mutation
- paper ledgers only
