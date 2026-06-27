# Phase13 Exit / Hold Management Audit Spec

Date: 2026-06-18

## Scope

This phase upgrades the exit/hold management evidence layer before changing any
trading behavior. It does not promote a new exit policy and does not change live
or paper execution rules.

## Current Workstream

We are working on exit/hold diagnostics:

1. Measure where existing exits sell relative to the best observed price during
   the position hold.
2. Separate trailing-stop issues from profit-trim sizing issues.
3. Wire missing ExitEngine inputs so future shadow snapshots can evaluate
   market failure and structured invalidation correctly.
4. Classify hard-stop failures into entry failures versus winner roundtrips.
5. Use the resulting evidence to decide which hold-extension challenger to test.

## References

Primary code references:

- `src/mypeice/agents/investment/exit_engine.py`
- `scripts/phase13_schwab_shadow_live.py`
- `src/mypeice/agents/investment/shadow_live/paper_execution_simulator.py`

Primary data references:

- Same-pipeline Phase13 artifact replay reports, especially
  `phase13_artifact_shadow_replay_report.json`.
- Phase13 live shadow paper ledger:
  `runtime/shadow_live/phase13/shadow_paper_trades.jsonl`.

Do not use signal-only backtests for promotion decisions. They do not preserve
the same execution/exit semantics.

## Exit Capture Metric

For every sell or trim event:

```text
exit_capture_ratio = exit_price / max_price_during_hold
exit_giveback_from_peak = 1 - exit_capture_ratio
```

Interpretation:

- `0.85-0.90`: trailing may be acceptable; investigate profit-trim sizing.
- `0.60-0.75`: exit timing or trailing width is likely giving back too much.
- High capture with poor absolute return: early partial trims may be reducing
  winner exposure too much.

## Replay Join Rule

Replay trade rows contain exit rows. Replay exit reviews contain per-snapshot
evidence including `peak_price`.

For each replay SELL row:

1. Use `ticker` and `entry_date` to find matching `exit_engine_open_position_reviews`.
2. Use the latest matching review as of the exit event. Replay reports currently
   do not persist review timestamps, so the first implementation uses the last
   review for that ticker-entry pair and marks the source as
   `replay_exit_review_last_match`.
3. Compute capture from `simulated_fill_price / evidence.peak_price`.
4. Report coverage and missing rows explicitly.

This is a diagnostic approximation from same-pipeline replay artifacts. It is
acceptable for identifying broad failure mode direction, not for final parameter
promotion.

## Output Schema

Top-level:

```json
{
  "available": true,
  "source_report": "...",
  "sell_event_count": 32,
  "audited_event_count": 32,
  "coverage_rate": 1.0,
  "summary": {},
  "by_trigger": {},
  "profit_trim_runner_audit": {},
  "hard_stop_review": {},
  "hard_stop_failure_audit": {},
  "rows": []
}
```

Row:

```json
{
  "ticker": "ARM",
  "entry_date": "2026-05-21",
  "exit_date": "2026-05-23",
  "exit_trigger": "profit_protection",
  "exit_decision": "trim",
  "exit_price": 331.026043,
  "max_price_during_hold": 331.49,
  "exit_capture_ratio": 0.9986,
  "exit_giveback_from_peak": 0.0014,
  "realized_return": 0.12,
  "source": "replay_exit_review_last_match"
}
```

## Hard-Stop Failure Audit

Hard-stop exits need separate attribution because low capture can mean two very
different problems:

- Entry failure: the trade never produced favorable excursion.
- Winner roundtrip: the trade had meaningful profit, then reverted into a hard
  stop.

For each hard-stop SELL row, join back to the matched BUY row using
`matched_entry_trade_id -> paper_trade_id` and carry:

- entry rank and score
- universe tier
- deployment class
- setup maturity fields, when present
- initial stop distance
- peak return during hold
- realized return
- holding-days bucket

Failure type:

```text
failed_without_favorable_excursion: peak_return <= 2%
roundtrip_from_winner: peak_return >= 8% and realized_return < 0
fast_entry_failure: holding_days <= 3 and realized_return < -8%
small_pop_then_failed: everything else with a hard stop
```

This is diagnostic only. It does not change live or paper execution.

## Challenger Audit

The first challenger pass evaluates two observation-only rules.

### Entry Failure Guard

Rule:

```text
entry_score < 85 OR abs(initial_stop_distance_pct) > 0.12
```

This rule uses entry-time fields only. It is allowed to be evaluated as an
ex-ante guard, but it must also report false-positive risk across all BUY rows,
not only hard-stop failures.

Required output:

```json
{
  "exit_if_original": "hard_stop",
  "exit_if_challenger": "no_entry",
  "divergence": true,
  "divergence_reason": "entry_score_below_85"
}
```

Promotion rule: do not promote if all-BUY false-positive risk is high, even if
hard-stop recall is high.

### Winner Protection

Rule:

```text
after observed peak_return >= 0.08, protect runner at breakeven/profit floor
```

This rule is path-aware but does not use future information. It only activates
after the position has already shown an 8% favorable excursion.

Required output:

```json
{
  "exit_if_original": "hard_stop",
  "exit_if_challenger": "breakeven_or_profit_floor",
  "divergence": true,
  "divergence_reason": "peak_return_above_8pct_then_negative_hard_stop"
}
```

Current diagnostic read:

- Entry guard catches many hard-stop failures but has high all-BUY false-positive
  risk in the tested replay artifacts.
- Winner protection has narrower impact and cleaner causal alignment for
  winner-roundtrip failures.

Path replay rule:

1. Order `exit_engine_open_position_reviews` by `price_path_points`.
2. Activate winner protection after observed `peak_return >= 8%`.
3. Evaluate two conservative profiles:
   - `breakeven_floor`: first later review with `current_return <= 0%`.
   - `profit_floor_3pct`: first later review with `current_return <= 3%`.
4. Use the observed review price/return as the challenger fill. Do not assume
   the floor price was actually fillable; 30-minute artifacts can gap through
   the floor.

Promotion rule: prefer the profile with meaningful path-level improvement and
low reliance on idealized fills. If most triggers only occur at the original
hard stop, the protection rule is not effective enough.

## Next Decision

After this audit:

1. If capture ratios are mostly low, test wider trailing giveback first.
2. If capture ratios are high but buy-hold still wins, test smaller/later
   profit trim first.
3. If time-stop exits have high later opportunity cost, test hold extension or
   time-stop suspension for strong winners.
4. If hard stops are mostly entry failures, test stricter entry qualification or
   initial-stop placement before changing trailing width.
5. If hard stops are mostly winner roundtrips, test earlier protection or
   partial trim before changing entry filters.
6. If an entry guard blocks too many all-BUY rows or positive exits, keep it as
   diagnostic only and prioritize winner protection first.
