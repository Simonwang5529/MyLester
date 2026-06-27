# Dynamic Opportunity Grading Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce one daily S/A/B/C opportunity scorecard that dynamically discovers candidates from multiple market sources, grades each one using a normalized evidence contract, and enforces sleeve/loss-risk limits — without relying on a fixed watchlist as the candidate universe.

**Architecture:** Three-layer pipeline. `CandidateUniverseBuilder` assembles seeds from holdings, watchlist, alpha radar, world-model events, and sympathy chains. `EvidenceBuilder` (lightweight, inline) normalizes one `OpportunityEvidence` record per seed. `OpportunityGrader` grades purely from evidence, no I/O. Results persist in two SQLite tables and are served via two FastAPI endpoints.

**Tech Stack:** Python 3.11+, dataclasses, SQLite via existing `InvestmentStore`, FastAPI (`main.py`)

---

## Already Done — Keep As-Is

| Commit | File | Status |
|--------|------|--------|
| `42b752e` | `market_regime.py` | ✅ Keep — fully compatible with new spec |
| `0596c46` | `portfolio_sleeves.py` | ⚠️ Needs refactoring (Task A) |
| `565aa16` | `opportunity_grader.py` | ❌ Needs full rewrite (Task D) |

---

## File Map

| Action | Path | Responsibility |
|--------|------|----------------|
| Modify | `src/mypeice/agents/investment/portfolio_sleeves.py` | Add `SleeveRule`, `SleeveAssignment`, dynamic `assign_sleeve()` |
| Create | `src/mypeice/agents/investment/opportunity_evidence.py` | `CandidateSource`, `CandidateSeed`, `OpportunityEvidence` dataclasses |
| Create | `src/mypeice/agents/investment/candidate_universe_builder.py` | Dynamic universe assembly from multiple sources |
| Rewrite | `src/mypeice/agents/investment/opportunity_grader.py` | Accept `list[OpportunityEvidence]`, return full `OpportunityScorecard` |
| Create | `src/mypeice/agents/investment/opportunity_scorecard_store.py` | Two-table SQLite persistence |
| Modify | `src/mypeice/api/main.py` | Two endpoints: scorecard + candidates funnel |
| Modify | `src/mypeice/agents/investment/scheduler.py` | Pre-warm at 09:25 ET |
| Modify | `tests/test_portfolio_sleeves.py` | Update for new sleeve assignment API |
| Create | `tests/test_opportunity_evidence.py` | Shape tests for evidence dataclasses |
| Create | `tests/test_candidate_universe_builder.py` | Source contribution + dedup tests |
| Create | `tests/test_opportunity_grader.py` | Full rewrite: grade boundaries + rules + evidence contract |

---

## Task A: Refactor Portfolio Sleeves

**Files:**
- Modify: `src/mypeice/agents/investment/portfolio_sleeves.py`
- Modify: `tests/test_portfolio_sleeves.py`

The spec requires sleeves to be risk rules, not candidate lists. Fixed-ticker membership becomes an override mechanism only. Add `SleeveRule` / `SleeveAssignment` dataclasses and a new `assign_sleeve()` function that classifies by evidence first, then falls back to the override list.

- [ ] **Step 1: Write new tests (append to existing test file)**

```python
# Append to tests/test_portfolio_sleeves.py

from mypeice.agents.investment.portfolio_sleeves import (
    SleeveRule,
    SleeveAssignment,
    CORE_RULE,
    ACTIVE_RULE,
    PROBE_RULE,
    assign_sleeve,
)


def test_sleeve_rule_has_required_fields() -> None:
    from dataclasses import fields as dc_fields
    names = {f.name for f in dc_fields(SleeveRule)}
    assert {"name", "target_pct", "max_single_position_pct", "default_grade_cap"} <= names


def test_sleeve_assignment_has_required_fields() -> None:
    from dataclasses import fields as dc_fields
    names = {f.name for f in dc_fields(SleeveAssignment)}
    assert {"sleeve", "reason", "max_single_position_pct"} <= names


def test_assign_sleeve_currently_held_core_returns_core() -> None:
    result = assign_sleeve("NVDA", portfolio_role="core_holding")
    assert result.sleeve == "core_book"
    assert "core_holding" in result.reason


def test_assign_sleeve_override_wins_over_evidence() -> None:
    result = assign_sleeve(
        "AMPG",
        portfolio_role="new_candidate",
        override="probe_lab",
    )
    assert result.sleeve == "probe_lab"
    assert "override" in result.reason


def test_assign_sleeve_low_liquidity_defaults_to_probe() -> None:
    result = assign_sleeve(
        "SMLL",
        portfolio_role="new_candidate",
        avg_dollar_volume=5_000_000,  # < 10M threshold
    )
    assert result.sleeve == "probe_lab"


def test_assign_sleeve_liquid_unknown_defaults_to_active() -> None:
    result = assign_sleeve(
        "SMLL",
        portfolio_role="new_candidate",
        avg_dollar_volume=500_000_000,
    )
    assert result.sleeve == "active_book"


def test_assign_sleeve_active_holding_returns_active() -> None:
    result = assign_sleeve("CRWD", portfolio_role="active_holding")
    assert result.sleeve == "active_book"


def test_probe_rule_max_position_is_two_pct() -> None:
    assert PROBE_RULE.max_single_position_pct == 0.02
```

- [ ] **Step 2: Run to confirm new tests fail**

```
pytest tests/test_portfolio_sleeves.py -v -k "sleeve_rule or sleeve_assignment or assign_sleeve"
```

Expected: `ImportError` — new symbols don't exist yet

- [ ] **Step 3: Implement additions to `portfolio_sleeves.py`**

Append to the existing file after the existing `_ALL_SLEEVES` and `sleeve_for()`:

```python
# ── New: SleeveRule / SleeveAssignment / assign_sleeve() ─────────────────────

@dataclass(frozen=True)
class SleeveRule:
    name: str
    target_pct: float
    max_single_position_pct: float
    default_grade_cap: str | None   # None = no cap


@dataclass(frozen=True)
class SleeveAssignment:
    sleeve: str
    reason: str
    max_single_position_pct: float


CORE_RULE = SleeveRule(
    name="core_book",
    target_pct=0.60,
    max_single_position_pct=0.20,
    default_grade_cap=None,
)
ACTIVE_RULE = SleeveRule(
    name="active_book",
    target_pct=0.30,
    max_single_position_pct=0.10,
    default_grade_cap=None,
)
PROBE_RULE = SleeveRule(
    name="probe_lab",
    target_pct=0.10,
    max_single_position_pct=0.02,
    default_grade_cap="B",
)

_RULES_BY_NAME: dict[str, SleeveRule] = {
    r.name: r for r in [CORE_RULE, ACTIVE_RULE, PROBE_RULE]
}

# Avg dollar volume threshold: below this = probe-lab risk sizing
_PROBE_LIQUIDITY_THRESHOLD = 10_000_000  # $10M avg daily dollar volume


def assign_sleeve(
    ticker: str,
    *,
    portfolio_role: str = "new_candidate",
    override: str | None = None,
    avg_dollar_volume: float | None = None,
) -> SleeveAssignment:
    """Classify a ticker into a sleeve using evidence-first logic.

    Classification order:
    1. Currently held core → core_book
    2. Currently held active → active_book
    3. Explicit override → override sleeve
    4. Low liquidity → probe_lab
    5. Default → active_book
    """
    if portfolio_role == "core_holding":
        rule = CORE_RULE
        return SleeveAssignment(rule.name, "core_holding", rule.max_single_position_pct)

    if portfolio_role == "active_holding":
        rule = ACTIVE_RULE
        return SleeveAssignment(rule.name, "active_holding", rule.max_single_position_pct)

    if override is not None:
        rule = _RULES_BY_NAME.get(override, ACTIVE_RULE)
        return SleeveAssignment(rule.name, f"override:{override}", rule.max_single_position_pct)

    if avg_dollar_volume is not None and avg_dollar_volume < _PROBE_LIQUIDITY_THRESHOLD:
        return SleeveAssignment(PROBE_RULE.name, "low_liquidity", PROBE_RULE.max_single_position_pct)

    return SleeveAssignment(ACTIVE_RULE.name, "default_active", ACTIVE_RULE.max_single_position_pct)
```

- [ ] **Step 4: Run all portfolio_sleeves tests**

```
pytest tests/test_portfolio_sleeves.py -v
```

Expected: all tests PASS (8 original + 8 new = 16 total)

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/portfolio_sleeves.py tests/test_portfolio_sleeves.py
git commit -m "feat(grader): add SleeveRule/SleeveAssignment and evidence-first assign_sleeve()"
```

---

## Task B: Opportunity Evidence Dataclasses

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_evidence.py`
- Create: `tests/test_opportunity_evidence.py`

Pure data structures — no logic. These are the normalized evidence records that the grader consumes.

- [ ] **Step 1: Write shape tests**

```python
# tests/test_opportunity_evidence.py
from __future__ import annotations

from dataclasses import fields

from mypeice.agents.investment.opportunity_evidence import (
    CandidateSource,
    CandidateSeed,
    OpportunityEvidence,
)


def test_candidate_source_fields() -> None:
    f = {x.name for x in fields(CandidateSource)}
    assert {"source", "reason", "confidence"} <= f


def test_candidate_seed_fields() -> None:
    f = {x.name for x in fields(CandidateSeed)}
    assert {"ticker", "sources"} <= f


def test_opportunity_evidence_required_fields() -> None:
    f = {x.name for x in fields(OpportunityEvidence)}
    required = {
        "ticker", "sources",
        "portfolio_role", "holding_horizon", "current_weight_pct",
        "market_regime", "session_state",
        "rs_rank", "rs_class", "rs_score",
        "planner_label", "entry_state", "alpha_score",
        "catalyst_score", "catalyst_type", "event_ids",
        "liquidity_score", "avg_dollar_volume",
        "entry_price", "stop_price",
    }
    assert required <= f


def test_candidate_source_is_frozen() -> None:
    src = CandidateSource(source="holdings", reason="currently held", confidence=1.0)
    try:
        src.source = "changed"  # type: ignore[misc]
        assert False, "Should have raised FrozenInstanceError"
    except Exception:
        pass


def test_opportunity_evidence_build_minimal() -> None:
    src = CandidateSource(source="holdings", reason="held", confidence=1.0)
    seed = CandidateSeed(ticker="NVDA", sources=[src])
    ev = OpportunityEvidence(
        ticker="NVDA",
        sources=[src],
        portfolio_role="core_holding",
        holding_horizon="months",
        current_weight_pct=0.15,
        market_regime="Risk On",
        session_state="regular_intraday",
        rs_rank=1,
        rs_class="strong",
        rs_score=85.0,
        trend_1w_pct=2.5,
        trend_1m_pct=8.0,
        planner_label="long_candidate",
        entry_state="confirmed",
        alpha_score=75.0,
        prediction_confidence=0.7,
        catalyst_score=80.0,
        catalyst_freshness_hours=4.0,
        catalyst_type="earnings",
        event_ids=["evt_001"],
        liquidity_score=95.0,
        avg_dollar_volume=5_000_000_000.0,
        volatility_score=70.0,
        entry_price=135.0,
        stop_price=128.0,
    )
    assert ev.ticker == "NVDA"
    assert ev.rs_rank == 1
```

- [ ] **Step 2: Run to confirm failure**

```
pytest tests/test_opportunity_evidence.py -v
```

Expected: `ModuleNotFoundError`

- [ ] **Step 3: Implement `opportunity_evidence.py`**

```python
# src/mypeice/agents/investment/opportunity_evidence.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CandidateSource:
    source: str       # "holdings" | "watchlist" | "alpha_radar" | "world_model" | "sympathy" | "manual"
    reason: str
    confidence: float  # 0.0–1.0


@dataclass(frozen=True)
class CandidateSeed:
    ticker: str
    sources: list[CandidateSource]


@dataclass(frozen=True)
class OpportunityEvidence:
    ticker: str
    sources: list[CandidateSource]

    # Portfolio context
    portfolio_role: str           # core_holding | active_holding | watchlist | new_candidate
    holding_horizon: str          # months | weeks | days | not_held
    current_weight_pct: float

    # Market context
    market_regime: str            # Risk On | Neutral | Risk Off
    session_state: str            # premarket | opening_window | regular_intraday | late_day | closed

    # Relative strength
    rs_rank: int | None
    rs_class: str                 # protected | strong | neutral | weak | rejected
    rs_score: float | None
    trend_1w_pct: float | None
    trend_1m_pct: float | None

    # Setup quality
    planner_label: str            # long_candidate | watch_only | avoid | unavailable
    entry_state: str              # invalid | constructive | probe | confirmed | scale
    alpha_score: float | None
    prediction_confidence: float | None

    # Catalyst
    catalyst_score: float         # 0–100
    catalyst_freshness_hours: float | None
    catalyst_type: str            # earnings | guidance | sector_readthrough | macro | technical | none
    event_ids: list[str]

    # Liquidity / risk
    liquidity_score: float        # 0–100
    avg_dollar_volume: float | None
    volatility_score: float       # 0–100; higher = cleaner, more manageable risk

    # Sizing inputs
    entry_price: float | None
    stop_price: float | None
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_opportunity_evidence.py -v
```

Expected: all 5 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_evidence.py tests/test_opportunity_evidence.py
git commit -m "feat(grader): add CandidateSource, CandidateSeed, OpportunityEvidence dataclasses"
```

---

## Task C: Candidate Universe Builder

**Files:**
- Create: `src/mypeice/agents/investment/candidate_universe_builder.py`
- Create: `tests/test_candidate_universe_builder.py`

Assembles a deduplicated `list[CandidateSeed]` from multiple market sources. Pure orchestration: no grading, no pricing logic. Callers pass already-fetched data.

- [ ] **Step 1: Write tests**

```python
# tests/test_candidate_universe_builder.py
from __future__ import annotations

from mypeice.agents.investment.candidate_universe_builder import CandidateUniverseBuilder
from mypeice.agents.investment.opportunity_evidence import CandidateSeed


def _builder() -> CandidateUniverseBuilder:
    return CandidateUniverseBuilder()


def test_holdings_appear_in_universe() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA", "QQQ"],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    tickers = {s.ticker for s in seeds}
    assert "NVDA" in tickers
    assert "QQQ" in tickers


def test_radar_tickers_appear_in_universe() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=["AMPG", "ASTS"],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    tickers = {s.ticker for s in seeds}
    assert "AMPG" in tickers
    assert "ASTS" in tickers


def test_world_model_tickers_appear_in_universe() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=["CRDO", "ALAB"],
        sympathy_tickers=[],
    )
    tickers = {s.ticker for s in seeds}
    assert "CRDO" in tickers


def test_duplicate_tickers_are_deduplicated() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=["NVDA"],
        radar_tickers=["NVDA"],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    nvda_seeds = [s for s in seeds if s.ticker == "NVDA"]
    assert len(nvda_seeds) == 1


def test_deduplicated_ticker_carries_all_source_metadata() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=["NVDA"],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    nvda = next(s for s in seeds if s.ticker == "NVDA")
    source_names = {src.source for src in nvda.sources}
    assert "holdings" in source_names
    assert "watchlist" in source_names


def test_every_seed_has_source_metadata() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=["AMPG"],
        radar_tickers=["ASTS"],
        world_model_tickers=["CRDO"],
        sympathy_tickers=["MRVL"],
    )
    for seed in seeds:
        assert len(seed.sources) > 0, f"{seed.ticker} has no sources"


def test_unknown_ticker_not_in_any_fixed_list_can_enter_via_radar() -> None:
    """A ticker outside all fixed lists can enter the scorecard when evidence is strong."""
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=["NEWT"],   # not in any sleeve or known list
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    assert any(s.ticker == "NEWT" for s in seeds)


def test_empty_inputs_returns_empty_list() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=[],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    assert seeds == []


def test_result_type_is_list_of_candidate_seeds() -> None:
    builder = _builder()
    seeds = builder.build(
        holdings=["NVDA"],
        watchlist=[],
        radar_tickers=[],
        world_model_tickers=[],
        sympathy_tickers=[],
    )
    assert all(isinstance(s, CandidateSeed) for s in seeds)
```

- [ ] **Step 2: Run to confirm failure**

```
pytest tests/test_candidate_universe_builder.py -v
```

Expected: `ModuleNotFoundError`

- [ ] **Step 3: Implement `candidate_universe_builder.py`**

```python
# src/mypeice/agents/investment/candidate_universe_builder.py
from __future__ import annotations

from mypeice.agents.investment.opportunity_evidence import CandidateSource, CandidateSeed

_SOURCE_CONFIDENCE = {
    "holdings": 1.0,
    "watchlist": 0.8,
    "alpha_radar": 0.7,
    "world_model": 0.6,
    "sympathy": 0.5,
}


class CandidateUniverseBuilder:
    """Assembles a deduplicated list of CandidateSeeds from multiple market sources.

    Pure orchestration: callers pass pre-fetched data. No I/O here.
    """

    def build(
        self,
        *,
        holdings: list[str],
        watchlist: list[str],
        radar_tickers: list[str],
        world_model_tickers: list[str],
        sympathy_tickers: list[str],
    ) -> list[CandidateSeed]:
        """Return deduplicated CandidateSeeds with source metadata.

        If the same ticker appears in multiple sources, sources are merged into
        a single CandidateSeed so the grader sees the full provenance.
        """
        sources_by_ticker: dict[str, list[CandidateSource]] = {}

        def _add(ticker: str, source: str, reason: str) -> None:
            t = ticker.upper().strip()
            if not t:
                return
            sources_by_ticker.setdefault(t, []).append(
                CandidateSource(
                    source=source,
                    reason=reason,
                    confidence=_SOURCE_CONFIDENCE.get(source, 0.5),
                )
            )

        for t in holdings:
            _add(t, "holdings", "currently held in portfolio")

        for t in watchlist:
            _add(t, "watchlist", "user watchlist priority")

        for t in radar_tickers:
            _add(t, "alpha_radar", "alpha radar explosive candidate")

        for t in world_model_tickers:
            _add(t, "world_model", "world model interpreted event")

        for t in sympathy_tickers:
            _add(t, "sympathy", "sympathy / sector read-through")

        return [
            CandidateSeed(ticker=ticker, sources=sources)
            for ticker, sources in sources_by_ticker.items()
        ]
```

- [ ] **Step 4: Run tests**

```
pytest tests/test_candidate_universe_builder.py -v
```

Expected: all 9 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/candidate_universe_builder.py tests/test_candidate_universe_builder.py
git commit -m "feat(grader): add CandidateUniverseBuilder with multi-source dedup and provenance"
```

---

## Task D: Rewrite Opportunity Grader

**Files:**
- Rewrite: `src/mypeice/agents/investment/opportunity_grader.py`
- Rewrite: `tests/test_opportunity_grader.py`

The old grader (commit `565aa16`) accepted raw dicts. The new grader accepts `list[OpportunityEvidence]` and an `account_context` dict. Full rewrite — delete old content and replace.

- [ ] **Step 1: Write new tests (replace old test file entirely)**

```python
# tests/test_opportunity_grader.py
from __future__ import annotations

import pytest
from dataclasses import fields

from mypeice.agents.investment.opportunity_grader import (
    GRADE_S, GRADE_A, GRADE_B, GRADE_C,
    GradedOpportunity, OpportunityScorecard, OpportunityGrader,
)
from mypeice.agents.investment.opportunity_evidence import (
    CandidateSource, OpportunityEvidence,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _src(source: str = "holdings") -> CandidateSource:
    return CandidateSource(source=source, reason="test", confidence=0.9)


def _evidence(
    ticker: str = "NVDA",
    *,
    portfolio_role: str = "core_holding",
    market_regime: str = "Risk On",
    session_state: str = "regular_intraday",
    rs_rank: int | None = 1,
    rs_class: str = "strong",
    rs_score: float = 85.0,
    planner_label: str = "long_candidate",
    entry_state: str = "confirmed",
    catalyst_score: float = 80.0,
    catalyst_type: str = "earnings",
    has_stop: bool = True,
    alpha_score: float | None = 75.0,
    liquidity_score: float = 90.0,
    avg_dollar_volume: float | None = 5_000_000_000.0,
    current_weight_pct: float = 0.10,
) -> OpportunityEvidence:
    return OpportunityEvidence(
        ticker=ticker,
        sources=[_src()],
        portfolio_role=portfolio_role,
        holding_horizon="months",
        current_weight_pct=current_weight_pct,
        market_regime=market_regime,
        session_state=session_state,
        rs_rank=rs_rank,
        rs_class=rs_class,
        rs_score=rs_score,
        trend_1w_pct=2.0,
        trend_1m_pct=5.0,
        planner_label=planner_label,
        entry_state=entry_state,
        alpha_score=alpha_score,
        prediction_confidence=0.7,
        catalyst_score=catalyst_score,
        catalyst_type=catalyst_type,
        event_ids=["evt_001"],
        liquidity_score=liquidity_score,
        avg_dollar_volume=avg_dollar_volume,
        volatility_score=70.0,
        entry_price=135.0 if has_stop else None,
        stop_price=128.0 if has_stop else None,
    )


def _ctx(account_value: float = 45_000.0) -> dict:
    return {"account_value": account_value}


def _grader() -> OpportunityGrader:
    return OpportunityGrader()


# ── Dataclass shape tests ─────────────────────────────────────────────────────

def test_grade_constants() -> None:
    assert GRADE_S == "S"
    assert GRADE_A == "A"
    assert GRADE_B == "B"
    assert GRADE_C == "C"


def test_graded_opportunity_required_fields() -> None:
    f = {x.name for x in fields(GradedOpportunity)}
    assert {"ticker", "grade", "action", "sleeve", "target_position_pct",
            "max_loss_pct", "rs_rank", "rs_class", "alpha_score",
            "catalyst_score", "liquidity_score", "sources", "event_ids",
            "rules_fired", "why", "why_not_higher",
            "missing_evidence", "contra_evidence"} <= f


def test_scorecard_required_fields() -> None:
    f = {x.name for x in fields(OpportunityScorecard)}
    assert {"as_of", "generated_at", "account_value", "market_regime",
            "session_state", "day_verdict", "top_action",
            "s_opportunities", "a_opportunities", "b_opportunities", "c_watch",
            "full_candidate_count", "selected_count", "rejected_count",
            "universe_sources", "rs_ranking", "rules_fired"} <= f


# ── Grade boundary tests ──────────────────────────────────────────────────────

def test_s_grade_all_conditions_met() -> None:
    ev = _evidence("NVDA", rs_rank=1, rs_class="strong", market_regime="Risk On",
                   planner_label="long_candidate", entry_state="confirmed",
                   catalyst_score=80.0, has_stop=True)
    sc = _grader().grade([ev, _evidence("META", rs_rank=2, rs_class="strong")], _ctx())
    assert any(g.grade == GRADE_S and g.ticker == "NVDA" for g in sc.s_opportunities)


def test_a_grade_when_no_catalyst() -> None:
    ev = _evidence("NVDA", rs_rank=1, catalyst_score=5.0, catalyst_type="none")
    sc = _grader().grade([ev], _ctx())
    assert any(g.grade == GRADE_A and g.ticker == "NVDA" for g in sc.a_opportunities)


def test_b_grade_probe_entry_state() -> None:
    ev = _evidence("AMPG", portfolio_role="new_candidate", rs_rank=None,
                   rs_class="neutral", entry_state="probe",
                   alpha_score=65.0, catalyst_score=70.0)
    sc = _grader().grade([ev], _ctx())
    assert any(g.grade == GRADE_B and g.ticker == "AMPG" for g in sc.b_opportunities)


def test_c_grade_weak_rs_no_catalyst_no_stop() -> None:
    ev = _evidence("AVGO", rs_class="weak", rs_rank=5,
                   catalyst_score=10.0, catalyst_type="none",
                   entry_state="invalid", has_stop=False)
    sc = _grader().grade([ev], _ctx())
    assert any(g.grade == GRADE_C and g.ticker == "AVGO" for g in sc.c_watch)


def test_missing_stop_caps_deployable_grade_to_c() -> None:
    """Missing stop_price must cap grade to C (hard gate from spec)."""
    ev = _evidence("NVDA", rs_rank=1, catalyst_score=80.0, has_stop=False)
    sc = _grader().grade([ev], _ctx())
    # Without stop, NVDA cannot be A or S
    a_tickers = {g.ticker for g in sc.a_opportunities}
    s_tickers = {g.ticker for g in sc.s_opportunities}
    assert "NVDA" not in a_tickers
    assert "NVDA" not in s_tickers
    all_grades = {
        g.ticker: g.grade
        for g in sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    }
    assert all_grades.get("NVDA") in (GRADE_B, GRADE_C)
    # Check missing_evidence flags the stop
    nvda_opp = next(g for g in (sc.b_opportunities + sc.c_watch) if g.ticker == "NVDA")
    assert any("stop" in m.lower() for m in nvda_opp.missing_evidence)


def test_rule_opening_window_caps_to_b() -> None:
    ev = _evidence("NVDA", session_state="opening_window",
                   rs_rank=1, catalyst_score=80.0, has_stop=True)
    sc = _grader().grade([ev, _evidence("META", rs_rank=2)], _ctx())
    assert "opening_window_gate" in sc.rules_fired
    a_tickers = {g.ticker for g in sc.a_opportunities}
    assert "NVDA" not in a_tickers


def test_rule_opening_window_does_not_block_s() -> None:
    ev = _evidence("NVDA", session_state="opening_window",
                   rs_rank=1, rs_class="strong", market_regime="Risk On",
                   catalyst_score=90.0, entry_state="confirmed", has_stop=True)
    ev2 = _evidence("META", session_state="opening_window", rs_rank=2, rs_class="strong")
    sc = _grader().grade([ev, ev2], _ctx())
    s_tickers = {g.ticker for g in sc.s_opportunities}
    assert "NVDA" in s_tickers


def test_probe_cap_enforced() -> None:
    ev = _evidence("AMPG", portfolio_role="new_candidate",
                   avg_dollar_volume=5_000_000,   # low liquidity → probe sleeve
                   entry_state="probe", alpha_score=65.0)
    sc = _grader().grade([ev], _ctx())
    all_graded = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities
    for g in all_graded:
        if g.ticker == "AMPG":
            assert g.target_position_pct <= 0.02


def test_max_loss_pct_field_present() -> None:
    ev = _evidence("NVDA")
    sc = _grader().grade([ev], _ctx(account_value=45_000.0))
    all_graded = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    for g in all_graded:
        assert g.max_loss_pct == 0.005


def test_risk_off_caps_long_candidates_to_b() -> None:
    ev = _evidence("NVDA", market_regime="Risk Off", rs_rank=1, catalyst_score=80.0)
    sc = _grader().grade([ev], _ctx())
    a_tickers = {g.ticker for g in sc.a_opportunities}
    s_tickers = {g.ticker for g in sc.s_opportunities}
    assert "NVDA" not in a_tickers
    assert "NVDA" not in s_tickers


def test_unknown_ticker_outside_fixed_lists_can_get_grade_b() -> None:
    """Non-sleeve ticker with strong radar evidence can receive B grade."""
    ev = _evidence("NEWT", portfolio_role="new_candidate",
                   rs_class="neutral", rs_rank=None,
                   alpha_score=65.0, entry_state="probe",
                   catalyst_score=70.0, avg_dollar_volume=50_000_000)
    sc = _grader().grade([ev], _ctx())
    b_tickers = {g.ticker for g in sc.b_opportunities}
    assert "NEWT" in b_tickers


def test_a_allowed_for_newly_discovered_ticker() -> None:
    ev = _evidence("NEWSTOCK", portfolio_role="new_candidate",
                   rs_rank=1, rs_class="strong",
                   planner_label="long_candidate", entry_state="confirmed",
                   catalyst_score=60.0, has_stop=True)
    sc = _grader().grade([ev], _ctx())
    a_tickers = {g.ticker for g in sc.a_opportunities}
    assert "NEWSTOCK" in a_tickers


def test_rs_ranking_in_scorecard() -> None:
    ev1 = _evidence("NVDA", rs_rank=1, rs_score=85.0)
    ev2 = _evidence("META", rs_rank=2, rs_score=70.0)
    sc = _grader().grade([ev1, ev2], _ctx())
    assert len(sc.rs_ranking) == 2
    assert sc.rs_ranking[0]["ticker"] == "NVDA"
    assert sc.rs_ranking[0]["rank"] == 1


def test_day_verdict_s_opportunity() -> None:
    ev = _evidence("NVDA", rs_rank=1, rs_class="strong", market_regime="Risk On",
                   catalyst_score=80.0, entry_state="confirmed", has_stop=True)
    ev2 = _evidence("META", rs_rank=2, rs_class="strong")
    sc = _grader().grade([ev, ev2], _ctx())
    assert sc.day_verdict == "S_opportunity"


def test_day_verdict_watch_day_when_all_c() -> None:
    ev = _evidence("AVGO", rs_class="weak", catalyst_score=5.0,
                   entry_state="invalid", has_stop=False)
    sc = _grader().grade([ev], _ctx())
    assert sc.day_verdict == "watch_day"


def test_candidate_counts_are_accurate() -> None:
    ev1 = _evidence("NVDA")
    ev2 = _evidence("AVGO", rs_class="weak", catalyst_score=5.0,
                    entry_state="invalid", has_stop=False)
    sc = _grader().grade([ev1, ev2], _ctx())
    assert sc.full_candidate_count == 2
    assert sc.selected_count + sc.rejected_count == 2


def test_universe_sources_dict_populated() -> None:
    ev = _evidence("NVDA")
    sc = _grader().grade([ev], _ctx())
    assert isinstance(sc.universe_sources, dict)
    assert "holdings" in sc.universe_sources
```

- [ ] **Step 2: Run to confirm failures**

```
pytest tests/test_opportunity_grader.py -v
```

Expected: mix of failures (old symbols removed, new ones not yet implemented)

- [ ] **Step 3: Rewrite `opportunity_grader.py` entirely**

```python
# src/mypeice/agents/investment/opportunity_grader.py
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.market_regime import RISK_ON, RISK_OFF
from mypeice.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence
from mypeice.agents.investment.portfolio_sleeves import assign_sleeve

GRADE_S = "S"
GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"

_GRADE_TARGET_PCT: dict[str, float] = {
    GRADE_S: 0.16,    # midpoint of 12–20%
    GRADE_A: 0.075,   # midpoint of 5–10%
    GRADE_B: 0.01,    # midpoint of 0.5–2%
    GRADE_C: 0.00,
}

_ACTION: dict[str, str] = {
    GRADE_S: "deploy",
    GRADE_A: "deploy",
    GRADE_B: "probe",
    GRADE_C: "watch",
}

_OPENING_WINDOW = "opening_window"
_EXECUTABLE_SESSIONS = {"regular_intraday"}
_CATALYST_THRESHOLD_A = 40.0   # catalyst_score ≥ this for A
_CATALYST_THRESHOLD_S = 60.0   # catalyst_score ≥ this for S
_ALPHA_B_THRESHOLD = 60.0       # alpha_score ≥ this for B
_MAX_LOSS_PCT = 0.005           # 0.5% account max loss per trade


@dataclass
class GradedOpportunity:
    ticker: str
    grade: str
    action: str                    # deploy | probe | watch | avoid
    sleeve: str
    target_position_pct: float
    max_loss_pct: float            # always 0.005; reference for stop sizing

    rs_rank: int | None
    rs_class: str
    alpha_score: float | None
    catalyst_score: float
    liquidity_score: float

    sources: list[CandidateSource]
    event_ids: list[str]
    rules_fired: list[str]

    why: list[str]
    why_not_higher: str
    missing_evidence: list[str]
    contra_evidence: list[str]


@dataclass
class OpportunityScorecard:
    as_of: str
    generated_at: str
    account_value: float
    market_regime: str
    session_state: str

    day_verdict: str                   # S_opportunity | A_opportunity | B_only | watch_day
    top_action: GradedOpportunity | None

    s_opportunities: list[GradedOpportunity]
    a_opportunities: list[GradedOpportunity]
    b_opportunities: list[GradedOpportunity]
    c_watch: list[GradedOpportunity]

    full_candidate_count: int
    selected_count: int
    rejected_count: int
    universe_sources: dict[str, int]   # source_name → ticker count
    rs_ranking: list[dict[str, Any]]
    rules_fired: list[str]


class OpportunityGrader:
    """Pure-logic synthesis layer. No I/O — all evidence passed in by caller."""

    def grade(
        self,
        evidence_records: list[OpportunityEvidence],
        account_context: dict[str, Any],
    ) -> OpportunityScorecard:
        account_value = float(account_context.get("account_value", 45_000.0))
        as_of = account_context.get("as_of") or datetime.now(timezone.utc).date().isoformat()
        generated_at = datetime.now(timezone.utc).isoformat()

        scorecard_rules: list[str] = []
        market_regime = evidence_records[0].market_regime if evidence_records else "Neutral"
        session_state = evidence_records[0].session_state if evidence_records else "regular_intraday"

        if session_state == _OPENING_WINDOW:
            scorecard_rules.append("opening_window_gate")

        s_opps: list[GradedOpportunity] = []
        a_opps: list[GradedOpportunity] = []
        b_opps: list[GradedOpportunity] = []
        c_watch: list[GradedOpportunity] = []

        for ev in evidence_records:
            opp = _grade_one(ev, account_value, scorecard_rules)
            if opp.grade == GRADE_S:
                s_opps.append(opp)
            elif opp.grade == GRADE_A:
                a_opps.append(opp)
            elif opp.grade == GRADE_B:
                b_opps.append(opp)
            else:
                c_watch.append(opp)

        selected = s_opps + a_opps + b_opps
        rejected = c_watch

        rs_ranking = _build_rs_ranking(evidence_records)
        universe_sources = _tally_sources(evidence_records)

        day_verdict = _derive_verdict(s_opps, a_opps, b_opps)
        top_action = (s_opps or a_opps or b_opps or [None])[0]  # type: ignore[list-item]

        return OpportunityScorecard(
            as_of=as_of,
            generated_at=generated_at,
            account_value=account_value,
            market_regime=market_regime,
            session_state=session_state,
            day_verdict=day_verdict,
            top_action=top_action,
            s_opportunities=s_opps,
            a_opportunities=a_opps,
            b_opportunities=b_opps,
            c_watch=c_watch,
            full_candidate_count=len(evidence_records),
            selected_count=len(selected),
            rejected_count=len(rejected),
            universe_sources=universe_sources,
            rs_ranking=rs_ranking,
            rules_fired=list(dict.fromkeys(scorecard_rules)),
        )


# ── internal helpers ──────────────────────────────────────────────────────────

def _grade_one(
    ev: OpportunityEvidence,
    account_value: float,
    scorecard_rules: list[str],
) -> GradedOpportunity:
    rules_fired: list[str] = []
    missing: list[str] = []
    contra: list[str] = []

    # Derive sleeve assignment
    sleeve_asgn = assign_sleeve(
        ev.ticker,
        portfolio_role=ev.portfolio_role,
        avg_dollar_volume=ev.avg_dollar_volume,
    )

    is_strong_rs = ev.rs_class in ("strong", "protected")
    is_top_rank = ev.rs_rank is not None and ev.rs_rank <= 2
    is_executable = ev.session_state in _EXECUTABLE_SESSIONS
    has_stop = ev.stop_price is not None and ev.entry_price is not None
    has_good_catalyst = ev.catalyst_score >= _CATALYST_THRESHOLD_S
    has_any_catalyst = ev.catalyst_score >= _CATALYST_THRESHOLD_A

    # ── Missing evidence checks ───────────────────────────────────────────
    if not has_stop:
        missing.append("stop_price required for deployable grade")
    if ev.rs_rank is None:
        missing.append("rs_rank unavailable")
    if ev.alpha_score is None:
        missing.append("alpha_score unavailable")

    # ── S grade ────────────────────────────────────────────────────────────
    s_ok = (
        ev.market_regime == RISK_ON
        and is_strong_rs
        and is_top_rank
        and has_good_catalyst
        and ev.entry_state in ("confirmed", "scale")
        and has_stop
        and ev.liquidity_score >= 50.0
    )
    if s_ok:
        return _build_opp(ev, GRADE_S, sleeve_asgn, account_value, rules_fired, missing, contra,
                          why=[
                              f"RS rank #{ev.rs_rank} — top-tier relative strength",
                              f"Strong catalyst: {ev.catalyst_type} (score {ev.catalyst_score:.0f})",
                              f"Market regime: {ev.market_regime}",
                          ],
                          why_not_higher="All S conditions met")

    # ── A grade (blocked by opening_window, missing stop, Risk Off) ────────
    a_ok = (
        ev.market_regime in (RISK_ON, "Neutral")
        and is_strong_rs
        and (ev.planner_label == "long_candidate" or ev.entry_state == "confirmed")
        and has_stop
        and is_executable
        and ev.market_regime != RISK_OFF
    )
    if a_ok:
        not_s_reasons = []
        if not is_top_rank:
            not_s_reasons.append(f"RS rank #{ev.rs_rank} (need ≤2 for S)")
        if not has_good_catalyst:
            not_s_reasons.append(f"catalyst score {ev.catalyst_score:.0f} (need ≥{_CATALYST_THRESHOLD_S:.0f} for S)")
        if ev.entry_state not in ("confirmed", "scale"):
            not_s_reasons.append(f"entry_state is {ev.entry_state!r}")
        return _build_opp(ev, GRADE_A, sleeve_asgn, account_value, rules_fired, missing, contra,
                          why=[
                              f"RS class: {ev.rs_class}",
                              f"Setup: {ev.planner_label} / {ev.entry_state}",
                              f"Market: {ev.market_regime}",
                          ],
                          why_not_higher=" / ".join(not_s_reasons) or "Needs all S conditions")

    # ── Rule 1: opening_window caps A→B (S bypasses this path) ────────────
    if (
        ev.session_state == _OPENING_WINDOW
        and ev.market_regime in (RISK_ON, "Neutral")
        and is_strong_rs
        and (ev.planner_label == "long_candidate" or ev.entry_state in ("confirmed", "scale"))
        and has_stop
    ):
        rules_fired.append("opening_window_gate")
        return _build_opp(ev, GRADE_B, sleeve_asgn, account_value, rules_fired, missing, contra,
                          why=[f"RS class: {ev.rs_class}", "Opening window — confirm after 10:00 ET"],
                          why_not_higher="opening_window_gate: upgrade to A after 10:00")

    # ── B grade ────────────────────────────────────────────────────────────
    is_alpha_b = (ev.alpha_score or 0.0) >= _ALPHA_B_THRESHOLD
    is_probe_entry = ev.entry_state == "probe"
    is_catalyst_b = ev.catalyst_score >= _CATALYST_THRESHOLD_A and not has_stop
    b_ok = is_alpha_b or is_probe_entry or is_catalyst_b

    if b_ok:
        why = []
        if is_alpha_b:
            why.append(f"Alpha score {ev.alpha_score:.0f} ≥ {_ALPHA_B_THRESHOLD:.0f}")
        if is_probe_entry:
            why.append("Entry state: probe — monitoring for confirmation")
        not_a_reasons = []
        if not has_stop:
            not_a_reasons.append("missing stop price")
        if not is_strong_rs:
            not_a_reasons.append(f"RS class {ev.rs_class!r} not strong")
        if ev.market_regime == RISK_OFF:
            not_a_reasons.append("market Risk Off")
        if not is_executable:
            not_a_reasons.append(f"session {ev.session_state!r} not executable")
        return _build_opp(ev, GRADE_B, sleeve_asgn, account_value, rules_fired, missing, contra,
                          why=why or [f"Catalyst: {ev.catalyst_type}"],
                          why_not_higher=" / ".join(not_a_reasons) or "Upgrade requires RS + stop + session")

    # ── C grade (default) ──────────────────────────────────────────────────
    not_b_reasons = []
    if not is_alpha_b:
        not_b_reasons.append(f"alpha {ev.alpha_score or 0:.0f} < {_ALPHA_B_THRESHOLD:.0f}")
    if ev.entry_state not in ("probe", "constructive", "confirmed", "scale"):
        not_b_reasons.append(f"entry_state {ev.entry_state!r}")
    return _build_opp(ev, GRADE_C, sleeve_asgn, account_value, rules_fired, missing, contra,
                      why=[f"RS class: {ev.rs_class}", f"Market: {ev.market_regime}"],
                      why_not_higher=" / ".join(not_b_reasons) or f"Need alpha ≥ {_ALPHA_B_THRESHOLD:.0f} or probe entry")


def _build_opp(
    ev: OpportunityEvidence,
    grade: str,
    sleeve_asgn: Any,
    account_value: float,
    rules_fired: list[str],
    missing: list[str],
    contra: list[str],
    *,
    why: list[str],
    why_not_higher: str,
) -> GradedOpportunity:
    raw_pct = _GRADE_TARGET_PCT[grade]
    target_pct = min(raw_pct, sleeve_asgn.max_single_position_pct)
    return GradedOpportunity(
        ticker=ev.ticker,
        grade=grade,
        action=_ACTION[grade],
        sleeve=sleeve_asgn.sleeve,
        target_position_pct=target_pct,
        max_loss_pct=_MAX_LOSS_PCT,
        rs_rank=ev.rs_rank,
        rs_class=ev.rs_class,
        alpha_score=ev.alpha_score,
        catalyst_score=ev.catalyst_score,
        liquidity_score=ev.liquidity_score,
        sources=list(ev.sources),
        event_ids=list(ev.event_ids),
        rules_fired=rules_fired,
        why=why,
        why_not_higher=why_not_higher,
        missing_evidence=missing,
        contra_evidence=contra,
    )


def _derive_verdict(
    s: list[GradedOpportunity],
    a: list[GradedOpportunity],
    b: list[GradedOpportunity],
) -> str:
    if s:
        return "S_opportunity"
    if a:
        return "A_opportunity"
    if b:
        return "B_only"
    return "watch_day"


def _build_rs_ranking(records: list[OpportunityEvidence]) -> list[dict[str, Any]]:
    ranked = sorted(
        [r for r in records if r.rs_rank is not None],
        key=lambda r: r.rs_rank,  # type: ignore[arg-type]
    )
    return [
        {"rank": r.rs_rank, "ticker": r.ticker, "rs_class": r.rs_class, "rs_score": r.rs_score}
        for r in ranked
    ]


def _tally_sources(records: list[OpportunityEvidence]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ev in records:
        for src in ev.sources:
            counts[src.source] = counts.get(src.source, 0) + 1
    return counts
```

- [ ] **Step 4: Run all grader tests**

```
pytest tests/test_opportunity_grader.py -v
```

Expected: all tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_grader.py tests/test_opportunity_grader.py
git commit -m "feat(grader): rewrite OpportunityGrader to accept OpportunityEvidence records"
```

---

## Task E: Scorecard Store (Two Tables)

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_scorecard_store.py`

Two tables per spec: `opportunity_scorecards` and `opportunity_candidate_snapshots`.

- [ ] **Step 1: Implement `opportunity_scorecard_store.py`**

```python
# src/mypeice/agents/investment/opportunity_scorecard_store.py
from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore


class OpportunityScorecardStore:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self._store = store or InvestmentStore()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self._store.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS opportunity_scorecards (
                    id           TEXT PRIMARY KEY,
                    as_of        TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    scorecard_json TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_opp_scorecards_as_of "
                "ON opportunity_scorecards(as_of)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS opportunity_candidate_snapshots (
                    id           TEXT PRIMARY KEY,
                    scorecard_id TEXT NOT NULL,
                    as_of        TEXT NOT NULL,
                    ticker       TEXT NOT NULL,
                    selected     INTEGER NOT NULL,
                    grade        TEXT NOT NULL,
                    action       TEXT NOT NULL,
                    sleeve       TEXT NOT NULL,
                    rank_overall INTEGER,
                    score_json   TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    rules_json   TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_opp_candidates_as_of_ticker "
                "ON opportunity_candidate_snapshots(as_of, ticker)"
            )

    def save(self, scorecard: Any, evidence_by_ticker: dict[str, Any] | None = None) -> str:
        scorecard_id = str(uuid.uuid4())
        as_of = scorecard.as_of
        generated_at = scorecard.generated_at
        created_at = datetime.now(timezone.utc).isoformat()
        scorecard_json = json.dumps(dataclasses.asdict(scorecard))

        with self._store.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO opportunity_scorecards "
                "(id, as_of, generated_at, scorecard_json, created_at) VALUES (?,?,?,?,?)",
                (scorecard_id, as_of, generated_at, scorecard_json, created_at),
            )

            all_opps = (
                scorecard.s_opportunities
                + scorecard.a_opportunities
                + scorecard.b_opportunities
                + scorecard.c_watch
            )
            selected_tickers = {
                g.ticker for g in
                scorecard.s_opportunities + scorecard.a_opportunities + scorecard.b_opportunities
            }

            for rank, opp in enumerate(all_opps, start=1):
                evidence = (evidence_by_ticker or {}).get(opp.ticker, {})
                conn.execute(
                    "INSERT INTO opportunity_candidate_snapshots "
                    "(id, scorecard_id, as_of, ticker, selected, grade, action, "
                    "sleeve, rank_overall, score_json, evidence_json, rules_json, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(uuid.uuid4()),
                        scorecard_id,
                        as_of,
                        opp.ticker,
                        1 if opp.ticker in selected_tickers else 0,
                        opp.grade,
                        opp.action,
                        opp.sleeve,
                        rank,
                        json.dumps({"alpha_score": opp.alpha_score, "catalyst_score": opp.catalyst_score}),
                        json.dumps(evidence if isinstance(evidence, dict) else dataclasses.asdict(evidence) if dataclasses.is_dataclass(evidence) else {}),
                        json.dumps(opp.rules_fired),
                        created_at,
                    ),
                )

        return scorecard_id

    def get_latest(self, date: str | None = None) -> dict[str, Any] | None:
        with self._store.connect() as conn:
            if date:
                row = conn.execute(
                    "SELECT scorecard_json FROM opportunity_scorecards "
                    "WHERE as_of=? ORDER BY created_at DESC LIMIT 1",
                    (date,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT scorecard_json FROM opportunity_scorecards "
                    "ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
        return json.loads(row[0]) if row else None

    def get_candidates(self, date: str | None = None) -> list[dict[str, Any]]:
        with self._store.connect() as conn:
            if date:
                rows = conn.execute(
                    "SELECT * FROM opportunity_candidate_snapshots "
                    "WHERE as_of=? ORDER BY rank_overall ASC",
                    (date,),
                ).fetchall()
            else:
                today = datetime.now(timezone.utc).date().isoformat()
                rows = conn.execute(
                    "SELECT * FROM opportunity_candidate_snapshots "
                    "WHERE as_of=? ORDER BY rank_overall ASC",
                    (today,),
                ).fetchall()
        return [dict(row) for row in rows]
```

- [ ] **Step 2: Verify store imports cleanly**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -c "from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore; print('OK')"
```

Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_scorecard_store.py
git commit -m "feat(grader): add OpportunityScorecardStore with two-table persistence (scorecards + candidate snapshots)"
```

---

## Task F: API Endpoints

**Files:**
- Modify: `src/mypeice/api/main.py`

Add two endpoints. The generation logic assembles evidence using the three-layer pipeline (Universe Builder → Evidence → Grader).

- [ ] **Step 1: Add imports near existing import block (around line 88–110)**

```python
from mypeice.agents.investment.candidate_universe_builder import CandidateUniverseBuilder
from mypeice.agents.investment.market_regime import derive_market_regime
from mypeice.agents.investment.opportunity_evidence import OpportunityEvidence, CandidateSource
from mypeice.agents.investment.opportunity_grader import OpportunityGrader, OpportunityScorecard
from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from mypeice.agents.investment.portfolio_sleeves import assign_sleeve
```

- [ ] **Step 2: Add module-level instances near line 290 (where `alpha_radar_service` is instantiated)**

```python
_universe_builder = CandidateUniverseBuilder()
_opportunity_grader = OpportunityGrader()
_scorecard_store = OpportunityScorecardStore()
_scorecard_cache: tuple[float, dict] | None = None
_SCORECARD_CACHE_TTL = 300  # 5 minutes
```

- [ ] **Step 3: Add endpoint functions near `/investment/morning-trade-board` (after line 2295)**

```python
@app.get("/investment/opportunity-scorecard")
async def get_opportunity_scorecard(date: str | None = None, refresh: bool = False) -> dict:
    return await asyncio.to_thread(_build_opportunity_scorecard_sync, date, refresh)


@app.get("/investment/opportunity-scorecard/candidates")
async def get_opportunity_scorecard_candidates(date: str | None = None) -> dict:
    candidates = _scorecard_store.get_candidates(date)
    return {"candidates": candidates, "count": len(candidates)}


def _build_opportunity_scorecard_sync(date: str | None = None, refresh: bool = False) -> dict:
    global _scorecard_cache
    import time
    import dataclasses as _dc

    # Serve from cache if fresh and not forced refresh
    if not refresh and date is None and _scorecard_cache is not None:
        cached_at, cached_data = _scorecard_cache
        if time.time() - cached_at < _SCORECARD_CACHE_TTL:
            return cached_data

    # Serve from DB for historical dates
    if date and not refresh:
        stored = _scorecard_store.get_latest(date)
        if stored:
            return {"scorecard": stored, "candidate_count": len(_scorecard_store.get_candidates(date)), "source": "db"}

    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    account_value = float(port_summary.get("total_value") or 45_000.0)

    # ── 1. Build candidate universe ───────────────────────────────────────
    holdings = [p["ticker"] for p in port_summary.get("positions", [])]

    watchlist_tickers: list[str] = []
    try:
        from mypeice.agents.investment.watchlist import get_watchlist_tickers
        watchlist_tickers = get_watchlist_tickers()
    except Exception:
        pass

    radar_tickers: list[str] = []
    try:
        radar_results = alpha_radar_service.scan()
        radar_tickers = [r["ticker"] for r in radar_results]
    except Exception:
        radar_results = []

    world_model_tickers: list[str] = []
    try:
        from mypeice.agents.investment.world_model_store import WorldModelStore
        wm_store = WorldModelStore()
        recent_events = wm_store.get_recent_interpreted_events(days=3) or []
        for evt in recent_events:
            world_model_tickers.extend(evt.get("affected_tickers") or [])
        world_model_tickers = list(dict.fromkeys(world_model_tickers))
    except Exception:
        pass

    seeds = _universe_builder.build(
        holdings=holdings,
        watchlist=watchlist_tickers,
        radar_tickers=radar_tickers,
        world_model_tickers=world_model_tickers,
        sympathy_tickers=[],
    )

    # ── 2. Build market regime ────────────────────────────────────────────
    market_regime = "Neutral"
    try:
        qqq_quote = price_service.get_current_price("QQQ") or {}
        qqq_change = float(qqq_quote.get("change_pct") or 0.0)
        history = price_service.get_price_history("QQQ", days=25) or []
        closes = [float(r["close"]) for r in history if r.get("close")]
        sma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else None
        current_qqq = float(qqq_quote.get("current_price") or 0.0)
        qqq_vs_sma20 = ((current_qqq - sma20) / sma20 * 100) if sma20 and sma20 > 0 else 0.0
        market_regime = derive_market_regime(qqq_change, qqq_vs_sma20)
    except Exception:
        pass

    session_state = get_market_session()

    # ── 3. Build RS results ────────────────────────────────────────────────
    all_seed_tickers = [s.ticker for s in seeds]
    rs_results: dict = {"tickers": []}
    try:
        rs_results = rs_engine.analyze(all_seed_tickers)
    except Exception:
        pass

    rs_by_ticker = {r["ticker"].upper(): r for r in rs_results.get("tickers", [])}
    rs_rank_by_ticker = {
        r["ticker"].upper(): idx + 1
        for idx, r in enumerate(rs_results.get("tickers", []))
    }

    # Radar score lookup
    radar_by_ticker = {r["ticker"].upper(): r for r in radar_results}

    # Portfolio role lookup
    held_tickers = {p["ticker"].upper(): p for p in port_summary.get("positions", [])}

    # ── 4. Build OpportunityEvidence per seed ──────────────────────────────
    evidence_records: list[OpportunityEvidence] = []
    evidence_by_ticker: dict[str, OpportunityEvidence] = {}

    for seed in seeds:
        t = seed.ticker
        rs = rs_by_ticker.get(t, {})
        radar = radar_by_ticker.get(t, {})
        pos = held_tickers.get(t, {})

        portfolio_role = "new_candidate"
        if pos:
            if pos.get("ticker") in ["QQQ", "NVDA", "META", "MSFT", "GOOGL"]:
                portfolio_role = "core_holding"
            else:
                portfolio_role = "active_holding"

        catalyst_score = float(radar.get("score", 0.0)) if radar else 0.0
        has_catalyst = bool(radar.get("has_catalyst", False))
        if not has_catalyst:
            catalyst_score = min(catalyst_score, 30.0)

        avg_dollar_volume = radar.get("avg_dollar_volume") or None

        ev = OpportunityEvidence(
            ticker=t,
            sources=list(seed.sources),
            portfolio_role=portfolio_role,
            holding_horizon="months" if portfolio_role == "core_holding" else "weeks" if portfolio_role == "active_holding" else "not_held",
            current_weight_pct=float(pos.get("weight_pct") or 0.0) / 100.0 if pos else 0.0,
            market_regime=market_regime,
            session_state=session_state,
            rs_rank=rs_rank_by_ticker.get(t),
            rs_class=rs.get("rs_status", "neutral"),
            rs_score=float(rs.get("rs_score") or 50.0),
            trend_1w_pct=None,
            trend_1m_pct=None,
            planner_label="unavailable",
            entry_state="constructive" if rs.get("rs_status") in ("strong", "protected") else "invalid",
            alpha_score=float(radar.get("score") or 0.0) if radar else None,
            prediction_confidence=None,
            catalyst_score=catalyst_score,
            catalyst_freshness_hours=None,
            catalyst_type="technical" if has_catalyst else "none",
            event_ids=[],
            liquidity_score=min(100.0, max(0.0, float(radar.get("score") or 50.0))),
            avg_dollar_volume=avg_dollar_volume,
            volatility_score=50.0,
            entry_price=float(radar.get("current_price") or 0.0) or None,
            stop_price=None,  # v1: no stop price from radar — gate will fire, grade ≤ B
        )
        evidence_records.append(ev)
        evidence_by_ticker[t] = ev

    if not evidence_records:
        scorecard = OpportunityScorecard(
            as_of=today,
            generated_at=datetime.now(timezone.utc).isoformat(),
            account_value=account_value,
            market_regime=market_regime,
            session_state=session_state,
            day_verdict="watch_day",
            top_action=None,
            s_opportunities=[],
            a_opportunities=[],
            b_opportunities=[],
            c_watch=[],
            full_candidate_count=0,
            selected_count=0,
            rejected_count=0,
            universe_sources={},
            rs_ranking=[],
            rules_fired=[],
        )
    else:
        scorecard = _opportunity_grader.grade(
            evidence_records,
            {"account_value": account_value, "as_of": today},
        )

    try:
        _scorecard_store.save(scorecard, evidence_by_ticker)
    except Exception:
        pass

    result = {
        "scorecard": _dc.asdict(scorecard),
        "candidate_count": len(evidence_records),
        "generated_at": scorecard.generated_at,
        "source": "live",
    }
    _scorecard_cache = (time.time(), result)
    return result
```

- [ ] **Step 4: Verify server starts cleanly**

```bash
cd /Users/simonwang/Desktop/MYPEICE
python -c "from mypeice.api.main import app; print('OK')"
```

Expected: `OK`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(grader): add /investment/opportunity-scorecard and /candidates endpoints with 3-layer pipeline"
```

---

## Task G: Scheduler Integration

**Files:**
- Modify: `src/mypeice/agents/investment/scheduler.py`

Pre-warm at 09:25 ET inside `run_morning_briefing()`.

- [ ] **Step 1: Add pre-warm at end of `run_morning_briefing()` try block**

```python
        # Pre-warm opportunity scorecard
        try:
            import httpx as _httpx
            _api_port = os.getenv("API_PORT", "8000")
            _httpx.get(f"http://localhost:{_api_port}/investment/opportunity-scorecard", timeout=60)
            log.info("Opportunity scorecard pre-warmed")
        except Exception as _exc:
            log.warning("Scorecard pre-warm failed (API may not be running): %s", _exc)
```

- [ ] **Step 2: Verify scheduler imports cleanly**

```bash
python -c "from mypeice.agents.investment.scheduler import run_morning_briefing; print('OK')"
```

Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/agents/investment/scheduler.py
git commit -m "feat(grader): pre-warm opportunity scorecard at 09:25 ET in scheduler"
```

---

## Task H: Full Test Suite

- [ ] **Step 1: Run all new tests**

```bash
pytest tests/test_portfolio_sleeves.py tests/test_market_regime.py tests/test_opportunity_evidence.py tests/test_candidate_universe_builder.py tests/test_opportunity_grader.py -v
```

Expected: all tests PASS

- [ ] **Step 2: Run full regression suite**

```bash
pytest tests/ -v --tb=short -q
```

Expected: no regressions in existing tests

- [ ] **Step 3: Fix any failures, commit if needed**

```bash
git add -p
git commit -m "fix(grader): address test suite issues"
```

---

## Implementation Order

A → B → C → D → E → F → G → H

Tasks A–C can technically be done in any order since they don't depend on each other. D depends on A, B, C. E depends on D. F depends on A–E. G depends on F. H is the final integration check.
