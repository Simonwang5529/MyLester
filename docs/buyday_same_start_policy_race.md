# Buyday Same-Start Policy Race

This is the observation-only lane for testing whether Lester's buyday entry gate is too strict.

It does not place broker orders. It runs two paper/shadow ledgers from the same candidate snapshot and compares entry behavior before any live replacement.

## Policy Contract

| lane | label | buyday entry policy |
|---|---|---|
| `lester_v0` | Lester v0 | `vwap_only` |
| `lester_v1` | Lester v1 | `vwap_or_green_reclaim`, `green_reclaim_rank_limit=2`, `green_reclaim_reject_chasing=true` |

The challenger profile is `green_rank2_no_chase`.

## Replay Evidence

Current replay/audit summary:

| metric | value |
|---|---:|
| best policy | `green_rank2_no_chase` |
| tested windows | 3 |
| positive windows | 3 |
| negative windows | 0 |
| min return lift vs current | +0.91pp |
| avg return lift vs current | +2.02pp |
| worst challenger-only episode P&L | -$93.51 |

Interpretation: the replay evidence is enough for a paper challenger, not enough for live replacement. The downside guard is not clean because challenger-only losing episodes still exist.

## Collector

Install or manage the LaunchAgent collector:

```bash
cd /Users/simonwang/Desktop/MYPEICE
PYTHONPATH=.:src .venv/bin/python scripts/manage_buyday_same_start_collector.py install
PYTHONPATH=.:src .venv/bin/python scripts/manage_buyday_same_start_collector.py restart
PYTHONPATH=.:src .venv/bin/python scripts/manage_buyday_same_start_collector.py status
```

The collector runs:

```bash
PYTHONPATH=.:src .venv/bin/python scripts/run_buyday_entry_same_start_observation.py --wait-until-open --repeat-until-close
```

It waits until the next regular-session observation time, then repeats until market close.

## Status API

Read the current state:

```bash
curl -s http://127.0.0.1:8010/investment/shadow-live/phase13/buyday-entry/same-start/status | .venv/bin/python -m json.tool
```

Important fields:

| field | meaning |
|---|---|
| `status` | `waiting_for_regular_session` or `ready_for_collection` |
| `policy_contract` | exact v0/v1 buyday policies being compared |
| `relaxation_audit` | replay rationale for the challenger |
| `collector.running` | whether the LaunchAgent collector is alive |
| `anchor.exists` | whether the same-start comparison has started |
| `same_start_comparison.promotion_gate.status` | whether there is enough fresh paper evidence |

## Promotion Gate

The challenger is not a live replacement until the paper race passes the gate:

| gate | current threshold |
|---|---:|
| trading days | at least 5 |
| challenger buys | at least 3 |
| total P&L delta | positive |
| challenger total P&L | non-negative |
| worst episode loss | at least -$150 |
| extra losing episodes | at most 1 |

Until then, keep `vwap_only` as the live/default buyday policy and keep `green_rank2_no_chase` as a same-start paper challenger.
