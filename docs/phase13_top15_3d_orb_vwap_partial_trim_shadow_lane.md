# Phase13 Top15+3D ORB/VWAP Partial-Trim Shadow Lane

Priority: high
Status: accepted for formal shadow-live observation, not approved for real-money automation
Date: 2026-06-13

## Verdict

The current formal shadow candidate is:

```text
1D/3D Top15 selector
+ per-ticker 3D candidate review window
+ buyday intraday ORB/VWAP EntryEngine
+ 30m ExitEngine
+ true partial-trim execution ledger
+ fixed calendar entry rebalance anchor
```

This lane is accepted for shadow-live use because it survives the key engineering objections found during audit:

- Liquidity was not the bottleneck; `current_cluster top_score-4` was the recall bottleneck.
- `top15 + 3D` improved recall without adding a liquidity hard gate.
- The 30m ExitEngine was not fundamentally eating the alpha; the simulator was incorrectly treating `trim 50%` as a full exit.
- After fixing partial trim semantics, the lane remained positive with strong PF and controlled drawdown.
- Start-date sensitivity showed the original +14.00% was too optimistic as a standalone headline, but the fixed-anchor lane remained positive and not fragile.

## Official Benchmark

The headline research run was:

| Lane | Window | Return | PF | Max DD | Opened | Closed Events | Winrate |
|---|---:|---:|---:|---:|---:|---:|---:|
| top15+3D + ORB/VWAP + partial-trim ExitEngine | 2026-05-01 to 2026-06-12 | +14.00% | 9.67 | -6.95% | 18 | 47 | 87.23% |

This number is useful, but it is not the only benchmark because it depends on the replay warm-up and entry cadence anchor.

The formal shadow-use benchmark is the fixed-anchor sensitivity set:

| Start | End | Return | PF | Max DD | Opened | Closed Events |
|---|---:|---:|---:|---:|---:|---:|
| 2026-04-29 | 2026-06-12 | +9.39% | 8.99 | -8.24% | 21 | 55 |
| 2026-04-30 | 2026-06-12 | +9.39% | 8.99 | -8.24% | 21 | 55 |
| 2026-05-01 | 2026-06-12 | +9.39% | 8.99 | -8.24% | 21 | 55 |
| 2026-05-04 | 2026-06-12 | +7.56% | 8.99 | -8.37% | 18 | 46 |
| 2026-05-05 | 2026-06-12 | +7.56% | 8.99 | -8.37% | 18 | 46 |

Interpretation: the robust claim is not "+14% guaranteed." The robust claim is that, after fixing entry cadence anchoring, the lane stayed positive across start-date perturbations with PF near 9 and DD around 8%.

## Philosophy

This lane separates discovery from execution.

The selector should find opportunity. It should not also pretend to be a fill engine, risk engine, or portfolio ledger. The execution layer should decide whether the discovered opportunity is tradable now. The exit layer should manage the position after entry. The ledger should tell the truth about cash, exposure, realized PnL, open risk, and drawdown.

The resulting system shape is:

```text
Top15 1D/3D selector
  discovers broad alpha candidates and keeps each candidate alive for 3 trading days

Buyday ORB/VWAP EntryEngine
  waits for intraday confirmation before opening a position

30m ExitEngine
  monitors open positions for hard stop, profit protection, trailing stop, time stop, and thesis/market failure

Portfolio ledger
  enforces true cash/exposure accounting and partial-trim state
```

The important design choice is that the selector is allowed to be high recall, while the EntryEngine and portfolio gate are allowed to say no.

## Why Top15+3D

The previous `current_cluster` selector was too narrow. It selected the hottest cluster near `top_score - 4`, which missed liquid winners such as CRWD, PANW, FSLR, and QUBT. The audit showed liquidity was not the blocker.

The replacement rule is:

```text
Each day:
  take top15 ranked candidates
  keep each selected ticker active for a 3 trading-day review window
  refresh recursively each day
```

This makes candidate supply less brittle while keeping the execution layer responsible for entry quality.

## Why ORB/VWAP Entry

The buyday EntryEngine prevents "selected means buy immediately." A ticker must still confirm intraday strength:

```text
current close > opening range high
and current close > intraday VWAP
```

This did not create the alpha by itself. Its value is execution quality:

- fewer entries
- lower gross exposure
- cleaner PF
- lower drawdown

## Why Partial Trim Matters

ExitEngine profit protection is a trim rule, not a liquidation rule.

The intended behavior:

```text
if position reaches profit_trim_return:
  sell profit_trim_size_pct
  mark profit_protection_taken = true
  raise stop to breakeven
  keep remaining shares alive for trailing/time/hard-stop management
```

The replay simulator previously sold the entire position for every `SELL`, even when `exit_size_pct = 0.5`. That bug made ExitEngine look worse than it was. Fixing this was a correctness fix, not a strategy optimization.

## Entry Cadence Rule

The 3D entry cadence must use a fixed calendar anchor. It must not depend on replay start date.

Required replay setting:

```text
--entry-rebalance-days 3
--entry-rebalance-anchor-date 2026-05-01
```

Without a fixed anchor, the same rule can produce different buyday phases only because the backtest window starts on a different date. That is not a real trading signal; it is a replay artifact.

## Current Shadow Command

```bash
PYTHONPATH=src .venv/bin/python scripts/run_phase13_artifact_shadow_replay.py \
  --runtime-dir runtime/shadow_live/phase13_top15_candidate_window_backfill_20260501_20260612 \
  --output-dir runtime/shadow_live/top15_candidate_window_30m_shadow_replay_3d_entry_orb_vwap_partial_trim_anchor20260501 \
  --core-position-pct 0.15 \
  --extended-position-pct 0.15 \
  --max-new-buys-per-day 3 \
  --max-concurrent-positions 5 \
  --max-gross-exposure-pct 0.75 \
  --min-cash-buffer-pct 0.0 \
  --entry-rebalance-days 3 \
  --entry-rebalance-anchor-date 2026-05-01 \
  --buyday-entry-engine orb_vwap
```

## Risk-Off Boundary

This lane scores **entry quality**: Top15+3D candidate supply, buyday ORB/VWAP confirmation, ExitEngine management, and true partial-trim accounting. **The lane does not depend on risk-off.** ORB/VWAP answers "is today a clean entry," not "is the macro regime safe." Risk-off is a separate, orthogonal overlay that decides "are new entries allowed, and how large" — it never overrides entry-quality logic and never forces exits.

Risk-off has three explicit layers, each with a fixed role:

1. **Long-term — hard pause.** QQQ below its 200DMA, with configurable confirmation days. Hard-pauses new entries: candidates are blocked with `blocked_reason="risk_off_pause"`. The slow bear-market circuit breaker.
2. **Short-term — reduce, not pause.** `RISK_OFF_SHORT` when QQQ is below its 20DMA AND its 3-day return is at or below `-2.5%`. Reduces entry risk instead of pausing: default max new buys `1`, size multiplier `0.5`. `RISK_WARNING_SHORT` (only one condition true) is recorded but does not downsize or pause.
3. **v2 regime — report only.** `risk_off_regime_v2_shadow` reports `RISK_ON / RISK_WARNING / RISK_OFF` for observation. It does not gate the live engine. `RISK_WARNING` may be raised by pool-breadth weakness, QQQ near its 200DMA, QQQ short-term warning, or a supplied volatility warning; those stay observational until a same-engine 30m replay proves they reduce losses.

Invariants shared across all layers:

- Existing positions always flow through ExitEngine; hard stop, trailing stop, time stop, and trim are never paused by risk-off (停买不停卖).
- Data failure is fail-open (`risk_off=False` plus an `error`), never fail-closed.
- A local `risk_off_override.json` can force entries; forced rows are marked `risk_off_override=true` for review.
- Wiring point: `run_phase13_snapshot` applies the entry gate after the ORB/VWAP entry filter and before the portfolio execution gate.

The soft macro overlay is independent of the three layers above and is unchanged: `OpportunityGrader` `capital_preservation`, grade / rank / probe-size / sector penalties, and `FactorRegistry` `risk_off_score` / `sector_flow` carried through the selector bridge. That overlay shapes *selection*; the three layers shape the *entry gate*. Neither shapes ORB/VWAP entry quality.

This gate is not a selector, not a ranking layer, and not a forced liquidation policy.

Still not accepted into this shadow lane:

- Unsubmitted label/freeze/lock-document machinery.
- Active portfolio de-risking or tax-triggering forced sells.
- Broad macro allocator changes that bypass the Phase13 shadow ledger.

## Related Opportunity Modules

These modules are the clean next layer for the user's own watchlist workflow. They should be treated as additive evidence and routing layers around the existing Phase13 lane, not as a replacement for the replay engine.

| Proposed module | Current overlap | Best integration path |
|---|---|---|
| `watchlist_stage2_monitor` | Partial. Existing code has trade lifecycle stage names such as anticipation/confirmation/extension/repair, plus trend fields like 20DMA/50DMA/20D high/compression. It does not have a clean Weinstein-style Stage 1/2/3/4 monitor. | Add a separate structural monitor with names like `STAGE_1_BASE`, `STAGE_2_ADVANCE`, `STAGE_3_TOP`, `STAGE_4_DECLINE` to avoid confusing structural market stage with trade lifecycle stage. |
| `setup_maturity_score` | Partial. The stack already has Top15+3D, short-horizon state, compression/breakout hints, and entry/stop requirements. It does not yet unify VCP contraction count, Darvas box state, and RS-line new high into `SETUP_READY / EARLY / EXTENDED / BROKEN`. | Build it as a pre-entry setup maturity layer that reads existing price/trend/RS fields and writes explainable setup state. Do not let it become an untested hard selector gate initially. |
| `entry_quality_orb_vwap` | High. ORB/VWAP already exists in replay and intraday context as the buyday EntryEngine. | Standardize the live shadow wiring and dashboard naming around the existing `orb_vwap` engine instead of rewriting it. |
| `sector_flow_shadow` | Partial. The current stack has `sector_flow_score` from relative sector/pool behavior and exposes it through evidence/factors. It does not yet use true ETF fund-flow data or price/flow divergence. | Add it as a shadow score adjustment and explanation layer. It should add/subtract confidence, not hard-gate entries. |

The guiding rule: the watchlist modules should help the system find "which names in my pool are maturing into opportunity" and then let ORB/VWAP plus portfolio gates decide "whether today is a clean entry."

## Acceptance Boundaries

Accepted:

- Use `phase12e_topn_candidate_window` as the selector mode for this shadow lane.
- Use `top15 + 3D` as fixed selector supply.
- Use ORB/VWAP as buyday intraday entry confirmation.
- Use ExitEngine with true partial-trim ledger semantics.
- Use a fixed calendar entry rebalance anchor.
- Keep risk-off as a soft selection overlay (grade/rank/capital) plus a separate three-layer entry gate: long-term 200DMA hard pause, short-term 20DMA/3-day-drawdown reduce, v2 regime report-only. The ORB/VWAP entry-quality lane does not depend on any of them.
- Use core 20% / extended 15% as the clean Phase13 paper sizing policy.

Not accepted:

- Real-money automation.
- Using the +14.00% run as the sole headline benchmark.
- Global hard-stop widening. The 12% and 15% hard-stop-min-distance audits were worse than default.
- Liquidity as a hard selector gate.
- Start-date-dependent entry cadence.
- Unsubmitted label/freeze/lock-document machinery.
- Hard risk-off forced sells.

## Next Work

The next useful audits are:

- Recent 30m gate replay runner: move the temporary risk-off engagement runner into `scripts/` only if it is needed as a repeatable audit tool.
- Structural watchlist stage monitor: daily Stage 1/2/3/4 labels for the user's pool, separate from trade lifecycle stage names.
- Setup maturity score: VCP + Darvas + RS new high into `SETUP_READY / EARLY / EXTENDED / BROKEN`.
- Sector flow shadow: ETF flow / sector RS as confidence adjustment only, not a hard gate.
- Re-entry after hard stop: allow re-entry only if the ticker re-enters top15+3D and ORB/VWAP reconfirms.
- Longer window validation beyond 2026-04-29 to 2026-06-12.
- Live shadow report wiring so the dashboard shows this lane separately from legacy simplified validation lanes.
- Broker-safe dry-run integration: quote refresh and ledger updates only, no order placement.
