# Buy-set Policy Race v0

- window: `2026-05-04` → `2026-06-16` (32 decision days)
- eligible pool: `33` | holding_days: `5` | top_n: `3`
- execution: `next_trading_day_open`, `laddered_book_1_over_holding_days_per_day`
- honest limits: conditional on TODAY's eligible pool (survivorship); split-adj close; historical selector artifacts are daily-decision, not intraday PIT

## Arms

| arm | total_ret | CAGR | maxDD | Sharpe | util | empty_d | avg_cohorts | verdict vs full-pool |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| equal_weight_hold | 0.2067 | 3.6061 | -0.1604 | 3.0947 | None | None | None | — |
| old_selector_topn | 0.1534 | 2.3173 | -0.1201 | 2.7232 | 0.8667 | 6 | 4.3333 | underpowered (n=27) |
| ai_infra_actionable | 0.2116 | 3.7592 | -0.1327 | 3.5875 | 0.8710 | 5 | 4.3548 | underpowered (n=27) |

## Found-better-names vs broke-the-basket (BH-buyset)

| arm | arm total_ret | BH-buyset total_ret | names_ever_bought |
|---|---:|---:|---:|
| old_selector_topn | 0.1534 | 0.3932 | 13 |
| ai_infra_actionable | 0.2116 | 0.2573 | 27 |
