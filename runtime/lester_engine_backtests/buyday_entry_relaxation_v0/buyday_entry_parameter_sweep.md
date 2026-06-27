# Buyday Entry Parameter Sweep

- contract: `buyday_entry_parameter_sweep_v0`
- status: `replay_only_not_live_execution`
- runtime_dir: `archive/runtime/20260505_around10_to_20260616_30m_vwap_only_richinputs`

## Rows

| trade_start | policy | confirmed | blocked | opened | return | max DD | PF | win |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| full | `vwap_only` | 2878 | 1919 | 18 | 14.01% | -10.44% | 3.3762 | 69.57% |
| full | `green_rank2` | 2906 | 1891 | 17 | 10.78% | -10.59% | 2.8138 | 68.42% |
| full | `green_rank3` | 2913 | 1884 | 17 | 10.78% | -10.59% | 2.8138 | 68.42% |
| full | `green_rank5` | 2930 | 1867 | 17 | 10.78% | -10.59% | 2.8138 | 68.42% |
| full | `green_score70` | 3031 | 1766 | 17 | 10.78% | -10.59% | 2.8138 | 68.42% |
| full | `green_score80` | 2983 | 1814 | 16 | 10.37% | -10.75% | 2.8138 | 68.42% |
| full | `green_broad` | 3043 | 1754 | 17 | 10.78% | -10.59% | 2.8138 | 68.42% |
| 2026-05-15 | `vwap_only` | 1904 | 1294 | 13 | 4.32% | -11.20% | 1.878 | 64.29% |
| 2026-05-15 | `green_rank2` | 1928 | 1270 | 14 | 4.73% | -11.03% | 1.878 | 64.29% |
| 2026-05-15 | `green_rank3` | 1933 | 1265 | 14 | 4.73% | -11.03% | 1.878 | 64.29% |
| 2026-05-15 | `green_rank5` | 1949 | 1249 | 14 | 4.73% | -11.03% | 1.878 | 64.29% |
| 2026-05-15 | `green_score70` | 2029 | 1169 | 14 | 4.73% | -11.03% | 1.878 | 64.29% |
| 2026-05-15 | `green_score80` | 1988 | 1210 | 13 | 4.32% | -11.20% | 1.878 | 64.29% |
| 2026-05-15 | `green_broad` | 2038 | 1160 | 14 | 4.73% | -11.03% | 1.878 | 64.29% |
| 2026-06-01 | `vwap_only` | 933 | 809 | 10 | -8.91% | -11.96% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank2` | 947 | 795 | 11 | -8.50% | -11.76% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank3` | 950 | 792 | 11 | -8.50% | -11.76% | 0.0 | 0.00% |
| 2026-06-01 | `green_rank5` | 959 | 783 | 11 | -8.50% | -11.76% | 0.0 | 0.00% |
| 2026-06-01 | `green_score70` | 1006 | 736 | 11 | -8.50% | -11.76% | 0.0 | 0.00% |
| 2026-06-01 | `green_score80` | 968 | 774 | 10 | -8.91% | -11.96% | 0.0 | 0.00% |
| 2026-06-01 | `green_broad` | 1015 | 727 | 11 | -8.50% | -11.76% | 0.0 | 0.00% |

## Winners

- 2026-05-15: `green_rank2` vs current 0.41 pp; trade delta 0 current-only / 1 challenger-only
- 2026-06-01: `green_rank2` vs current 0.41 pp; trade delta 0 current-only / 1 challenger-only
- full: `vwap_only` vs current 0.0 pp; trade delta 0 current-only / 0 challenger-only

## Verdict

- best_stable_policy: `green_rank2`
- positive_windows: `2` / `3`
- avg_return_pp_vs_current: `-0.8`
- note: A candidate is only promotion-worthy if it improves trade-level results across starts, not merely confirmation counts. This sweep is replay-only and should feed paper observation first.
