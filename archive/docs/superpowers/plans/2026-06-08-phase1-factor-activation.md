# Phase 1 Factor Activation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Activate six permanently-defaulted factors (`thesis_directness_score`, `confirmation_score`, `profit_quality_score`, `upside_quality`, `catalyst_quality`, `failure_memory_score`), investigate the D8 thesis×market-structure anomaly, then re-run attribution to measure the predictive power gain.

**Architecture:** Each dead factor has a specific bug category — normalization mismatch (values stored in the wrong scale and mangled by `_coerce_factor`), missing replay-path seeding (values computed in opportunity builders but not passed into `replay_active_factor_values`), or no implementation (upside_quality). Fixes touch two files only: `weekly_plan.py` for the normalization bugs and new `_upside_quality_score()` function; `factor_registry.py` for the replay path seeding and failure_memory_score cold-start proxy. Two analysis scripts are added for Priority 2 and 3.

**Tech Stack:** Python 3.14, uv, pytest. No new dependencies. Run tests with `uv run pytest`.

---

## Root-cause map (read before touching any code)

```
thesis_directness_score BUG:
  _thesis_directness() returns score ∈ {0.0, 0.4, 1.2, 2.0}.
  _coerce_factor(2.0) → abs(2.0) NOT < 1.5 → returns 2.0 (not 100).
  Fix: store directness_score * 50.0 in _active_evidence_profile() → {0, 20, 60, 100}.

confirmation_score BUG:
  _confirmation_profile() returns score ∈ [0.0, 3.0].
  _coerce_factor(0.5) → abs(0.5) < 1.5 → 50.0 (WRONG, should be 16.7).
  _coerce_factor(2.0) → abs(2.0) NOT < 1.5 → 2.0 (WRONG, should be 66.7).
  Fix: store round(confirmation_score / 3.0 * 100, 1) in _active_evidence_profile().

profit_quality_score BUG:
  Correctly computed in _active_opportunity_from_buy_plan() and _active_opportunity_from_gem()
  and stored in the opportunity dict as "profit_quality_score": score.
  BUT replay_active_factor_values() does NOT seed it in row_with_seed["active_factor_values"].
  canonical_active_factor_values() then reads existing["profit_quality_score"] = 50.0 (old stored
  value) which overwrites the live computed value.
  Fix: add "profit_quality_score" to the seed dict in replay_active_factor_values().

upside_quality BUG:
  Hardcoded to 60 (buy_plan) or min(100, raw_score) (gem). Not in replay path at all.
  Fix: implement _upside_quality_score(return_21d, entry_state, rotation_score),
       call it in both builders, seed in replay path.

catalyst_quality BUG:
  Correctly computed and stored in opportunity["catalyst_quality"].
  replay_active_factor_values() line 544 reads row.get("catalyst_quality") BUT also seeds
  it at row_with_seed["active_factor_values"]["catalyst_quality"]. canonical_active_factor_values()
  then overwrites with the seeded value since existing["catalyst_quality"] takes precedence.
  Wait — actually the seed IS: _value_or_default(row.get("catalyst_quality"), 50.0).
  So if row.get("catalyst_quality") is e.g. 58.0 → seeded correctly as 58.0.
  The bug is subtler: active_factor_values stored in old scorecard_rows has catalyst_quality=50.0.
  canonical_active_factor_values merges existing (50.0) OVER base (computed 58.0) because
  existing always wins. The seed in row_with_seed["active_factor_values"] becomes the "existing"
  that overwrites base.
  Fix: same fix as profit_quality — explicitly seed from row.get("catalyst_quality") to
       ensure the live computed value propagates through canonical.

failure_memory_score BUG:
  Experience replay data (failure_score, survivor_score) is always 0.0 in current backtests
  (experience replay not yet seeded). Formula: 50.0 + (0-0)*0.5 = 50.0. Always.
  Additionally, row.get("failure_memory_score") = 50.0 (stored default) takes precedence
  in active_opportunity_factors(), so the formula never fires.
  Fix: in replay_active_factor_values(), when failure_score AND survivor_score are both near-0
  (cold start), derive failure_memory_score from entry_state proxy instead of defaulting to 50.0.
```

---

## File map

| File | Change |
|------|--------|
| `src/mypeice/agents/investment/weekly_plan.py` | Lines 3796, 3798: normalize thesis_directness_score and confirmation_score. Add `_upside_quality_score()` function (~line 2490). Call it in `_active_opportunity_from_buy_plan()` (replaces line 1283) and `_active_opportunity_from_gem()` (replaces line 1360). |
| `src/mypeice/agents/investment/factor_registry.py` | `replay_active_factor_values()` lines ~543–561: add `profit_quality_score`, `upside_quality` to seed; replace `catalyst_quality` seeding to guarantee correct value; replace `failure_memory_score` seeding with entry-state proxy. |
| `tests/test_factor_registry.py` | Add tests for each fixed factor (Tasks 1–6). |
| `tests/test_weekly_plan_factors.py` | New file. Tests for `_active_evidence_profile()` normalization and `_upside_quality_score()`. |
| `scripts/factor_activation_report.py` | New script. Loads all replay JSONs, computes distribution stats for all 9 active factors, writes `factor_activation_report.json`. |
| `scripts/thesis_market_structure_matrix.py` | New script. Loads all replay JSONs, builds thesis_score × market_structure_value matrix, writes `thesis_market_structure_matrix.json`. |

---

## Task 1 — Fix `thesis_directness_score` normalization

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py:3796`
- Test: `tests/test_weekly_plan_factors.py` (new file)

- [ ] **Step 1: Write the failing tests**

Create `tests/test_weekly_plan_factors.py`:

```python
from __future__ import annotations
from mypeice.agents.investment.weekly_plan import _active_evidence_profile


def _make_profile(ticker: str, interpretation: dict | None = None) -> dict:
    return _active_evidence_profile(
        ticker=ticker,
        catalyst_score=50.0,
        why_this_week="test setup",
        memory={},
        trend={"state": "mixed"},
        source="buy_plan",
        market_interpretation=interpretation or {},
    )


def test_thesis_directness_direct_ticker_normalizes_to_100() -> None:
    # NVDA is in _DIRECT_AI_INFRA_TICKERS → score 2.0 → normalized to 100.0
    profile = _make_profile("NVDA")
    assert profile["thesis_directness_score"] == 100.0


def test_thesis_directness_adjacent_ticker_normalizes_to_60() -> None:
    # VRT is in _ADJACENT_AI_INFRA_TICKERS → score 1.2 → normalized to 60.0
    profile = _make_profile("VRT")
    assert profile["thesis_directness_score"] == 60.0


def test_thesis_directness_indirect_ticker_normalizes_to_20() -> None:
    # OKLO is in _INDIRECT_AI_POWER_TICKERS → score 0.4 → normalized to 20.0
    profile = _make_profile("OKLO")
    assert profile["thesis_directness_score"] == 20.0


def test_thesis_directness_unknown_ticker_normalizes_to_0() -> None:
    # JPM is not in any list → score 0.0 → normalized to 0.0
    profile = _make_profile("JPM")
    assert profile["thesis_directness_score"] == 0.0
```

- [ ] **Step 2: Run the tests to confirm they fail**

```bash
uv run pytest tests/test_weekly_plan_factors.py -v
```

Expected: 4 FAILs. `thesis_directness_score` currently returns 2.0 for NVDA (not 100.0).

- [ ] **Step 3: Apply the normalization fix**

In `src/mypeice/agents/investment/weekly_plan.py`, change line 3796:

```python
        "thesis_directness": directness["label"],
        "thesis_directness_score": directness_score,         # ← BEFORE
```

to:

```python
        "thesis_directness": directness["label"],
        "thesis_directness_score": round(directness_score * 50.0, 1),  # 0→0, 0.4→20, 1.2→60, 2.0→100
```

- [ ] **Step 4: Run the tests to confirm they pass**

```bash
uv run pytest tests/test_weekly_plan_factors.py::test_thesis_directness_direct_ticker_normalizes_to_100 tests/test_weekly_plan_factors.py::test_thesis_directness_adjacent_ticker_normalizes_to_60 tests/test_weekly_plan_factors.py::test_thesis_directness_indirect_ticker_normalizes_to_20 tests/test_weekly_plan_factors.py::test_thesis_directness_unknown_ticker_normalizes_to_0 -v
```

Expected: 4 PASSes.

- [ ] **Step 5: Run the full suite to confirm no regressions**

```bash
uv run pytest tests/ -v
```

Expected: all existing tests still pass.

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py tests/test_weekly_plan_factors.py
git commit -m "fix(factors): normalize thesis_directness_score from 0-2 to 0-100 scale"
```

---

## Task 2 — Fix `confirmation_score` normalization

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py:3798`
- Test: `tests/test_weekly_plan_factors.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_weekly_plan_factors.py`:

```python
def test_confirmation_score_all_signals_present_normalizes_to_100() -> None:
    # price_reaction(1.0) + flow(1.0) + options(0.8) + consensus(0.7) + surprise(0.6) + positioning(0.4)
    # raw = 4.5, capped at 3.0 → normalized 3.0/3.0*100 = 100.0
    profile = _make_profile(
        "AAPL",
        interpretation={
            "inputs_used": {
                "has_price_reaction": True,
                "has_flow": True,
                "has_options": True,
                "has_consensus": True,
            },
            "surprise_profile": "positive_fundamental_positive_price_reaction",
            "positioning": "bullish",
        },
    )
    assert profile["confirmation_score"] == 100.0


def test_confirmation_score_price_and_flow_only_normalizes_to_67() -> None:
    # price_reaction(1.0) + flow(1.0) = 2.0 → 2.0/3.0*100 = 66.7
    profile = _make_profile(
        "AAPL",
        interpretation={
            "inputs_used": {"has_price_reaction": True, "has_flow": True},
        },
    )
    assert profile["confirmation_score"] == 66.7


def test_confirmation_score_no_signals_is_zero() -> None:
    profile = _make_profile("AAPL", interpretation={"inputs_used": {}})
    assert profile["confirmation_score"] == 0.0


def test_confirmation_score_is_in_0_100_range() -> None:
    profile = _make_profile("NVDA")
    assert 0.0 <= profile["confirmation_score"] <= 100.0
```

- [ ] **Step 2: Run the tests to confirm they fail**

```bash
uv run pytest tests/test_weekly_plan_factors.py -k confirmation -v
```

Expected: all 4 FAILs. Currently `confirmation_score` returns 0–3 (raw) so `all_signals_present` returns 3.0, not 100.0.

- [ ] **Step 3: Apply the normalization fix**

In `src/mypeice/agents/investment/weekly_plan.py`, change line 3798:

```python
        "confirmation_score": confirmation_score,     # ← BEFORE (raw 0-3)
```

to:

```python
        "confirmation_score": round(confirmation_score / 3.0 * 100.0, 1),  # normalize to 0-100
```

`confirmation_score` at that line is the `float(confirmation["score"])` computed two lines above (line 3675), which is the raw 0–3.0 value from `_confirmation_profile()`.

- [ ] **Step 4: Run tests to confirm they pass**

```bash
uv run pytest tests/test_weekly_plan_factors.py -k confirmation -v
```

Expected: 4 PASSes.

- [ ] **Step 5: Full suite**

```bash
uv run pytest tests/ -v
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py tests/test_weekly_plan_factors.py
git commit -m "fix(factors): normalize confirmation_score from 0-3 to 0-100 scale"
```

---

## Task 3 — Fix `profit_quality_score` in replay path

**Files:**
- Modify: `src/mypeice/agents/investment/factor_registry.py:544` (inside `replay_active_factor_values()`)
- Test: `tests/test_factor_registry.py`

**Root cause:** `replay_active_factor_values()` seeds `row_with_seed["active_factor_values"]` with several fields. `profit_quality_score` is absent from that seed. When `canonical_active_factor_values()` runs, `existing["profit_quality_score"]` = 50.0 (value stored in old scorecard_row's `active_factor_values`) overwrites the `base` value computed from `row.get("profit_quality_score")`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_factor_registry.py`:

```python
def test_replay_factor_values_propagate_profit_quality_score() -> None:
    row = {
        "profit_quality_score": 78.5,
        "active_factor_values": {"capital_flow_score": 65.0, "profit_quality_score": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["profit_quality_score"] == 78.5
```

- [ ] **Step 2: Run to confirm it fails**

```bash
uv run pytest tests/test_factor_registry.py::test_replay_factor_values_propagate_profit_quality_score -v
```

Expected: FAIL. Current value is 50.0 (overwritten by old stored value).

- [ ] **Step 3: Add `profit_quality_score` to the replay seed**

In `src/mypeice/agents/investment/factor_registry.py`, find the `row_with_seed` dict in `replay_active_factor_values()` (around line 544). Add one line after the `catalyst_quality` entry:

```python
            "catalyst_quality": float(_value_or_default(row.get("catalyst_quality"), 50.0)),
            "profit_quality_score": float(_value_or_default(row.get("profit_quality_score"), 50.0)),  # ← ADD
            "extension_score": float(_value_or_default(row.get("extension_score"), 0.0)),
```

Because `existing["profit_quality_score"]` in the seed overwrites the base value in `canonical_active_factor_values()`, placing the live value in the seed is the correct fix — it means the seed itself carries the right number.

- [ ] **Step 4: Run test to confirm pass**

```bash
uv run pytest tests/test_factor_registry.py::test_replay_factor_values_propagate_profit_quality_score -v
```

Expected: PASS.

- [ ] **Step 5: Full suite**

```bash
uv run pytest tests/ -v
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/factor_registry.py tests/test_factor_registry.py
git commit -m "fix(factors): propagate profit_quality_score through replay path"
```

---

## Task 4 — Implement real `upside_quality` calculation

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py` (new function ~line 2490, replace lines 1283 and 1360)
- Modify: `src/mypeice/agents/investment/factor_registry.py` (add to replay seed)
- Test: `tests/test_weekly_plan_factors.py`, `tests/test_factor_registry.py`

**What `upside_quality` measures:** expected profit potential of the setup if it works — driven by price momentum, setup quality (entry_state), and sector alignment.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_weekly_plan_factors.py`:

```python
from mypeice.agents.investment.weekly_plan import _upside_quality_score


def test_upside_quality_confirmed_strong_momentum_is_above_60() -> None:
    score = _upside_quality_score(
        return_21d=0.12,
        entry_state="CONFIRMED",
        rotation_score=75.0,
    )
    assert score > 60.0


def test_upside_quality_invalid_negative_momentum_is_below_50() -> None:
    score = _upside_quality_score(
        return_21d=-0.08,
        entry_state="INVALID",
        rotation_score=35.0,
    )
    assert score < 50.0


def test_upside_quality_neutral_baseline_is_near_50() -> None:
    score = _upside_quality_score(
        return_21d=0.0,
        entry_state="PROBE",
        rotation_score=50.0,
    )
    assert 40.0 <= score <= 60.0


def test_upside_quality_is_clamped_0_100() -> None:
    score = _upside_quality_score(
        return_21d=0.99,
        entry_state="CONFIRMED",
        rotation_score=100.0,
    )
    assert 0.0 <= score <= 100.0

    score_low = _upside_quality_score(
        return_21d=-0.99,
        entry_state="INVALID",
        rotation_score=0.0,
    )
    assert 0.0 <= score_low <= 100.0
```

Append to `tests/test_factor_registry.py`:

```python
def test_replay_factor_values_propagate_upside_quality() -> None:
    row = {
        "upside_quality": 73.0,
        "active_factor_values": {"upside_quality": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["upside_quality"] == 73.0
```

- [ ] **Step 2: Run to confirm they fail**

```bash
uv run pytest tests/test_weekly_plan_factors.py -k upside -v
uv run pytest tests/test_factor_registry.py::test_replay_factor_values_propagate_upside_quality -v
```

Expected: `_upside_quality_score` NameError + replay test returns 50.0.

- [ ] **Step 3: Implement `_upside_quality_score()` in weekly_plan.py**

Add this function in `weekly_plan.py` after `_infer_catalyst_score()` (around line 2423). Keep it a pure function — no I/O, no side effects:

```python
def _upside_quality_score(
    return_21d: float,
    entry_state: str,
    rotation_score: float,
) -> float:
    """Estimate upside potential from momentum, setup quality, and sector alignment."""
    score = 50.0
    # Momentum: recent 21-day return signals room to continue or headwind
    score += min(20.0, max(-20.0, return_21d * 100.0))
    # Entry quality: confirmed setups have proven technical conditions
    entry_bonus: dict[str, float] = {
        "CONFIRMED": 12.0,
        "SCALE": 8.0,
        "CONSTRUCTIVE": 5.0,
        "PROBE": 0.0,
        "INVALID_PROBE": -6.0,
        "INVALID": -12.0,
    }
    score += entry_bonus.get(str(entry_state or "").upper(), 0.0)
    # Sector alignment: strong rotation = tailwind for upside
    if rotation_score >= 70.0:
        score += 8.0
    elif rotation_score < 40.0:
        score -= 8.0
    return round(min(100.0, max(0.0, score)), 1)
```

- [ ] **Step 4: Call `_upside_quality_score()` in `_active_opportunity_from_buy_plan()`**

In `weekly_plan.py`, find the line in `_active_opportunity_from_buy_plan()` (around line 1283):

```python
            "upside_quality": 60,                              # ← BEFORE
```

Replace with:

```python
            "upside_quality": _upside_quality_score(
                return_21d=float(trend.get("ret_10d") or 0.0),
                entry_state=entry_status,
                rotation_score=float(
                    (market_interpretation or {}).get("rotation_score")
                    or (market_interpretation or {}).get("rotation_alignment_score")
                    or 50.0
                ),
            ),
```

- [ ] **Step 5: Call `_upside_quality_score()` in `_active_opportunity_from_gem()`**

In `weekly_plan.py`, find the line in `_active_opportunity_from_gem()` (around line 1360):

```python
            "upside_quality": min(100.0, raw_score),            # ← BEFORE
```

Replace with:

```python
            "upside_quality": _upside_quality_score(
                return_21d=float(trend.get("ret_10d") or 0.0),
                entry_state="CONSTRUCTIVE",  # gem candidates are pre-breakout, not confirmed
                rotation_score=float(trend.get("rotation_score") or 50.0),
            ),
```

- [ ] **Step 6: Seed `upside_quality` in `replay_active_factor_values()`**

In `factor_registry.py`, in the `row_with_seed["active_factor_values"]` dict, add after the `profit_quality_score` line added in Task 3:

```python
            "profit_quality_score": float(_value_or_default(row.get("profit_quality_score"), 50.0)),
            "upside_quality": float(_value_or_default(row.get("upside_quality"), 50.0)),  # ← ADD
```

- [ ] **Step 7: Run all new tests**

```bash
uv run pytest tests/test_weekly_plan_factors.py -k upside -v
uv run pytest tests/test_factor_registry.py::test_replay_factor_values_propagate_upside_quality -v
```

Expected: all PASSes.

- [ ] **Step 8: Full suite**

```bash
uv run pytest tests/ -v
```

- [ ] **Step 9: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py src/mypeice/agents/investment/factor_registry.py tests/test_weekly_plan_factors.py tests/test_factor_registry.py
git commit -m "feat(factors): implement _upside_quality_score() and propagate through replay path"
```

---

## Task 5 — Fix `catalyst_quality` in replay path

**Files:**
- Modify: `src/mypeice/agents/investment/factor_registry.py:544`
- Test: `tests/test_factor_registry.py`

**Root cause:** `catalyst_quality` is correctly computed in opportunity builders (via `_catalyst_score_from_interpretation()`). In `replay_active_factor_values()` the seed at line 544 reads `row.get("catalyst_quality")` and uses it as `row_with_seed["active_factor_values"]["catalyst_quality"]`. However, `canonical_active_factor_values()` merges `existing` (from `row_with_seed["active_factor_values"]`) OVER `base`, so the seed IS the "existing" and it correctly propagates the value. 

The bug is actually that for older stored scorecard_rows, `row.get("catalyst_quality")` may be `None` (field absent from old format) while `row.get("active_factor_values", {}).get("catalyst_quality")` = 50.0. In that case `_value_or_default(None, 50.0)` = 50.0 and the seed carries 50.0.

Fix: prefer the top-level `row.get("catalyst_quality")` over the stored `active_factor_values["catalyst_quality"]` by seeding it explicitly, which the existing line 544 already does — but we must also ensure the stored `active_factor_values` does NOT overwrite it after the seed. The issue is that the seed sets `active_factor_values["catalyst_quality"]` = value, and `canonical_active_factor_values` then copies it with higher priority than `base`. Since the seed IS the right value, this is actually correct.

Verify by checking: does `active_opportunity_factors` also read catalyst_quality? Looking at line 343: `"catalyst_quality": _coerce_factor(row.get("catalyst_quality")) or 30.0`. Yes, so `base["catalyst_quality"]` = computed from `row.get("catalyst_quality")` (correct). Then `existing["catalyst_quality"]` = from seed = same value. So they agree. The 50.0 default in line 544 is the issue when `row.get("catalyst_quality")` is None.

The real fix is simple: in line 544, make the default 30.0 (the `or 30.0` in line 343 of `active_opportunity_factors`) to match the semantics:

- [ ] **Step 1: Write the failing test**

Append to `tests/test_factor_registry.py`:

```python
def test_replay_factor_values_propagate_catalyst_quality_when_present() -> None:
    row = {
        "catalyst_quality": 62.0,
        "active_factor_values": {"catalyst_quality": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["catalyst_quality"] == 62.0


def test_replay_factor_values_catalyst_quality_defaults_to_30_when_absent() -> None:
    row = {
        "active_factor_values": {},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["catalyst_quality"] == 30.0
```

- [ ] **Step 2: Run to confirm the second test fails**

```bash
uv run pytest tests/test_factor_registry.py -k catalyst -v
```

Expected: first test passes (catalyst_quality is already seeded from row), second test fails (returns 50.0, not 30.0).

- [ ] **Step 3: Fix the default in `replay_active_factor_values()`**

In `factor_registry.py` line 544:

```python
            "catalyst_quality": float(_value_or_default(row.get("catalyst_quality"), 50.0)),  # ← BEFORE
```

Change to:

```python
            "catalyst_quality": float(
                _value_or_default(row.get("catalyst_quality"), 30.0)   # 30.0 = no-catalyst baseline
            ),
```

- [ ] **Step 4: Run tests**

```bash
uv run pytest tests/test_factor_registry.py -k catalyst -v
uv run pytest tests/ -v
```

Expected: both catalyst tests pass; full suite green.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/factor_registry.py tests/test_factor_registry.py
git commit -m "fix(factors): propagate catalyst_quality through replay path with correct default"
```

---

## Task 6 — Fix `failure_memory_score` cold-start proxy

**Files:**
- Modify: `src/mypeice/agents/investment/factor_registry.py` (inside `replay_active_factor_values()`, lines ~551–561)
- Test: `tests/test_factor_registry.py`

**Root cause:** When experience replay has not yet accumulated outcomes (failure_score = survivor_score = 0.0), all deployed trades receive failure_memory_score = 50.0. This makes the factor constant and useless. We substitute a cold-start proxy from `entry_state` (which is known at scoring time and is historically correlated with outcome quality).

The proxy is an interim measure until experience replay accumulates enough data; real replay data overrides it when failure_score or survivor_score diverge from 0.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_factor_registry.py`:

```python
def test_replay_failure_memory_uses_entry_state_proxy_when_cold() -> None:
    # failure_score = survivor_score = 0.0 → cold start → use entry_state proxy
    row = {
        "entry_state": "CONFIRMED",
        "failure_score": 0.0,
        "survivor_score": 0.0,
        "active_factor_values": {"failure_memory_score": 50.0},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.05},
        "rotation_alignment_score": 60.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    # CONFIRMED proxy = 62.0
    assert factors["failure_memory_score"] == 62.0


def test_replay_failure_memory_confirmed_better_than_invalid() -> None:
    def run(entry_state: str) -> float:
        row = {
            "entry_state": entry_state,
            "failure_score": 0.0,
            "survivor_score": 0.0,
            "active_factor_values": {},
            "capital_flow": {
                "score": 65.0,
                "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
                "factors": {"sector_rotation": {"score": 50.0}},
            },
            "price_features": {"return_21d": 0.0},
            "rotation_alignment_score": 50.0,
        }
        return replay_active_factor_values(
            row,
            world_snapshot={"market_regime": "Neutral"},
            context_profile={"sample_count": 0},
            router_shadow={"router_score": 50.0},
        )["failure_memory_score"]

    assert run("CONFIRMED") > run("INVALID")


def test_replay_failure_memory_uses_formula_when_replay_data_present() -> None:
    # failure_score=70, survivor_score=80 → not cold → formula: 50 + (80-70)*0.5 = 55
    row = {
        "entry_state": "CONFIRMED",
        "failure_score": 70.0,
        "survivor_score": 80.0,
        "active_factor_values": {},
        "capital_flow": {
            "score": 65.0,
            "components": {"relative_strength": 60.0, "volume_confirmation": 50.0, "theme_rotation": 50.0},
            "factors": {"sector_rotation": {"score": 50.0}},
        },
        "price_features": {"return_21d": 0.0},
        "rotation_alignment_score": 50.0,
    }

    factors = replay_active_factor_values(
        row,
        world_snapshot={"market_regime": "Neutral"},
        context_profile={"sample_count": 0},
        router_shadow={"router_score": 50.0},
    )

    assert factors["failure_memory_score"] == 55.0
```

- [ ] **Step 2: Run to confirm they fail**

```bash
uv run pytest tests/test_factor_registry.py -k failure_memory -v
```

Expected: `test_replay_failure_memory_uses_entry_state_proxy_when_cold` fails (returns 50.0 not 62.0), `test_replay_failure_memory_confirmed_better_than_invalid` fails (both return 50.0), `test_replay_failure_memory_uses_formula_when_replay_data_present` fails (formula not applying because stored 50.0 takes precedence).

- [ ] **Step 3: Replace the `failure_memory_score` seed logic**

In `factor_registry.py`, replace lines ~553–561 (inside `replay_active_factor_values()`, within `row_with_seed["active_factor_values"]`):

```python
            # BEFORE:
            "failure_memory_score": float(
                _value_or_default(
                    row.get("failure_memory_score"),
                    50.0 + (
                        float(_value_or_default(row.get("survivor_score"), 50.0))
                        - float(_value_or_default(row.get("failure_score"), 50.0))
                    ) * 0.5,
                )
            ),
```

Replace with:

```python
            # AFTER:
            "failure_memory_score": float(_replay_failure_memory_score(row)),
```

Add the new helper function directly above `replay_active_factor_values()`:

```python
_ENTRY_STATE_FAILURE_PROXY: dict[str, float] = {
    "CONFIRMED": 62.0,
    "SCALE": 58.0,
    "CONSTRUCTIVE": 55.0,
    "PROBE": 50.0,
    "INVALID_PROBE": 44.0,
    "INVALID": 40.0,
}


def _replay_failure_memory_score(row: dict[str, Any]) -> float:
    """Compute failure_memory_score for the replay path.

    Uses the survivor/failure formula when replay data is present (both non-zero).
    Falls back to an entry_state proxy for cold-start contexts where experience
    replay has not yet accumulated outcomes.
    """
    fs = _to_float(row.get("failure_score"), default=0.0) or 0.0
    ss = _to_float(row.get("survivor_score"), default=0.0) or 0.0
    if abs(fs) > 1.0 or abs(ss) > 1.0:
        # Experience replay has data — use the formula
        return _clamp(50.0 + (ss - fs) * 0.5)
    # Cold start: derive proxy from entry_state
    entry_state = str(row.get("entry_state") or "").upper()
    return _ENTRY_STATE_FAILURE_PROXY.get(entry_state, 50.0)
```

- [ ] **Step 4: Run the new tests**

```bash
uv run pytest tests/test_factor_registry.py -k failure_memory -v
```

Expected: all 3 pass.

- [ ] **Step 5: Full suite**

```bash
uv run pytest tests/ -v
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/factor_registry.py tests/test_factor_registry.py
git commit -m "feat(factors): add entry_state cold-start proxy for failure_memory_score"
```

---

## Task 7 — Validation script: `factor_activation_report.json`

**Files:**
- Create: `scripts/factor_activation_report.py`
- Output: `factor_activation_report.json` (in project root)

- [ ] **Step 1: Create the validation script**

```python
#!/usr/bin/env python3
"""
Validate that the 6 previously dead factors now show non-constant distributions.
Reads all replay JSON files, extracts active_factor_values, computes distribution
statistics, and writes factor_activation_report.json.
"""
from __future__ import annotations

import json
import glob
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ACTIVE_FACTORS = [
    "capital_flow_score",
    "predictive_signal_score",
    "thesis_score",
    "thesis_directness_score",
    "confirmation_score",
    "profit_quality_score",
    "upside_quality",
    "catalyst_quality",
    "failure_memory_score",
]

TARGET_FACTORS = {
    "thesis_directness_score",
    "confirmation_score",
    "profit_quality_score",
    "upside_quality",
    "catalyst_quality",
    "failure_memory_score",
}


def collect_factor_values() -> dict[str, list[float]]:
    values: dict[str, list[float]] = {f: [] for f in ACTIVE_FACTORS}

    files = sorted(glob.glob(str(ROOT / "*.json")) + glob.glob(str(ROOT / "tmp" / "*.json")))
    loaded = 0
    for f in files:
        try:
            data = json.load(open(f))
            rows = data.get("scorecard_rows", [])
            for row in rows:
                afv = row.get("active_factor_values")
                if not isinstance(afv, dict):
                    continue
                for factor in ACTIVE_FACTORS:
                    v = afv.get(factor)
                    if v is not None:
                        try:
                            values[factor].append(float(v))
                        except (TypeError, ValueError):
                            pass
            if rows:
                loaded += 1
        except Exception:
            pass

    print(f"Loaded {loaded} files, collected factor values.")
    return values


def stats(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0, "mean": None, "std": None, "p10": None, "p50": None, "p90": None, "is_constant": True}
    arr = np.array(vals)
    return {
        "n": len(arr),
        "mean": round(float(np.mean(arr)), 2),
        "std": round(float(np.std(arr)), 2),
        "p10": round(float(np.percentile(arr, 10)), 2),
        "p50": round(float(np.percentile(arr, 50)), 2),
        "p90": round(float(np.percentile(arr, 90)), 2),
        "is_constant": bool(np.std(arr) < 0.01),
    }


def main() -> None:
    print("Collecting factor values from replay files...")
    values = collect_factor_values()

    report: dict = {"factors": {}, "summary": {}}
    previously_dead_now_active = []
    still_dead = []

    for factor in ACTIVE_FACTORS:
        s = stats(values[factor])
        report["factors"][factor] = {**s, "previously_dead": factor in TARGET_FACTORS}
        status = "ACTIVE" if not s["is_constant"] else "DEAD"
        tag = " ← TARGET" if factor in TARGET_FACTORS else ""
        print(f"  {status:6} {factor:<30}{tag}  std={s.get('std', 0):.2f}")
        if factor in TARGET_FACTORS:
            if not s["is_constant"]:
                previously_dead_now_active.append(factor)
            else:
                still_dead.append(factor)

    report["summary"] = {
        "target_factor_count": len(TARGET_FACTORS),
        "activated": previously_dead_now_active,
        "still_dead": still_dead,
        "activation_rate": f"{len(previously_dead_now_active)}/{len(TARGET_FACTORS)}",
    }

    out = ROOT / "factor_activation_report.json"
    with open(out, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nWrote {out}")
    print(f"Activation: {len(previously_dead_now_active)}/{len(TARGET_FACTORS)} factors now live")
    if still_dead:
        print(f"Still dead: {still_dead}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run the script against existing (pre-fix) replay files**

```bash
uv run python scripts/factor_activation_report.py
```

Expected output: all 6 target factors show `DEAD  std=0.00`. This establishes the baseline.

Note: the existing replay JSON files were generated before the fixes. The script should show all 6 target factors constant at 50.0. This is the baseline measurement.

- [ ] **Step 3: After all fix tasks are complete, re-run the script**

(Do this step after Task 6 is committed.)

```bash
uv run python scripts/factor_activation_report.py
```

Expected: target factors now show non-zero std. `factor_activation_report.json` confirms activation.

- [ ] **Step 4: Commit the script**

```bash
git add scripts/factor_activation_report.py
git commit -m "feat(scripts): add factor_activation_report.py for validation"
```

---

## Task 8 — D8 anomaly: `thesis_score × market_structure` matrix

**Files:**
- Create: `scripts/thesis_market_structure_matrix.py`
- Output: `thesis_market_structure_matrix.json`

This is a pure analysis task — no code changes to production code.

- [ ] **Step 1: Create the analysis script**

```python
#!/usr/bin/env python3
"""
Investigate the D8 anomaly: thesis_score 59-61 has worse win rate than D7 (52-59).
Build a thesis_score × market_structure_layer_value matrix: for each cell, measure
win rate and mean alpha from all matched (scorecard_row, trade) pairs.
"""
from __future__ import annotations

import glob
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]

# 5 buckets for each axis
THESIS_EDGES = [0, 30, 45, 55, 65, 101]
THESIS_LABELS = ["<30", "30-45", "45-55", "55-65", "65+"]
MS_EDGES = [0, 60, 70, 75, 80, 101]
MS_LABELS = ["<60", "60-70", "70-75", "75-80", "80+"]


def bucket(val: float, edges: list[float]) -> int:
    for i in range(len(edges) - 1):
        if edges[i] <= val < edges[i + 1]:
            return i
    return len(edges) - 2


def main() -> None:
    cells: dict[tuple[int, int], list[dict]] = defaultdict(list)
    loaded = 0

    files = sorted(glob.glob(str(ROOT / "*.json")) + glob.glob(str(ROOT / "tmp" / "*.json")))
    for f in files:
        try:
            data = json.load(open(f))
            sc = data.get("scorecard_rows", [])
            tr = data.get("trades", [])
            if not sc or not tr:
                continue
            trade_lk: dict[tuple, dict] = {}
            for t in tr:
                k = (t["ticker"], t["checkpoint_date"])
                if k not in trade_lk:
                    trade_lk[k] = t
            for row in sc:
                k = (row.get("ticker"), row.get("date"))
                if k not in trade_lk:
                    continue
                ts = row.get("thesis_score")
                ms_val = (row.get("ranking_components") or {}).get("market_structure_layer", {}).get("value")
                alpha = trade_lk[k].get("alpha")
                if ts is None or ms_val is None or alpha is None:
                    continue
                tb = bucket(float(ts), THESIS_EDGES)
                mb = bucket(float(ms_val), MS_EDGES)
                cells[(tb, mb)].append({"alpha": float(alpha), "ts": float(ts), "ms": float(ms_val)})
            loaded += 1
        except Exception:
            pass

    print(f"Loaded {loaded} files")

    matrix = {}
    for (tb, mb), entries in cells.items():
        alphas = [e["alpha"] for e in entries]
        win_rate = sum(1 for a in alphas if a > 0) / len(alphas)
        matrix[f"thesis={THESIS_LABELS[tb]}_ms={MS_LABELS[mb]}"] = {
            "thesis_bucket": THESIS_LABELS[tb],
            "market_structure_bucket": MS_LABELS[mb],
            "n": len(alphas),
            "win_rate": round(win_rate, 3),
            "mean_alpha_pct": round(float(np.mean(alphas)) * 100, 2),
            "median_alpha_pct": round(float(np.median(alphas)) * 100, 2),
        }

    # Print the matrix as a readable table
    print(f"\n{'Thesis \\ MS':<12}", end="")
    for ml in MS_LABELS:
        print(f"  {ml:>10}", end="")
    print()
    print("-" * 70)

    for ti, tl in enumerate(THESIS_LABELS):
        print(f"{tl:<12}", end="")
        for mi in range(len(MS_LABELS)):
            key = f"thesis={tl}_ms={MS_LABELS[mi]}"
            if key in matrix:
                cell = matrix[key]
                print(f"  {cell['win_rate']:>9.1%}", end="")
            else:
                print(f"  {'n/a':>9}", end="")
        print()

    print("\n(Numbers are win rates by cell)\n")

    # Highlight high-thesis + weak-ms cells (the D8 hypothesis)
    print("High-thesis (55-65) + weak-MS (<60) vs high-thesis + strong-MS (80+):")
    for key, cell in sorted(matrix.items()):
        if cell["thesis_bucket"] == "55-65":
            print(f"  thesis=55-65, ms={cell['market_structure_bucket']}: "
                  f"n={cell['n']}, win={cell['win_rate']:.1%}, alpha={cell['mean_alpha_pct']:+.2f}%")

    out = ROOT / "thesis_market_structure_matrix.json"
    with open(out, "w") as f:
        json.dump({"matrix": matrix, "thesis_buckets": THESIS_LABELS, "ms_buckets": MS_LABELS}, f, indent=2)
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run the script**

```bash
uv run python scripts/thesis_market_structure_matrix.py
```

Expected: a 5×5 win-rate matrix printed to stdout; `thesis_market_structure_matrix.json` written. The D8 anomaly hypothesis is confirmed if the `thesis=55-65, ms=<60` cell shows win rate significantly below `thesis=55-65, ms=80+`.

- [ ] **Step 3: Commit the script and output**

```bash
git add scripts/thesis_market_structure_matrix.py thesis_market_structure_matrix.json
git commit -m "feat(analysis): add thesis × market_structure matrix for D8 anomaly investigation"
```

---

## Task 9 — Re-run 6m and 24m attribution after factor activation

**Prerequisite:** Tasks 1–6 must be committed. This task re-runs the existing replay and attribution scripts to measure how much predictive power the activated factors add.

**Important:** The existing replay JSON files were generated by the old code (before the normalization fixes). They contain stale `active_factor_values` with all 6 factors at 50.0. Re-running the full replay pipeline regenerates the scorecard_rows with the fixed factor values.

- [ ] **Step 1: Check that the production replay script is runnable**

```bash
uv run python scripts/run_production_workflow_replay.py --help 2>&1 | head -20
```

Note the `--window-months` and `--universe` flags used by the attribution script.

- [ ] **Step 2: Re-run the 6m replay**

```bash
uv run python scripts/run_production_workflow_replay.py \
  --window-months 6 \
  --output full_agent_replay_6m_postfix.json
```

(Adjust flags as needed based on `--help` output. If the script uses positional args or config, follow the existing pattern from the most recent run.)

Wait for the replay to complete. This may take several minutes.

- [ ] **Step 3: Re-run the 24m replay**

```bash
uv run python scripts/run_production_workflow_replay.py \
  --window-months 24 \
  --output full_agent_replay_24m_postfix.json
```

- [ ] **Step 4: Run the attribution audit on both new files**

```bash
uv run python scripts/audit_ranking_stability_layer_attribution.py
```

The script reads `full_agent_replay_24m.json` by default. If it needs to be pointed at the new file, update the path at the top of the script temporarily or pass a flag.

- [ ] **Step 5: Compare attribution selectivities**

Open `layer_attribution_report.json` (new) and compare `thesis_layer.alpha_selectivity` against the pre-fix value of `-0.35`. Additionally compare each of the 6 dead factors:

```bash
uv run python -c "
import json
before = {'thesis_directness_score': 0.0, 'confirmation_score': 0.0, 'profit_quality_score': 0.0,
          'upside_quality': 0.0, 'catalyst_quality': 0.0, 'failure_memory_score': 0.0}
after = json.load(open('layer_attribution_report.json'))
for layer, vals in after.get('layer_contribution_to_alpha', {}).items():
    sel = vals['alpha_selectivity']
    print(f'{layer:<30} selectivity={sel:+.2f}')
"
```

- [ ] **Step 6: Run `factor_activation_report.py` against the new replay files**

Point the script at the new replay files and confirm all 6 factors now show non-zero std.

```bash
uv run python scripts/factor_activation_report.py
```

Expected output: all 6 target factors show `ACTIVE  std > 0`.

- [ ] **Step 7: Commit the new replay outputs and report**

```bash
git add full_agent_replay_6m_postfix.json full_agent_replay_24m_postfix.json \
        layer_attribution_report.json factor_activation_report.json
git commit -m "feat(attribution): post-fix 6m and 24m replay with activated factors"
```

---

## Self-review

**Spec coverage check:**

| Requirement | Task |
|-------------|------|
| Activate `thesis_directness_score` | Task 1 |
| Activate `confirmation_score` | Task 2 |
| Activate `profit_quality_score` | Task 3 |
| Activate `upside_quality` | Task 4 |
| Activate `catalyst_quality` | Task 5 |
| Activate `failure_memory_score` | Task 6 |
| `factor_activation_report.json` with mean/std/p10/p50/p90 | Task 7 |
| Do not change layer weights | ✅ No weight changes anywhere in the plan |
| Do not tune parameters | ✅ Only normalization fixes and new pure functions |
| thesis × market_structure matrix | Task 8 |
| Rerun 6m and 24m attribution | Task 9 |

**Type consistency:** `_upside_quality_score(return_21d: float, entry_state: str, rotation_score: float) -> float` is defined in Task 4 Step 3 and imported in tests in Task 4 Step 1. `_replay_failure_memory_score(row: dict[str, Any]) -> float` is defined and called within `factor_registry.py` only — no external references.

**Placeholder check:** No TBDs, no "fill in later." All test values are concrete. All expected test outputs are stated.

**Normalization sanity:**
- thesis_directness: 0→0, 0.4→20, 1.2→60, 2.0→100. `_coerce_factor(100.0)` = 100.0 ✓
- confirmation: 0→0, 1→33.3, 2→66.7, 3→100. `_coerce_factor(66.7)` = 66.7 ✓ (not < 1.5)
- After normalization, all values are in [0, 100] so `_coerce_factor` will not mangle them.
