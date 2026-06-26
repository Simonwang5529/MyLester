# Theme Engine Minimal Core — Condensation Design

**Date:** 2026-06-08
**Phase:** Project Condensation
**Source of truth:** `scripts/phase5_risk_controlled_theme_basket.py` (Phase 5 / Phase 5.1 audited)
**Approach:** Extract and wrap Phase 5 script into clean module boundaries (Approach A)

---

## 1. Purpose

Compress the Mypiece alpha system into a smaller, deployable research core. The engine is no longer a broad LLM-driven alpha engine. It is a **risk-controlled static/semi-static thematic beta engine**. Current deployment status: shadow-trading candidate only.

Old modules are archived or isolated, not deleted. No new alpha scores. No new LLM decision logic. No production funnel mutation.

---

## 2. Active Strategies (Frozen — Phase 5.1)

Parameters are extracted verbatim from `phase5_risk_controlled_theme_basket.py`. Do not modify these entries. Any experiment requires a new strategy ID (e.g. `hybrid__full_v2_aggressive_v2`).

### `hybrid__full_v2_aggressive`

```
vol_target:           0.30  (30%)
vol_window:           20 trading days
trend_filter:         basket_gt_20ma
on_fail_exposure:     0.50
dd_reduce_threshold: -0.12
dd_exit_threshold:   -0.20
dd_reduce_exposure:   0.50
dd_exit_exposure:     0.00
dd_reentry_days:      10
dd_reentry_exposure:  1.00
basket:               et_plus_energy
rebalance_freq:       monthly
phase:                phase5_1_frozen
```

### `hybrid__vol20_basket50ma_dd10`

```
vol_target:           0.20  (20%)
vol_window:           40 trading days
trend_filter:         basket_gt_50ma
on_fail_exposure:     0.00
dd_reduce_threshold: -0.08
dd_exit_threshold:   -0.12
dd_reduce_exposure:   0.50
dd_exit_exposure:     0.00
dd_reentry_days:      10
dd_reentry_exposure:  0.75
basket:               et_plus_energy
rebalance_freq:       monthly
phase:                phase5_1_frozen
```

### Retired from active candidate set

- `hybrid__vol20_dd10` — Pareto-dominated by `hybrid__full_v2_aggressive` per Phase 5.1 Audit 10.

---

## 3. Frozen Basket Definitions

Equal weight. No score weighting. Tickers from Phase 5 script.

### `et_plus_energy` (primary)
NVDA, AMD, AVGO, CRDO, SMCI, ALAB, VRT, MSFT, GOOGL, AAPL, AMZN, META, TSLA, PLTR, APP, RBRK, NU, HIMS, IONQ, RGTI, QBTS, RKLB, ASTS, OKLO

### `et_only`
Same as above minus OKLO.

### `et_plus_energy_power` (optional extended)
`et_plus_energy` + VST, NRG, CEG

---

## 4. Directory Structure

```
mypeice_theme_engine/
  README.md
  config/
    basket_definitions.yaml       # frozen ticker lists + equal weights
    strategy_rules.yaml           # frozen Phase 5 params for 2 active strategies
    risk_controls.yaml            # tc, slippage, pass thresholds
    execution_config.yaml         # output paths, rebalance freq
  src/
    data_loader.py
    basket_builder.py
    risk_engine.py
    backtester.py
    metrics.py
    shadow_portfolio.py
    reporting.py
  reports/
    phase5_summary.md
    phase5_1_robustness_summary.md
    system_truth_map.md
  outputs/                        # gitignored (runtime)
    shadow_portfolio_daily.csv
    exposure_log.csv
    risk_state_log.csv
    performance_summary.json
    strategy_fingerprint.json     # committed — audit trail
  archive_reference/
    original_agent_system_notes.md
```

`mypeice_theme_engine/` lives alongside `src/mypeice/` — fully self-contained, zero imports from the old agent system.

---

## 5. Data Flow

```
config/*.yaml
     │
     ▼
data_loader.py ──── yfinance ──► price_data: dict[ticker → dict[date → float]]
     │
     ▼
basket_builder.py ──► basket_returns, basket_index
     │
     ▼
risk_engine.py ──► list[DailyRiskDecision]
     │
     ├──► backtester.py ──► nav_curve, trades, exposure_log
     │         │
     │         ├──► metrics.py ──► performance_summary.json
     │         └──► shadow_portfolio.py ──► shadow_portfolio_daily.csv
     │
     └──► reporting.py ──► console tables, markdown
```

---

## 6. Architectural Constraints

### 6.1 Risk Engine Output Contract

`risk_engine.py` emits `DailyRiskDecision`, not a state enum:

```python
@dataclass
class DailyRiskDecision:
    date: str
    target_exposure: float        # e.g. 0.82 — this is the actual signal
    risk_state: str               # "FULL" / "REDUCED" / "CASH" / "REENTRY" — label only
    trigger_reason: str           # e.g. "vol_target:30% real:41% exp:0.73"
    active_controls: list[str]    # e.g. ["vol_target", "dd_reduce"]
    basket_drawdown_pct: float    # from basket peak, not portfolio peak
    realized_volatility_pct: float
    reentry_days_remaining: int
```

`risk_state` is a human-readable label. `target_exposure` is the executable signal. All downstream consumers use `target_exposure` directly.

### 6.2 Risk Engine Input Boundary (Hard)

Forbidden inputs — these parameters must not exist in any `risk_engine.py` function signature:

```
strategy_pnl
cumulative_return
portfolio_nav
realized_strategy_performance
```

Allowed inputs:

```
basket_returns
basket_index
basket_drawdown      ← from basket index, not portfolio
realized_volatility
moving_averages
benchmark_prices
```

Rationale: prevents the system from drifting into a PnL-feedback loop. The risk overlay must respond to basket/market conditions only, not to how well the strategy has been performing.

### 6.3 Basket Drawdown Invariant

The drawdown state machine triggers on `basket_nav_since_peak` — the basket **index**'s drawdown from its own peak — not on portfolio NAV. This is the exact behavior implemented in Phase 5 and must be preserved verbatim.

### 6.4 Strategy Fingerprint

Each frozen strategy generates `strategy_fingerprint.json` at engine initialization. Format:

```json
{
  "strategy_id": "hybrid__full_v2_aggressive",
  "phase": "phase5_1_frozen",
  "basket": "et_plus_energy",
  "vol_target": 30,
  "vol_window": 20,
  "ma_filter": 20,
  "on_fail_exposure": 0.5,
  "dd_reduce_threshold": 12,
  "dd_exit_threshold": 20,
  "reentry_rule": "10d_or_ma",
  "rebalance_freq": "monthly"
}
```

Fingerprint is committed to `outputs/` as audit trail. Future Phase 7/8/Shadow/Live runs must log the fingerprint hash alongside results. Fingerprint change = new strategy ID.

### 6.5 Frozen Strategy Rule

```yaml
# strategy_rules.yaml
frozen_strategies:
  - hybrid__full_v2_aggressive     # phase5_1_frozen — do not modify
  - hybrid__vol20_basket50ma_dd10  # phase5_1_frozen — do not modify
```

Any modification to a frozen strategy's parameters is treated as a new strategy ID. Original entries are immutable.

---

## 7. Module Responsibilities

### `data_loader.py`
- Only module that calls yfinance
- Fetches with warmup window (120 days before start) for MA/vol calculations
- Outputs: `price_data: dict[str, dict[date, float]]`, `trading_dates: list[date]`

### `basket_builder.py`
- Loads tickers from `basket_definitions.yaml`
- Validates price coverage (warns on partial coverage, errors on missing)
- Constructs equal-weight basket return series and basket index
- Monthly rebalance by default
- No dynamic ranking, no score input

### `risk_engine.py`
- Computes `DailyRiskDecision` for each trading date
- Respects input boundary (Constraint 6.2)
- Respects basket drawdown invariant (Constraint 6.3)
- Three control layers in priority order: vol_target → trend_filter → drawdown_state
- Exposure = minimum across all active controls

### `backtester.py`
- Non-overlapping portfolio accounting
- t-1 signal / t+1 execution enforced
- Configurable tc + slippage (bps) from `risk_controls.yaml`
- Monthly rebalance
- Benchmark comparison: static basket, QQQ, SPY, SMH, XLK, XLE

### `metrics.py`
- 18 metrics in four groups: Return, Risk, Efficiency, Concentration
- Computed from same nav_curve + trade log as Phase 5 script
- `performance_summary.json` includes strategy fingerprint hash

### `shadow_portfolio.py`
- Daily state log: one row per ticker per day
- Columns: date, strategy_name, basket_name, target_exposure, cash_weight, ticker, target_weight, current_risk_state, trigger_reason, rebalance_flag
- `target_weight = target_exposure / n_tickers` on rebalance days
- No order routing, no broker calls

### `reporting.py`
- Console tables and markdown report generation
- References Phase 5 pass conditions for verdict display

---

## 8. Output File Git Treatment

| File | Location | Git |
|------|----------|-----|
| `performance_summary.json` | `outputs/` | `.gitignore` |
| `shadow_portfolio_daily.csv` | `outputs/` | `.gitignore` |
| `exposure_log.csv` | `outputs/` | `.gitignore` |
| `risk_state_log.csv` | `outputs/` | `.gitignore` |
| `strategy_fingerprint.json` | `outputs/` | **committed** |
| `reports/*.md` | `reports/` | **committed** |

---

## 9. Acceptance Criteria

1. The condensed engine runs independently from the old agent system.
2. No LLM score or dynamic ranking required.
3. The two active strategies reproduce Phase 5/5.1 metrics within reasonable tolerance.
4. Every exposure change is traceable to exactly one of: `vol_target`, `MA_filter`, `drawdown_state`, `reentry_state`, `rebalance`.
5. No production funnel mutation.
6. `risk_engine.py` has no function parameter named `strategy_pnl`, `cumulative_return`, `portfolio_nav`, or `realized_strategy_performance`.
7. `strategy_fingerprint.json` is generated and committed for each frozen strategy.

---

## 10. Archived / Frozen Modules

Not deleted. Isolated from the condensed engine.

| Module / Concept | Status | Reason |
|------------------|--------|--------|
| LLM scoring | Frozen | Not yet validated as alpha source |
| Dynamic theme rotation | Frozen | Phase 3 found no edge |
| Nonlinear theme score | Frozen | Phase 3.2 kill test: weak |
| Score-driven ranking | Frozen | Phase 7.5: ranking causality not confirmed |
| Event gate | Unknown | Phase 6: not yet validated |
| News sentiment | Unknown | Not yet validated |
| `hybrid__vol20_dd10` | Retired | Pareto-dominated per Phase 5.1 Audit 10 |
