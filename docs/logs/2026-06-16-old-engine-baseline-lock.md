# Old Engine Baseline Lock

Date: 2026-06-16

Scope: Phase 13 shadow-live old engine. This engine is kept running only as
forward data collection, a live baseline, and a warm runtime pipeline.

## Decision

- Freeze old-engine strategy semantics. Do not tune ranking, sizing, score
  thresholds, or opportunity-trigger parameters in this lane.
- Keep the lane running only for out-of-sample evidence collection and future
  old-vs-new overlap comparison.
- Treat old-engine P&L as baseline telemetry, not as strategy validation.
- Preserve paper/shadow-only execution. No live order path is enabled.

## Code Lock

The shadow-live artifacts now carry these explicit labels:

- `engine_lineage_label`: `old_engine_baseline`
- `strategy_code_status`: `frozen_baseline`
- `pnl_interpretation`: `forward_data_collection_not_strategy_validation`

Labels are written to:

- `shadow_daily_report.json`
- `shadow_signal_ledger.jsonl`
- `shadow_paper_trades.jsonl`
- `shadow_paper_trades.csv`
- `shadow_quote_cache.json`
- quote-cache refresh return payloads

## Safety Check

- `run_phase13_snapshot()` and `refresh_phase13_quote_cache()` call
  `ensure_market_data_only()` before using the injected client.
- `ensure_market_data_only()` rejects clients exposing order/account mutation
  methods such as `place_order`, `replace_order`, `cancel_order`,
  `submit_order`, `create_order`, or `mutate_account`.
- Daily reports continue to assert:
  - `trading_enabled: false`
  - `schwab_order_endpoints_enabled: false`
  - `account_mutation_enabled: false`

## Known Defects (do NOT fix in this lane — fix in the new engine)

These are recorded so the frozen baseline's quirks are documented without
breaking the OOS freeze. Fixing any of them = unfreezing the baseline and
restarting the OOS clock.

### D1 — stale-decision-price stop → fill-on-stop instant flip (秒平)

- **Observed**: 2026-06-16. QBTS BUY 11:05 ET (probe, EXTENDED_ALPHA_QUALIFIED,
  fill 24.94) → SELL 11:06 ET (exit, `hard_stop`, fill 24.91, realized
  -0.16%). Bought and stopped out one minute apart.
- **Root cause**: the stop is anchored to the **decision-snapshot** reference
  price, not to the actual fill price. QBTS candidate had
  `entry_price = 26.855`, `stop_price = 25.6465` (= 26.855 × 0.955, ~4.5%
  below the reference). But the probe actually filled at 24.94 after QBTS had
  already dropped ~7% between decision snapshot and execution. The fill price
  (24.94) was already below the pre-computed stop (25.65), so `exit_engine`
  triggered `hard_stop` immediately: "Current price 24.94 is at or below stop
  25.65." Net effect: the engine bought a name that was already below its own
  stop, then exited on the next tick.
- **Why it matters**: any name that gaps/drops between the decision snapshot
  and execution can be entered already-stopped, producing churn trades that
  lose the spread+slippage for nothing and pollute baseline telemetry.
- **Fix in new engine (pick one)**:
  1. Recompute the stop off the **actual fill price** (fill × stop_pct), not
     the stale `entry_price`; or
  2. Add a pre-entry guard: if current price is already at/below the would-be
     stop (or has dropped > X% from the decision snapshot), **skip the probe**
     entirely — never enter a name already below its own stop.

## Verification

- `PYTHONPATH=src:. .venv/bin/pytest tests/test_shadow_live_daily_report.py tests/test_phase13_schwab_shadow_live.py`

