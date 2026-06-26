# Phase 12E Percent Sizing Replay

Final verdict: `PHASE12E_PERCENT_SIZING_PASS`
Initial capital: `$50,000`
Requested window: `2018-01-01` to `2026-06-05`
Effective window: `2018-02-02` to `2026-06-03`
Actionable rows: `2248`

| Model | Base % | Total Return | CAGR | Monthly | Sharpe | Max DD | Avg Capital | Peak Capital | Capital Constraint | Profit Factor |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| top3_1pct | 1.00% | 12.27% | 1.40% | 0.12% | 2.051810 | -0.96% | 2.25% | 6.00% | cash_account_feasible | 1.907221 |
| top3_2pct | 2.00% | 25.96% | 2.81% | 0.23% | 2.051810 | -1.91% | 4.51% | 12.00% | cash_account_feasible | 1.897669 |
| top3_3pct | 3.00% | 41.23% | 4.23% | 0.35% | 2.051810 | -2.85% | 6.76% | 18.00% | cash_account_feasible | 1.887739 |
| top3_5pct | 5.00% | 77.20% | 7.11% | 0.57% | 2.051810 | -4.72% | 11.26% | 30.00% | cash_account_feasible | 1.866824 |
| top3_15pct | 15.00% | 431.07% | 22.19% | 1.68% | 2.051810 | -13.65% | 33.79% | 90.00% | cash_account_feasible | 1.747510 |
| top3_20pct | 20.00% | 799.30% | 30.17% | 2.22% | 2.051810 | -17.88% | 45.06% | 120.00% | requires_leverage_or_margin | 1.684315 |
| top3_25pct | 25.00% | 1401.67% | 38.43% | 2.75% | 2.051810 | -21.95% | 56.32% | 150.00% | requires_leverage_or_margin | 1.622659 |

This audit changes only portfolio percent sizing. Momentum, RS, Flow, Recovery, and Phase 10/11 protocol logic remain frozen.