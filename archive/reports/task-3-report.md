# Task 3 Report: Point-In-Time Correlation Basket

## Status

GREEN

## Scope

- Modified `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Modified `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13_selection_attribution.py`

No execution gate, score retune, broker mutation, order mutation, or account mutation changes were made.

## RED Evidence

Command:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Initial result before implementation:

- `ImportError: cannot import name 'pit_correlation_basket'`
- `KeyError: 'correlated_open_position_count'`
- Summary: `3 failed, 15 passed`

## GREEN Evidence

Command:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Final result after implementation:

- Summary: `18 passed in 0.38s`

## What Changed

### Tests

Added Task 3 coverage for:

- PIT basket correlation using only closes strictly before `as_of`
- 20-trading-day preference with 10-trading-day fallback
- insufficient-history flag when aligned returns are below 10
- candidate-row annotation for:
  - open positions
  - same-day selected candidates
  - same-day top-eligible candidates

### Implementation

Added pure analysis helpers to:

- build sorted panel-by-ticker data
- slice pre-`as_of` close history only
- derive return series with 20-row preference and 10-row fallback
- align pair return series by trading date
- compute point-in-time peer correlation summaries
- annotate selected BUY rows with:
  - `correlated_open_position_count`
  - `max_pair_corr_to_open_positions`
  - `avg_pair_corr_to_open_positions`
  - `same_day_correlated_selected_count`
  - `same_day_correlated_top_eligible_count`
  - `correlation_basket_id`
  - `basket_insufficient_history`

Also added minimal `exit_date` carry-through from linked SELL rows so already-open positions can be inferred without changing Task 2 labeling semantics.

## Evidence Standard

- PIT-only: yes. Correlation inputs use closes with `date < as_of` only.
- Lookback rule: yes. Uses 20 trading rows when available, otherwise 10.
- History guard: yes. Fewer than 10 aligned return observations sets `basket_insufficient_history=True`.
- Surface area: constrained to the owned module, owned test file, and this report.

## Self-Review

- The implementation stays analysis-only and does not alter trade decisions.
- The open-position inference is conservative: prior selected BUY rows remain open when `exit_date` is absent or strictly after the candidate `as_of`.
- `same_day_correlated_top_eligible_count` is inferred from current v1 dataset rows as the union of same-day selected BUY rows and `eligible_but_not_bought` rows. That matches the available Task 3 brief, but it is still an inference because there is no separate persisted `top_eligible` flag yet.
- Pair correlations that cannot produce 10 aligned returns are excluded from correlation aggregates and still propagate `basket_insufficient_history=True`.

## Concerns

1. `same_day_correlated_top_eligible_count` currently uses a v1 inference because the dataset does not expose a dedicated `top_eligible` marker. If Task 4 or later introduces an explicit field, this should be tightened to that field instead of the current union rule.

## Files Changed

- `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13_selection_attribution.py`
- `/Users/simonwang/Desktop/MYPEICE/.superpowers/sdd/task-3-report.md`
