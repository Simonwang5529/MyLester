# Buyday Entry Parameter Sweep

- contract: `buyday_entry_parameter_sweep_v0`
- status: `replay_only_not_live_execution`
- profile: `lester_live_profile`
- runtime_dir: `archive/runtime/20260505_around10_to_20260616_30m_vwap_only_richinputs`

## Rows

| trade_start | policy | reject_chasing | confirmed | blocked | opened | return | max DD | PF | win |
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

## Winners

- 2026-05-15: best `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 9.36 pp; efficient `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 9.36 pp; trade delta 4 current-only / 3 challenger-only
- 2026-06-01: best `green_rank2` vs current 2.58 pp; efficient `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 2.58 pp; trade delta 1 current-only / 1 challenger-only
- full: best `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 3.0 pp; efficient `open_price_green_bar_rank2_no_chase_plus_buyday` vs current 3.0 pp; trade delta 4 current-only / 4 challenger-only

## Verdict

- best_stable_policy: `open_price_green_bar_rank2_no_chase_plus_buyday`
- positive_windows: `3` / `3`
- negative_windows: `0`
- min_return_pp_vs_current: `2.58`
- max_return_pp_vs_current: `9.36`
- avg_return_pp_vs_current: `4.98`
- avg_confirmed_delta_vs_current: `-243.67`
- avg_opened_delta_vs_current: `-0.33`
- avg_challenger_only_trade_count: `2.67`
- avg_challenger_only_loss_count: `1.33`
- avg_challenger_only_episode_pnl: `364.29`
- worst_challenger_only_episode_pnl: `-93.51`
- efficiency_note: Stable policy ranking maximizes repeatable positive windows, then worst-window return lift, then average return lift. It next prefers fewer added losing episodes, less severe challenger-only losses, fewer trade substitutions, fewer extra confirmations, and no-chase variants when tied.
- note: A candidate is only promotion-worthy if it improves trade-level results across starts, not merely confirmation counts. Ranking prefers all-positive windows and stronger worst-window return before average return. Ties prefer fewer added losing episodes, fewer trade substitutions, fewer extra confirmations, and no-chase variants. This sweep is replay-only and should feed paper observation first.
