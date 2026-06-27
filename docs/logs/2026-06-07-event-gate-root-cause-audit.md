# 2026-06-07 Event Gate Root Cause Audit

## Problem

`HYBRID` and `NEXTGEN` were underperforming in the bad `W1` window even after construction cleanup.

The visible symptom was not random noise:

- both modes repeatedly deployed `QBTS`
- setup thesis was `QBTS:market_chatter:grade_A:entry_CONFIRMED`
- realized forward alpha was poor

## Root Cause

The issue was not final ranking alone.

It originated upstream in the shared replay event gate imported by
`run_production_workflow_replay.py` from
`scripts/run_real_month_news_backtest.py`.

Before the fix, `_event_entry_gate(...)` allowed this path:

- `event_type = market_chatter`
- `news_quality = medium`
- `flow_gate = probe_allowed`
- no hard block if:
  - `return_5d <= 8%`
  - `return_21d <= 30%` or volume was not extremely weak

That made medium-quality chatter setups too easy to promote into
`probe_allowed`, especially when relative strength and theme rotation were strong.

## Fix

Added a stricter gate for medium-quality chatter:

- if `event_type == market_chatter`
- and `news_quality == medium`
- and `flow_score < 80` or `volume_ratio_20d < 1.2`

then:

- hard block with `medium_quality_chatter_needs_stronger_flow`
- downgrade to `validate_first`

This keeps chatter trades possible, but only when flow and volume are materially stronger.

## Evidence

After the fix, `QBTS` on:

- `2025-12-19`
- `2026-01-16`

now shows:

- `event_gate = validate_first`
- `allowed_action = watch`
- `hard_blocks = ["medium_quality_chatter_needs_stronger_flow"]`

instead of entering deployment.

## Validation

- `PYTHONPATH=src:scripts .venv/bin/pytest tests/test_production_workflow_replay_policy.py -q`
  - `37 passed`
- `PYTHONPATH=src .venv/bin/pytest tests/test_weekly_plan.py tests/test_portfolio_construction.py tests/test_weekly_plan_api.py -q`
  - `62 passed`
- `py_compile`
  - passed

## Walk-Forward Impact

Compared against the prior `HYBRID/NEXTGEN` v3 state:

### 12M

- `HYBRID v3`
  - `mean_return = -0.60%`
  - `worst_maxdd = -2.28%`
  - `total_test_trades = 25`
- `HYBRID v4`
  - `mean_return = +0.30%`
  - `worst_maxdd = -1.51%`
  - `total_test_trades = 17`

- `NEXTGEN v3`
  - `mean_return = -0.59%`
  - `worst_maxdd = -2.28%`
  - `total_test_trades = 26`
- `NEXTGEN v4`
  - `mean_return = +0.34%`
  - `worst_maxdd = -1.51%`
  - `total_test_trades = 17`

### 18M

- `HYBRID v4`
  - `mean_return = +0.30%`
  - `worst_maxdd = -1.51%`
- `NEXTGEN v4`
  - `mean_return = +0.34%`
  - `worst_maxdd = -1.51%`

## Conclusion

The root cause was decision admission, not only final ranking.

The most valuable fix was tightening the upstream event gate for
medium-quality market chatter, rather than adding more downstream penalties.
