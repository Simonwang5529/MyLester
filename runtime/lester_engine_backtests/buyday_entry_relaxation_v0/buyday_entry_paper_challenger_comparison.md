# Buyday Entry Paper Challenger Comparison

- contract: `buyday_entry_paper_challenger_comparison_v0`
- comparison_scope: `same_start_from_challenger_runtime`
- comparison_start: `2026-06-25T13:35:57.994848+00:00`
- comparison_start_source: `challenger_buyday_entry_same_start_anchor.json:comparison_start`
- interpretation: `no_same_start_trades_yet`
- promotion_gate: `insufficient_paper_evidence`
- failed_checks: `min_trading_days, min_challenger_buys, positive_total_pnl_delta`
- latest_baseline_blockers: `{'extended_watch_only': 41, 'missing_quote': 1, 'not_actionable_small_trade': 28, 'not_daily_selected': 1, 'orb_below_open_price': 3}`
- latest_challenger_blockers: `{'extended_watch_only': 41, 'missing_quote': 1, 'not_actionable_small_trade': 28, 'not_daily_selected': 1, 'orb_below_open_price': 3}`
- latest_baseline_buyday_bottleneck: `open_price_entry_filter`
- latest_challenger_buyday_bottleneck: `open_price_entry_filter`

| lane | days | buys | sells | open | losing episodes | worst episode | realized P&L | unrealized P&L | total P&L |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline v0 | 0 | 0 | 0 | 0 | 0 | $0.00 | $0.00 | $0.00 | $0.00 |
| challenger v1 | 0 | 0 | 0 | 0 | 0 | $0.00 | $0.00 | $0.00 | $0.00 |

## Deltas

- total_pnl_delta: `$0.00`
- realized_pnl_delta: `$0.00`
- unrealized_pnl_delta: `$0.00`
- buy_count_delta: `0`
- open_position_count_delta: `0`
