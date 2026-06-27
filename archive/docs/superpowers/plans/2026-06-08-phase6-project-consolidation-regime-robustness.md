# Phase 6 Project Consolidation & Regime Robustness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Phase 6 audit pipeline that consolidates prior findings into a system truth map and tests whether the validated theme engine remains viable across regimes and live-style execution constraints.

**Architecture:** Reuse prior Phase 2–5 artifact files as primary evidence for consolidation, then run a single new Python audit script for regime robustness, theme dependency, benchmark attribution, and live deployability. Keep the implementation audit-only: no production strategy changes, no score optimization, no new alpha features.

**Tech Stack:** Python 3, repo-local scripts under `scripts/`, `pytest`, existing Phase 5 simulation utilities in `scripts/phase5_risk_controlled_theme_basket.py` and `scripts/phase51_robustness_audit.py`, CSV/JSON/Markdown outputs.

---

### Task 1: Add failing tests for Phase 6 output structure and core verdict logic

**Files:**
- Create: `tests/test_phase6_project_consolidation_regime_robustness.py`
- Test: `tests/test_phase6_project_consolidation_regime_robustness.py`

- [ ] **Step 1: Write the failing test**

Create tests that verify:
- the system truth map carries `CONFIRMED / PARTIAL / FAILED / UNKNOWN / WEAK_INFORMATION_VALUE`
- regime classification splits bull / bear / sideways deterministically
- QQQ beta attribution returns `beta / alpha / r_squared`
- theme removal and fake-theme control rows are produced
- final verdict downgrades when theme dependence is too high or OOS robustness is weak

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=src .venv/bin/pytest tests/test_phase6_project_consolidation_regime_robustness.py -q`
Expected: FAIL because `scripts/phase6_project_consolidation_regime_robustness.py` does not exist yet.

- [ ] **Step 3: Write minimal implementation**

Create `scripts/phase6_project_consolidation_regime_robustness.py` with the smallest public functions required by the tests.

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=src .venv/bin/pytest tests/test_phase6_project_consolidation_regime_robustness.py -q`
Expected: PASS for the initial behavior slice.

### Task 2: Implement consolidation outputs from existing Phase 2–5 evidence

**Files:**
- Create: `scripts/phase6_project_consolidation_regime_robustness.py`
- Output: `phase6_system_truth_map.json`
- Output: `phase6_strategy_lineage.md`
- Output: `phase6_hypothesis_registry.csv`
- Output: `system_truth_map.json`
- Output: `strategy_lineage.md`
- Output: `research_hypothesis_registry.csv`

- [ ] **Step 1: Load prior audit artifacts**

Use existing files such as:
- `phase3_theme_rotation_report.json`
- `phase3_1_theme_score_redefinition_report.json`
- `phase3_2_theme_score_kill_test_report.json`
- `phase5_risk_controlled_theme_basket_report.json`
- `phase51_robustness_audit_report.json`
- `phase45_theme_audit.json`
- `phase47_controlled_theme_replay.json`

- [ ] **Step 2: Build the truth map**

Assign statuses only when evidence exists; otherwise keep `UNKNOWN`. Capture explicit evidence strings with source file references and raw verdicts/metrics.

- [ ] **Step 3: Write lineage and hypothesis registry**

Record discarded experiments, why they were discarded, and which path remains standing: static/semi-static theme basket with risk controls.

- [ ] **Step 4: Verify outputs**

Run the Phase 6 script once and inspect the generated JSON/Markdown/CSV files.

### Task 3: Implement regime robustness and theme dependency tests

**Files:**
- Modify: `scripts/phase6_project_consolidation_regime_robustness.py`
- Output: `phase6_regime_performance.csv`
- Output: `phase6_theme_dependency_study.csv`
- Output: `phase6_single_theme_results.csv`
- Output: `phase6_fake_theme_control.csv`

- [ ] **Step 1: Reuse the best validated Phase 5 variant**

Use the most robust existing risk-controlled theme basket as the baseline engine for Phase 6 analysis.

- [ ] **Step 2: Add bull / bear / sideways segmentation**

Compute annual return, max drawdown, and calmar by regime using benchmark trend slices.

- [ ] **Step 3: Add theme dependency, single-theme, and fake-theme tests**

Measure return loss and drawdown change when removing real themes, then compare against isolated real themes and fake replacement theme baskets.

- [ ] **Step 4: Verify outputs**

Run the script and confirm all CSV outputs are written with expected headers and non-empty rows.

### Task 4: Implement QQQ attribution and live deployability audit

**Files:**
- Modify: `scripts/phase6_project_consolidation_regime_robustness.py`
- Output: `phase6_live_deployability_audit.json`
- Output: `phase6_final_verdict.md`

- [ ] **Step 1: Add QQQ beta attribution**

Estimate `beta`, `alpha`, and `r_squared` from strategy daily returns versus QQQ daily returns.

- [ ] **Step 2: Add live-style constraint and execution simulation**

Evaluate minimum liquidity, spread proxies, position-size caps, and next-day open / next-day VWAP approximations using the existing replay/basket data path.

- [ ] **Step 3: Add shadow portfolio outputs**

Write 30d / 60d / 90d shadow snapshots with `date`, `positions`, `weights`, `risk_state`, and `exposure`, while staying audit-only.

- [ ] **Step 4: Verify final verdict**

Ensure the final verdict resolves to exactly one of:
- `THEME_ENGINE_READY_FOR_SHADOW`
- `THEME_ENGINE_REQUIRES_REGIME_WORK`
- `THEME_ENGINE_IS_AI_BULL_MARKET_DEPENDENT`
- `THEME_ENGINE_DEPLOYABLE_WITH_CONSTRAINTS`
- `NO_DEPLOYABLE_EDGE_FOUND`

### Task 5: Run end-to-end verification

**Files:**
- Test: `tests/test_phase6_project_consolidation_regime_robustness.py`
- Verify: all `phase6_*` outputs

- [ ] **Step 1: Run targeted tests**

Run: `PYTHONPATH=src .venv/bin/pytest tests/test_phase6_project_consolidation_regime_robustness.py -q`

- [ ] **Step 2: Run syntax verification**

Run: `PYTHONPATH=src .venv/bin/python -m py_compile scripts/phase6_project_consolidation_regime_robustness.py`

- [ ] **Step 3: Run the full audit**

Run: `PYTHONPATH=src .venv/bin/python scripts/phase6_project_consolidation_regime_robustness.py`

- [ ] **Step 4: Inspect final outputs**

Confirm all required deliverables exist and the final verdict is evidence-backed rather than narrative-only.
