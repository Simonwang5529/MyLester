# Pool74 Membership Timeline

- evidence_grade: `membership_timeline_reconstruction_not_true_pit_universe`
- requested_window: `2026-01-02` to `2026-06-22`
- current_universe_ticker_count: `74`
- trading_day_count: `117`
- pit_confirmed_ticker_count: `73`

## Active Counts

| Day | current_pool_all_dates | price_listed | pit_confirmed |
|---|---:|---:|---:|
| 2026-01-02 | 73 | 73 | 0 |
| 2026-01-05 | 73 | 73 | 0 |
| 2026-01-06 | 73 | 73 | 0 |
| 2026-06-17 | 74 | 74 | 73 |
| 2026-06-18 | 74 | 74 | 73 |
| 2026-06-22 | 74 | 74 | 73 |

## Honest Limits

- current_universe.added_at is a bridge generation timestamp, not historical membership date
- current_pool_all_dates and price_listed retain current-pool survivorship/hindsight bias
- pit_confirmed is bounded by locally persisted selector artifacts and may start after the requested window
- this timeline does not reconstruct historical news, thesis, scorecard, or discovery provenance

## Mode Definitions

- `current_pool_all_dates`: Current 74 pool member is treated as active from window start once it has historical price data. This is hindsight/survivorship-biased.
- `price_listed`: Current pool member is active from the first available daily price bar. This removes pre-listing bars but still uses current-pool hindsight.
- `pit_confirmed`: Ticker is active only after it appears in an available point-in-time daily selector artifact. This is the cleanest local evidence but starts only when those artifacts exist.
