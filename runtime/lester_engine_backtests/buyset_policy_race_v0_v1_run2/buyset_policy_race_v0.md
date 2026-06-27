# Buy-set Policy Race v0

- window: `2026-05-04` → `2026-06-16` (32 decision days)
- eligible pool: `32` | holding_days: `5` | top_n: `3`
- execution: `next_trading_day_open`, `laddered_book_1_over_holding_days_per_day`
- honest limits: conditional on TODAY's eligible pool (survivorship); split-adj close; historical selector artifacts are daily-decision, not intraday PIT

## Arms

| arm | total_ret | CAGR | maxDD | Sharpe | util | empty_d | avg_cohorts | verdict vs full-pool |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| equal_weight_hold | 0.2136 | 3.8234 | -0.1594 | 3.1658 | None | None | None | — |
| old_selector_topn | 0.1364 | 1.9278 | -0.1230 | 2.2802 | 0.6000 | 14 | 3.0000 | powered_no_edge (n=27) |
| ai_infra_actionable | None | None | None | None | 0.0000 | 32 | 0.0000 | powered_loss (n=27) |
| lester_v1_setup_family | None | None | None | None | 0.0000 | 32 | 0.0000 | powered_loss (n=27) |

## Found-better-names vs broke-the-basket (BH-buyset)

| arm | arm total_ret | BH-buyset total_ret | names_ever_bought |
|---|---:|---:|---:|
| old_selector_topn | 0.1364 | 0.4555 | 12 |
| ai_infra_actionable | None | 0.6712 | 3 |
| lester_v1_setup_family | None | None | 0 |

## System (v1 when enabled) vs Buy-and-Hold Benchmarks

| benchmark | benchmark_window | benchmark_total_ret | system_total_ret | system - benchmark | status |
|---|---|---:|---:|---:|---|
| QQQ | 2026-05-04 -> 2026-06-16 | 0.0847 | None | None | ok |
| SMH | 2026-05-04 -> 2026-06-16 | None | None | None | no_start_price_for_all_tickers |
| AI infra equal-weight pool | 2026-05-04 -> 2026-06-16 | 0.2503 | None | None | ok |
| AI infra top 10 | 2026-05-04 -> 2026-06-16 | 0.3542 | None | None | ok |
