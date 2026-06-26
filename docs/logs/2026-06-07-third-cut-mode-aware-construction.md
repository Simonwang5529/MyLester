# 2026-06-07 Third Cut: Mode-Aware Portfolio Construction

## Objective

Make `Portfolio Construction` a true ranking-mode owner so `LEGACY`, `HYBRID`, and `NEXTGEN` no longer share one post-ranking sizing path.

## What Changed

- `portfolio_construction.py` now has mode-specific construction profiles:
  - `LEGACY`: more concentrated
  - `HYBRID`: balanced
  - `NEXTGEN`: broader lane tolerance with higher score blending
- `weekly_plan.py` now passes `ranking_mode` into portfolio construction instead of using the default legacy path.
- `run_production_workflow_replay.py` now passes `ranking_mode` into replay construction.

## Important Bug Found

The first implementation of the third cut was still structurally muted inside replay.

Reason:

- `agent_v1_candidate` keeps `deployment_rank_cap = 1`
- replay was clipping the candidate list to rank cap before construction
- therefore `Top3` and `Top5` construction lanes never had enough candidates to act on

This meant the architecture looked mode-aware, but replay ownership still effectively stayed with a pre-construction top-1 gate.

## Fix

Replay now lets portfolio construction inspect a minimum candidate pool before final deployment selection.

Practical effect:

- `deployment_rank_cap` is no longer allowed to silently override construction breadth
- construction lane now owns final deployment breadth
- `LEGACY` can stay concentrated while `HYBRID/NEXTGEN` can widen when the score profile supports it

## Validation

- `PYTHONPATH=src .venv/bin/pytest tests/test_portfolio_construction.py tests/test_weekly_plan.py tests/test_weekly_plan_api.py -q`
  - `61 passed`
- `PYTHONPATH=src:scripts .venv/bin/pytest tests/test_production_workflow_replay_policy.py -q`
  - `36 passed`
- `PYTHONPATH=src:scripts .venv/bin/python -m py_compile ...`
  - passed

## Walk-Forward Results

Artifacts:

- `tmp/ranking_mode_walkforward_2026-06-07_modeaware/12m_legacy.json`
- `tmp/ranking_mode_walkforward_2026-06-07_modeaware/12m_hybrid.json`
- `tmp/ranking_mode_walkforward_2026-06-07_modeaware/12m_nextgen.json`
- `tmp/ranking_mode_walkforward_2026-06-07_modeaware/18m_legacy.json`
- `tmp/ranking_mode_walkforward_2026-06-07_modeaware/18m_hybrid.json`
- `tmp/ranking_mode_walkforward_2026-06-07_modeaware/18m_nextgen.json`

### 12M

- `LEGACY`
  - `mean_return = -0.004055`
  - `worst_max_drawdown = -0.021244`
  - `positive_window_rate = 0.5`
  - `total_test_trades = 27`
  - `total_blocked = 0`
- `HYBRID`
  - `mean_return = -0.001048`
  - `worst_max_drawdown = -0.023327`
  - `positive_window_rate = 0.5`
  - `total_test_trades = 26`
  - `total_blocked = 1`
- `NEXTGEN`
  - `mean_return = -0.001008`
  - `worst_max_drawdown = -0.023327`
  - `positive_window_rate = 0.5`
  - `total_test_trades = 27`
  - `total_blocked = 1`

### 18M

- `LEGACY`
  - `mean_return = -0.004055`
  - `worst_max_drawdown = -0.021244`
  - `positive_window_rate = 0.5`
  - `total_test_trades = 27`
  - `total_blocked = 0`
- `HYBRID`
  - `mean_return = -0.001048`
  - `worst_max_drawdown = -0.023327`
  - `positive_window_rate = 0.5`
  - `total_test_trades = 26`
  - `total_blocked = 1`
- `NEXTGEN`
  - `mean_return = -0.001008`
  - `worst_max_drawdown = -0.023327`
  - `positive_window_rate = 0.5`
  - `total_test_trades = 27`
  - `total_blocked = 1`

## Readout

- Third cut succeeded at the architecture level:
  - construction is now mode-aware
  - replay no longer suppresses construction breadth before it can act
- Third cut produced real behavioral divergence:
  - `HYBRID/NEXTGEN` no longer collapse to the exact same trade path as `LEGACY`
  - `NEXTGEN` now differs slightly from `HYBRID` in trade count and return
- The edge is still modest:
  - `NEXTGEN` is only marginally better than `HYBRID`
  - both improve mean return vs `LEGACY`
  - both currently pay for that with slightly worse drawdown

## Conclusion

The next bottleneck is no longer whether construction exists.

The next bottleneck is whether construction weights and lane thresholds are calibrated well enough to improve return without giving back too much stability.
