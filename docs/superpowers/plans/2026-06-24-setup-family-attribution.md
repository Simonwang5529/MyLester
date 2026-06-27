# Setup Family Attribution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an observation-only attribution artifact that shows which setup families, setup states, and subtypes have helped or hurt over 5D/10D/21D forward windows.

**Architecture:** Add a tested library module under `src/mypeice/agents/investment/shadow_live/` that loads selector artifacts, recomputes current v1.1 setup metadata per row, joins daily close prices, and summarizes forward returns by bucket. Add a thin CLI script to generate JSON/Markdown artifacts; do not update dashboard, selector, execution, broker, or sizing.

**Tech Stack:** Python 3, pytest, JSON/Markdown artifacts, existing selector artifact shape and `classify_selector_setup_family()`.

## Global Constraints

- Do not update dashboard UI or dashboard routes.
- Do not change Phase13 selector, execution, broker, sizing, or account-mutation behavior.
- Treat attribution as descriptive / observation-only; daily overlapping labels are not promotion-grade.
- Give verdicts only on non-overlapping paired diffs with minimum sample count.
- Compare each setup bucket against the same-day active pool forward return, not QQQ.

---

### Task 1: Add Attribution Engine

**Files:**
- Create: `src/mypeice/agents/investment/shadow_live/setup_family_attribution.py`
- Test: `tests/test_setup_family_attribution.py`

**Interfaces:**
- Produces: `build_setup_family_attribution(daily_panel_path: Path, selector_dirs: dict[str, Path], output_json_path: Path | None = None, horizons: tuple[int, ...] = (5, 10, 21), min_n: int = 30) -> dict[str, Any]`
- Consumes: selector artifacts with `as_of` and `rows`, CSV daily panel with `date,ticker,close`.

- [ ] Write tests for bucket summaries, paired diffs, selected-only cohort, and non-overlap underpowered verdicts.
- [ ] Implement CSV panel loader, selector artifact loader, forward-return calculation, setup classifier join, bucket summarization, and Markdown renderer.
- [ ] Run `PYTHONPATH=src .venv/bin/pytest tests/test_setup_family_attribution.py -q`.

### Task 2: Add CLI Artifact Builder

**Files:**
- Create: `scripts/build_setup_family_attribution.py`
- Test: `tests/test_setup_family_attribution.py`

**Interfaces:**
- CLI defaults:
  - panel: `archive/pool_intelligence/pool74_daily_prices_2024_2026.csv`
  - price-listed selector dir: `runtime/shadow_live/phase13_setup_first_fresh_pool74_price_listed_20260102_20260622/daily_selector_artifacts`
  - PIT selector dir: `runtime/shadow_live/phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622/daily_selector_artifacts`
  - output: `runtime/lester_engine_backtests/setup_family_attribution_v1/setup_family_attribution_latest.json`

- [ ] Add CLI wrapper around `build_setup_family_attribution()`.
- [ ] Generate `.json` and `.md` artifacts.
- [ ] Run focused tests and generation command.

### Task 3: Verify Scope

**Files:**
- No dashboard file edits.

- [ ] Run `git diff --check` on changed files.
- [ ] Run `PYTHONPATH=src .venv/bin/pytest tests/test_setup_family_attribution.py tests/test_selector_setup_family.py -q`.
- [ ] Confirm dashboard files were not modified by this task.

### Self-Review

- This plan creates an attribution report, not a selector replacement.
- No dashboard, broker, sizing, or execution mutation is included.
- Non-overlapping verdicts are explicitly separated from overlapping daily descriptives.
