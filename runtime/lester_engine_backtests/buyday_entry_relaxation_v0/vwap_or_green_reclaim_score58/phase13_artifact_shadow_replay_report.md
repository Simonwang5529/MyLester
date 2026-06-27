# Phase13 Artifact Shadow Replay

- snapshots: `416`
- candidate_rows: `29978`
- processed_snapshot_count: `416`
- processed_candidate_rows: `29978`
- unique_tickers: `73`
- missing_quote_rows: `0`
- signal_rows: `27495`
- paper_trades_opened: `9`
- paper_trades_closed: `10`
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
- entry_priority_candidate_count: `3043`
- buyday_entry_engine: `vwap_or_green_reclaim_score58`
- buyday_entry_engine_blocked: `1754`
- buyday_entry_engine_confirmed: `3043`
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
- portfolio_final_equity: `10699.631433`
- portfolio_total_return: `0.069963`
- portfolio_max_drawdown: `-0.063544`
- portfolio_max_gross_exposure_pct: `0.452562`
- portfolio_min_cash: `6245.586594`
- portfolio_negative_cash_observed: `False`
- execution_gate_blocked_counts: `{'daily_new_buy_cap': 1249, 'max_gross_exposure': 1151, 'max_concurrent_positions': 93}`

## Trades By Ticker

- `ALAB`: 5
- `AMD`: 2
- `CLS`: 1
- `CRWD`: 5
- `MRVL`: 2
- `PANW`: 3
- `TSM`: 1

## Daily Performance

| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |
|------|-----------|---------|--------|----------|----------|
| 2026-04-30 |    +0.00 |      n/a |    0.00 |       n/a |        0 |
| 2026-05-01 |    +0.00 |      0.0 |    0.00 |       n/a |        0 |
| 2026-05-04 |    +0.00 |      0.0 |    0.00 |       n/a |        0 |
| 2026-05-05 |    +0.95 |     0.24 |    0.00 |       n/a |        1 |
| 2026-05-06 |    -0.73 |     0.04 |   -0.73 |       n/a |        1 |
| 2026-05-07 |    -1.14 |    -0.18 |   -1.87 |       0.0 |        0 |
| 2026-05-08 |    +0.85 |    -0.01 |   -1.87 |       0.0 |        1 |
| 2026-05-11 |    +0.21 |     0.03 |   -1.87 |       0.0 |        2 |
| 2026-05-12 |    -0.36 |    -0.23 |   -1.87 |       0.0 |        2 |
| 2026-05-13 |    +0.99 |     0.11 |   -1.87 |       0.0 |        3 |
| 2026-05-14 |    +0.99 |     0.54 |   -1.87 |       0.0 |        3 |
| 2026-05-15 |    -0.29 |     0.31 |   -1.87 |      66.7 |        3 |
| 2026-05-18 |    +0.55 |     0.38 |   -1.87 |      66.7 |        3 |
| 2026-05-19 |    +1.06 |     0.66 |   -1.87 |      60.0 |        3 |
| 2026-05-20 |    +2.40 |     0.94 |   -1.87 |      60.0 |        3 |
| 2026-05-21 |    +1.00 |     0.94 |   -1.87 |      60.0 |        3 |
| 2026-05-22 |    +0.57 |     1.12 |   -1.87 |      60.0 |        3 |
| 2026-05-26 |    +0.14 |     1.03 |   -1.87 |      60.0 |        3 |
| 2026-05-27 |    +0.24 |     0.87 |   -1.87 |      60.0 |        3 |
| 2026-05-28 |    +1.70 |     0.73 |   -1.87 |      60.0 |        3 |
| 2026-05-29 |    +0.81 |     0.69 |   -1.87 |      60.0 |        3 |
| 2026-06-01 |    -0.41 |      0.5 |   -1.87 |      60.0 |        3 |
| 2026-06-02 |    +1.68 |      0.8 |   -1.87 |      60.0 |        3 |
| 2026-06-03 |    -1.68 |     0.42 |   -1.87 |      60.0 |        3 |
| 2026-06-04 |    +0.73 |     0.23 |   -1.87 |      71.4 |        3 |
| 2026-06-05 |    -3.27 |    -0.59 |   -4.21 |      66.7 |        1 |
| 2026-06-08 |    -0.07 |    -0.52 |   -4.27 |      66.7 |        2 |
| 2026-06-09 |    -0.32 |    -0.92 |   -4.58 |      60.0 |        1 |
| 2026-06-10 |    -0.66 |    -0.72 |   -5.20 |      60.0 |        1 |
| 2026-06-11 |    +0.56 |    -0.75 |   -5.20 |      60.0 |        1 |
| 2026-06-12 |    +0.34 |    -0.03 |   -5.20 |      60.0 |        2 |
| 2026-06-15 |    +0.96 |     0.18 |   -5.20 |      60.0 |        2 |
| 2026-06-16 |    -1.43 |    -0.05 |   -5.20 |      60.0 |        2 |
| 2026-06-17 |    +0.58 |      0.2 |   -5.20 |      60.0 |        2 |
