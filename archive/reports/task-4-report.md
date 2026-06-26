# Task 4 Report: Attribution Summaries And Verdict

## Status

GREEN

## Scope

- Modified `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Modified `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13_selection_attribution.py`
- No replay, live execution, broker, account, dashboard, or runtime artifact code changed.

## RED Evidence

Command:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Initial result:

- `6 failed, 18 passed in 0.52s`
- Failures were the new Task 4 imports:
  - `winner_vs_loser_summary`
  - `selected_vs_rejected_summary`
  - `theme_exposure_attribution`
  - `selection_attribution_verdict`

This was the expected red state after adding the new tests first.

## GREEN Evidence

Command:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Final result:

- `24 passed in 0.38s`

## What Changed

### `phase13_selection_attribution.py`

Added exact Task 4 constants:

- `SCORE_SEPARATION_THRESHOLD = 10.0`
- `RANK_SEPARATION_THRESHOLD = 1.0`
- `BASKET_CORR_THRESHOLD = 0.60`
- `BASKET_HARD_STOP_PNL_CAPTURE_THRESHOLD = 0.50`

Added pure analysis functions:

- `winner_vs_loser_summary(rows)`
  - compares `selected_big_winner` vs `hard_stop_loser`
  - computes counts, avg score, avg rank, avg stop distance, avg forward 10d return, avg QQQ alpha
  - emits:
    - `score_spread_big_winner_minus_hard_stop`
    - `rank_spread_big_winner_minus_hard_stop`

- `selected_vs_rejected_summary(rows)`
  - only includes rejected names where `eligible_but_not_bought is True`
  - computes:
    - `eligible_rejected_count`
    - `rejected_winner_count`
    - `raw_rejected_winner_count`
    - `alpha_rejected_winner_count`
    - executed vs rejected winner score/rank averages
    - `executed_winners_outrank_rejected_winners`

- `theme_exposure_attribution(rows)`
  - uses Task 3 correlation-basket fields only
  - treats hard-stop rows as theme-exposed only when:
    - `avg_pair_corr_to_open_positions >= 0.60`
    - `correlated_open_position_count > 0`
  - computes:
    - `avg_pairwise_corr_hard_stop_basket`
    - `hard_stop_pnl_capture_rate`
    - `theme_risk_dominates`

- `selection_attribution_verdict(winner_loser, selected_rejected, theme)`
  - returns exactly one of:
    - `SCORE_HAS_SELECTION_EDGE`
    - `SCORE_EDGE_WEAK_THEME_RISK_DOMINATES`
    - `NO_CLEAR_SELECTION_EDGE`

### `test_phase13_selection_attribution.py`

Added TDD coverage for:

- winner vs loser summary separation
- selected vs rejected eligible-name filtering
- theme exposure capture logic
- all three approved verdicts

## Self-Review

- The selected-vs-rejected summary is intentionally restricted to `eligible_but_not_bought` rows, per the brief.
- Theme exposure uses only correlation basket fields from Task 3 and does not invent sector/theme labels.
- Hard-stop PnL capture is computed on absolute realized loss magnitude so the rate is interpretable for negative PnL rows.
- The verdict logic only uses the Task 4 summaries and constants; it does not pull in tier2/tier3 or execution-path behavior.

## Concerns

- `selected_vs_rejected_summary()` defines executed winners as `selected_big_winner` rows, because the brief’s “executed winners” language is aligned to winner-vs-rejected-winner comparison. If you intended all bought winners including `selected_positive`, that would change the comparison cohort.
- `theme_exposure_attribution()` currently measures basket dominance from open-position correlation fields (`avg_pair_corr_to_open_positions`, `correlated_open_position_count`). That matches Task 3’s point-in-time co-held basket semantics, but the brief does not define an alternative same-day basket interpretation.

## Files Changed

- `/Users/simonwang/Desktop/MYPEICE/src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- `/Users/simonwang/Desktop/MYPEICE/tests/test_phase13_selection_attribution.py`
- `/Users/simonwang/Desktop/MYPEICE/.superpowers/sdd/task-4-report.md`
