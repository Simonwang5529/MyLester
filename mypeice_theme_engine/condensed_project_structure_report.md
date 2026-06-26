# Condensed Project Structure Report

**Date:** 2026-06-08  
**Phase:** Theme Engine Minimal Core

## Summary

The broader Mypiece research project has been condensed into a focused
risk-controlled thematic beta engine. The surviving core is a static or
semi-static theme basket with interpretable risk overlays.

## What Was Built

`mypeice_theme_engine/` is a standalone module with no imports from
`src/mypeice/`.

| Component | File | Description |
|-----------|------|-------------|
| Basket definitions | `config/basket_definitions.yaml` | Frozen basket membership |
| Strategy rules | `config/strategy_rules.yaml` | Two active frozen strategies, one retired |
| Risk constants | `config/risk_controls.yaml` | Costs, thresholds, baseline references |
| Execution config | `config/execution_config.yaml` | Shadow output paths |
| Data loading | `src/data_loader.py` | yfinance + trading dates |
| Basket construction | `src/basket_builder.py` | Equal-weight returns + index |
| Risk engine | `src/risk_engine.py` | `DailyRiskDecision`, vol / MA / DD |
| Backtester | `src/backtester.py` | t-1 / t+1 execution and monthly rebalance |
| Metrics | `src/metrics.py` | Phase-5-style metric set |
| Shadow portfolio | `src/shadow_portfolio.py` | Daily shadow rows + fingerprints |
| Reporting | `src/reporting.py` | JSON / CSV / console formatting |

## What Was Frozen or Archived

See `archived_module_registry.json` and
`archive_reference/original_agent_system_notes.md`.

## Active Strategies

See `active_strategy_registry.json`.

## Acceptance Status

| Criterion | Status |
|-----------|--------|
| Runs independently from old agent system | Yes |
| No LLM score or dynamic ranking required | Yes |
| Two strategies covered by integration test | Yes |
| Exposure changes traceable to control layer | Yes |
| No production funnel mutation | Yes |
| Committed strategy fingerprint | Yes |
