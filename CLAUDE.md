# MYPEICE

## Purpose

MYPEICE is an AI-assisted trading research, replay, shadow-live, and portfolio decision-support platform.

The system is built to research market opportunities, evaluate them with evidence-backed workflows, simulate and replay decisions, surface portfolio/risk context, and support human-confirmed trading decisions. It is not an autonomous live-trading bot.

## Core Principles

- Never place live trades automatically.
- Default to paper trading, replay, simulation, and read-only broker sync.
- Preserve broker safety and account mutation boundaries.
- Ask before modifying broker integration, order routing, execution, or live-trading code.
- Treat dashboard recommendations as decision support, not instructions to trade.
- Prefer workflow-level replay over signal-only backtests when validating strategy changes.
- Use exact trading-day windows and the same pipeline for A/B comparisons.
- Keep candidate features in shadow or research mode until walk-forward / locked holdout evidence supports promotion.
- Be objective: do not agree with a thesis just because it sounds plausible.

## Architecture Map

- `src/mypeice/api/` - FastAPI app, dashboard routes, investment endpoints, broker/status surfaces.
- `src/mypeice/agents/investment/` - opportunity engine, ranking, risk, execution qualification, replay, dashboard artifacts, broker-facing investment services.
- `src/mypeice/agents/investment/shadow_live/` - Phase13 shadow-live candidate, gate, and execution simulation logic.
- `src/mypeice/agents/investment/brokers/` - broker client abstractions and Schwab integration surfaces.
- `src/mypeice/agents/market/`, `src/mypeice/agents/stock/`, `src/mypeice/agents/realtime/`, `src/mypeice/agents/weekly/` - market, ticker, realtime, and weekly intelligence helpers.
- `src/mypeice/web/static/` - dashboard frontend assets.
- `scripts/` - replay, audit, artifact generation, shadow-live, and research runners.
- `tests/` - unit and workflow tests.
- `docs/` - architecture notes, specs, logs, project status, research conclusions, and operational runbooks.
- `runtime/`, `outputs/`, `artifacts/`, `data/dashboard_v2/` - generated state and evidence artifacts; check whether a file is source truth or generated output before editing.

## Development Rules

- Inspect the real code path before making architecture or behavior claims.
- Use CodeGraph first when `.codegraph/` exists and you need to understand code.
- Prefer small, scoped commits.
- Write or update tests before major behavioral changes.
- Explain reasoning before refactors.
- Do not rewrite unrelated dashboard/runtime artifacts while working on source code.
- Use `PYTHONPATH=src .venv/bin/python` and `.venv/bin/pytest` for local Python execution.
- For investment validation, report what was tested, what was not tested, and whether the evidence is workflow-level or only signal-level.

## Current Goal

Build a multi-agent stock research, replay, shadow-live, and execution-support platform that can discover opportunities, validate them with repeatable evidence, manage portfolio risk, and keep live execution under explicit human control.

## Key Docs

- `AGENTS.md` - agent behavior, role boundaries, and repo-specific Codex/Claude instructions.
- `ROADMAP.md` - current project direction and promotion gates.
- `docs/architecture.md` - high-level system map.
- `docs/trading_rules.md` - safety, validation, and execution rules.
- `docs/broker_design.md` - broker integration boundaries.
- `docs/opportunity_engine_current_state.md` - current opportunity engine evidence and limitations.
- `docs/phase13_shadow_live_runtime.md` - Phase13 shadow-live runtime outputs and constraints.
- `docs/investment_agent_team.md` - original research/calculation/coordinator agent roles.
