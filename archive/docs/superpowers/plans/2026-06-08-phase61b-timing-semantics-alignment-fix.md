# Phase 6.1b Timing Semantics Alignment Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Align `mypeice_theme_engine` timing semantics with Phase 5 for audit reproduction while preserving a separate live-safe execution mode.

**Architecture:** Add explicit `timing_mode` handling at the backtester/logging boundary instead of changing risk rules. `phase5_legacy` will mirror original Phase 5 same-day decision/log semantics for equivalence work; `live_safe` will keep lagged executable semantics for shadow/live use. Metrics and audit code will consume explicit exposure fields rather than assuming one generic `exposure`.

**Tech Stack:** Python, pytest, CSV/JSON reporting, existing `mypeice_theme_engine` modules, Phase 5 source script.

---

### Task 1: Lock Timing Semantics in Tests

**Files:**
- Modify: `mypeice_theme_engine/tests/test_backtester.py`
- Modify: `mypeice_theme_engine/tests/test_metrics.py`
- Create: `tests/test_phase61b_timing_semantics_alignment.py`

### Task 2: Add Timing Mode Support to Engine

**Files:**
- Modify: `mypeice_theme_engine/src/backtester.py`
- Modify: `mypeice_theme_engine/src/metrics.py`
- Modify: `mypeice_theme_engine/src/reporting.py`

### Task 3: Implement Phase 6.1b Audit Outputs

**Files:**
- Create: `scripts/phase61b_timing_semantics_alignment_fix.py`
- Update: `tests/test_phase61b_timing_semantics_alignment.py`

### Task 4: Run Verification and Produce Reports

**Files:**
- Generate: `phase61b_timing_semantics_report.json`
- Generate: `phase61b_timing_semantics_summary.md`
- Generate: `phase61b_metric_diff.csv`
- Generate: `phase61b_exposure_diff.csv`
- Generate: `phase61b_monthly_return_diff.csv`
- Generate: `phase61b_legacy_vs_live_safe_comparison.csv`
