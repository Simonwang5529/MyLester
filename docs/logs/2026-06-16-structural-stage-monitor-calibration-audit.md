# Structural Stage Monitor Calibration Audit

## Scope

This audit covers the observation-only `structural_stage_monitor` layer for the 74-name pool as of `2026-06-16`. It is a watchlist curation label, not a selector, sizing, or execution gate.

## What Changed

- Kept the fail-open artifact contract: benchmark and per-ticker price failures no longer abort the whole snapshot.
- Lowered the default 30-week SMA slope threshold from `0.5%/week` to `0.15%/week`, because a 30-week moving average is already heavily smoothed.
- Reworked stage classification so `STAGE_2_ADVANCE` is primarily price-structure driven: `price ABOVE 30w SMA + 30w SMA RISING + HH/HL`.
- Kept 5-week RS exposed as evidence, but stopped allowing short-window RS weakness to single-handedly demote clean price advances into `STAGE_3_TOP`.
- Gave `STAGE_3_TOP` positive distribution evidence requirements: `LH/LL`, falling SMA, wide flat topping action, or RS weakness when structure is not still `HH_HL`.

## Current Snapshot

Artifact: `outputs/pool_intelligence/structural_stage_calibrated_current.json`

| Stage | Count |
|---|---:|
| `STAGE_2_ADVANCE` | 32 |
| `STAGE_4_DECLINE` | 24 |
| `STAGE_3_TOP` | 9 |
| `ERROR` | 5 |
| `STAGE_1_BASE` | 3 |
| `INSUFFICIENT_DATA` | 1 |

## Named Samples

| Ticker | Stage | Evidence |
|---|---|---|
| `NVDA` | `STAGE_2_ADVANCE` | 30w SMA rising, price above 30w SMA, `HH_HL`; 5w RS is falling but no longer overrides clean price structure. |
| `AVGO` | `STAGE_2_ADVANCE` | 30w SMA rising, price above 30w SMA, `HH_HL`; 5w RS is falling but price structure remains advance. |
| `AMD` | `STAGE_2_ADVANCE` | 30w SMA rising, price above 30w SMA, RS rising, `HH_HL`, wide range. |
| `VRT` | `STAGE_2_ADVANCE` | 30w SMA rising, price above 30w SMA, `HH_HL`; short RS weakness is retained as evidence only. |
| `RKLB` | `STAGE_2_ADVANCE` | 30w SMA rising, price above 30w SMA, `HH_HL`, wide range. |
| `LUNR` | `STAGE_2_ADVANCE` | 30w SMA rising, price above 30w SMA, `HH_HL`, wide range. |
| `HIMS` | `STAGE_3_TOP` | Price remains above 30w SMA, but 30w SMA slope is falling and base compression is wide; not forced into Stage 2. |

## Data Failures

The following tickers were isolated as `ERROR` rows due to `PriceService` sanity-check failures:

- `MRVL`
- `DELL`
- `LITE`
- `MU`
- `WDC`

These failures do not abort the full pool snapshot.

## Dashboard Wiring

Dashboard V2 now exposes a `pool_intelligence` section on the `market_intelligence` artifact. The lane reads structural-stage shadow artifacts, compresses stage counts and sample rows, and explicitly declares:

- `observation_only=true`
- `selector_gate_enabled=false`
- `participates_in_recommendation=false`

## Verdict

The labeler is now good enough for dashboard observation and for starting the `setup_maturity_score` skeleton. It should not be promoted into a selector gate. The next module should continue the same discipline: shadow artifact first, dashboard lane second, replay validation before any ranking or gate use.
