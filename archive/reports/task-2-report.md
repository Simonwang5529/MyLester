## Task 2 Report

### What changed

- In `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`, selected BUYs with no realized exit outcome now land in `selected_open_unknown` instead of being forced into `non_hard_stop_loser`.
- In the same file, top-quartile PnL promotion for `selected_big_winner` now requires a positive quartile cutoff as well as a positive realized PnL. That prevents loss-heavy selected samples from accidentally promoting a loser into the winner bucket.
- In `tests/test_phase13_selection_attribution.py`, I added two regressions:
  - a loss-heavy selected sample where a non-positive PnL candidate stays a loser/non-winner
  - a selected BUY with no linked SELL and no realized PnL/return that resolves to `selected_open_unknown`

### Test output

Command:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Result:

```text
15 passed in 0.41s
```

### Files changed

- `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- `tests/test_phase13_selection_attribution.py`

### Concerns

- The working tree already contained unrelated modified and untracked files. I left them untouched and only changed the two approved code files plus this report.

## Fix Addendum

### What changed

- In `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`, `outcome_label_for_candidate` now keeps the requested three-argument public signature and reads top-quartile context from `candidate["selected_pnl_q3"]` instead of taking a separate keyword argument.
- In the same file, `rejected_winner` is now gated on `candidate["eligible_but_not_bought"]` being true; otherwise not-bought candidates fall through to `rejected_other` even if their forward return is strong.
- In `tests/test_phase13_selection_attribution.py`, I updated the outcome-label coverage to exercise the new eligibility gate, kept the open-unknown and loss-heavy regressions, and switched the top-quartile winner case to use candidate-supplied quartile context.

### Test output

Command:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_phase13_selection_attribution.py -q
```

Result:

```text
15 passed in 0.41s
```

### Files changed

- `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- `tests/test_phase13_selection_attribution.py`

### Concerns

- None beyond the pre-existing unrelated dirty files already noted above.
