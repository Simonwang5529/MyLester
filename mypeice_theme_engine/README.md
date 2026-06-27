# Mypiece Theme Engine - Minimal Core

## What This Is

This is no longer a broad LLM-driven alpha engine.

It is a risk-controlled static/semi-static thematic beta engine. It holds a
fixed Emerging Tech + Energy basket, applies three risk controls
(volatility targeting, moving-average filter, drawdown state machine), and
produces deterministic shadow portfolio logs.

Current deployment status: shadow-trading candidate only. Not live.

## Active Strategies

| Strategy | Vol Target | MA Filter | DD Exit | Avg Exposure |
|----------|------------|-----------|---------|--------------|
| hybrid__full_v2_aggressive | 30% / 20d | basket < 20MA -> 50% | -20% -> cash | 65.9% |
| hybrid__vol20_basket50ma_dd10 | 20% / 40d | basket < 50MA -> cash | -12% -> cash | 52.6% |

Both strategies are frozen under `phase5_1_frozen`. Do not modify them in
place. Any change requires a new strategy ID.

## Main Remaining Risk

The surviving engine is still regime-dependent. Phase 6 concluded
`THEME_ENGINE_REQUIRES_REGIME_WORK`, with the weakest behavior appearing in
bear conditions rather than in QQQ beta alone.

## Directory Layout

```text
config/             Frozen parameters and basket definitions
src/                Standalone engine modules
tests/              Unit and integration tests
reports/            Distilled research conclusions
outputs/            Runtime artifacts; committed fingerprint is the audit trail
archive_reference/  Notes on archived or frozen legacy modules
```

## Running

```bash
pip install yfinance pyyaml pytest
PYTHONPATH=src pytest tests/ -v
```

Backtests require internet access for `yfinance`. Unit and integration tests use
synthetic data only.

## Acceptance Criteria

- Runs independently from `src/mypeice/`
- No LLM score or dynamic ranking required
- Two frozen strategies covered by integration tests
- Every exposure change traceable to `vol_target`, `MA_filter`,
  `drawdown_state`, or `reentry_state`
- `outputs/strategy_fingerprint.json` committed as audit trail
