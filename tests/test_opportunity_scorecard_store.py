from __future__ import annotations

from dataclasses import replace

from mypeice.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence
from mypeice.agents.investment.opportunity_grader import OpportunityGrader
from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from mypeice.agents.investment.storage import InvestmentStore


def _source() -> CandidateSource:
    return CandidateSource(source="alpha_radar", reason="test", confidence=0.7)


def _evidence(ticker: str, alpha_score: float) -> OpportunityEvidence:
    return OpportunityEvidence(
        ticker=ticker,
        sources=[_source()],
        portfolio_role="new_candidate",
        holding_horizon="not_held",
        current_weight_pct=0.0,
        market_regime="Neutral",
        session_state="regular_intraday",
        rs_rank=3,
        rs_class="neutral",
        rs_score=55.0,
        trend_1w_pct=2.0,
        trend_1m_pct=4.0,
        planner_label="unavailable",
        entry_state="probe",
        alpha_score=alpha_score,
        prediction_confidence=70.0,
        catalyst_score=alpha_score,
        catalyst_freshness_hours=2.0,
        catalyst_type="technical",
        event_ids=[],
        liquidity_score=70.0,
        avg_dollar_volume=50_000_000.0,
        volatility_score=60.0,
        entry_price=10.0,
        stop_price=9.5,
    )


def test_get_candidates_returns_latest_scorecard_run_only(tmp_path) -> None:
    store = OpportunityScorecardStore(InvestmentStore(db_path=tmp_path / "opp.sqlite3"))
    grader = OpportunityGrader()

    first_ev = _evidence("OLD", 65.0)
    first = grader.grade([first_ev], {"account_value": 10_000.0, "as_of": "2026-06-05"})
    store.save(first, {"OLD": first_ev})

    second_ev = _evidence("NEW", 70.0)
    second = grader.grade([second_ev], {"account_value": 10_000.0, "as_of": "2026-06-05"})
    second = replace(second, generated_at="2026-06-05T15:00:00+00:00")
    store.save(second, {"NEW": second_ev})

    rows = store.get_candidates("2026-06-05")
    assert [row["ticker"] for row in rows] == ["NEW"]


def test_get_recent_scorecards_returns_full_scorecard_json(tmp_path) -> None:
    store = OpportunityScorecardStore(InvestmentStore(db_path=tmp_path / "opp.sqlite3"))
    grader = OpportunityGrader()

    first_ev = _evidence("OLD", 65.0)
    first = grader.grade([first_ev], {"account_value": 10_000.0, "as_of": "2026-06-05"})
    store.save(first, {"OLD": first_ev})

    second_ev = _evidence("NEW", 70.0)
    second = grader.grade([second_ev], {"account_value": 10_000.0, "as_of": "2026-06-05"})
    store.save(second, {"NEW": second_ev})

    scorecards = store.get_recent_scorecards(limit=2)
    assert [sc["rs_ranking"][0]["ticker"] for sc in scorecards] == ["NEW", "OLD"]
