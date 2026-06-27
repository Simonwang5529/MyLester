# Lester Selector Setup Family Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an observation-only setup-family research layer so Lester stops treating the composite selector score as a proven cross-sectional alpha ranker.

**Architecture:** Keep the current Phase13 candidate and replay behavior unchanged. Add a pure setup classifier, attach its fields to candidate snapshots, and extend the existing analysis-only attribution dataset to group outcomes by setup family. Score remains a coarse filter and same-family tie-breaker, not a cross-family execution rule.

**Tech Stack:** Python 3, pytest, existing MYPEICE `src/mypeice/agents/investment/shadow_live` modules, repo-local `.venv`, `PYTHONPATH=src`.

## Global Constraints

- Do not change broker, order-management, account-mutation, Schwab order, or live execution behavior.
- Default all new setup-family fields to observation-only.
- Do not promote score/rank-based execution rules.
- Do not remove existing `selection_score_v2`, `rank`, `daily_selected`, or selector-lock compatibility fields.
- Use `PYTHONPATH=src .venv/bin/pytest` for tests.
- Use the same Phase13 replay artifact family when comparing before/after behavior.
- Preserve dirty-tree user work; stage only files touched for this layer if committing later.

---

## File Structure

- Create `src/mypeice/agents/investment/shadow_live/selector_setup_family.py`
  - Owns pure setup-family classification.
  - No I/O, no trading decisions, no account mutation.
- Create `tests/test_selector_setup_family.py`
  - Unit tests for setup family classification and score-role guardrails.
- Modify `src/mypeice/agents/investment/shadow_live/candidates.py`
  - Calls the classifier inside `build_phase13_candidates()`.
  - Adds setup fields to actionable and diagnostic candidate payloads.
  - Does not change `_initial_probe_bridge()`, `_phase12e_3d_ranked_rows()`, or selected symbols.
- Modify `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
  - Carries setup-family fields into candidate-day attribution rows.
  - Adds summary helpers grouped by setup family.
- Modify `tests/test_phase13_selection_attribution.py`
  - Verifies attribution rows preserve setup family and summarize outcomes by family.
- Modify `tests/test_phase13_current_cluster_backfill.py` or the existing candidate payload test that covers `build_phase13_candidates()`
  - Verifies setup-family fields appear without changing candidate count or eligibility.
- Optional later: modify dashboard/audit renderer only after the JSON report fields exist and tests pass.

---

### Task 1: Add Pure Setup-Family Classifier

**Files:**
- Create: `src/mypeice/agents/investment/shadow_live/selector_setup_family.py`
- Test: `tests/test_selector_setup_family.py`

**Interfaces:**
- Consumes: `row: dict[str, Any]`, `score: dict[str, Any]`, `evidence: dict[str, Any]`, `unified: dict[str, Any]`
- Produces: `classify_selector_setup_family(row, score, evidence, unified) -> dict[str, Any]`

- [ ] **Step 1: Write classifier tests**

Add `tests/test_selector_setup_family.py`:

```python
from mypeice.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)


def test_classifies_theme_rotation_before_score_rank() -> None:
    result = classify_selector_setup_family(
        row={"rank_overall": 1, "selection_score_v2": 96.0},
        score={},
        evidence={},
        unified={
            "theme_cluster_pass": True,
            "theme_cluster_score": 0.83,
            "theme_cluster_reason": "semiconductor peer basket strong",
        },
    )

    assert result["setup_family"] == "theme_rotation"
    assert result["score_role"] == "coarse_filter_only"
    assert result["selector_alpha_status"] == "not_validated_for_ranking"
    assert "theme_cluster_pass" in result["setup_quality_components"]


def test_classifies_extended_momentum_risk_when_stop_is_wide() -> None:
    result = classify_selector_setup_family(
        row={"selection_score_v2": 92.0},
        score={},
        evidence={"entry_price": 100.0, "stop_price": 82.0},
        unified={"short_horizon_score": 92.0},
    )

    assert result["setup_family"] == "extended_momentum_risk"
    assert result["setup_subtype"] == "wide_stop_high_score"
    assert result["setup_quality_score"] < 0.5


def test_classifies_stage2_pullback_from_existing_stage_fields() -> None:
    result = classify_selector_setup_family(
        row={},
        score={},
        evidence={
            "selection_features": {
                "setup_maturity_stage": "STAGE_2_ADVANCE",
                "setup_maturity_label": "SETUP_READY",
            }
        },
        unified={},
    )

    assert result["setup_family"] == "stage2_pullback"
    assert result["setup_subtype"] == "stage2_setup_ready"
    assert result["setup_quality_components"]["setup_maturity_stage"] == "STAGE_2_ADVANCE"


def test_defaults_unclassified_without_required_evidence() -> None:
    result = classify_selector_setup_family(row={}, score={}, evidence={}, unified={})

    assert result == {
        "setup_family": "unclassified",
        "setup_subtype": "insufficient_setup_evidence",
        "setup_quality_score": 0.0,
        "setup_quality_components": {},
        "score_role": "coarse_filter_only",
        "selector_alpha_status": "not_validated_for_ranking",
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest -q tests/test_selector_setup_family.py
```

Expected: FAIL because `selector_setup_family.py` does not exist.

- [ ] **Step 3: Implement classifier**

Add `src/mypeice/agents/investment/shadow_live/selector_setup_family.py`:

```python
from __future__ import annotations

from typing import Any


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed != parsed:
        return None
    return parsed


def _nested_dict(*values: Any) -> dict[str, Any]:
    for value in values:
        if isinstance(value, dict):
            return value
    return {}


def _selection_features(row: dict[str, Any], evidence: dict[str, Any], unified: dict[str, Any]) -> dict[str, Any]:
    return _nested_dict(
        evidence.get("selection_features"),
        unified.get("selection_features"),
        row.get("selection_features"),
    )


def _stop_distance(entry_price: Any, stop_price: Any) -> float | None:
    entry = _float_or_none(entry_price)
    stop = _float_or_none(stop_price)
    if entry is None or stop is None or entry <= 0.0:
        return None
    return abs(entry - stop) / entry


def _base(
    *,
    family: str,
    subtype: str,
    quality: float,
    components: dict[str, Any],
) -> dict[str, Any]:
    return {
        "setup_family": family,
        "setup_subtype": subtype,
        "setup_quality_score": round(max(0.0, min(1.0, quality)), 4),
        "setup_quality_components": components,
        "score_role": "coarse_filter_only",
        "selector_alpha_status": "not_validated_for_ranking",
    }


def classify_selector_setup_family(
    row: dict[str, Any],
    score: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    """Classify a selector row into an observation-only setup family.

    This function must not make execution decisions. Its output is research
    metadata for attribution and dashboard explanation.
    """
    features = _selection_features(row, evidence, unified)
    stage = str(
        features.get("setup_maturity_stage")
        or evidence.get("setup_maturity_stage")
        or unified.get("setup_maturity_stage")
        or ""
    ).upper()
    label = str(
        features.get("setup_maturity_label")
        or evidence.get("setup_maturity_label")
        or unified.get("setup_maturity_label")
        or ""
    ).upper()
    theme_pass = bool(
        unified.get("theme_cluster_pass")
        or evidence.get("theme_cluster_pass")
        or row.get("theme_cluster_pass")
    )
    theme_score = _float_or_none(
        unified.get("theme_cluster_score")
        or evidence.get("theme_cluster_score")
        or row.get("theme_cluster_score")
    )
    selector_score = _float_or_none(
        row.get("selection_score_v2")
        or score.get("selection_score_v2")
        or unified.get("selection_score_v2")
        or evidence.get("selection_score_v2")
        or row.get("short_horizon_score")
        or unified.get("short_horizon_score")
    )
    stop_pct = _stop_distance(evidence.get("entry_price"), evidence.get("stop_price"))

    if stop_pct is not None and stop_pct >= 0.15 and selector_score is not None and selector_score >= 80.0:
        return _base(
            family="extended_momentum_risk",
            subtype="wide_stop_high_score",
            quality=0.25,
            components={"stop_distance_pct": round(stop_pct, 6), "selector_score": selector_score},
        )

    if theme_pass:
        return _base(
            family="theme_rotation",
            subtype="theme_cluster_confirmed",
            quality=theme_score if theme_score is not None else 0.65,
            components={
                "theme_cluster_pass": True,
                "theme_cluster_score": theme_score,
                "theme_cluster_reason": unified.get("theme_cluster_reason") or evidence.get("theme_cluster_reason"),
            },
        )

    if stage == "STAGE_2_ADVANCE" and label in {"SETUP_READY", "EARLY"}:
        quality = 0.75 if label == "SETUP_READY" else 0.6
        return _base(
            family="stage2_pullback",
            subtype=f"stage2_{label.lower()}",
            quality=quality,
            components={"setup_maturity_stage": stage, "setup_maturity_label": label},
        )

    if bool(features.get("range_expansion_flag")) or bool(evidence.get("range_expansion_flag")):
        return _base(
            family="momentum_breakout",
            subtype="range_expansion",
            quality=0.65,
            components={
                "range_expansion_flag": True,
                "volume_surge": features.get("volume_surge") or evidence.get("volume_surge"),
            },
        )

    if bool(features.get("episodic_pivot_flag")) or bool(evidence.get("episodic_pivot_flag")):
        return _base(
            family="episodic_pivot",
            subtype="gap_volume_catalyst",
            quality=0.7,
            components={
                "episodic_pivot_flag": True,
                "gap_pct": features.get("gap_pct") or evidence.get("gap_pct"),
                "catalyst_type": features.get("catalyst_type") or evidence.get("catalyst_type"),
            },
        )

    return _base(
        family="unclassified",
        subtype="insufficient_setup_evidence",
        quality=0.0,
        components={},
    )
```

- [ ] **Step 4: Run classifier tests**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest -q tests/test_selector_setup_family.py
```

Expected: PASS.

---

### Task 2: Attach Setup Fields To Phase13 Candidate Payloads

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/candidates.py`
- Test: existing candidate-payload test file covering `build_phase13_candidates()`

**Interfaces:**
- Consumes: `classify_selector_setup_family(row, score, evidence, unified)`
- Produces candidate fields: `setup_family`, `setup_subtype`, `setup_quality_score`, `setup_quality_components`, `score_role`, `selector_alpha_status`

- [ ] **Step 1: Add import**

In `src/mypeice/agents/investment/shadow_live/candidates.py`, add:

```python
from mypeice.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)
```

- [ ] **Step 2: Compute setup metadata inside `build_phase13_candidates()`**

Immediately after `theme_cluster = _theme_cluster_gate_fields(...)`, add:

```python
        setup_family = classify_selector_setup_family(
            row=row,
            score=score,
            evidence={
                **evidence,
                "theme_cluster_pass": theme_cluster["theme_cluster_pass"],
                "theme_cluster_score": theme_cluster["theme_cluster_score"],
                "theme_cluster_reason": theme_cluster["theme_cluster_reason"],
            },
            unified=unified,
        )
```

- [ ] **Step 3: Add setup fields to normalized candidate dict**

Inside the dict passed to `normalize_execution_ready_candidate(...)`, add:

```python
            "setup_family": setup_family["setup_family"],
            "setup_subtype": setup_family["setup_subtype"],
            "setup_quality_score": setup_family["setup_quality_score"],
            "setup_quality_components": setup_family["setup_quality_components"],
            "score_role": setup_family["score_role"],
            "selector_alpha_status": setup_family["selector_alpha_status"],
```

- [ ] **Step 4: Add setup fields to diagnostic candidate dict**

Inside the `diagnostic = { ... }` dict for skipped rows, add:

```python
                    "setup_family": candidate.get("setup_family"),
                    "setup_subtype": candidate.get("setup_subtype"),
                    "setup_quality_score": candidate.get("setup_quality_score"),
                    "setup_quality_components": candidate.get("setup_quality_components"),
                    "score_role": candidate.get("score_role"),
                    "selector_alpha_status": candidate.get("selector_alpha_status"),
```

- [ ] **Step 5: Add candidate payload assertions**

In the existing test that builds Phase13 candidates with a fake store, assert:

```python
    candidate = payload["candidates"][0]
    assert candidate["setup_family"] in {
        "momentum_breakout",
        "stage2_pullback",
        "episodic_pivot",
        "theme_rotation",
        "extended_momentum_risk",
        "unclassified",
    }
    assert candidate["score_role"] == "coarse_filter_only"
    assert candidate["selector_alpha_status"] == "not_validated_for_ranking"
```

- [ ] **Step 6: Run focused tests**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest -q tests/test_selector_setup_family.py tests/test_phase13_current_cluster_backfill.py
```

Expected: PASS. If `tests/test_phase13_current_cluster_backfill.py` does not build this payload in the current checkout, move the payload assertions to the existing candidate builder test that imports `build_phase13_candidates()`.

---

### Task 3: Preserve Setup Family In Selection Attribution Dataset

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Modify: `tests/test_phase13_selection_attribution.py`

**Interfaces:**
- Consumes candidate snapshot row fields from Task 2.
- Produces attribution row fields: `setup_family`, `setup_subtype`, `setup_quality_score`, `score_role`, `selector_alpha_status`.

- [ ] **Step 1: Extend output row in `build_candidate_dataset()`**

In `phase13_selection_attribution.py`, inside `output.append({ ... })`, add:

```python
                "setup_family": row.get("setup_family") or "unclassified",
                "setup_subtype": row.get("setup_subtype") or "insufficient_setup_evidence",
                "setup_quality_score": row.get("setup_quality_score"),
                "score_role": row.get("score_role") or "coarse_filter_only",
                "selector_alpha_status": row.get("selector_alpha_status") or "not_validated_for_ranking",
```

- [ ] **Step 2: Add attribution preservation test**

In `tests/test_phase13_selection_attribution.py`, add a candidate row in an existing dataset test with:

```python
{
    "ticker": "TEST",
    "rank": 1,
    "score": 88.0,
    "setup_family": "stage2_pullback",
    "setup_subtype": "stage2_setup_ready",
    "setup_quality_score": 0.75,
    "score_role": "coarse_filter_only",
    "selector_alpha_status": "not_validated_for_ranking",
    "entry_price": 100.0,
    "stop_price": 94.0,
}
```

Then assert:

```python
    row = rows[0]
    assert row["setup_family"] == "stage2_pullback"
    assert row["setup_subtype"] == "stage2_setup_ready"
    assert row["score_role"] == "coarse_filter_only"
    assert row["selector_alpha_status"] == "not_validated_for_ranking"
```

- [ ] **Step 3: Run attribution tests**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest -q tests/test_phase13_selection_attribution.py
```

Expected: PASS.

---

### Task 4: Add Setup-Family Attribution Summary

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/phase13_selection_attribution.py`
- Modify: `tests/test_phase13_selection_attribution.py`
- Modify: `scripts/build_phase13_selection_attribution.py`

**Interfaces:**
- Consumes: candidate attribution rows with `setup_family`.
- Produces: `setup_family_summary(rows) -> dict[str, Any]`.

- [ ] **Step 1: Add summary helper**

Add to `phase13_selection_attribution.py` near other summary helpers:

```python
def setup_family_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        family = str(row.get("setup_family") or "unclassified")
        grouped.setdefault(family, []).append(row)

    families: dict[str, dict[str, Any]] = {}
    for family, family_rows in sorted(grouped.items()):
        selected = [row for row in family_rows if bool(row.get("selected_for_buy"))]
        eligible_rejected = [row for row in family_rows if bool(row.get("eligible_but_not_bought"))]
        hard_stops = [row for row in family_rows if row.get("outcome_bucket") == "hard_stop_loser"]
        rejected_winners = [row for row in family_rows if row.get("outcome_bucket") == "rejected_winner"]
        families[family] = {
            "candidate_count": len(family_rows),
            "selected_count": len(selected),
            "eligible_rejected_count": len(eligible_rejected),
            "hard_stop_loser_count": len(hard_stops),
            "rejected_winner_count": len(rejected_winners),
            "avg_fwd_3d_alpha_vs_qqq": _mean_from_rows(family_rows, "fwd_3d_alpha_vs_qqq"),
            "avg_fwd_5d_alpha_vs_qqq": _mean_from_rows(family_rows, "fwd_5d_alpha_vs_qqq"),
            "avg_fwd_10d_alpha_vs_qqq": _mean_from_rows(family_rows, "fwd_10d_alpha_vs_qqq"),
            "avg_stop_distance_pct": _mean_from_rows(family_rows, "stop_distance_pct"),
        }

    return {
        "family_count": len(families),
        "families": families,
        "interpretation": "observation_only_not_execution_rule",
    }
```

- [ ] **Step 2: Add summary test**

In `tests/test_phase13_selection_attribution.py`, add:

```python
from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
    setup_family_summary,
)


def test_setup_family_summary_groups_outcomes() -> None:
    rows = [
        {
            "setup_family": "stage2_pullback",
            "selected_for_buy": True,
            "eligible_but_not_bought": False,
            "outcome_bucket": "selected_positive",
            "fwd_10d_alpha_vs_qqq": 0.04,
            "stop_distance_pct": 0.06,
        },
        {
            "setup_family": "stage2_pullback",
            "selected_for_buy": False,
            "eligible_but_not_bought": True,
            "outcome_bucket": "rejected_winner",
            "fwd_10d_alpha_vs_qqq": 0.11,
            "stop_distance_pct": 0.05,
        },
        {
            "setup_family": "extended_momentum_risk",
            "selected_for_buy": True,
            "eligible_but_not_bought": False,
            "outcome_bucket": "hard_stop_loser",
            "fwd_10d_alpha_vs_qqq": -0.09,
            "stop_distance_pct": 0.18,
        },
    ]

    summary = setup_family_summary(rows)

    assert summary["interpretation"] == "observation_only_not_execution_rule"
    assert summary["families"]["stage2_pullback"]["candidate_count"] == 2
    assert summary["families"]["stage2_pullback"]["rejected_winner_count"] == 1
    assert summary["families"]["extended_momentum_risk"]["hard_stop_loser_count"] == 1
```

- [ ] **Step 3: Wire CLI/report output**

In `scripts/build_phase13_selection_attribution.py`, import and include `setup_family_summary` beside the existing summary payload:

```python
from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
    setup_family_summary,
)
```

Add to the output JSON payload:

```python
        "setup_family_summary": setup_family_summary(rows),
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest -q tests/test_phase13_selection_attribution.py
```

Expected: PASS.

---

### Task 5: Validate On Existing Phase13 Attribution Path

**Files:**
- No source changes unless tests expose a real mismatch.
- Review generated artifact under the existing attribution output path.

**Interfaces:**
- Consumes: existing Phase13 selection attribution CLI.
- Produces: JSON/Markdown report with `setup_family_summary`.

- [ ] **Step 1: Run focused test suite**

Run:

```bash
PYTHONPATH=src .venv/bin/pytest -q \
  tests/test_selector_setup_family.py \
  tests/test_phase13_selection_attribution.py \
  tests/test_phase13_current_cluster_backfill.py
```

Expected: PASS.

- [ ] **Step 2: Run existing attribution builder**

Run the same command currently used for the Phase13 selection-attribution artifact. If unsure, inspect `docs/superpowers/plans/2026-06-22-phase13-selection-attribution.md` and reuse its exact command.

Expected: generated JSON includes:

```json
{
  "setup_family_summary": {
    "interpretation": "observation_only_not_execution_rule",
    "families": {}
  }
}
```

The real `families` object should contain observed buckets such as `unclassified`, `theme_rotation`, `stage2_pullback`, or `extended_momentum_risk` depending on available fields in the replay artifact.

- [ ] **Step 3: Check behavior preservation**

Compare before/after candidate counts and selected tickers for the same artifact:

```text
candidate_count must match
selected tickers must match
paper BUY count must match
new fields may appear in candidate rows
```

- [ ] **Step 4: Record first interpretation**

Use these rules:

```text
If one setup_family has positive 5d/10d QQQ-alpha but effective_n is low:
  verdict = PROMISING_UNDERPOWERED_SETUP_FAMILY

If extended_momentum_risk captures hard-stop losers:
  verdict = RISK_DIAGNOSTIC_NOT_ENTRY_GATE

If unclassified dominates:
  verdict = INSTRUMENTATION_GAP

If family means are mixed:
  verdict = NO_SETUP_FAMILY_EDGE_YET
```

---

## Acceptance Criteria

- Current selector execution behavior is unchanged.
- Candidate payloads carry setup-family fields.
- Attribution rows preserve setup-family fields.
- Report output includes `setup_family_summary`.
- The final interpretation explicitly says observation-only and not execution-ready.
- Score is described as `coarse_filter_only`, not validated ranking alpha.

## Recommended First Version Scope

Build only:

```text
selector_setup_family.py
candidate payload fields
attribution dataset fields
setup_family_summary
focused tests
```

Defer:

```text
new execution rules
new sizing rules
dashboard redesign
fundamental CANSLIM ingestion
GitHub screener cloning
automatic promotion of setup families
```

## Follow-Up Promotion Gate

A setup family can be considered for rule changes only after:

```text
same-pipeline replay over multiple trading-day starts
selected-vs-rejected comparison inside the same family
positive 5d/10d QQQ-alpha spread
hard-stop loser concentration check
theme/sector exposure check
holdout or walk-forward check
```

Until then, setup family is research metadata only.
