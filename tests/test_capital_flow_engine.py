from __future__ import annotations

from typing import Any

from mypeice.agents.investment.capital_flow_engine import (
    CapitalFlowEngine,
    apply_event_reaction,
)


class StubPriceService:
    def __init__(self, rows_by_ticker: dict[str, list[dict[str, Any]]]) -> None:
        self.rows_by_ticker = rows_by_ticker

    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]:
        return self.rows_by_ticker[str(ticker).upper()]


def test_capital_flow_scores_relative_strength_and_volume_expansion() -> None:
    svc = StubPriceService({
        "QQQ": _rows([100 + i * 0.25 for i in range(30)]),
        "CRDO": _rows(
            [100 + i * 1.0 for i in range(29)] + [134],
            volumes=[1_000_000] * 29 + [2_500_000],
        ),
        "ALAB": _rows(
            [100 + i * 0.8 for i in range(30)],
            volumes=[1_000_000] * 29 + [2_000_000],
        ),
    })

    result = CapitalFlowEngine(svc).analyze_many(["CRDO", "ALAB"], as_of="2026-06-03")

    crdo = result["CRDO"]
    assert crdo["score"] >= 75
    assert crdo["verdict"] == "accumulation"
    assert crdo["relative_strength_20d"] > 0
    assert crdo["volume_state"] == "expanding_up"
    assert crdo["accumulation_distribution_state"] in {"accumulation", "constructive"}
    assert crdo["theme_rotation"].startswith("ai_infrastructure")
    assert set(crdo["factors"]) == {
        "relative_strength",
        "relative_volume",
        "accumulation_distribution",
        "expectation_reaction",
        "sector_rotation",
    }
    assert crdo["factors"]["relative_strength"]["weight"] == 0.30
    assert crdo["factors"]["relative_volume"]["weight"] == 0.20
    assert crdo["factors"]["accumulation_distribution"]["weight"] == 0.20
    assert crdo["factors"]["expectation_reaction"]["weight"] == 0.20
    assert crdo["factors"]["sector_rotation"]["weight"] == 0.10


def test_event_reaction_penalizes_bullish_event_rejected_by_price() -> None:
    flow = {
        "score": 80.0,
        "verdict": "accumulation",
        "volume_state": "normal",
        "components": {
            "relative_strength": 80.0,
            "relative_volume": 70.0,
            "volume_confirmation": 70.0,
            "accumulation_distribution": 75.0,
            "expectation_reaction": 50.0,
            "sector_rotation": 70.0,
            "theme_rotation": 70.0,
            "event_reaction": 50.0,
        },
        "factors": {
            "expectation_reaction": {"score": 50.0, "weight": 0.20, "label": "event reaction"},
        },
        "reasoning": [],
    }

    result = apply_event_reaction(
        flow,
        market_interpretation={
            "surprise_profile": "positive_fundamental_negative_price_reaction",
        },
        events=[{"direction": "bullish"}],
    )

    assert result["event_reaction"] == "bullish_event_rejected_by_price"
    assert result["event_reaction_score"] == 20.0
    assert result["event_reaction_hard_block"] is True
    assert result["factors"]["expectation_reaction"]["score"] == 20.0
    assert result["score"] < flow["score"]


def _rows(
    closes: list[float],
    *,
    volumes: list[int] | None = None,
) -> list[dict[str, Any]]:
    vols = volumes or [1_000_000] * len(closes)
    return [
        {
            "date": f"2026-05-{(idx % 28) + 1:02d}",
            "open": close * 0.99,
            "high": close * 1.01,
            "low": close * 0.98,
            "close": close,
            "volume": vols[idx],
        }
        for idx, close in enumerate(closes)
    ]
