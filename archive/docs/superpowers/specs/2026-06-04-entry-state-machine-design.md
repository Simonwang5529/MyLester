# Entry State Machine v1 — Design

**Date:** 2026-06-04

## Purpose

Separate WHEN to buy from WHAT to buy. The Capital Flow Engine identifies candidates. The Entry State Machine determines whether intraday market behavior justifies deploying capital right now.

No LLM. No narrative. No news count. Observable market behavior only.

## Architecture

**New file:** `entry_state_machine.py` — pure function module, no class, no state.

**Updated file:** `intraday_flow_context.py` — computes intraday inputs, calls ESM, adds `entry_state_machine` key to output. Accepts optional `flow_score` and `sector_rotation_score` from `capital_flow_engine.py`.

**No changes to:** `capital_flow_engine.py`, `session_decision.py`.

## Inputs

| Input | Source | Type |
|---|---|---|
| `flow_score` | `capital_flow_engine.analyze_many()` | float 0–100, optional |
| `relative_strength_score` | `intraday_flow_context` intraday RS score | float 0–100 |
| `relative_volume_score` | `intraday_flow_context` volume pace score | float 0–100 |
| `recovery_score` | `recovery_from_low * 100` | float 0–100 |
| `price_above_vwap` | `price_vs_vwap_pct > 0` | bool |
| `vwap_distance_pct` | `price_vs_vwap_pct` | float |
| `orb_breakout` | `opening_range_break` | bool |
| `minutes_above_vwap` | computed from bars: consecutive bars above VWAP × frequency_min | float |
| `sector_rotation_score` | `capital_flow_engine` theme score | float 0–100, optional |

## States

```
INVALID      → no deploy, flow/recovery/RS too weak
CONSTRUCTIVE → watch only, improving but not tradable
PROBE        → small position, deployment_limit = min(portfolio * 0.005, 250)
CONFIRMED    → full position, deployment_limit = min(portfolio * 0.01, 500)
SCALE        → rare max, deployment_limit = min(portfolio * 0.02, 1000)
```

### Transition Conditions

**INVALID** (any of):
- `flow_score < 60`
- `recovery_score < 30`
- `relative_strength_score < 40`

**CONSTRUCTIVE** (all of):
- `flow_score >= 60`
- `recovery_score >= 50`
- `relative_strength_score >= 60`
- `price_above_vwap == True`

**PROBE** (all of):
- `flow_score >= 70`
- `recovery_score >= 70`
- `relative_strength_score >= 80`
- `price_above_vwap == True`

**CONFIRMED** (prior state == PROBE, plus all of):
- `minutes_above_vwap >= 30`
- `relative_strength_score >= 80`
- `recovery_score >= 75`

**SCALE** (prior state == CONFIRMED, plus all of):
- `flow_score >= 85`
- `relative_volume_score >= 80`
- `sector_rotation_score >= 80`

### Downgrade Rules

Triggered by any of: `price_below_vwap`, `recovery_score_drop` (falls below current-state floor), `relative_strength_collapse` (RS drops below current-state floor).

```
SCALE → CONFIRMED → PROBE → INVALID
```

## Entry Score (display only)

```python
entry_score = (
    0.35 * recovery_score
    + 0.25 * relative_strength_score
    + 0.20 * vwap_score        # derived from vwap_distance_pct
    + 0.20 * relative_volume_score
)
```

Not used for deployment decisions.

## Output Shape

```python
{
    "state": "probe",                     # INVALID | CONSTRUCTIVE | PROBE | CONFIRMED | SCALE
    "deployment_limit": 250.0,            # 0 if not deployable
    "action": "deploy_probe",             # no_deploy | watch | deploy_probe | deploy_confirmed | deploy_scale
    "entry_score": 76.2,                  # display only
    "downgrade_reason": None,             # str if state was downgraded
}
```

## minutes_above_vwap Computation

Scan session bars in reverse from most recent. For each bar, check `close > running_vwap`. Count consecutive bars where this holds, multiply by `frequency_min`. A VWAP break resets the count.

## Defaults for Missing Inputs

- `flow_score=None` → treated as 50 (neutral, allows CONSTRUCTIVE but blocks PROBE+)
- `sector_rotation_score=None` → treated as 0 (SCALE never triggers without explicit score)

## Design Principle

```
Capital Flow Engine  →  what to buy
Entry State Machine  →  when to buy
Position Sizing      →  how much to buy
```

Deployment is determined by state, not by narrative strength.
