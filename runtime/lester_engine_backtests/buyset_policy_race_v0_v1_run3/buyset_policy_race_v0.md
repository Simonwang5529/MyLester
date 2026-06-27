# Buy-set Policy Race v0

- window: `2026-01-05` → `2026-06-22` (117 decision days)
- eligible pool: `32` | holding_days: `5` | top_n: `3`
- execution: `next_trading_day_open`, `laddered_book_1_over_holding_days_per_day`
- honest limits: conditional on TODAY's eligible pool (survivorship); split-adj close; historical selector artifacts are daily-decision, not intraday PIT

## Arms

| arm | total_ret | CAGR | maxDD | Sharpe | util | empty_d | avg_cohorts | verdict vs full-pool |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| equal_weight_hold | 0.7755 | 2.5975 | -0.1529 | 3.0373 | None | None | None | — |
| old_selector_topn | 0.7785 | 2.6112 | -0.1501 | 3.3872 | 0.8053 | 26 | 4.0265 | powered_no_edge (n=109) |
| ai_infra_actionable | 0.7331 | 2.4087 | -0.1054 | 3.4469 | 0.9558 | 9 | 4.7788 | powered_win (n=109) |
| lester_v1_setup_family | 0.7785 | 2.6112 | -0.1501 | 3.3872 | 0.8053 | 26 | 4.0265 | powered_no_edge (n=109) |

## Found-better-names vs broke-the-basket (BH-buyset)

| arm | arm total_ret | BH-buyset total_ret | names_ever_bought |
|---|---:|---:|---:|
| old_selector_topn | 0.7785 | 0.9211 | 24 |
| ai_infra_actionable | 0.7331 | 0.7755 | 31 |
| lester_v1_setup_family | 0.7785 | 0.9211 | 24 |

## System (v1 when enabled) vs Buy-and-Hold Benchmarks

| benchmark | benchmark_window | benchmark_total_ret | system_total_ret | system - benchmark | status |
|---|---|---:|---:|---:|---|
| QQQ | 2026-01-05 -> 2026-06-22 | 0.1825 | 0.7785 | 0.5960 | ok |
| SMH | 2026-01-05 -> 2026-06-22 | None | 0.7785 | None | no_start_price_for_all_tickers |
| AI infra equal-weight pool | 2026-01-05 -> 2026-06-22 | 1.0237 | 0.7785 | -0.2452 | ok |
| AI infra top 10 | 2026-01-05 -> 2026-06-22 | 1.0571 | 0.7785 | -0.2786 | ok |
