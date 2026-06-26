# Phase13 Audit Observability Landing Plan - 2026-06-17

## Goal

Land the fastest useful subset of the external research without changing Lester Engine trading decisions or touching live broker/order behavior.

## Landed Scope

1. Runtime audit events
   - `shadow_run_events.jsonl` is appended on every `run_phase13_snapshot()`.
   - Current event types: `QuoteSnapshot`, `CandidateSnapshot`, `GateDecision`, optional `ExitReview`, optional `PaperFill`, `LedgerMutation`, `DailyReport`.

2. Run metadata
   - `shadow_daily_report.json` now includes `run_metadata` with run id, trigger source, optional scheduled time, started/finished timestamps, duration, quote tickers, candidate count, signal row count, and paper trade count.

3. Blocker attribution
   - `shadow_daily_report.json` now includes `blocker_attribution`, grouped by blocker reason and blocker stage.
   - This makes "why no trade?" inspectable without reading the full signal ledger.

4. Exit decision trace
   - Each open-position exit review now includes a `decision_trace` across the fixed rule order:
     hard stop, thesis invalidation, market failure, event exhaustion, early protection, profit protection, trailing stop, time stop.

## Explicit Non-Goals

- No Schwab order endpoints.
- No live account mutation.
- No selector/ranking change.
- No risk-rule or exit-rule behavior change.
- No migration to an external trading engine.

## Verification

Focused and full Phase13 shadow-live tests passed:

```bash
PYTHONPATH=src:. .venv/bin/pytest -q tests/test_phase13_schwab_shadow_live.py
```
