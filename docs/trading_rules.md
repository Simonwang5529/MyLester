# MYPEICE Trading Rules

## Non-Negotiable Safety Rules

- Never place live trades automatically.
- Default to paper trading, replay, simulation, and shadow-live observation.
- Do not add Schwab order placement or account mutation without explicit human approval.
- Treat dashboard output as decision support, not trading instruction.
- Do not recommend using emergency, tuition, tax-reserved, or required cash for trading.
- Flag concentration, liquidity, stale broker data, and weak evidence before recommending exposure.

## Evidence Rules

- Prefer workflow-level replay over signal-only backtests.
- Use exact trading-day windows for replay comparisons.
- Keep A/B tests on the same pipeline and same artifact family.
- State whether a result is from replay, shadow-live, dashboard artifact, broker state, or static code inspection.
- Report trade count, candidate coverage, skipped rows, and key limitations.
- Do not call a feature useful if only a micro-reorder or partial-path improvement was shown.
- Do not promote a signal from one positive return metric.

## Execution Rules

- Execution code is high-risk. Ask before modifying it.
- Broker integration is high-risk. Ask before modifying account or order behavior.
- Paper execution simulators must match live selector semantics when they are meant to validate the same path.
- Caps are upper bounds, not mandatory position sizes.
- Prefer reduced size, replacement, or no-action when risk is high instead of forcing a trade.

## Portfolio Rules

- Check cash, gross exposure, concentration, risk score, and broker freshness before adding exposure.
- Separate buy/sell recommendation from evidence and sizing.
- Make invalidation conditions explicit.
- Treat stale broker sync as a warning even if dashboard artifacts are recently generated.

## Promotion Rules

Before promoting research logic toward production behavior, require:

- Same-engine replay evidence.
- Walk-forward or locked holdout where appropriate.
- Benchmark and selected-vs-rejected context.
- No known leakage path.
- No unexplained start-date drift.
- Tests covering changed logic.
- Human review for any execution or broker boundary.

## Current Default

MYPEICE is a research, paper, and shadow-live platform by default. Live execution remains human-controlled.
