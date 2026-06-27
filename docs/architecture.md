# MYPEICE Architecture

## System Purpose

MYPEICE is a trading research and decision-support platform. It combines market/news context, opportunity discovery, ranking, risk qualification, execution qualification, workflow replay, shadow-live paper observation, portfolio state, and dashboard reporting.

The system should be understood as a layered evidence pipeline, not as a single model.

```text
Market / news / broker / portfolio data
-> Discovery and context engines
-> Opportunity aggregation and ranking
-> Risk qualification
-> Execution qualification
-> Replay / shadow-live paper trades
-> Dashboard and human decision support
```

## Main Code Areas

### API and Dashboard

- `src/mypeice/api/main.py` wires the FastAPI app, investment endpoints, broker status, dashboard routes, and service objects.
- `src/mypeice/agents/investment/dashboard_v2.py` builds dashboard V2 artifacts under `data/dashboard_v2/`.
- `src/mypeice/web/static/` contains dashboard frontend assets.

### Investment Engine

- `src/mypeice/agents/investment/` contains the main investment research, ranking, portfolio, replay, validation, and dashboard logic.
- `src/mypeice/agents/investment/flow_intelligence.py` and `capital_flow_engine.py` support flow discovery.
- `src/mypeice/agents/investment/opportunity_grader.py`, `opportunity_tier.py`, and `unified_opportunity_contract.py` support layered opportunity scoring and eligibility.
- `src/mypeice/agents/investment/risk_qualification.py` and `execution_qualification.py` are control layers, not standalone alpha engines.

### Shadow-Live and Replay

- `src/mypeice/agents/investment/shadow_live/` contains Phase13 shadow-live gating and simulation pieces.
- `scripts/run_phase13_artifact_shadow_replay.py` is a key same-pipeline validation route for Phase13 selector/retention questions.
- `scripts/` contains many replay, audit, and artifact runners. Treat script outputs as evidence artifacts, but verify whether they are current before using them as proof.

### Broker Boundary

- `src/mypeice/agents/investment/brokers/` contains broker integration surfaces.
- Broker sync should remain read-only unless a task explicitly requests execution changes.
- Dashboard and daily action surfaces should show broker freshness rather than silently assuming local state is current.

### Data and Artifacts

- `data/dashboard_v2/` contains generated dashboard artifact JSON.
- `runtime/` contains runtime state and logs.
- `outputs/` and `artifacts/` contain replay, audit, and generated research outputs.
- Before editing any artifact, decide whether it is source-of-truth configuration, generated evidence, or disposable runtime output.

## Current Architecture Principle

The strongest current framing is:

```text
Daily / 3D selector for discovery
-> Intraday entry and execution protocol
-> Risk and retention controls
-> Shadow-live paper validation
-> Dashboard evidence and human confirmation
```

This keeps broad discovery separate from narrow execution eligibility.

## Known Caution

Do not equate positive isolated returns with proven alpha. Some reports show useful edge or risk-control behavior, while ranking causality and full-engine robustness still require careful validation.

See also:

- `docs/opportunity_engine_current_state.md`
- `docs/project_status.md`
- `docs/phase13_shadow_live_runtime.md`
- `docs/research/conclusions/`
- `docs/logs/`
