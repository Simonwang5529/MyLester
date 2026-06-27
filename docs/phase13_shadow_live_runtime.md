# Phase 13 Shadow-Live Runtime Outputs

Phase 13 writes operational ledgers under:

```
runtime/shadow_live/phase13/
```

These files are runtime evidence, not source code:

- `shadow_signal_ledger.jsonl`
- `shadow_paper_trades.jsonl`
- `shadow_positions.json`
- `shadow_forward_outcomes.jsonl`
- `shadow_daily_report.json`

They are intentionally gitignored. Source code, tests, and design docs are tracked; generated ledgers from live shadow observation are not.

Phase 13 remains shadow-only:

- no live orders
- no Schwab order endpoints
- no account mutation
- no real positions

The initial implementation verdict is only `SHADOW_LIVE_READY_FOR_30D_OBSERVATION`.
