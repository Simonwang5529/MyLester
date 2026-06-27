# Flow Intelligence Engine V1

## Scope

Flow Intelligence Engine (FIE) is a standalone tactical signal layer for intraday, 1-3 day, and one-week opportunity review. It is not a forecasting engine, valuation engine, or replacement for the existing alpha/ranking stack.

Phase 1 output is available through:

- `FlowIntelligenceEngine.analyze_many(...)`
- `GET /investment/flow-intelligence?tickers=NVDA,AVGO,AMD`

The API response includes `mode=standalone_not_production_ranking`, `phase=phase1_1min_flow`, `data_frequency_min=1`, `refresh_interval_seconds=60`, and an explicit validation gate. Do not wire FIE into production ranking until standalone contribution is quantified.

## Existing Engines Reused

- `CapitalFlowEngine`: daily relative strength, relative volume, accumulation/distribution, theme rotation.
- `RelativeStrengthEngine`: current RS score and 1d/5d relative strength fields.
- `StyleRotationEngine`: sector/style ETF rotation score and status.
- Layer 2 intraday provider: 1min OHLCV for ticker, SPY, QQQ, and sector/style ETF.
- `WorldModelContextProvider`: recent interpreted event context used only for catalyst scoring.

## Phase 1 Intraday Contract

Phase 1 uses 1min OHLCV data on each refresh. Every call refreshes the Flow Score from the latest available or delayed 1min bars.

Required synchronized symbols per ticker:

- The ticker itself.
- `SPY`.
- `QQQ`.
- The mapped sector/style ETF, for example `XLK` for AI Growth.

Computed intraday fields:

- RS vs SPY.
- RS vs QQQ.
- RS vs sector ETF.
- RVOL versus expected cumulative volume or available volume pace fields.
- VWAP.
- Volume acceleration over 5, 15, and 30 minute windows.
- Distance from VWAP.

Output status remains:

- `WATCH`
- `SETUP`
- `ENTRY_ALLOWED`
- `EXTENDED_RISK`
- `NO_TRADE` when the signal fails or risk is high for reasons other than extension.

## V1 Scoring

Composite opportunity score:

- 30% flow score
- 25% relative strength
- 20% market structure
- 15% sector strength
- 10% catalyst strength

Risk is a separate gate. A strong score can still become `EXTENDED_RISK` or `NO_TRADE` when the setup is chase-prone, below VWAP, or showing distribution.

## External Research Translation

- Relative strength/momentum: implemented as security return minus benchmark return, consistent with momentum/relative-strength framing.
- RVOL: implemented as current volume versus historical average or intraday expected volume pace.
- VWAP: implemented from intraday typical price weighted by volume; price above/below VWAP informs structure and chase risk.
- Sector rotation: implemented through sector/style ETF relative strength plus peer breadth where available.

## Current Limits

V1 does not include:

- Options activity as a scored factor.
- Level 2/order book imbalance.
- Reddit/X social signals.
- Validated alpha contribution.

## Required Validation Before Production Use

Run standalone backtests:

1. Flow Engine only.
2. Existing Alpha Engine only.
3. Alpha + Flow combined.

Proceed only if FIE adds independent value or improves execution/risk without degrading alpha integrity.
