Task 6 Report: Selection Attribution Data-Quality Fix

Status
DONE

Summary
Fixed `build_candidate_dataset(...)` so selection-trace rows join to snapshot rows by exact snapshot timestamp plus ticker when timestamp data is available. This prevents later same-day trace rows from overwriting the true executed snapshot and stops a single BUY from being duplicated across every intraday snapshot for the same `(as_of, ticker)`.

What changed
- Added snapshot timestamp resolution in priority order:
  - `snapshot["generated_at"]`
  - `snapshot["timestamp"]`
  - fallback `snapshot["as_of"]`
- Added trace timestamp resolution in priority order:
  - `trace["timestamp"]`
  - fallback `trace["as_of"]`
- Built the primary trace index on `(timestamp_key, ticker)` with a conservative `(as_of, ticker)` fallback index for older fixtures without timestamps.
- Changed `selected_for_buy` so, when trace rows are present, a row is selected only if:
  - a replay BUY exists for `(entry_date, ticker)`, and
  - that exact matched trace row is an executed BUY via `terminal_disposition == "executed_buy"` or `executed_buy is True`
- Preserved the previous no-trace fallback: if `trace_rows` is empty, a linked replay BUY still marks the row selected by `(as_of, ticker)`.
- Restricted realized fields and selected outcome buckets to the true executed row only. Same-day non-executed duplicates now keep their own rejected/other trace outcome and do not inherit BUY PnL.

Regression coverage
- Added a same-day duplicate snapshot regression with two `generated_at` values for one ticker/date.
- Verified exactly one dataset row is `selected_for_buy == True`.
- Verified the later non-executed snapshot does not inherit realized PnL, realized return, exit trigger, or selected outcome bucket.

Files changed
- `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- `tests/test_phase13_selection_attribution.py`
- `.superpowers/sdd/task-6-data-quality-fix-report.md`

Concerns
- The `(as_of, ticker)` fallback remains intentionally conservative for older test fixtures and any trace payloads that do not carry timestamp data. If production trace generation is inconsistent about timestamp fields, date-level ambiguity can still exist for those legacy payloads until they are normalized upstream.

Addendum
- Tightened `build_candidate_dataset(...)` so trace rows only match through the exact `(timestamp, ticker)` key whenever trace rows are present.
- Removed the post-miss `(as_of, ticker)` trace fallback that could reintroduce same-day ambiguity for executed-buy attribution and trace-derived eligibility.
- Kept the no-trace replay BUY fallback in place for the empty `trace_rows` case.
- Added regression coverage for an exact timestamp miss with a same-day BUY and for the `snapshot["timestamp"]` timestamp-resolution branch.
