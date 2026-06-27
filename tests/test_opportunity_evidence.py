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
