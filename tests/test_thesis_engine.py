from __future__ import annotations

import json

from mypeice.agents.investment.thesis_engine.fuser import fuse_thesis
from mypeice.agents.investment.thesis_engine.models import (
    DataQuality,
    FundamentalsLayer,
    RegimeLayer,
    SourceRef,
    ThesisScores,
)
from mypeice.agents.investment.sec_fundamentals_adapter import SecFundamentalsResult
from mypeice.agents.investment.thesis_engine.service import ThesisEngine
from mypeice.agents.investment.thesis_engine.store import ThesisStore


class StubWorldModelContext:
    def ticker_context(self, ticker: str, *, as_of: str, days_back: int = 7, **kwargs):
        assert ticker == "NVDA"
        assert as_of == "2026-06-06"
        return {
            "ticker": ticker,
            "as_of": as_of,
            "recent_events": [
                {
                    "id": "evt-1",
                    "event_type": "earnings",
                    "event_subtype": "ai_demand",
                    "affected_tickers": ["NVDA", "AVGO"],
                    "direction": "bullish",
                    "confidence": "high",
                    "market_channel": "AI",
                    "time_horizon": "1w",
                    "source_title": "NVDA demand read-through",
                }
            ],
            "memory_signal": {"stance": "use_recent_events"},
        }


class StubFundamentalsAdapter:
    def fetch(self, ticker: str, *, as_of: str | None = None):
        assert ticker == "NVDA"
        assert as_of == "2026-06-06"
        return SecFundamentalsResult(
            ticker="NVDA",
            cik="0001045810",
            fundamentals=FundamentalsLayer(
                revenue_growth_ttm=25.0,
                eps_growth_ttm=20.0,
                gross_margin=62.0,
                fcf_margin=25.0,
                debt_ratio=0.2,
            ),
            source_refs=[
                SourceRef(
                    source_type="sec.companyfacts",
                    source_id="CIK0001045810",
                    confidence=0.86,
                )
            ],
            missing_fields=["fundamentals.pe", "fundamentals.peg"],
            source_confidence=0.86,
            freshness_score=0.82,
            raw={"cik": "0001045810"},
        )


def test_fuser_caps_low_quality_buy_signal() -> None:
    thesis = fuse_thesis(
        "NVDA",
        ThesisScores(
            growth=90,
            profitability=90,
            risk=82,
            valuation=74,
            expectation=70,
            event=80,
            regime=80,
        ),
        DataQuality(
            freshness_score=0.45,
            source_confidence=0.48,
            missing_fields=["fundamentals.pe"],
        ),
        RegimeLayer(regime="Risk On", regime_strength=0.8),
        has_persisted_events=True,
        portfolio_role="active_profit",
    )

    assert thesis.composite_score <= 68
    assert thesis.recommendation == "watch"
    assert "data_quality_caps_recommendation" in thesis.contradiction_flags


def test_thesis_engine_builds_and_persists_snapshot_from_candidate_evidence(tmp_path) -> None:
    store = ThesisStore(tmp_path / "advice.sqlite3")
    engine = ThesisEngine(
        world_model_context_provider=StubWorldModelContext(),
        fundamentals_adapter=StubFundamentalsAdapter(),
        store=store,
    )
    candidate_row = {
        "id": "candidate-1",
        "ticker": "NVDA",
        "selected": 1,
        "grade": "A",
        "action": "probe",
        "score_json": json.dumps({"sector": "Semiconductors", "alpha_score": 72.0}),
        "evidence_json": json.dumps(
            {
                "ticker": "NVDA",
                "sources": [
                    {
                        "source": "world_model",
                        "reason": "world model interpreted event",
                        "confidence": 0.7,
                    }
                ],
                "portfolio_role": "new_candidate",
                "holding_horizon": "not_held",
                "market_regime": "Risk On",
                "session_state": "regular_intraday",
                "volatility_score": 65.0,
                "liquidity_score": 80.0,
                "sector_flow_score": 72.0,
            }
        ),
    }

    snapshot = engine.build(
        "NVDA",
        as_of="2026-06-06",
        candidate_row=candidate_row,
        persist=True,
    )

    assert snapshot.ticker == "NVDA"
    assert snapshot.fundamentals.revenue_growth_ttm == 25.0
    assert snapshot.fundamentals.gross_margin == 62.0
    assert snapshot.events.persisted_event_ids == ["evt-1"]
    assert any(ref.source_type == "sec.companyfacts" for ref in snapshot.source_refs)
    assert snapshot.candidate_source[0].source_type == "world_model"
    assert snapshot.thesis.recommendation in {"probe", "watch", "buy"}
    stored = store.get(snapshot.thesis_id)
    assert stored is not None
    assert stored["events"]["persisted_event_ids"] == ["evt-1"]
