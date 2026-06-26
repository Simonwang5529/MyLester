# Buy-set Policy Race v0

- window: `2026-06-12` → `2026-06-26` (14 decision days)
- eligible pool: `32` | holding_days: `5` | top_n: `3`
- execution: `next_trading_day_open`, `laddered_book_1_over_holding_days_per_day`
- honest limits: conditional on TODAY's eligible pool (survivorship); split-adj close; historical selector artifacts are daily-decision, not intraday PIT

## Arms

| arm | total_ret | CAGR | maxDD | Sharpe | util | empty_d | avg_cohorts | verdict vs full-pool |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| equal_weight_hold | 0.0219 | 5.1535 | -0.0311 | 4.3637 | None | None | None | — |
| old_selector_topn | None | None | None | None | 0.0000 | 14 | 0.0000 | underpowered (n=0) |
| ai_infra_actionable | None | None | None | None | 0.0000 | 14 | 0.0000 | underpowered (n=0) |
| lester_v1_setup_family | None | None | None | None | 0.0000 | 14 | 0.0000 | underpowered (n=0) |

## Found-better-names vs broke-the-basket (BH-buyset)

| arm | arm total_ret | BH-buyset total_ret | names_ever_bought |
|---|---:|---:|---:|
| old_selector_topn | None | 0.0323 | 9 |
| ai_infra_actionable | None | 0.0547 | 9 |
| lester_v1_setup_family | None | 0.0366 | 5 |

## System (v1 when enabled) vs Buy-and-Hold Benchmarks

| benchmark | benchmark_window | benchmark_total_ret | system_total_ret | system - benchmark | status |
|---|---|---:|---:|---:|---|
| QQQ | 2026-06-12 -> 2026-06-26 | 0.0118 | None | None | ok |
| SMH | 2026-06-12 -> 2026-06-26 | None | None | None | no_start_price_for_all_tickers |
| AI infra equal-weight pool | 2026-06-12 -> 2026-06-26 | 0.0102 | None | None | ok |
| AI infra top 10 | 2026-06-12 -> 2026-06-26 | -0.0025 | None | None | ok |
