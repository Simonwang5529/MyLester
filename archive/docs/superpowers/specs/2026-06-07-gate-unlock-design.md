# Gate Unlock — Entry State Audit Fixes

**Date:** 2026-06-07  
**Status:** Approved  
**Scope:** Replay engine only (no changes to signal/weekly_plan layer)

## Problem

Entry State Audit (24M replay, forward 20D alpha) revealed two groups of candidates with positive alpha that the system currently blocks:

| Group | n | Forward 20D Alpha | Verdict |
|---|---|---|---|
| INVALID + flow_gate=probe_allowed | 39 | +10.6% | Gate tags these as probe-able but doesn't deploy |
| CONSTRUCTIVE + avoid + event_gate=validate_first | 48 | +19.0% | Blocked by decision=avoid filter |
| CONFIRMED + avoid + event_gate=validate_first | 12 | +49.7% | Blocked by decision=avoid filter |

## Root Cause

### Bug 1: probe_allowed INVALID not deployed

The candidate filter at `_apply_portfolio_replay_day` admits `decision=watch` (correct) but then `build_active_portfolio_construction` limits to `lane_slots` candidates. With INVALID entries ranked lower than CONFIRMED/CONSTRUCTIVE, they never surface.

More directly: the outer loop uses `candidate_pool_size = max(1, deployment_rank_cap, construction_candidate_pool_size)`. With `deployment_rank_cap=1`, only the top-1 candidate is ever evaluated. INVALID entries at rank ≥2 never enter `deployment_candidates`.

### Bug 2: validate_first event_gate blocks CONSTRUCTIVE/CONFIRMED

Decision `avoid` is not in the allowed set `{"buy_probe", "watch", "validate_first"}`, so all `avoid` candidates are excluded from `deployment_candidates` regardless of entry_state quality.

## Design

### New `ReplayPolicy` fields

```python
allow_probe_allowed_invalid: bool = False
# When True: INVALID + flow_gate=probe_allowed candidates enter deployment pool at 50% slot size.

allow_validate_first_gl: bool = False  
# When True: CONSTRUCTIVE/CONFIRMED + decision=avoid + event_gate=validate_first
# enter deployment pool at graded size (CONSTRUCTIVE=25%, CONFIRMED=75%).
```

### Candidate filter extension (in `_apply_portfolio_replay_day`)

```python
# Existing path (unchanged)
allow_constructive_probe = (
    policy.constructive_small_probe
    and candidate_decision in {"watch", "validate_first"}
    and candidate_entry_state == "CONSTRUCTIVE"
    and candidate_event_gate == "validate_first"
)

# New: probe_allowed INVALID
allow_probe_allowed_invalid = (
    policy.allow_probe_allowed_invalid
    and candidate_entry_state == "INVALID"
    and candidate_flow_gate == "probe_allowed"
)

# New: validate_first gate-unlock for CONSTRUCTIVE/CONFIRMED
allow_validate_first_gl = (
    policy.allow_validate_first_gl
    and candidate_decision == "avoid"
    and candidate_event_gate == "validate_first"
    and candidate_entry_state in {"CONSTRUCTIVE", "CONFIRMED"}
)

if (
    candidate["ticker"] in positions
    or (
        candidate_decision not in {"buy_probe", "watch", "validate_first"}
        and not allow_constructive_probe
        and not allow_probe_allowed_invalid
        and not allow_validate_first_gl
    )
):
    continue
```

### Pool size

When any new flag is active, expand the candidate pool to full `top_candidates` (same as `constructive_small_probe` already does):

```python
if policy.constructive_small_probe or policy.allow_probe_allowed_invalid or policy.allow_validate_first_gl:
    candidate_pool_size = max(candidate_pool_size, len(top_candidates))
```

### Sizing multipliers

The opportunity dict passed to `build_active_portfolio_construction` carries `amount` and `probe_amount`. New paths multiply `baseline_slot_amount` before passing:

| Path | Multiplier |
|---|---|
| Normal (buy_probe) | 1.0 |
| constructive_small_probe | `constructive_probe_multiplier` (0.25) |
| probe_allowed INVALID (new) | 0.50 |
| validate_first CONSTRUCTIVE (new) | 0.25 |
| validate_first CONFIRMED (new) | 0.75 |

The multiplier is stored in a local variable `slot_multiplier` and applied before the opportunity dict is built.

### Attribution script

New flag `--gate-unlock` in `run_full_agent_replay_attribution.py`:

```
python scripts/run_full_agent_replay_attribution.py --gate-unlock --force-rerun
```

Outputs:
- `gate_unlock_replay_{horizon}.json` per window
- `gate_unlock_comparison.json` — baseline vs gate_unlock metrics across all windows
- `gate_unlock_manifest.json`

## What is NOT changed

- `weekly_plan.py` signal layer: no changes. Decisions (watch/avoid) still come from the agent unchanged.
- `portfolio_construction.py`: no changes. `_is_deployable` already passes `active_capital_status=probe` entries through.
- Exit logic: no changes.
- Existing policy flags: no changes to existing behavior when new flags are False.

## Success Criteria

- Gate-unlock replay shows avg_deployed_pct increase vs baseline
- QQQ alpha improves vs baseline  
- New deployment records tagged with `gate_unlock_path: probe_allowed_invalid | validate_first_constructive | validate_first_confirmed`
- All existing tests pass
- New test covers candidate filter expansion logic

## Files Changed

1. `scripts/run_production_workflow_replay.py` — ReplayPolicy + `_apply_portfolio_replay_day`
2. `scripts/run_full_agent_replay_attribution.py` — `--gate-unlock` flag + output
3. `tests/test_full_agent_attribution.py` — new test for gate-unlock filter logic
