# Ranking Mode Architecture Landing

Generated at: 2026-06-06 EDT

## Why this change

The system had already built new decision-support layers:

- Experience Replay
- Regime Router
- Pattern Expectation
- Factor Registry snapshots

But final ranking was still mostly owned by the legacy `active_ranking_score`.

That meant:

- the new architecture observed and audited,
- the old architecture still steered.

## What landed

The weekly-plan pipeline now supports:

- `LEGACY`
- `HYBRID`
- `NEXTGEN`

through `ranking_mode`.

## Decision ownership model

### LEGACY

- final ranking stays with `active_ranking_score`
- replay and router remain visible but non-owning

### HYBRID

Final ranking keeps the primary alpha engine in front:

- `75%` primary alpha engine
  - flow
  - relative strength
  - rotation
  - event context folded in as a supporting input
- `15%` experience layer
- `10%` regime layer

Hard deployment gates still remain upstream.

### NEXTGEN

Final ranking follows the explicit layered architecture:

- `40%` market structure layer
- `20%` rotation layer
- `15%` event layer
- `15%` experience layer
- `10%` regime layer

This is a controlled transfer of ownership, not a memory-first replacement of the old engine.

## Guardrails kept on purpose

This change does **not** remove:

- capital-flow gates
- session gates
- style-rotation gates
- relative-strength gates
- deployment throttles

The refactor changes ranking ownership after the gate layer, not before it.

## New output surfaces

Each active-profit opportunity now carries:

- `ranking_mode`
- `final_ranking_score`
- `ranking_owner`
- `ranking_components`
- `ranking_notes`

This allows walk-forward comparison without hiding how the score was produced.

## Alpha ownership rule

Flow, relative strength, and rotation remain the primary alpha generators.

Experience replay, pattern expectation, and regime fit are calibration layers:

- they can improve rank quality,
- they can reduce false confidence,
- they must not dominate stronger live flow and structure evidence.

## Practical interpretation

The architecture is now closer to:

- V1.5 in `LEGACY`
- transition state in `HYBRID`
- real V2 direction in `NEXTGEN`

The next serious question is no longer whether the new layers exist.
The next serious question is which ranking mode wins in walk-forward evidence.
