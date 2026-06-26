# Phase13 Artifact Shadow Replay

- snapshots: `390`
- candidate_rows: `28088`
- processed_snapshot_count: `390`
- processed_candidate_rows: `28088`
- unique_tickers: `73`
- missing_quote_rows: `0`
- signal_rows: `27767`
- paper_trades_opened: `11`
- paper_trades_closed: `14`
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
- entry_rebalance_entry_day_count: `30`
- entry_priority_candidate_count: `346`
- buyday_entry_engine: `vwap_only`
- buyday_entry_engine_blocked: `108`
- buyday_entry_engine_confirmed: `346`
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
- portfolio_final_equity: `11083.049739`
- portfolio_total_return: `0.108305`
- portfolio_max_drawdown: `-0.0597`
- portfolio_max_gross_exposure_pct: `0.460296`
- portfolio_min_cash: `5886.136653`
- portfolio_negative_cash_observed: `False`
- execution_gate_blocked_counts: `{'daily_new_buy_cap': 72, 'max_gross_exposure': 262, 'max_concurrent_positions': 1}`

## Trades By Ticker

- `ARM`: 3
- `CAVA`: 2
- `COHR`: 2
- `DDOG`: 3
- `IREN`: 3
- `LITE`: 2
- `MU`: 3
- `MYRG`: 3
- `NUVL`: 1
- `QBTS`: 2
- `TMDX`: 1

## Daily Performance

| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |
|------|-----------|---------|--------|----------|----------|
| 2026-05-01 |    +0.00 |      n/a |    0.00 |       n/a |        1 |
| 2026-05-04 |    +0.75 |     0.38 |    0.00 |       n/a |        2 |
| 2026-05-05 |    +2.05 |     0.93 |    0.00 |     100.0 |        3 |
| 2026-05-06 |    +1.74 |     1.14 |    0.00 |     100.0 |        3 |
| 2026-05-07 |    -1.66 |     0.58 |   -1.66 |     100.0 |        3 |
| 2026-05-08 |    +4.16 |     1.41 |   -1.66 |     100.0 |        3 |
| 2026-05-11 |    +0.14 |     1.29 |   -1.66 |     100.0 |        3 |
| 2026-05-12 |    -2.15 |     0.45 |   -2.15 |     100.0 |        2 |
| 2026-05-13 |    +0.53 |      0.2 |   -2.15 |     100.0 |        3 |
| 2026-05-14 |    -0.41 |     0.45 |   -2.15 |     100.0 |        3 |
| 2026-05-15 |    -0.68 |    -0.51 |   -2.70 |     100.0 |        3 |
| 2026-05-18 |    -1.54 |    -0.85 |   -4.20 |     100.0 |        3 |
| 2026-05-19 |    -1.56 |    -0.73 |   -5.69 |      77.8 |        2 |
| 2026-05-20 |    +0.28 |    -0.78 |   -5.69 |      77.8 |        3 |
| 2026-05-21 |    +2.91 |    -0.12 |   -5.69 |      80.0 |        3 |
| 2026-05-22 |    +0.53 |     0.12 |   -5.69 |      80.0 |        3 |
| 2026-05-26 |    +0.89 |     0.61 |   -5.69 |      80.0 |        3 |
| 2026-05-27 |    -0.82 |     0.76 |   -5.69 |      80.0 |        3 |
| 2026-05-28 |    +0.91 |     0.88 |   -5.69 |      80.0 |        3 |
| 2026-05-29 |    +1.36 |     0.57 |   -5.69 |      80.0 |        3 |
| 2026-06-01 |    +3.27 |     1.12 |   -5.69 |      80.0 |        3 |
| 2026-06-02 |    -0.37 |     0.87 |   -5.69 |      80.0 |        3 |
| 2026-06-03 |    -0.22 |     0.99 |   -5.69 |      81.8 |        2 |
| 2026-06-04 |    -1.14 |     0.58 |   -5.69 |      83.3 |        1 |
| 2026-06-05 |    -0.34 |     0.24 |   -5.69 |      83.3 |        2 |
| 2026-06-08 |    +0.43 |    -0.33 |   -5.69 |      83.3 |        3 |
| 2026-06-09 |    -0.49 |    -0.35 |   -5.69 |      76.9 |        3 |
| 2026-06-10 |    +1.05 |     -0.1 |   -5.69 |      78.6 |        3 |
| 2026-06-11 |    +0.39 |     0.21 |   -5.69 |      78.6 |        3 |
| 2026-06-12 |    +0.10 |      0.3 |   -5.69 |      78.6 |        3 |
