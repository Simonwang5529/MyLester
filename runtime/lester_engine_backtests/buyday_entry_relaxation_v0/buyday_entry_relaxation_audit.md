# Buyday Entry Relaxation Audit

- contract: `buyday_entry_relaxation_audit_v0`
- status: `replay_only_not_live_execution`
- runtime_window: `archive/runtime/20260505_around10_to_20260616_30m_vwap_only_richinputs`
- live_baseline: Current Lester live profile uses vwap_only; this audit does not change live execution.
- artifact_coverage: Directory name says 20260102_20260622, but available persisted selector artifacts only cover 2026-06-05 to 2026-06-19 across 5 dates.

| lane | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No buyday gate | `None` | 0 | 0 | 9 | 4.96% | -5.43% | 2.7434 | 72.73% |
| Current Lester vwap_only | `vwap_only` | 2878 | 1919 | 9 | 6.08% | -8.15% | 3.3284 | 72.73% |
| Strict orb_vwap | `orb_vwap` | 2271 | 2526 | 9 | 6.12% | -8.15% | 3.3376 | 72.73% |
| Relaxed vwap_or_green_reclaim | `vwap_or_green_reclaim` | 3043 | 1754 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| Selective relaxed top3 | `vwap_or_green_reclaim_top3` | 2913 | 1884 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| Selective relaxed score>=58 | `vwap_or_green_reclaim_score58` | 3043 | 1754 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |

## Recent Smoke Window

- recent_runtime_window: `runtime/shadow_live/phase13_historical_capture_20260102_20260622 with primary trade_start=2026-06-01 and smoke trade_start=2026-06-17`

| lane | engine | rank_limit | reject_chasing | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recent 2026-06-01 current vwap_only | `vwap_only` | None | None | 135 | 112 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent 2026-06-01 green_rank2 | `vwap_or_green_reclaim` | 2 | False | 139 | 108 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent 2026-06-01 green_rank2 no-chase | `vwap_or_green_reclaim` | 2 | True | 139 | 108 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent 2026-06-01 selective relaxed top3 | `vwap_or_green_reclaim_top3` | None | None | 140 | 107 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent 2026-06-01 broad green reclaim | `vwap_or_green_reclaim` | None | None | 148 | 99 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent current vwap_only | `vwap_only` | None | None | 66 | 90 | 1 | 0.52% | -0.88% | None | n/a |
| Recent selective relaxed top3 | `vwap_or_green_reclaim_top3` | None | None | 66 | 90 | 1 | 0.52% | -0.88% | None | n/a |

## Live Snapshot Smoke

- live_snapshot_window: `runtime/shadow_live/phase13 with trade_start=2026-06-24`

| lane | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-06-24 live snapshots current vwap_only | `vwap_only` | 30 | 81 | 2 | 0.89% | -1.65% | None | n/a |
| 2026-06-24 live snapshots selective top3 | `vwap_or_green_reclaim_top3` | 30 | 81 | 2 | 0.89% | -1.65% | None | n/a |

## Capacity Stress

| lane | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recent current cap2 | `vwap_only` | 135 | 112 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent top3 cap2 | `vwap_or_green_reclaim_top3` | 140 | 107 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent current cap2 gross65 pos4 | `vwap_only` | 135 | 112 | 5 | 3.57% | -1.66% | 0.8528 | 33.33% |
| Recent top3 cap2 gross65 pos4 | `vwap_or_green_reclaim_top3` | 140 | 107 | 5 | 3.57% | -1.66% | 0.8528 | 33.33% |

## Slot Replacement Stress

| lane | engine | confirmed | blocked | opened | replacements | total return | max drawdown | profit factor | win rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recent current slot replacement | `vwap_only` | 135 | 112 | 3 | 0 | 4.79% | -1.59% | inf | 100.00% |
| Recent top3 slot replacement | `vwap_or_green_reclaim_top3` | 140 | 107 | 3 | 0 | 4.79% | -1.59% | inf | 100.00% |
| Recent top3 slot replacement threshold0 | `vwap_or_green_reclaim_top3` | 140 | 107 | 3 | 0 | 4.79% | -1.59% | inf | 100.00% |

## Priority Stress

| lane | engine | priority | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recent current score_momentum_52w priority | `vwap_only` | `score_momentum_52w` | 135 | 112 | 3 | 4.79% | -1.59% | inf | 100.00% |
| Recent top3 score_momentum_52w priority | `vwap_or_green_reclaim_top3` | `score_momentum_52w` | 140 | 107 | 3 | 4.79% | -1.59% | inf | 100.00% |

## Main Runtime Start-Date Sensitivity

| lane | trade_start | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Main sensitivity 2026-05-15 current vwap_only | `2026-05-15` | `vwap_only` | 1904 | 1294 | 7 | 0.84% | -8.53% | 2.0766 | 75.00% |
| Main sensitivity 2026-05-15 selective relaxed top3 | `2026-05-15` | `vwap_or_green_reclaim_top3` | 1933 | 1265 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| Main sensitivity 2026-05-15 broad green reclaim | `2026-05-15` | `vwap_or_green_reclaim` | 2038 | 1160 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| Main sensitivity 2026-06-01 current vwap_only | `2026-06-01` | `vwap_only` | 933 | 809 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| Main sensitivity 2026-06-01 selective relaxed top3 | `2026-06-01` | `vwap_or_green_reclaim_top3` | 950 | 792 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| Main sensitivity 2026-06-01 broad green reclaim | `2026-06-01` | `vwap_or_green_reclaim` | 1015 | 727 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |

## Live Profile Parameter Sweep

- profile: `lester_live_profile`
- source: `buyday_entry_live_profile_parameter_sweep.json`

| trade_start | policy | reject_chasing | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| full | `vwap_only` | None | 2878 | 1919 | 9 | 6.08% | -8.15% | 3.3284 | 72.73% |
| full | `green_rank1` | False | 2894 | 1903 | 9 | 4.41% | -8.27% | 2.4816 | 60.00% |
| full | `green_rank1_no_chase` | True | 2894 | 1903 | 9 | 4.41% | -8.27% | 2.4816 | 60.00% |
| full | `green_rank2` | None | 2906 | 1891 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `green_rank2_no_chase` | True | 2906 | 1891 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `green_rank3` | None | 2913 | 1884 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `green_rank3_no_chase` | True | 2913 | 1884 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `green_rank5` | None | 2930 | 1867 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `green_score70` | None | 3031 | 1766 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `green_score80` | None | 2983 | 1814 | 9 | 4.41% | -8.27% | 2.4816 | 60.00% |
| full | `green_broad` | None | 3043 | 1754 | 9 | 7.00% | -6.35% | 2.4816 | 60.00% |
| full | `open_price_gate_vwap_only` | False | 2414 | 599 | 9 | 6.09% | -8.15% | 3.3295 | 72.73% |
| full | `open_price_green_bar_rank2_no_chase` | False | 2461 | 666 | 9 | 6.08% | -8.15% | 3.3284 | 72.73% |
| full | `open_price_green_bar_rank2_no_chase_plus_buyday` | True | 2489 | 638 | 9 | 9.08% | -4.90% | 3.8319 | 63.64% |
| 2026-05-15 | `vwap_only` | None | 1904 | 1294 | 7 | 0.84% | -8.53% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank1` | False | 1916 | 1282 | 7 | 0.84% | -8.53% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank1_no_chase` | True | 1916 | 1282 | 7 | 0.84% | -8.53% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank2` | None | 1928 | 1270 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank2_no_chase` | True | 1928 | 1270 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank3` | None | 1933 | 1265 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank3_no_chase` | True | 1933 | 1265 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `green_rank5` | None | 1949 | 1249 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `green_score70` | None | 2029 | 1169 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `green_score80` | None | 1988 | 1210 | 7 | 0.84% | -8.53% | 2.0766 | 75.00% |
| 2026-05-15 | `green_broad` | None | 2038 | 1160 | 7 | 3.43% | -6.55% | 2.0766 | 75.00% |
| 2026-05-15 | `open_price_gate_vwap_only` | False | 1601 | 470 | 6 | 7.62% | -6.74% | 11.2986 | 85.71% |
| 2026-05-15 | `open_price_green_bar_rank2_no_chase` | False | 1630 | 503 | 6 | 7.62% | -6.74% | 11.2986 | 85.71% |
| 2026-05-15 | `open_price_green_bar_rank2_no_chase_plus_buyday` | True | 1654 | 479 | 6 | 10.20% | -4.85% | 11.2986 | 85.71% |
| 2026-06-01 | `vwap_only` | None | 933 | 809 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank1` | False | 941 | 801 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank1_no_chase` | True | 941 | 801 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank2` | None | 947 | 795 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank2_no_chase` | True | 947 | 795 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank3` | None | 950 | 792 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank3_no_chase` | True | 950 | 792 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank5` | None | 959 | 783 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `green_score70` | None | 1006 | 736 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `green_score80` | None | 968 | 774 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| 2026-06-01 | `green_broad` | None | 1015 | 727 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |
| 2026-06-01 | `open_price_gate_vwap_only` | False | 809 | 303 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| 2026-06-01 | `open_price_green_bar_rank2_no_chase` | False | 827 | 316 | 5 | -6.00% | -7.79% | 0.0 | 0.00% |
| 2026-06-01 | `open_price_green_bar_rank2_no_chase_plus_buyday` | True | 841 | 302 | 5 | -3.41% | -5.64% | 0.0 | 0.00% |

### Sweep Winners
- 2026-05-15: best `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 9.36 pp; efficient `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 9.36 pp; current-only PANW, ALAB, ASTS, SPCX; challenger-only ALAB, AMD, TSM
- 2026-06-01: best `green_rank2` vs current 2.58 pp; efficient `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 2.58 pp; current-only SPCX; challenger-only TSM
- full: best `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 3.0 pp; efficient `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 3.0 pp; current-only ALAB, PANW, MRVL, SPCX; challenger-only ALAB, RKLB, AMD, TSM

### Sweep Verdict
- best_stable_policy: `open_price_green_bar_rank2_no_chase_plus_buyday`
- avg_return_pp_vs_current: `4.98`
- avg_confirmed_delta_vs_current: `-243.67`
- avg_challenger_only_trade_count: `2.67`
- efficiency_note: Stable policy ranking maximizes repeatable positive windows, then worst-window return lift, then average return lift. It next prefers fewer added losing episodes, less severe challenger-only losses, fewer trade substitutions, fewer extra confirmations, and no-chase variants when tied.

## Paper Challenger Runtime

- available: `True`
- runtime_dir: `runtime/shadow_live/phase13_buyday_green_rank2_no_chase`
- run_id: `2026-06-25T14:20:32.287618+00:00`
- daily_verdict: `SHADOW_BLOCKED`
- session_phase: `REGULAR_HOURS`
- engine: `vwap_or_green_reclaim`
- green_reclaim_rank_limit: `2`
- green_reclaim_reject_chasing: `True`
- confirmed / blocked / unavailable: `0` / `0` / `0`
- paper opened / closed / open positions: `0` / `0` / `0`
- blocker attribution: `{'extended_watch_only': 41, 'missing_quote': 1, 'not_actionable_small_trade': 28, 'not_daily_selected': 1, 'orb_below_open_price': 3}`
- comparison_scope: `not_directly_comparable_until_same_start_paper_evidence_exists`
- interpretation: This runtime proves the green_rank2 challenger is wired and runnable. It is not performance evidence when generated outside regular market hours or before same-start paper observation accumulates.

## Paper Challenger Same-Start Comparison

- comparison_scope: `same_start_from_challenger_runtime`
- comparison_start: `2026-06-25T13:35:57.994848+00:00`
- comparison_start_source: `challenger_buyday_entry_same_start_anchor.json:comparison_start`
- interpretation: `no_same_start_trades_yet`
- promotion_gate: `insufficient_paper_evidence`
- failed_checks: `min_trading_days, min_challenger_buys, positive_total_pnl_delta`

| lane | days | buys | sells | open | losing episodes | worst episode | realized P&L | unrealized P&L | total P&L |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| baseline v0 | 0 | 0 | 0 | 0 | 0 | $0.00 | $0.00 | $0.00 | $0.00 |
| challenger v1 | 0 | 0 | 0 | 0 | 0 | $0.00 | $0.00 | $0.00 | $0.00 |

- total_pnl_delta: `$0.00`
- buy_count_delta: `0`

## Trade Delta

### Main window current vs top3
- unchanged buys: `6`
- current-only buys: `3`
- challenger-only buys: `3`
- current-only episode P&L: `$156.10`
- challenger-only episode P&L: `$140.57`
- challenger minus current-only episode P&L: `$-15.53`
- interpretation: Entry sequence changed; attribution should inspect challenger-only rows before promotion. This is a slot/timing substitution, not proof that every relaxed confirmation is better.
- current-only:
  - ALAB · 2026-05-01T13:30:00+00:00 · rank=2 · score=95.0 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=closed · pnl=$152.68 · realized=$152.68 · unrealized=$0.00 · sells=2 · last_exit=trailing_stop
  - PANW · 2026-05-18T16:30:00+00:00 · rank=3 · score=95.0 · entry_state=constructive · class=EXTENDED_ALPHA_QUALIFIED · episode=closed · pnl=$159.27 · realized=$159.27 · unrealized=$0.00 · sells=2 · last_exit=trailing_stop
  - SPCX · 2026-06-16T13:30:00+00:00 · rank=1 · score=84.42 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=open · pnl=$-155.85 · realized=$0.00 · unrealized=$-155.85 · sells=0
- challenger-only:
  - ALAB · 2026-05-05T13:30:00+00:00 · rank=1 · score=95.0 · entry_state=constructive · class=EXTENDED_ALPHA_QUALIFIED · episode=closed · pnl=$-93.51 · realized=$-93.51 · unrealized=$0.00 · sells=1 · last_exit=hard_stop
  - PANW · 2026-05-13T13:30:00+00:00 · rank=5 · score=94.71 · entry_state=constructive · class=EXTENDED_ALPHA_QUALIFIED · episode=closed · pnl=$238.39 · realized=$238.39 · unrealized=$0.00 · sells=2 · last_exit=trailing_stop
  - TSM · 2026-06-08T13:30:00+00:00 · rank=2 · score=79.83 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=open · pnl=$-4.31 · realized=$0.00 · unrealized=$-4.31 · sells=0

### Recent window current vs top3
- unchanged buys: `3`
- current-only buys: `0`
- challenger-only buys: `0`
- current-only episode P&L: `$0.00`
- challenger-only episode P&L: `$0.00`
- challenger minus current-only episode P&L: `$0.00`
- interpretation: No entry-sequence change in this window.

### Live snapshot current vs top3
- unchanged buys: `2`
- current-only buys: `0`
- challenger-only buys: `0`
- current-only episode P&L: `$0.00`
- challenger-only episode P&L: `$0.00`
- challenger minus current-only episode P&L: `$0.00`
- interpretation: No entry-sequence change in this window.

### Capacity stress current vs top3
- unchanged buys: `5`
- current-only buys: `0`
- challenger-only buys: `0`
- current-only episode P&L: `$0.00`
- challenger-only episode P&L: `$0.00`
- challenger minus current-only episode P&L: `$0.00`
- interpretation: No entry-sequence change in this window.

### Slot replacement current vs top3
- unchanged buys: `3`
- current-only buys: `0`
- challenger-only buys: `0`
- current-only episode P&L: `$0.00`
- challenger-only episode P&L: `$0.00`
- challenger minus current-only episode P&L: `$0.00`
- interpretation: No entry-sequence change in this window.

### Priority stress current vs top3
- unchanged buys: `3`
- current-only buys: `0`
- challenger-only buys: `0`
- current-only episode P&L: `$0.00`
- challenger-only episode P&L: `$0.00`
- challenger minus current-only episode P&L: `$0.00`
- interpretation: No entry-sequence change in this window.

### Main sensitivity 2026-05-15 current vs top3
- unchanged buys: `6`
- current-only buys: `1`
- challenger-only buys: `1`
- current-only episode P&L: `$-155.85`
- challenger-only episode P&L: `$-4.31`
- challenger minus current-only episode P&L: `$151.54`
- interpretation: Entry sequence changed; attribution should inspect challenger-only rows before promotion. This is a slot/timing substitution, not proof that every relaxed confirmation is better.
- current-only:
  - SPCX · 2026-06-16T13:30:00+00:00 · rank=1 · score=84.42 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=open · pnl=$-155.85 · realized=$0.00 · unrealized=$-155.85 · sells=0
- challenger-only:
  - TSM · 2026-06-08T13:30:00+00:00 · rank=2 · score=79.83 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=open · pnl=$-4.31 · realized=$0.00 · unrealized=$-4.31 · sells=0

### Main sensitivity 2026-06-01 current vs top3
- unchanged buys: `4`
- current-only buys: `1`
- challenger-only buys: `1`
- current-only episode P&L: `$-155.85`
- challenger-only episode P&L: `$-4.31`
- challenger minus current-only episode P&L: `$151.54`
- interpretation: Entry sequence changed; attribution should inspect challenger-only rows before promotion. This is a slot/timing substitution, not proof that every relaxed confirmation is better.
- current-only:
  - SPCX · 2026-06-16T13:30:00+00:00 · rank=1 · score=84.42 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=open · pnl=$-155.85 · realized=$0.00 · unrealized=$-155.85 · sells=0
- challenger-only:
  - TSM · 2026-06-08T13:30:00+00:00 · rank=2 · score=79.83 · entry_state=constructive · class=CORE_DEPLOYABLE · episode=open · pnl=$-4.31 · realized=$0.00 · unrealized=$-4.31 · sells=0


## Recent Trace Attribution

- extra top3-confirmed rows: `5`
- extra disposition counts: `{'already_open': 4, 'not_selected_by_priority': 1}`
- extra execution block counts: `{'none': 4, 'daily_new_buy_cap': 1}`
- interpretation: Top3's extra recent confirmations did not create new buys: most were already-open repeat confirmations and the only new ticker was blocked by the daily new-buy cap.
- CELH · 2026-06-05T15:30:00+00:00 · rank=1 · score=74.35 · disposition=already_open · block=None
- CELH · 2026-06-05T16:30:00+00:00 · rank=1 · score=74.35 · disposition=already_open · block=None
- CELH · 2026-06-05T18:30:00+00:00 · rank=1 · score=74.35 · disposition=already_open · block=None
- CELH · 2026-06-05T19:00:00+00:00 · rank=1 · score=74.35 · disposition=already_open · block=None
- QBTS · 2026-06-15T15:00:00+00:00 · rank=3 · score=79.28 · disposition=not_selected_by_priority · block=daily_new_buy_cap

## Verdict

- Current vwap_only vs no gate: +1.13 pp total return.
- Relaxed vwap_or_green_reclaim vs current: +0.91 pp total return.
- Relaxed profit-factor delta: -0.8468.
- Relaxed win-rate delta: -12.73 pp.
- Top3 vs broad relaxed confirmed delta: -130.
- Top3 vs broad relaxed return delta: 0.0 pp.
- Score58 vs broad relaxed confirmed delta: 0.
- Recent top3 vs current return delta: 0.0 pp.
- Recent top3 vs current confirmed delta: 5.
- Recent broad green vs current return delta: 0.0 pp.
- Recent broad green vs current confirmed delta: 13.
- Recent rank2 no-chase vs rank2 return delta: 0.0 pp.
- Recent rank2 no-chase vs rank2 confirmed delta: 0.
- Recent rank2 no-chase vs rank2 opened delta: 0.
- Recent rank2 no-chase note: In the recent historical-capture window with setup_quality_components available, rejecting explicit chasing buckets did not change rank2 confirmations or trades.
- Recent note: Recent 2026-06-01+ historical-capture window is still small but wider than the 2026-06-17 smoke. Top3 confirmed more candidates yet produced the same actual trade sequence, so current portfolio gates absorbed the buyday-entry difference in this recent window.
- Capacity stress top3 vs current return delta: 0.0 pp.
- Capacity stress vs normal recent current return delta: -1.22 pp.
- Capacity stress trade count: 5.
- Capacity stress note: Cap2 plus gross65/pos4 is replay-only capacity stress. It allowed more trades, but current and top3 remained identical and total return fell versus the normal recent current lane.
- Slot replacement top3 vs normal recent current return delta: 0.0 pp.
- Slot replacement top3 replacement count: 0.
- Slot replacement threshold0 replacement count: 0.
- Slot replacement note: Slot replacement did not fire, even with threshold0. The recent extra top3 confirmations are blocked before replacement can create a better trade sequence.
- Priority52w top3 vs current return delta: 0.0 pp.
- Priority52w top3 vs normal recent current return delta: 0.0 pp.
- Priority52w trade count: 3.
- Priority52w note: score_momentum_52w priority changed candidate annotations but did not change the recent trade sequence.
- Main sensitivity 2026-05-15 top3 vs current return delta: 2.58 pp.
- Main sensitivity 2026-06-01 top3 vs current return delta: 2.58 pp.
- Main sensitivity replacement pattern: In the rich main runtime, top3 consistently replaces the later SPCX entry with earlier TSM for both 2026-05-15 and 2026-06-01 trade_start sensitivity runs.
- Main sensitivity note: This strengthens the observation that a selective green-reclaim challenger can fix at least one timing/slot miss in the richer archive runtime. It still conflicts with the sparse recent historical-capture replay, where extra confirmations did not change the trade sequence.
- Live-profile sweep best policy: open_price_green_bar_rank2_no_chase_plus_buyday.
- Live-profile sweep positive windows: 3 / 3.
- Live-profile sweep negative windows: 0.
- Live-profile sweep min/max return delta: 2.58 / 9.36 pp.
- Live-profile sweep avg return delta: 4.98 pp.
- Live-profile sweep avg challenger-only loss count: 1.33.
- Live-profile sweep avg challenger-only episode P&L: $364.29.
- Live-profile sweep worst challenger-only episode P&L: $-93.51.
- Live-profile sweep note: Live-profile sweep favors open_price_green_bar_rank2_no_chase_plus_buyday: it combines the open-price entry-filter bypass for rank<=2 no-chase green bars with the selective buyday vwap_or_green_reclaim rule. This directly targets the latest live bottleneck, where top candidates were blocked by orb_below_open_price before reaching buyday. Downside guard is not clean: the chosen policy still averaged 1.33 challenger-only losing episodes per window and its worst added episode was -93.51, so paper observation remains required before live replacement.
- Live-snapshot top3 vs current return delta: 0.0 pp.
- Live-snapshot top3 vs current confirmed delta: 0.
- Live-snapshot note: 2026-06-24 live-snapshot smoke uses actual persisted shadow snapshots with irregular timestamps; it is useful for workflow diagnostics, not powered promotion.
- Recommendation: Keep current live execution unchanged. Promote open_price_green_bar_rank2_no_chase_plus_buyday only to the next same-start paper challenger lane: the live-profile archive sweep improved 3/3 start windows and directly addresses the observed orb_below_open_price bottleneck, but it still introduced challenger-only losing episodes. Do not replace live execution until the same rule produces repeatable paper-trade improvement on fresh shadow-live days.
