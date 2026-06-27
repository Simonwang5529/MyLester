# Phase13 Artifact Shadow Replay

- snapshots: `416`
- candidate_rows: `29978`
- processed_snapshot_count: `416`
- processed_candidate_rows: `29978`
- unique_tickers: `73`
- missing_quote_rows: `0`
- signal_rows: `28114`
- paper_trades_opened: `18`
- paper_trades_closed: `23`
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
- portfolio_final_equity: `11401.243035`
- portfolio_total_return: `0.140124`
- portfolio_max_drawdown: `-0.104416`
- portfolio_max_gross_exposure_pct: `0.864307`
- portfolio_min_cash: `1652.085951`
- portfolio_negative_cash_observed: `False`
- execution_gate_blocked_counts: `{'daily_new_buy_cap': 1387, 'max_gross_exposure': 330, 'max_concurrent_positions': 170}`

## Trades By Ticker

- `ALAB`: 6
- `AMD`: 6
- `ASTS`: 4
- `CLS`: 1
- `CRWD`: 5
- `LITE`: 1
- `MRVL`: 5
- `PANW`: 3
- `RKLB`: 6
- `SMCI`: 2
- `SPCX`: 1
- `WDC`: 1

## Daily Performance

| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |
|------|-----------|---------|--------|----------|----------|
| 2026-04-30 |    +0.00 |      n/a |    0.00 |       n/a |        0 |
| 2026-05-01 |    +0.45 |     0.23 |    0.00 |       n/a |        2 |
| 2026-05-04 |    -1.29 |    -0.28 |   -1.29 |       n/a |        3 |
| 2026-05-05 |    +5.84 |     1.25 |   -1.29 |       n/a |        3 |
| 2026-05-06 |    -1.03 |     0.79 |   -1.29 |     100.0 |        3 |
| 2026-05-07 |    -3.00 |     0.19 |   -4.00 |     100.0 |        3 |
| 2026-05-08 |    +5.33 |     1.17 |   -4.00 |     100.0 |        5 |
| 2026-05-11 |    +1.47 |     1.72 |   -4.00 |     100.0 |        6 |
| 2026-05-12 |    -2.33 |     0.09 |   -4.00 |      66.7 |        5 |
| 2026-05-13 |    +5.69 |     1.43 |   -4.00 |      66.7 |        6 |
| 2026-05-14 |    +1.70 |     2.37 |   -4.00 |      80.0 |        6 |
| 2026-05-15 |    -1.08 |     1.09 |   -4.00 |      85.7 |        6 |
| 2026-05-18 |    -0.41 |     0.71 |   -4.00 |      80.0 |        3 |
| 2026-05-19 |    +0.95 |     1.37 |   -4.00 |      83.3 |        3 |
| 2026-05-20 |    +2.37 |     0.71 |   -4.00 |      83.3 |        4 |
| 2026-05-21 |    +0.92 |     0.55 |   -4.00 |      83.3 |        5 |
| 2026-05-22 |    +1.90 |     1.15 |   -4.00 |      83.3 |        5 |
| 2026-05-26 |    +2.95 |     1.82 |   -4.00 |      84.6 |        6 |
| 2026-05-27 |    +0.75 |     1.78 |   -4.00 |      85.7 |        6 |
| 2026-05-28 |    +2.30 |     1.76 |   -4.00 |      85.7 |        6 |
| 2026-05-29 |    -1.69 |     1.24 |   -4.00 |      80.0 |        5 |
| 2026-06-01 |    -1.59 |     0.54 |   -4.00 |      75.0 |        4 |
| 2026-06-02 |    +1.97 |     0.35 |   -4.00 |      75.0 |        5 |
| 2026-06-03 |    -3.01 |     -0.4 |   -4.31 |      75.0 |        5 |
| 2026-06-04 |    +1.29 |    -0.61 |   -4.31 |      77.8 |        5 |
| 2026-06-05 |    -4.30 |    -1.13 |   -7.25 |      72.7 |        1 |
| 2026-06-08 |    -0.10 |    -0.83 |   -7.34 |      72.7 |        1 |
| 2026-06-09 |    -0.18 |    -1.26 |   -7.50 |      69.6 |        0 |
| 2026-06-10 |    +0.00 |    -0.66 |   -7.50 |      69.6 |        0 |
| 2026-06-11 |    +0.00 |    -0.92 |   -7.50 |      69.6 |        0 |
| 2026-06-12 |    +0.73 |     0.09 |   -7.50 |      69.6 |        2 |
| 2026-06-15 |    +0.90 |     0.29 |   -7.50 |      69.6 |        2 |
| 2026-06-16 |    -3.67 |    -0.41 |   -9.45 |      69.6 |        4 |
| 2026-06-17 |    +0.27 |    -0.35 |   -9.45 |      69.6 |        4 |
