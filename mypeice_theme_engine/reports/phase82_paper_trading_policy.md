# Phase 8.2: Stage 0 Paper Trading Governance Policy

**Status:** ACTIVE — Stage 0 Paper Trading  
**Approved:** 2026-06-09  
**Live trading:** DISABLED  
**Broker connection:** NONE  

---

## Strategy Roles

| Strategy                      | Role         | Paper Allocation |
|-------------------------------|--------------|-----------------|
| hybrid__vol20_basket50ma_dd10 | PRIMARY      | 100%            |
| hybrid__full_v2_aggressive    | SHADOW_ONLY  | 0%              |

The shadow strategy (`hybrid__full_v2_aggressive`) is observed for tracking purposes only.
It MUST NOT be promoted to primary. It MUST NOT receive paper capital.

---

## Paper Portfolio Parameters

- **Initial notional:** $10,000 (paper only — no real money)
- **Timing mode:** `live_safe` (t-1 signal, t+1 execution)
- **Rebalance:** Monthly (inherited from strategy config)
- **Basket:** `et_plus_energy` (24 tickers, frozen Phase 5.1)
- **Benchmarks:** QQQ, SPY, SMH, XLK, static_basket

---

## Return Expectation Labels

| Period    | Label       | Note                                                              |
|-----------|-------------|-------------------------------------------------------------------|
| 2024–2026 | EXCEPTIONAL | Must NOT be used as baseline expectation for live deployment      |
| Forward   | NORMAL      | Expected: 20–45% annualized, max drawdown -25% to -45%           |

---

## Daily Process

1. Pull latest close prices for all basket tickers and benchmarks.
2. Run `hybrid__vol20_basket50ma_dd10` in `live_safe` mode.
3. Compute: target_exposure, cash_weight, target_ticker_weights, shadow_orders, risk_state, trigger_reasons, constraints.
4. Run all risk checks — block if any hard condition fails.
5. Record next-day realized paper PnL (yesterday's executed exposure × today's basket return).
6. Compare NAV against: static_basket, QQQ, SPY, SMH, XLK.

---

## Risk Controls and Thresholds

| Condition                              | Threshold | Action                  |
|----------------------------------------|-----------|-------------------------|
| Shadow verdict invalid                 | Any       | BLOCK order generation  |
| Missing price (any basket ticker)      | Any       | BLOCK order generation  |
| Stale price (unchanged from prior day) | Any       | BLOCK order generation  |
| Target weight sum failure              | >1% error | BLOCK order generation  |
| Exposure jump                          | >25pp     | MANUAL_REVIEW_REQUIRED  |
| Estimated spread cost                  | >30 bps   | FLAG (no block)         |
| Portfolio drawdown                     | >10%      | Mark WARNING            |
| Portfolio drawdown                     | >15%      | Mark PAPER_RISK_REVIEW  |
| Portfolio drawdown                     | >20%      | Mark PAPER_STOP_CONDITION |

---

## Graduation Criteria (after ≥30 trading days)

1. No missing exposure decisions
2. No unexplained exposure changes
3. No target-weight sum failures
4. No repeated stale-price failures (≤3 events)
5. Paper drawdown < 15%
6. Realized behavior broadly matches live_safe backtest expectation
7. vol20 remains superior or comparable to static basket (risk-adjusted)
8. All risk events are explainable

### Graduation Verdicts

| Verdict                         | Meaning                                      |
|---------------------------------|----------------------------------------------|
| PAPER_TRADING_STABLE            | All criteria met                             |
| PAPER_TRADING_STABLE_WITH_WARNINGS | Criteria met with minor issues            |
| PAPER_TRADING_UNSTABLE          | Criteria failed but not hard-blocked         |
| PAPER_TRADING_BLOCKED           | Hard blocking condition active               |

---

## Immutable Constraints

- DO NOT enable live trading.
- DO NOT connect broker execution.
- DO NOT modify strategy parameters.
- DO NOT promote `hybrid__full_v2_aggressive` to primary.
- DO NOT treat 2024–2026 backtest returns as forward expectation.
