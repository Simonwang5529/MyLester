# Phase13 Artifact Shadow Replay

- snapshots: `416`
- candidate_rows: `29978`
- processed_snapshot_count: `416`
- processed_candidate_rows: `29978`
- unique_tickers: `73`
- missing_quote_rows: `0`
- signal_rows: `28013`
- paper_trades_opened: `17`
- paper_trades_closed: `19`
- execution_warmup_trading_days: `0`
- enable_slot_replacement: `False`
- slot_replacement_threshold: `0.0`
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
- entry_priority_candidate_count: `2913`
- buyday_entry_engine: `vwap_or_green_reclaim`
- buyday_entry_engine_blocked: `1884`
- buyday_entry_engine_confirmed: `2913`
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
- portfolio_final_equity: `11078.185957`
- portfolio_total_return: `0.107819`
- portfolio_max_drawdown: `-0.105868`
- portfolio_max_gross_exposure_pct: `0.897768`
- portfolio_min_cash: `2401.276557`
- portfolio_negative_cash_observed: `False`
- execution_gate_blocked_counts: `{'daily_new_buy_cap': 1703, 'max_gross_exposure': 159, 'max_concurrent_positions': 122}`

## Trades By Ticker

- `ALAB`: 6
- `AMD`: 5
- `ASTS`: 4
- `CLS`: 1
- `CRWD`: 5
- `LITE`: 1
- `MRVL`: 2
- `PANW`: 3
- `RKLB`: 6
- `SPCX`: 1
- `TSM`: 1
- `WDC`: 1

## Daily Performance

| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |
|------|-----------|---------|--------|----------|----------|
| 2026-04-30 |    +0.00 |      n/a |    0.00 |       n/a |        0 |
| 2026-05-01 |    +0.25 |     0.12 |    0.00 |       n/a |        1 |
| 2026-05-04 |    -0.15 |     0.03 |   -0.15 |       n/a |        1 |
| 2026-05-05 |    +1.99 |     0.52 |   -0.15 |       n/a |        1 |
| 2026-05-06 |    -0.93 |     0.23 |   -0.93 |       n/a |        1 |
| 2026-05-07 |    -1.68 |     -0.1 |   -2.60 |       n/a |        1 |
| 2026-05-08 |    +3.06 |     0.46 |   -2.60 |       n/a |        3 |
| 2026-05-11 |    +2.04 |      0.9 |   -2.60 |     100.0 |        4 |
| 2026-05-12 |    -0.49 |      0.4 |   -2.60 |     100.0 |        4 |
| 2026-05-13 |    +3.55 |      1.3 |   -2.60 |     100.0 |        5 |
| 2026-05-14 |    +1.45 |     1.92 |   -2.60 |     100.0 |        5 |
| 2026-05-15 |    -0.92 |     1.13 |   -2.60 |     100.0 |        5 |
| 2026-05-18 |    +0.22 |     0.76 |   -2.60 |     100.0 |        4 |
| 2026-05-19 |    +0.22 |      0.9 |   -2.60 |      87.5 |        3 |
| 2026-05-20 |    +2.45 |     0.68 |   -2.60 |      87.5 |        4 |
| 2026-05-21 |    +0.95 |     0.58 |   -2.60 |      87.5 |        5 |
| 2026-05-22 |    +1.96 |     1.16 |   -2.60 |      87.5 |        5 |
| 2026-05-26 |    +3.04 |     1.72 |   -2.60 |      88.9 |        6 |
| 2026-05-27 |    +0.77 |     1.83 |   -2.60 |      90.0 |        6 |
| 2026-05-28 |    +2.37 |     1.82 |   -2.60 |      90.0 |        6 |
| 2026-05-29 |    -1.74 |     1.28 |   -2.60 |      81.8 |        5 |
| 2026-06-01 |    -1.64 |     0.56 |   -3.35 |      75.0 |        4 |
| 2026-06-02 |    +2.03 |     0.36 |   -3.35 |      75.0 |        5 |
| 2026-06-03 |    -3.10 |    -0.42 |   -4.44 |      75.0 |        5 |
| 2026-06-04 |    +1.33 |    -0.62 |   -4.44 |      78.6 |        5 |
| 2026-06-05 |    -4.43 |    -1.16 |   -7.47 |      72.2 |        1 |
| 2026-06-08 |    -0.06 |    -0.85 |   -7.52 |      72.2 |        2 |
| 2026-06-09 |    -0.30 |    -1.31 |   -7.81 |      68.4 |        1 |
| 2026-06-10 |    -0.62 |    -0.82 |   -8.38 |      68.4 |        1 |
| 2026-06-11 |    +0.53 |    -0.98 |   -8.38 |      68.4 |        1 |
| 2026-06-12 |    +0.89 |     0.09 |   -8.38 |      68.4 |        3 |
| 2026-06-15 |    +1.45 |     0.39 |   -8.38 |      68.4 |        3 |
| 2026-06-16 |    -4.19 |    -0.39 |   -9.68 |      68.4 |        5 |
| 2026-06-17 |    +0.59 |    -0.15 |   -9.68 |      68.4 |        5 |
