# Recovery Engine Backtest Methodology

**Date:** 2026-06-10  
**Status:** Score Decile Audit complete. WM Ablation pending (data window mismatch).

---

## What This Is

Real-data evaluation of the Recovery Engine against actual historical price outcomes.  
**Question being answered:** Does the Recovery Engine correctly distinguish true repair from false bounce?  
**Not answered here:** Can Recovery make money alone. That requires Catalyst + Risk + Execution.

---

## Data

**Source:** yfinance (Yahoo Finance), pulled at runtime via `PriceService.get_price_range()`  
**Saved observations:** `data/recovery_backtest_observations.csv`  
**Scripts:**  
- `scripts/recovery_real_backtest.py` — base scan, final validation report  
- `scripts/recovery_score_decile_audit.py` — score decile audit + WM ablation  

### Universe (21 tickers)

| Group | Tickers |
|---|---|
| AI / Semiconductor | NVDA, AMD, SMCI, MRVL, AVGO |
| Mega-cap corrections | META, GOOGL, MSFT, AMZN |
| High-vol | TSLA, COIN |
| Biotech / event-driven | MRNA, BNTX, NVAX |
| Rate-sensitive / macro | NFLX, SHOP, SNAP, PYPL, UBER, ABNB, ZM |

### Scan parameters

| Parameter | Value |
|---|---|
| Date range | 2023-01-01 → 2025-03-01 |
| Sampling frequency | Weekly (every Monday) |
| Lookback window per date | 45 trading days |
| Drawdown eligibility gate | ≥ 5% from 20-day high |
| Benchmark | SPY |
| Forward return offsets | T+1, T+3, T+5 |

### Exclusion rules

- Dates where ticker has fewer than 45 price rows available: skipped
- Dates where engine returns `eligible=False` (drawdown < 5%): excluded
- Dates where engine returns `NO_TRADE`: excluded (not surfaced as candidates)
- Dates where T+1 or T+3 forward return unavailable: excluded

**Total observations:** 373 eligible candidate dates across 21 tickers

---

## Score Decile Audit Results (2026-06-10)

### Raw results

| Bucket | N | up_rate_3d | avg_3d_ret | avg_3d_alpha | Status mix |
|---|---|---|---|---|---|
| 50–55 | 3 | 33.3% | -4.67% | -4.03% | 100% FALSE_BOUNCE |
| 55–60 | 82 | 45.1% | -0.05% | -0.37% | 8.5% FB / 91.5% EARLY |
| 60–65 | 90 | 41.1% | -0.06% | -0.01% | 3.3% FB / 96.7% EARLY |
| 65–70 | 76 | 48.7% | +0.29% | +0.08% | 3.9% FB / 96.1% EARLY |
| 70–75 | 55 | 45.5% | +1.05% | +0.55% | 5.5% FB / 36.4% EARLY / 58.2% CR |
| 75–80 | 34 | 29.4% | -0.41% | -0.55% | 5.9% FB / 2.9% EARLY / 91.2% CR |
| 80–85 | 16 | 43.8% | -2.45% | -2.63% | 6.2% FB / 93.8% CR |
| 85+ | 5 | 40.0% | -2.24% | -1.34% | 40% FB / 60% CR |

**Monotonicity: NOT STRICT**  
Concordant adjacent pairs: 3/7 (43% trending upward)

### Key findings

**1. Score is NOT monotonically ordered.**  
The score peaks in signal quality at 65–70 (48.7% up_rate, +1.05% avg return at 70–75), then collapses at 75–80 (29.4% up_rate, -0.41% avg). The engine's highest-confidence calls are not its best predictors.

**2. The cause is CONFIRMED_RECOVERY contaminating high buckets.**  
- Buckets 70+ are dominated by CONFIRMED_RECOVERY (58–93%)
- CONFIRMED_RECOVERY has only 38.3% 3D up-rate (previous audit)
- EARLY_RECOVERY in buckets 55–70 has roughly 41–48% up-rate
- Result: high-score buckets underperform mid-score buckets because CONFIRMED_RECOVERY pulls them down

**3. Raw signal quality by state:**

| State | N | 3D up_rate | avg 3D return |
|---|---|---|---|
| CONFIRMED_RECOVERY | 81 | 38.3% | +0.37% |
| EARLY_RECOVERY | 256 | 45.3% | +0.04% |
| FALSE_BOUNCE | 36 | 33.3% (declining) | -2.16% |

The FALSE_BOUNCE signal is the strongest: 66.7% continued-decline precision, avg -2.16% forward return. Engine knows what a false bounce looks like.

CONFIRMED_RECOVERY is the broken signal. The engine says "confirmed" but outcomes are actually worse than EARLY_RECOVERY.

**4. Score construction needs to be fixed before threshold tuning.**  
The score is useful at moderate levels (55–70) but the CONFIRMED_RECOVERY transition at score≥72 introduces noise. Simply moving the threshold up won't fix this — the features driving high scores are not the ones predicting recovery.

---

## World Model Ablation Status

**Not runnable yet.**

The WM database (`investment_agent.sqlite3`) contains events from **2026-05-06 → 2026-06-08**. The `PriceService` validates that requested dates are not in the future relative to the actual system clock. Since 2026-05 is in the future from yfinance's perspective (data availability ends earlier), no price data can be fetched for those dates, making ablation impossible.

**When ablation becomes possible:**  
- Option A: WM data accumulates for dates where yfinance has price history (past dates)  
- Option B: Run ablation prospectively — score today's candidates with/without WM, then check forward returns after T+3

---

## Next Steps

**Decision gate before proceeding:**

1. **Score monotonicity fix required.** The score needs to be recalibrated so that higher scores predict higher 3D up-rates. The current architecture scores on repair signal strength, but CONFIRMED_RECOVERY's hard gate at score≥72 is not well-calibrated against actual outcomes.

2. **CONFIRMED_RECOVERY precision problem.** Either:
   - The confirmation criteria need to add more constraints (not just score threshold)
   - Or the confirmation signal needs different features than what's currently weighted

3. **WM ablation pending.** Cannot evaluate until WM data covers dates with available price history.

**Condition to proceed to threshold tuning:**  
Score decile audit must show concordant pairs ≥ 5/7 (70%+) trending upward before threshold calibration is justified.

---

## Reproducibility

```bash
# Re-run base backtest (saves to data/recovery_backtest_observations.csv)
.venv/bin/python scripts/recovery_real_backtest.py

# Re-run score decile audit (reads fresh from yfinance)
.venv/bin/python scripts/recovery_score_decile_audit.py
```

Both scripts pull fresh data from yfinance at runtime. Results may vary slightly as new price data becomes available. The saved CSV captures the state at time of run.
