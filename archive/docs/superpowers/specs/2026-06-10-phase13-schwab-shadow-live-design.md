# Phase 13 Schwab Shadow Live Market Data And Paper Trading Design

**Date:** 2026-06-10
**Status:** Design approved for implementation planning
**Deployment verdict target:** `SHADOW_LIVE_READY_FOR_30D_OBSERVATION`

---

## 1. Objective

Use Schwab real-time market data to run 30 trading days of shadow-live paper trading without placing real orders.

Phase 13 moves the system from historical replay into reality-checked observation. It must answer two questions that backtests cannot answer:

1. What price was actually available when the signal appeared?
2. Does the 1D / 3D forward edge still exist after real-time signal generation, bid/ask execution, and conservative slippage?

This phase is not live trading. Schwab is used only for market data, real timestamps, optional read-only account context, and historical price data needed for forward outcome tracking.

---

## 2. Hard Boundaries

Phase 13 must never:

- Place live orders.
- Call Schwab order placement endpoints.
- Mutate Schwab account state.
- Open real positions.
- Use backtest close prices as simulated entries.
- Use `last` price as the execution fill.
- Promote `phase5_legacy` as a deployable path.
- Change discovery, ranking, risk, protocol, or strategy thresholds.

The Schwab client already follows the correct boundary: `SchwabBrokerClient` is read-only and intentionally exposes no order placement methods. Phase 13 must preserve that property.

Allowed Schwab usage:

- `/quotes`
- `/pricehistory`
- account read-only endpoints only if explicitly needed for context

Forbidden Schwab usage:

- order placement
- order replacement
- order cancellation
- any account mutation endpoint

---

## 3. System Flow

```
Schwab Market Data
  -> Real-Time Snapshot Logger
  -> Signal Engine Refresh
  -> Paper Execution Simulator
  -> Shadow Position Ledger
  -> Forward Outcome Tracker
  -> Daily Shadow Report
```

The system runs as an observation loop. Each run captures the current market data, evaluates the frozen signal engine, simulates conservative paper fills, updates shadow positions, updates matured forward outcomes, and writes a daily report.

---

## 4. Module Layout

Create a bounded package:

```
src/mypeice/agents/investment/shadow_live/
  __init__.py
  schwab_market_data.py
  realtime_signal_logger.py
  paper_execution_simulator.py
  shadow_position_ledger.py
  forward_outcome_tracker.py
  daily_shadow_report.py
```

Create one script entrypoint:

```
scripts/phase13_schwab_shadow_live.py
```

The package owns Phase 13 shadow-live behavior. It may call existing quote providers and signal-generation code, but existing production ranking, broker, dashboard, theme-engine, and Phase 12 replay code must not be rewritten as part of this phase.

---

## 5. Data Artifacts

Runtime files are appendable or replaceable operational ledgers:

```
shadow_quote_cache.json
shadow_signal_ledger.jsonl
shadow_paper_trades.jsonl
shadow_positions.json
shadow_forward_outcomes.jsonl
shadow_daily_report.json
```

Recommended output directory:

```
runtime/shadow_live/phase13/
```

The files are runtime truth, not source code. They should be gitignored if the directory is not already ignored.

---

## 6. Operating Cadence

Phase 13 is a real-time shadow observation process, not an end-of-day backtest.

Minimum operating modes:

- `snapshot_once`: run one immediate Schwab quote capture, signal refresh, paper simulation, outcome update, and report write.
- `market_hours_loop`: run repeatedly during regular market hours at a configured interval.
- `end_of_day_report`: finalize the day after market close using the same ledgers.

Default decision loop interval:

- 15 minutes during regular market hours.

Default quote-cache loop interval:

- 1 minute during regular market hours.

Phase 13E splits observation cadence from decision cadence:

- `quote_refresh_interval = 60` seconds.
- `decision_refresh_interval = 900` seconds.
- The quote loop refreshes only `shadow_quote_cache.json`.
- The quote loop must not rerun Discovery, Score, candidate construction, ranking, risk rules, or paper execution.
- The decision loop may run the frozen candidate/decision path and must consume the freshest cached quote available for each ticker.

Allowed cadence modes:

- `5m`
- `15m`
- `30m`
- `snapshot_once`
- `end_of_day_report`

If `5m` is used, the daily report must emit `cadence_warning = "high_frequency_observation_mode"`.

The implementation must be re-runnable. Re-running the same timestamp/ticker/protocol observation must not duplicate paper entries. Dedupe keys should include:

- trading date
- timestamp bucket or run id
- ticker
- protocol name
- side

If the system is started outside market hours, it may still write a status report, but it must not pretend that delayed or stale quotes are real-time executable quotes.

---

## 7. Signal Ledger Contract

Every generated candidate must be logged, including blocked or missing-quote candidates.

Minimum signal row:

```json
{
  "run_id": "2026-06-10T14:35:08Z",
  "timestamp": "2026-06-10T14:35:08Z",
  "decision_timestamp": "2026-06-10T14:35:08Z",
  "ticker": "NVDA",
  "signal_state": "ACTIONABLE_SMALL_TRADE",
  "rank": 1,
  "bid": 201.12,
  "ask": 201.18,
  "last": 201.15,
  "mark": 201.16,
  "quote_time": "2026-06-10T14:35:07Z",
  "last_quote_update": "2026-06-10T14:35:07Z",
  "quote_age_seconds": 1.0,
  "quote_refresh_interval": 60,
  "decision_refresh_interval": 900,
  "spread_bps": 2.98,
  "simulated_entry_price": 201.2202,
  "side": "BUY",
  "protocol_name": "risky_bucket_followthrough_protocol",
  "add_allowed": false,
  "same_day_add_blocked": true,
  "paper_trade_created": true,
  "blocked_reason": null,
  "source": "schwab_market_data"
}
```

If `bid`, `ask`, or quote timestamp is missing, the row is still logged but `paper_trade_created` must be false and `blocked_reason` must be set to a specific value such as `missing_bid_ask` or `missing_quote_time`.

---

## 8. Paper Execution Rules

Eligible entries:

- Top 3 is the primary execution bucket.
- Top 1 and Top 5 are diagnostic buckets and must be logged for forward comparison.
- `ACTIONABLE_SMALL_TRADE` only.
- `risky_bucket_followthrough_protocol` only.
- No same-day add.
- `ADD_ALLOWED` is tracked for analysis but does not allow same-day automatic add.
- An add can only be considered after follow-through is observed by the existing protocol.

Only Top 3 creates paper trades by default. Top 1 and Top 5 diagnostic rows must not create duplicate paper trades unless explicitly configured in a later approved phase.

Execution pricing:

- Buy fill = `ask * (1 + slippage_bps / 10000)`.
- Sell fill = `bid * (1 - slippage_bps / 10000)`.
- Default slippage = 10 bps.
- Configurable allowed range = 5 to 20 bps.
- `last`, `mark`, and historical close may be logged as context but cannot be used as the simulated fill.

Position behavior:

- A ticker cannot be opened twice on the same trading day.
- The ledger must preserve open positions between runs.
- Position state is local shadow state only.
- No position update may call Schwab account mutation endpoints.

Quote freshness:

- `bid` must be present.
- `ask` must be present.
- `quote_time` must be present.
- `freshness_seconds` must be less than or equal to 120 seconds by default.
- Phase 13E daily reports must preserve quote freshness audit fields:
  `blocked_stale_quote_count`, `quote_age_distribution`,
  `stale_quote_alpha_lost`, `what_if_60s`, and `what_if_120s`.
- `market_session` must equal `regular`.

If any condition fails, the signal remains logged but `paper_trade_created = false`.

---

## 9. Forward Outcome Tracking

The forward tracker updates outcomes for logged paper entries after the required horizon matures.

Required horizons:

- 1 trading day realized forward return
- 3 trading day realized forward return
- 3 trading day MAE
- 3 trading day MFE

Outcomes must use real post-entry data. If the needed data is unavailable, the row remains pending with a reason such as `horizon_not_matured` or `price_history_unavailable`.

The tracker must distinguish:

- realized 1D outcome
- pending 3D outcome
- missing data
- blocked signal with no paper fill

---

## 10. Daily Shadow Report

Each trading day produces `shadow_daily_report.json`.

Required fields:

```json
{
  "date": "2026-06-10",
  "run_id": "2026-06-10T20:05:00Z",
  "trading_enabled": false,
  "schwab_order_endpoints_enabled": false,
  "account_mutation_enabled": false,
  "cadence": "15m",
  "signals_generated": 7,
  "paper_trades_opened": 2,
  "paper_trades_closed": 1,
  "paper_pnl": 123.45,
  "open_positions": 3,
  "realized_forward_1d_count": 4,
  "pending_forward_3d_count": 6,
  "slippage_estimate_bps": 10.0,
  "missed_signal_count": 1,
  "blocked_reasons": {
    "missing_bid_ask": 1
  },
  "top1_forward_pending_count": 1,
  "top3_forward_pending_count": 3,
  "top5_forward_pending_count": 5,
  "add_allowed_count": 1,
  "non_add_actionable_count": 2,
  "add_allowed_forward_1d_pending": 1,
  "add_allowed_forward_3d_pending": 1,
  "daily_verdict": "SHADOW_OK"
}
```

Allowed daily verdicts:

- `SHADOW_OK`
- `SHADOW_OK_WITH_WARNINGS`
- `SHADOW_BLOCKED`

`SHADOW_OK_WITH_WARNINGS` is appropriate when the system runs but has non-fatal issues such as a small number of missing quotes. `SHADOW_BLOCKED` is required when no reliable quote capture occurred, ledgers cannot be written, or the signal path cannot be refreshed.

---

## 11. Thirty-Day Pass Standard

After at least 30 trading days, Phase 13 can pass only if all of the following hold:

- Top3 paper 1D forward alpha is greater than 0.
- Top3 paper 3D forward alpha is greater than 0.
- Top1 and Top5 diagnostic forward outcomes are separately available for comparison.
- `ADD_ALLOWED` candidates beat non-`ADD_ALLOWED` candidates.
- MAE remains controlled relative to the Phase 12 / protocol stop assumptions.
- Actual entry slippage is not large enough to erase the observed edge.
- The system does not overtrade.
- No live orders were placed.
- No Schwab order endpoints were called.
- No account mutation occurred.
- Ledger writes are complete, deduped, and replayable.

Failing any safety boundary is an immediate stop, even if paper returns are positive.

---

## 12. Implementation Testing Standard

Tests must use fake Schwab quote and price-history providers. Unit tests must prove:

- missing bid/ask blocks paper fill but still logs the signal
- stale quotes block paper fill but still log the signal
- outside regular session blocks paper fill but still logs the signal
- buy fills use ask plus slippage
- sell fills use bid minus slippage
- `last` is never used as fill price
- Top3 filtering is enforced
- Top1 and Top5 diagnostic rows are logged
- non-`ACTIONABLE_SMALL_TRADE` signals do not create trades
- same-day duplicate opens are blocked
- duplicate timestamp/ticker/protocol observations do not create duplicate trades
- forward outcomes remain pending until the horizon matures
- stale or outside-hours quotes do not become executable paper fills without an explicit stale quote warning
- daily report emits the required verdict fields
- the Schwab client exposes no order placement method used by Phase 13

Any optional live Schwab smoke test must be manually invoked and must use market-data endpoints only.

---

## 13. Non-Goals

Phase 13 does not:

- Add automated trading.
- Build a broker execution system.
- Optimize thresholds.
- Change the Opportunity Engine scoring.
- Change `risky_bucket_followthrough_protocol`.
- Replace Phase 12 historical replay.
- Claim deployment readiness before the 30-trading-day observation window completes.

The only acceptable initial completion verdict is:

`SHADOW_LIVE_READY_FOR_30D_OBSERVATION`
