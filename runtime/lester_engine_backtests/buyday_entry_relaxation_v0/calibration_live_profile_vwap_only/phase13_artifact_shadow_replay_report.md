# Phase13 Artifact Shadow Replay

- snapshots: `416`
- candidate_rows: `29978`
- processed_snapshot_count: `416`
- processed_candidate_rows: `29978`
- unique_tickers: `73`
- missing_quote_rows: `0`
- signal_rows: `27654`
- paper_trades_opened: `9`
- paper_trades_closed: `11`
- execution_warmup_trading_days: `0`
- enable_slot_replacement: `False`
- slot_replacement_threshold: `0.5`
- execution_slot_replacement_count: `0`
- execution_slot_replacement_avg_margin: `0.0`
- replacement_exit_count: `0`
- enable_winner_add_overlay: `False`
- winner_add_gross_ceiling_pct: `0.55`
- winner_add_position_cap_pct: `0.25`
- winner_add_min_return_pct: `0.05`
- winner_add_overlay_count: `0`
- winner_add_overlay_blocked_counts: `{}`
- entry_rebalance_days: `None`
- entry_rebalance_anchor_date: `None`
- entry_rebalance_anchor_seed: `2020-01-01`
- entry_blocked_by_rebalance_cadence: `0`
- entry_rebalance_entry_day_count: `32`
- entry_priority_candidate_count: `2878`
- buyday_entry_engine: `vwap_only`
- buyday_entry_engine_blocked: `1919`
- buyday_entry_engine_confirmed: `2878`
- buyday_entry_engine_stale_blocked: `0`
- buyday_entry_engine_stale_confirmed: `0`
- stocks_in_play_challenger: `off`
- stocks_in_play_challenger_stats: `{'candidate_count': 0, 'confirmed': 0, 'blocked': 0, 'unavailable': 0, 'stocks_in_play_count': 0, 'orb_vwap_confirmed_count': 0}`
- momentum_52w_challenger: `off`
- momentum_52w_challenger_stats: `{'candidate_count': 0, 'signal_strong_momentum': 0, 'signal_neutral': 0, 'signal_junk': 0, 'signal_unavailable': 0, 'boost_count': 0, 'industry_boost_count': 0, 'unavailable': 0}`
- entry_priority_mode: `None`
- entry_priority_trace_count: `0`
- candidate_window_stale_allowed: `0`
- hard_stop_min_distance_pct: `None`
- portfolio_final_equity: `10608.264633`
- portfolio_total_return: `0.060826`
- portfolio_max_drawdown: `-0.08152`
- portfolio_max_gross_exposure_pct: `0.452562`
- portfolio_min_cash: `5844.083336`
- portfolio_negative_cash_observed: `False`
- execution_gate_blocked_counts: `{'daily_new_buy_cap': 1249, 'max_gross_exposure': 1067, 'max_concurrent_positions': 19}`

## Trades By Ticker

- `ALAB`: 6
- `AMD`: 2
- `CLS`: 1
- `CRWD`: 5
- `MRVL`: 2
- `PANW`: 3
- `SPCX`: 1

## Daily Performance

| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |
|------|-----------|---------|--------|----------|----------|
| 2026-04-30 |    +0.00 |      n/a |    0.00 |       n/a |        0 |
| 2026-05-01 |    +0.25 |     0.12 |    0.00 |       n/a |        1 |
| 2026-05-04 |    -0.15 |     0.03 |   -0.15 |       n/a |        1 |
| 2026-05-05 |    +1.99 |     0.52 |   -0.15 |       n/a |        1 |
| 2026-05-06 |    -0.93 |     0.23 |   -0.93 |       n/a |        1 |
| 2026-05-07 |    -1.68 |     -0.1 |   -2.60 |       n/a |        1 |
| 2026-05-08 |    +1.29 |      0.1 |   -2.60 |       n/a |        2 |
| 2026-05-11 |    +0.92 |     0.32 |   -2.60 |       n/a |        3 |
| 2026-05-12 |    -0.64 |    -0.21 |   -2.60 |       n/a |        3 |
| 2026-05-13 |    +2.58 |     0.49 |   -2.60 |       n/a |        3 |
| 2026-05-14 |    +0.26 |     0.88 |   -2.60 |     100.0 |        3 |
| 2026-05-15 |    -0.50 |     0.52 |   -2.60 |     100.0 |        3 |
| 2026-05-18 |    -0.58 |     0.22 |   -2.60 |     100.0 |        3 |
| 2026-05-19 |    +0.80 |     0.51 |   -2.60 |      80.0 |        3 |
| 2026-05-20 |    +2.54 |      0.5 |   -2.60 |      80.0 |        3 |
| 2026-05-21 |    +1.25 |      0.7 |   -2.60 |      80.0 |        3 |
| 2026-05-22 |    +0.76 |     0.95 |   -2.60 |      80.0 |        3 |
| 2026-05-26 |    -0.15 |     1.04 |   -2.60 |      80.0 |        3 |
| 2026-05-27 |    +0.24 |     0.93 |   -2.60 |      80.0 |        3 |
| 2026-05-28 |    +1.97 |     0.81 |   -2.60 |      80.0 |        3 |
| 2026-05-29 |    +1.32 |     0.83 |   -2.60 |      83.3 |        3 |
| 2026-06-01 |    -0.40 |      0.6 |   -2.60 |      83.3 |        3 |
| 2026-06-02 |    +1.66 |     0.96 |   -2.60 |      83.3 |        3 |
| 2026-06-03 |    -1.66 |     0.58 |   -2.60 |      83.3 |        3 |
| 2026-06-04 |    +0.72 |     0.33 |   -2.60 |      87.5 |        3 |
| 2026-06-05 |    -3.22 |    -0.58 |   -4.14 |      80.0 |        1 |
| 2026-06-08 |    -0.10 |    -0.52 |   -4.24 |      80.0 |        1 |
| 2026-06-09 |    -0.19 |    -0.89 |   -4.43 |      72.7 |        0 |
| 2026-06-10 |    +0.00 |    -0.56 |   -4.43 |      72.7 |        0 |
| 2026-06-11 |    +0.00 |     -0.7 |   -4.43 |      72.7 |        0 |
| 2026-06-12 |    +0.19 |    -0.02 |   -4.43 |      72.7 |        1 |
| 2026-06-15 |    +0.40 |     0.08 |   -4.43 |      72.7 |        1 |
| 2026-06-16 |    -2.07 |     -0.3 |   -5.85 |      72.7 |        2 |
| 2026-06-17 |    -0.66 |    -0.43 |   -6.47 |      72.7 |        2 |
