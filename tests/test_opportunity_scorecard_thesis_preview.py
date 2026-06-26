from __future__ import annotations

from datetime import date

from mypeice.agents.investment.thesis_engine.models import (
    DataQuality,
    EventLayer,
    FundamentalsLayer,
    RegimeLayer,
    ThesisNarrative,
    ThesisScores,
    ThesisSnapshot,
)
from mypeice.api import main


class StubThesisEngine:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def build(self, ticker, *, as_of=None, candidate_row=None, persist=True):
        self.calls.append(
            {
                "ticker": ticker,
                "as_of": as_of,
                "candidate_row": candidate_row,
                "persist": persist,
            }
        )
        return ThesisSnapshot(
            thesis_id=f"thesis-{ticker}-{as_of}",
            ticker=ticker,
            as_of=date.fromisoformat(as_of),
            data_quality=DataQuality(),
            fundamentals=FundamentalsLayer(
                revenue_growth_ttm=22.0,
                eps_growth_ttm=18.0,
                gross_margin=71.0,
                fcf_margin=30.0,
                debt_ratio=0.2,
            ),
            events=EventLayer(persisted_event_ids=["evt-1", "evt-2"]),
            regime=RegimeLayer(regime="Risk On"),
            scores=ThesisScores(
                growth=80,
                profitability=82,
                risk=74,
                valuation=68,
                expectation=50,
                event=76,
                regime=80,
            ),
            thesis=ThesisNarrative(
                bull_case="Growth and event context support a probe.",
                bear_case="Valuation can compress if regime weakens.",
                contradiction_flags=["valuation_risk"],
                composite_score=78.4,
                confidence=0.72,
                recommendation="probe",
                conviction=0.68,
            ),
        )


def test_opportunity_scorecard_candidates_receive_thesis_preview(monkeypatch) -> None:
    engine = StubThesisEngine()
    monkeypatch.setattr(main, "_thesis_engine", engine)
    scorecard = {
        "as_of": "2026-06-06",
        "s_opportunities": [],
        "a_opportunities": [
            {
                "ticker": "NVDA",
                "grade": "A",
                "action": "probe",
                "alpha_score": 74,
                "sector": "Semiconductors",
            }
        ],
        "b_opportunities": [],
        "c_watch": [],
    }

    enriched = main._attach_thesis_previews_to_scorecard_dict(scorecard)
    row = enriched["a_opportunities"][0]

    assert row["thesis_id"] == "thesis-NVDA-2026-06-06"
    assert row["thesis_score"] == 78.4
    assert row["thesis_confidence"] == 0.72
    assert row["thesis_preview"]["fundamentals"]["gross_margin"] == 71.0
    assert row["thesis_preview"]["event_ids"] == ["evt-1", "evt-2"]
    assert row["thesis_preview"]["bull_case"].startswith("Growth")
    assert row["thesis_preview"]["bear_case"].startswith("Valuation")
    assert row["thesis_preview"]["contradiction_flags"] == ["valuation_risk"]
    assert row["thesis_preview"]["recommendation"] == "probe"
    assert engine.calls[0]["persist"] is True
