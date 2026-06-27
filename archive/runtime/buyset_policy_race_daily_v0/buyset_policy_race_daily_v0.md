# Buy-set Policy Race — Daily-Feature Powered (option B + C)

- selector: `daily_multi_horizon_momentum_composite (light, ~RS-equivalent)`
- eligible: `33` | top_n: `3`
- honest limits: conditional on TODAY's eligible pool (survivorship); split-adj close; AI-Infra arm excluded (needs rich inputs absent from daily panel)

## Selector top-N vs own-the-pool, by holding horizon (C: does longer holding recover return?)

| holding | window | n | selector ret | equal-wt ret | selector–pool | selector Sharpe | BH-buyset ret | verdict (n) |
|---|---|---:|---:|---:|---:|---:|---:|---|
| holding_5d | 2024-02-02→2026-06-10 | 119 | 2.4799 | 5.2560 | -2.7761 | 1.6013 | 5.3433 | powered_no_edge (n=118, t=0.8969) |
| holding_10d | 2024-02-02→2026-06-10 | 60 | 3.1165 | 5.2560 | -2.1396 | 1.9007 | 5.5125 | powered_no_edge (n=59, t=1.6351) |
| holding_20d | 2024-02-02→2026-05-27 | 30 | 3.7017 | 6.3108 | -2.6091 | 2.1172 | 6.8568 | underpowered (n=29, t=None) |
