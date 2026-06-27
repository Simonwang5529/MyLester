# Phase13 Artifact Shadow Replay

- snapshots: `65`
- candidate_rows: `4810`
- processed_snapshot_count: `65`
- processed_candidate_rows: `4810`
- unique_tickers: `74`
- missing_quote_rows: `91`
- signal_rows: `4716`
- paper_trades_opened: `3`
- paper_trades_closed: `1`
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
- entry_rebalance_entry_day_count: `5`
- entry_priority_candidate_count: `140`
- buyday_entry_engine: `vwap_or_green_reclaim_top3`
- buyday_entry_engine_blocked: `107`
- buyday_entry_engine_confirmed: `140`
- buyday_entry_engine_stale_blocked: `0`
- buyday_entry_engine_stale_confirmed: `0`
- stocks_in_play_challenger: `off`
- stocks_in_play_challenger_stats: `{'candidate_count': 0, 'confirmed': 0, 'blocked': 0, 'unavailable': 0, 'stocks_in_play_count': 0, 'orb_vwap_confirmed_count': 0}`
- momentum_52w_challenger: `observe`
- momentum_52w_challenger_stats: `{'candidate_count': 140, 'signal_strong_momentum': 47, 'signal_neutral': 11, 'signal_junk': 49, 'signal_unavailable': 33, 'boost_count': 36, 'industry_boost_count': 35, 'unavailable': 33}`
- entry_priority_mode: `score_momentum_52w`
- entry_priority_trace_count: `39`
- candidate_window_stale_allowed: `0`
- hard_stop_min_distance_pct: `None`
- portfolio_final_equity: `10479.212245`
- portfolio_total_return: `0.047921`
- portfolio_max_drawdown: `-0.015885`
- portfolio_max_gross_exposure_pct: `0.462754`
- portfolio_min_cash: `5860.542245`
- portfolio_negative_cash_observed: `False`
- execution_gate_blocked_counts: `{'daily_new_buy_cap': 82, 'max_gross_exposure': 13}`

## Trades By Ticker

- `BEAM`: 1
- `CELH`: 1
- `WDC`: 2

## Daily Performance

| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |
|------|-----------|---------|--------|----------|----------|
| 2026-06-04 |    +0.00 |      n/a |    0.00 |       n/a |        0 |
| 2026-06-05 |    -0.55 |    -0.28 |   -0.55 |       n/a |        1 |
| 2026-06-08 |    -0.07 |    -0.21 |   -0.63 |       n/a |        1 |
| 2026-06-09 |    +0.06 |    -0.14 |   -0.63 |       n/a |        1 |
| 2026-06-10 |    +0.06 |     -0.1 |   -0.63 |       n/a |        1 |
| 2026-06-11 |    +0.16 |    -0.07 |   -0.63 |       n/a |        1 |
| 2026-06-12 |    +0.36 |     0.11 |   -0.63 |       n/a |        1 |
| 2026-06-15 |    +0.34 |      0.2 |   -0.63 |       n/a |        2 |
| 2026-06-16 |    +1.55 |     0.49 |   -0.63 |       n/a |        2 |
| 2026-06-17 |    +1.87 |     0.86 |   -0.63 |     100.0 |        3 |
| 2026-06-18 |    +0.93 |     1.01 |   -0.63 |     100.0 |        3 |
