# Profit-Protection Conditioned Challenger — Design Spec

Date: 2026-06-21
Status: Approved for planning
Scope: exit/hold evidence layer (observation-only)

## Purpose

Add an observation-only challenger that tests whether the existing
`profit_protection` trim fires **too early** — specifically when a position is
still at or near new highs with little giveback from its peak.

The motivating evidence is the 2026-06-21 ATR-proxy replay forward-path
adjudication: CAVA and HIMS were both trimmed 50% by `profit_protection` at the
exact snapshot where `current_return == peak_return` (new high, zero giveback).
CAVA then ran from the +12.4% trim point to a +27% peak. The shared failure
feature is "trimmed while still making new highs," not "the +12% threshold is
wrong." So the challenger conditions the trim on peak-to-current **giveback**,
not on the profit threshold.

This is a replay/shadow-only diagnostic. It does **not** change trading
behavior.

## Hard Boundaries

- Does **not** change `ExitDecision.decision`, `.trigger`, or `.new_stop`.
- Does **not** send real orders or enter any SELL/trim path.
- Pure replay + shadow audit, gated behind a config flag, default `False`.
- Independent evidence namespace; does **not** reuse ATR-proxy or winner-floor
  fields.

## Config (ExitEngineConfig additions, default disabled)

```python
profit_protection_conditioned_enabled: bool = False
profit_protection_conditioned_giveback_pct: float = 0.03
profit_protection_conditioned_activation_return: float = 0.12
```

`giveback_pct = 0.03` is the default. Rationale: 3% is large enough to filter
the CAVA/HIMS "trim at new high" pattern, but not so wide it lets an already-
clearly-reversing +12% winner round-trip. `2% / 3% / 5%` are reserved for a
later replay sweep, not hard-run in code.

`activation_return = 0.12` mirrors the live `profit_trim_return = 0.12` so the
challenger evaluates exactly where the original `profit_protection` rule would
fire.

## Integration Point

Inlined into `ExitEngine.evaluate()`, mirroring the ATR-proxy / winner-floor
pattern exactly:

1. `_annotate_profit_protection_conditioned_observation(...)` is called **after
   the evidence dict is built but before any early return**, so the observation
   is recorded for every evaluated position.
2. `_finalize_profit_protection_conditioned_observation(evidence, decision,
   trigger)` is called inside `_decision()`, so divergence is computed against
   the **final** decision.

Runner post-processing and standalone audit scripts are rejected for the same
reason as the ATR-proxy challenger: they let the dashboard see divergence the
replay artifacts could miss, dirtying same-pipeline attribution.

## Activation

The challenger is **active** at a review only when the original
`profit_protection` rule would be eligible to fire there:

```
pp_conditioned_active = (current_return >= profit_protection_conditioned_activation_return)
                        and (not profit_protection_taken)
```

Before activation the challenger has no actionable verdict — exactly like the
ATR-proxy un-activated case. When not active, abstain (see schema).

## Verdict (when active)

```
# return-space giveback: difference of returns, NOT a price-space drop.
# return_giveback_pct = peak_return - current_return
#   (e.g. peak +27% then current +20% -> 0.07), distinct from
#   price-space (current_price / peak_price - 1).
return_giveback_pct = peak_return - current_return
exit_if_pp_conditioned = "defer_trim" if return_giveback_pct < profit_protection_conditioned_giveback_pct
                         else "trim"
```

`return_giveback_pct` is the canonical name across evidence, summary, and
dashboard copy. Do not relabel it as a price drop.

- `defer_trim`: still at / near new highs (giveback below the gate) — the
  challenger would NOT trim; it would let the trailing rule take over.
- `trim`: the position has already pulled back at least the gate amount from its
  peak — the challenger agrees with the original trim.

## Divergence (finalized against the final decision)

Divergence is counted **only** when the original rule actually trimmed via
`profit_protection` and the challenger would have deferred:

```
pp_conditioned_divergence = (
    pp_conditioned_active
    and decision == "trim" and trigger == "profit_protection"
    and exit_if_pp_conditioned == "defer_trim"
)
```

- If the challenger says `trim` (giveback >= gate), it agrees with the original
  → no divergence.
- If a higher-priority rule (hard_stop, thesis, market_failure) returned before
  profit_protection, the original did not trim here → no divergence.
- If not active, abstain — do not emit `pp_conditioned_divergence`.

## Evidence Schema (independent namespace)

Naming: config fields use the full `profit_protection_conditioned_*` prefix;
evidence keys use the shorter `pp_conditioned_*` prefix for readability. The two
map 1:1 (e.g. config `profit_protection_conditioned_giveback_pct` →
evidence `pp_conditioned_giveback_pct`).

Always emitted when `profit_protection_conditioned_enabled` is true:

```
pp_conditioned_enabled
pp_conditioned_giveback_pct
pp_conditioned_activation_return
pp_conditioned_active
```

Emitted only when `pp_conditioned_active` is true:

```
pp_conditioned_return_giveback_pct   # return-space: peak_return - current_return
exit_if_pp_conditioned
pp_conditioned_divergence            # finalized in _decision()
```

`ExitDecision.decision`, `.trigger`, and `.new_stop` are unchanged.

## Replay / Shadow Wiring

Mirror the ATR-proxy wiring:

- `_exit_candidates_from_open_positions()` gains
  `profit_protection_conditioned_enabled: bool = False`, threaded into
  `ExitEngineConfig`.
- `run_phase13_artifact_shadow_replay.py` gains
  `--pp-conditioned-challenger off|observe`; `observe` sets the flag True. The
  report carries the mode and `pp_conditioned_observation_only=True`.
- A summary aggregator (parallel to `atr_proxy_challenger_summary`) reports
  coverage, active/inactive counts, defer-vs-trim counts, divergence count, and
  examples, wired into the replay report and the Lester/Phase13 `/report` +
  `/audit` surfaces and the dashboard exit-audit panel.

## Testing

`tests/test_exit_engine.py`:

- verdict `defer_trim` when at new high (peak_giveback == 0 < gate)
- verdict `trim` when peak_giveback >= gate
- activation gate: below activation_return → not active, no verdict/divergence
- `profit_protection_taken` already True → not active
- divergence True only when original trigger == profit_protection trim AND
  challenger == defer_trim (CAVA/HIMS shape)
- no divergence when challenger agrees (`trim`) or when a higher-priority exit
  fired first
- `ExitDecision` invariance and zero side effects when disabled

`tests/test_phase13_schwab_shadow_live.py` / replay tests: observe mode emits
`pp_conditioned_*` evidence and a divergence summary without materializing any
trim/SELL.

The `2% / 3% / 5%` gate sweep is run later via
`run_phase13_artifact_shadow_replay.py`, not inside unit tests.

## Validation

- Same-pipeline replay (`run_phase13_artifact_shadow_replay.py`) produces the
  divergence sample; forward-path adjudication of each divergence (as done for
  ATR proxy) tells direction: did the deferred-trim positions keep running
  (profit_protection cut runners early) or give back (the trim was right)?
- Conclusion discipline: results may only describe divergence count, direction,
  and per-case forward adjudication. No "conditioning improves returns" claim is
  permitted until Tier-1 ledger trust (QuantStats stop_price fix + MAE/MFE
  baseline) is confirmed, and not from a single window. The 2026-06-21 ATR-proxy
  run is `n=1` per pattern; CAVA is one anecdote, not statistical evidence.

## Provenance

Design derived from: static inspection of `exit_engine.py:228` (unconditional
`profit_protection` trim at `current_return >= 0.12`) plus the 2026-06-21
ATR-proxy replay forward-path adjudication (CAVA/HIMS trimmed at zero giveback;
CAVA ran +12% → +27%). This is **not** a same-pipeline returns result; it
establishes "trim while at new highs" as the most defensible next exit
challenger, scoped to the engine's deterministic price/path boundary.
