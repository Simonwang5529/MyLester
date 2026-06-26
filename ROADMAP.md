# MYPEICE Roadmap

## Current Direction

MYPEICE is moving toward a multi-agent investment research and execution-support system with strong evidence boundaries:

1. Discover opportunities broadly.
2. Classify candidates through layered opportunity, risk, and execution protocols.
3. Validate changes through same-pipeline replay and shadow-live observation.
4. Surface recommendations in the dashboard with broker freshness, risk, and attribution context.
5. Keep live execution human-confirmed and safety-preserving.

## Near-Term Priorities

### 1. Project Context and Architecture Memory

- Keep `CLAUDE.md`, `AGENTS.md`, and `ROADMAP.md` current.
- Keep `docs/architecture.md`, `docs/trading_rules.md`, and `docs/broker_design.md` as stable entry points.
- Link new specs and audit reports from the relevant entry docs instead of leaving them only as isolated files.

### 2. Phase13 Shadow-Live Evidence

- Preserve Phase13 as shadow-only until the observation window and validation gates are complete.
- Validate selector, retention, sizing, and execution changes through the same shadow replay pipeline.
- Report exact trading-day coverage, trade counts, and layer attribution.

### 3. Opportunity Engine Validation

- Continue separating discovery quality from monetization quality.
- Validate Flow, Recovery, Catalyst/Event, Macro, Risk, and Execution layers against their own jobs.
- Judge the full engine primarily by realized workflow-level return, benchmark-relative behavior, and robustness.

### 4. Dashboard Truth and Broker Freshness

- Keep dashboard artifacts evidence-backed.
- Surface stale broker sync directly.
- Avoid treating recent generated artifacts as proof that broker state is fresh.

### 5. Research Promotion Discipline

- Keep new signals, selectors, and allocators in candidate/shadow mode until they pass repeatable evidence gates.
- Use walk-forward or locked holdout before promotion.
- Treat micro-reorders and partial improvements as partial, not as proof of alpha.

## Promotion Gates

A feature is not production-ready just because a backtest looks good. Promotion requires:

- Same-pipeline A/B comparison.
- Clear tested/not-tested scope.
- Exact trading-day window.
- Sufficient candidate/trade coverage.
- Benchmark and selected-vs-rejected context where relevant.
- No unexplained leakage, start-date drift, or mixed execution path.
- Tests for changed behavior.
- Explicit broker safety review if execution or broker code is touched.

## Current Caution

Existing evidence suggests there are useful layers in the system, but the full engine should not be treated as proven deployable alpha without continued replay, shadow-live, and attribution evidence.
