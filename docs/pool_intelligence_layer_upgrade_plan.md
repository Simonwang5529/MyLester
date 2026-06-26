# Pool Intelligence Layer Upgrade Plan

## Architecture

The pool intelligence layer is a watchlist curation funnel, not a timing-alpha engine:

```text
structural_stage -> setup_maturity -> entry_quality_orb_vwap -> soft risk-off overlay -> Phase13 execution
       \---------------- sector_flow_shadow confidence side-channel ----------------/
```

Every module starts observation-only. It writes a shadow artifact and dashboard lane first, and it does not gate selector, sizing, or execution until same-engine replay proves the change reduces real workflow loss or improves decision quality.

## 1. structural_stage_monitor

Purpose: classify each ticker in the pool into a structural market stage using roughly one year of daily prices resampled into weekly bars. This namespace is separate from the world-model `TickerStage` lifecycle concept.

Inputs:
- Pool ticker daily OHLCV history, about one year.
- Benchmark daily OHLCV history for QQQ, with SPY support later if needed.

Programmatic rules:
- `sma30w`: 30-week simple moving average.
- `sma30w_slope_state`: recent five-week SMA change, default threshold +/-0.15% per week because a 30-week SMA is already heavily smoothed.
- `price_vs_sma30w`: current weekly close above or below the 30-week SMA.
- `rs_state`: ticker close divided by benchmark close, with five-week slope and 26-week new-high flag.
- `base_compression`: average recent weekly range as a percent of close, labelled tight, normal, or wide.
- `structure`: last six weeks versus prior six weeks, labelled `HH_HL`, `LH_LL`, or `MIXED`.

Stage labels:
- `STAGE_1_BASE`: flat SMA, price near the SMA, and non-wide compression.
- `STAGE_2_ADVANCE`: price above SMA, rising SMA, and HH/HL structure. RS remains exposed as evidence, but short-window RS weakness does not by itself override clean price structure.
- `STAGE_3_TOP`: price still above SMA with positive distribution evidence such as LH/LL structure, falling SMA, or wide flat topping action.
- `STAGE_4_DECLINE`: price below SMA, falling SMA, negative RS, and LH/LL structure.

Output:
- `structural_stage_monitor_shadow` artifact.
- Per-ticker fields: `stage`, `sma30w`, `sma30w_slope_state`, `price_vs_sma30w`, `rs_state`, `base_compression`, `structure`.
- Explicit `confidence_only=true` and `selector_gate_enabled=false`.

## 2. setup_maturity_score

Purpose: evaluate only late Stage 1 and early Stage 2 tickers for setup maturity. Stage 3 and Stage 4 tickers are not scored.

Rules:
- VCP evidence: contraction count, decreasing pullback depth, and volume dry-up.
- Darvas box evidence: box high, box low, box width, and distance to box high.
- RS line new high: 52-week RS new high, including cases where price has not made a new high.
- Extension guard: distance from 20DMA and 50DMA.

Labels:
- `SETUP_READY`: final contraction tightening, near box high, RS new high, not extended.
- `EARLY`: constructive base or contraction sequence not mature yet.
- `EXTENDED`: too far above 20DMA or 50DMA.
- `BROKEN`: box low break or failed contraction.

Output remains observation-only until replay validates a downstream use.

## 3. entry_quality_orb_vwap

Purpose: expose whether the current day offers a clean entry context. Existing logic stays the source of truth.

Existing surfaces:
- `intraday_flow_context`
- `entry_state_machine`
- Replay flag `--buyday-entry-engine orb_vwap`

Dashboard fields to expose:
- Opening range high/low for 15m or 30m.
- `close > OR high`
- `close > VWAP`
- VWAP slope.
- Relative volume.
- Intraday RS versus QQQ.
- Guardrails for avoiding the first three minutes and avoiding breaks below the day open.

No new matching engine is introduced.

## 4. sector_flow_shadow

Purpose: add sector confidence context without creating a hard trading gate.

Rules:
- Sector ETF RS versus QQQ/SPY.
- Five-day and twenty-day sector momentum plus acceleration.
- RRG-style RS ratio and RS momentum quadrant.
- Optional ETF flow from a real flow source; missing data fails open.
- Flow-price divergence warning when price rises but RS or flow weakens.
- Sector breadth from pool constituents above 20DMA and 50DMA.

Output:
- Per-sector shadow score.
- Per-ticker confidence adjustment in evidence only.
- No hard block without same-engine replay proof.

## Cross-Cutting Discipline

- Observation first: write shadow artifacts and dashboard lanes before any gate.
- Data first: structural and setup modules need about one year of daily bars; sector flow needs sector ETF daily bars; entry quality uses existing intraday bars.
- Naming isolation: `STAGE_1..4` does not mean world-model `TickerStage`.
- Interpretation: this layer helps curate and understand the pool. It does not need to beat buy-and-hold on its own.
