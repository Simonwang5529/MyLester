# Setup Family v1.1 Observation-Only Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend Lester setup-family metadata so each candidate carries clearer swing-trader state without changing dashboard, ranking gates, sizing, broker, or Phase13 execution behavior.

**Architecture:** Keep the existing `classify_selector_setup_family()` entry point as the only production code change. Add derived metadata in the returned observation-only payload: `setup_state`, `entry_quality`, `extension_risk`, `invalidation_quality`, and `days_in_setup`; keep `score_role` and `selector_alpha_status` unchanged so downstream consumers cannot treat this as promotion-grade ranking.

**Tech Stack:** Python 3, pytest, existing `mypeice.agents.investment.shadow_live.selector_setup_family` module.

## Global Constraints

- Do not update dashboard UI or dashboard routes in this implementation.
- Do not change Phase13 selector, execution, broker, sizing, or account-mutation behavior.
- Preserve `score_role = coarse_filter_only` and `selector_alpha_status = not_validated_for_ranking`.
- New fields are observation-only metadata for attribution, reports, and future audits.
- Keep existing setup-family names stable: `theme_rotation`, `stage2_pullback`, `momentum_breakout`, `extended_momentum_risk`, `episodic_pivot`, `unclassified`.

---

### Task 1: Add v1.1 Metadata To Setup Family Classifier

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/selector_setup_family.py`
- Test: `tests/test_selector_setup_family.py`

**Interfaces:**
- Consumes: existing `classify_selector_setup_family(row, score, evidence, unified) -> dict[str, Any]`.
- Produces: same dict plus `setup_state: str`, `entry_quality: str`, `extension_risk: str`, `invalidation_quality: str`, `days_in_setup: int | None`.

- [ ] **Step 1: Write failing tests for metadata fields**

Add assertions to existing tests:

```python
def test_classifies_momentum_breakout_from_rs_momentum_clean_extension() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 93.0,
                "momentum": 91.0,
                "rotation_alignment": 35.0,
                "extension_score": 5.0,
                "extension_penalty": 0.0,
                "chasing_penalty_bucket": "none",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "momentum_breakout"
    assert result["setup_subtype"] == "rs_momentum_clean_extension"
    assert result["setup_state"] == "actionable_now"
    assert result["entry_quality"] == "entry_ready"
    assert result["extension_risk"] == "low"
    assert result["invalidation_quality"] == "unknown"
    assert result["days_in_setup"] is None
```

Add a new test:

```python
def test_extended_momentum_risk_marks_watch_or_do_not_chase_state() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 86.0,
                "momentum": 86.0,
                "extension_penalty": 12.0,
                "chasing_penalty_bucket": "extended_5d",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["setup_family"] == "extended_momentum_risk"
    assert result["setup_state"] == "extended_do_not_chase"
    assert result["entry_quality"] == "avoid_chase"
    assert result["extension_risk"] == "high"
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest tests/test_selector_setup_family.py -q
```

Expected: FAIL with missing keys such as `setup_state`.

- [ ] **Step 3: Implement metadata helpers and extend `_base()`**

Change `_base()` signature to accept keyword-only metadata defaults:

```python
def _base(
    *,
    family: str,
    subtype: str,
    quality: float,
    components: dict[str, Any],
    setup_state: str,
    entry_quality: str,
    extension_risk: str,
    invalidation_quality: str = "unknown",
    days_in_setup: int | None = None,
) -> dict[str, Any]:
    return {
        "setup_family": family,
        "setup_subtype": subtype,
        "setup_quality_score": round(max(0.0, min(1.0, quality)), 4),
        "setup_quality_components": components,
        "setup_state": setup_state,
        "entry_quality": entry_quality,
        "extension_risk": extension_risk,
        "invalidation_quality": invalidation_quality,
        "days_in_setup": days_in_setup,
        "score_role": "coarse_filter_only",
        "selector_alpha_status": "not_validated_for_ranking",
    }
```

Update each return site with explicit metadata:

- `extended_momentum_risk`: `setup_state="extended_do_not_chase"`, `entry_quality="avoid_chase"`, `extension_risk="high"`.
- `episodic_pivot`: `setup_state="actionable_now"`, `entry_quality="event_confirmed"`, `extension_risk="medium"`.
- `theme_rotation`: `setup_state="watch_for_trigger"`, `entry_quality="needs_trigger"`, `extension_risk="medium"`.
- `stage2_pullback`: `setup_state="watch_for_trigger"`, `entry_quality="pullback_constructive"`, `extension_risk="low"`.
- `momentum_breakout`: `setup_state="actionable_now"`, `entry_quality="entry_ready"`, `extension_risk="low"`.
- `range_expansion`: `setup_state="actionable_now"`, `entry_quality="volume_confirmed"`, `extension_risk="medium"`.
- `unclassified`: `setup_state="no_current_edge"`, `entry_quality="insufficient_evidence"`, `extension_risk="unknown"`.

- [ ] **Step 4: Run tests to verify pass**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest tests/test_selector_setup_family.py -q
```

Expected: PASS.

### Task 2: Preserve Downstream Observation-Only Contract

**Files:**
- Modify: `tests/test_selector_setup_family.py`

**Interfaces:**
- Consumes: v1.1 classifier payload from Task 1.
- Produces: tests proving no execution promotion fields changed.

- [ ] **Step 1: Add contract test**

Add:

```python
def test_v1_1_metadata_remains_observation_only_contract() -> None:
    result = classify_selector_setup_family(
        row={
            "active_factor_values": {
                "rs_score": 93.0,
                "momentum": 91.0,
                "chasing_penalty_bucket": "none",
            }
        },
        score={},
        evidence={},
        unified={},
    )

    assert result["score_role"] == "coarse_filter_only"
    assert result["selector_alpha_status"] == "not_validated_for_ranking"
    assert "ranking_gate" not in result
    assert "sizing" not in result
    assert "broker_order" not in result
```

- [ ] **Step 2: Run focused tests**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest tests/test_selector_setup_family.py -q
```

Expected: PASS.

### Task 3: Verify No Dashboard Change And Run Relevant Tests

**Files:**
- No dashboard file edits.

**Interfaces:**
- Consumes: changed classifier and tests.
- Produces: verified observation-only implementation.

- [ ] **Step 1: Confirm dashboard files were not modified by this task**

Run:

```bash
git diff -- src/mypeice/web/index.html src/mypeice/web/static/dashboard.js src/mypeice/web/static/dashboard.css
```

Expected: no diff caused by this task.

- [ ] **Step 2: Run relevant test set**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest tests/test_selector_setup_family.py tests/test_opportunity_state_snapshot.py tests/test_phase13_setup_first_selector_challenger.py -q
```

Expected: PASS, or if a listed file is not present in this checkout, run the present subset and report the missing file explicitly.

### Self-Review

- Spec coverage: The plan only changes setup-family observation metadata and tests; it explicitly excludes dashboard, selector, broker, sizing, and execution changes.
- Placeholder scan: No TBD/TODO placeholders remain.
- Type consistency: The produced metadata fields are all plain JSON-safe scalars and are returned by the existing classifier dict interface.
