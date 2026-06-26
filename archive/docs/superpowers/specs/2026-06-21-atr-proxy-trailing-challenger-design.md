# ATR Proxy Trailing Challenger — Design Spec

Date: 2026-06-21
Status: Approved for planning
Scope: exit/hold evidence layer (observation-only)

## Purpose

Add a volatility-adaptive trailing-stop **challenger** to the exit engine as
observation-only evidence. It evaluates whether the current fixed `10% giveback`
trailing rule gives winners too much or too little room, by computing a
volatility-scaled alternative stop from the position's own price path.

This is a replay/shadow-only diagnostic. It does **not** change trading behavior.

## Hard Boundaries

- Does **not** change `ExitDecision.decision`, `ExitDecision.trigger`, or
  `ExitDecision.new_stop`.
- Does **not** send real orders or enter any SELL path.
- Pure replay + shadow audit, gated behind a config flag, default `False`.
- Out of scope this phase: true ATR (needs daily OHLC), RS-line breakdown exit,
  winner-floor changes.

## Two-Tier Workstream

This phase runs two independent lanes.

### Tier-1 — Data Trust Layer (parallel, non-blocking)

Prerequisite for trustworthy challenger conclusions, but does not block landing
the challenger code:

- Fix / verify that `effective_stop_price`, `hard_stop_price`, and `stop_price`
  semantics are no longer conflated.
- Verify the QuantStats `stop_price` trailing bug and the replay-ledger trust
  baseline.
- Establish a MAE/MFE data-trust baseline.

Until Tier-1 confirms ledger trust, the challenger may only report **how much
divergence it produces and in which direction** — it may **not** support any
"ATR improves returns" conclusion.

### Tier-2 — ATR Proxy Challenger (this spec's main body)

## Integration Point

Inlined into `ExitEngine.evaluate()`, mirroring the existing `winner_floor`
pattern exactly:

1. `_annotate_atr_proxy_observation(...)` is called **after the evidence dict is
   built but before any early return** (hard_stop, thesis, market_failure,
   profit_protection, trailing, time_stop). This guarantees the observation is
   recorded for every evaluated position, not only the ones that reach the
   trailing block.
2. `_finalize_atr_proxy_observation(evidence, decision, trigger)` is called
   inside `_decision()`, mirroring `_finalize_winner_floor_observation()`, so
   divergence is computed against the **final** decision.

This keeps replay and shadow on the same pipeline. Runner/report post-processing
(option B) and standalone audit scripts (option C) were rejected because they
let the dashboard see divergence the replay artifacts could miss, which would
dirty later same-pipeline attribution.

## Computation

The challenger uses a **proxy** for ATR derived from the position's own
`mark_path` close sequence. It is explicitly **not** true ATR. The label and
`source_quality` must keep this distinction visible.

```
# window = atr_proxy_window most recent clean close-to-close intervals
#          from mark_path (NOT 14 trading days; intraday/mark cadence)
proxy_range_pct      = mean(abs(close_t / close_{t-1} - 1)) over the window
atr_proxy_giveback_pct = clamp(k * proxy_range_pct, min_giveback, max_giveback)
atr_proxy_stop       = peak_price * (1 - atr_proxy_giveback_pct)
exit_if_atr_proxy    = "sell" if current_price <= atr_proxy_stop else "hold"
```

Activation matches the existing trailing rule: only meaningful once
`peak_return >= atr_proxy_activation_return` (default `0.10`).

### source_quality (three-state, B-phase ready)

```
insufficient     — fewer than atr_proxy_min_points clean intervals
mark_path_proxy  — computed from mark_path close-to-close (phase 1)
daily_ohlc_true  — computed from true ATR(14) once daily OHLC exists (phase B)
```

### Insufficient-data fallback (corrected)

When `source_quality == insufficient`:

- Record `atr_proxy_enabled`, `atr_proxy_source_quality`, and the parameters
  (`atr_proxy_k`, `atr_proxy_window`, `atr_proxy_activation_return`).
- Do **NOT** emit `exit_if_atr_proxy`, `atr_proxy_stop`,
  `atr_proxy_giveback_pct`, `atr_proxy_range_pct`, or `atr_proxy_divergence`.

This avoids disguising "insufficient data" as a fixed-10%-giveback challenger.
The live decision still uses the existing fixed-giveback trailing rule; the
challenger simply abstains.

## Divergence Definition (corrected)

Divergence is computed against the **final original decision**, not against the
original trailing behavior alone. Hard stop, thesis invalidation, market
failure, profit protection, and time stop can all return earlier; comparing only
to trailing would mis-report those as divergences.

```
# exit_if_original is derived in _finalize_atr_proxy_observation() the same way
# _finalize_winner_floor_observation() derives it:
#   "hold" if decision == "hold" or trigger == "no_exit" else decision
atr_proxy_divergence = exit_if_atr_proxy.decision != exit_if_original
```

If the final decision already sold (e.g. hard_stop), the challenger is not
reported as a divergence merely because its stop would also have fired.

## Evidence Schema (independent namespace)

Does not reuse winner_floor's generic `divergence` key.

Always emitted when `atr_proxy_enabled` is true:

```
atr_proxy_enabled
atr_proxy_source_quality
atr_proxy_k
atr_proxy_window
atr_proxy_activation_return
```

Emitted only when `source_quality != insufficient`:

```
atr_proxy_range_pct
atr_proxy_giveback_pct
atr_proxy_stop
exit_if_atr_proxy
atr_proxy_divergence            # finalized in _decision()
```

`ExitDecision.decision`, `.trigger`, and `.new_stop` are unchanged.

## Config (ExitEngineConfig additions, default disabled)

```python
atr_proxy_enabled: bool = False
atr_proxy_k: float = 2.5
atr_proxy_min_giveback_pct: float = 0.06
atr_proxy_max_giveback_pct: float = 0.18
atr_proxy_min_points: int = 20
atr_proxy_window: int = 14
atr_proxy_activation_return: float = 0.10
```

Default parameters are the "balanced" profile, chosen so the challenger produces
divergence without prematurely cutting high-volatility winners. Grid values
`k = 2.0 / 2.5 / 3.0` are reserved for a later replay sweep, not hard-run in
code.

## B-Phase Upgrade Path (seamless)

When a daily-OHLC provider exists, a `price_path` row or
`position.exit_plan` may carry `atr_14d` / `atr_source`.
`_annotate_atr_proxy_observation()` prefers true ATR and sets
`source_quality = daily_ohlc_true`, otherwise falls back to the mark-path proxy.
No caller changes required.

## Testing

`tests/test_exit_engine.py` additions:

- proxy computation correctness on a known close sequence
- `clamp` boundaries (below min, above max, inside)
- `min_points` fallback → `insufficient`, with no `exit_if_atr_proxy` emitted
- divergence annotation against the **final** decision (incl. a hard_stop case
  where the challenger does NOT report divergence)
- `ExitDecision` invariance (decision/trigger/new_stop unchanged when enabled)
- zero side effects when `atr_proxy_enabled` is `False`

The `k` grid sweep (2.0/2.5/3.0) is run later via
`run_phase13_artifact_shadow_replay.py`, not inside unit tests.

## Validation

- Same-pipeline replay (`run_phase13_artifact_shadow_replay.py`) produces the
  divergence sample.
- Conclusion discipline: until Tier-1 confirms ledger trust, results may only
  describe divergence count and direction. No "ATR improves returns" claim is
  permitted from this phase alone.

## Provenance

Design derived from: static inspection of current `exit_engine.py` (fixed 10%
giveback at the trailing block; same logic mirrored in
`phase13_schwab_shadow_live.py` effective-stop display) plus external research
(MFE capture-rate targets, ATR-adaptive trailing, IBD/Minervini trade
management, Freqtrade protections). This is **not** a same-pipeline replay
result; it does not yet show ATR improves returns. It only establishes ATR proxy
as the most defensible first exit challenger within the engine's current
deterministic price/path boundary.
