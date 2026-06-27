from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_ranker import PremarketRanker
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, SentimentDivergenceResult,
)

AS_OF = "2026-06-02"


def _div(ticker: str, emotion_gap: float, direction: str = "long_setup",
         catalyst_score: int = 50) -> SentimentDivergenceResult:
    return SentimentDivergenceResult(
        ticker=ticker, as_of=AS_OF,
        sentiment_score=float(catalyst_score),
        price_reaction_score=float(catalyst_score) - emotion_gap,
        emotion_gap=emotion_gap,
        direction=direction,
    )


def _cat(ticker: str, score: int = 50) -> CatalystSignal:
    return CatalystSignal(
        ticker=ticker, as_of=AS_OF, catalyst_score=score,
        reason="test", news_intensity=1, analyst_intensity=1,
        earnings_surprise_prob=0, social_activity_spike=0,
    )


ranker = PremarketRanker()


def test_rank_returns_top_5():
    divs = [_div(f"T{i}", float(i * 5)) for i in range(10)]
    cats = [_cat(f"T{i}", score=50) for i in range(10)]
    ranked = ranker.rank(divs, cats, top_n=5)
    assert len(ranked) == 5


def test_rank_order_descending_by_composite():
    divs = [
        _div("HIGH", emotion_gap=60, direction="long_setup"),
        _div("LOW", emotion_gap=5, direction="neutral"),
        _div("MED", emotion_gap=30, direction="long_setup"),
    ]
    cats = [_cat("HIGH", 80), _cat("LOW", 20), _cat("MED", 50)]
    ranked = ranker.rank(divs, cats, top_n=3)
    tickers = [r.ticker for r in ranked]
    assert tickers.index("HIGH") < tickers.index("MED")
    assert tickers.index("MED") < tickers.index("LOW")


def test_rank_assigns_sequential_rank_numbers():
    divs = [_div(f"T{i}", float(i * 10)) for i in range(3)]
    cats = [_cat(f"T{i}") for i in range(3)]
    ranked = ranker.rank(divs, cats, top_n=3)
    assert [r.rank for r in ranked] == [1, 2, 3]


def test_rank_fewer_candidates_than_top_n():
    divs = [_div("ONLY", emotion_gap=40)]
    cats = [_cat("ONLY", 60)]
    ranked = ranker.rank(divs, cats, top_n=5)
    assert len(ranked) == 1
    assert ranked[0].rank == 1


def test_rank_composite_score_bounded_0_1():
    divs = [_div("BIG", emotion_gap=100, direction="long_setup")]
    cats = [_cat("BIG", 100)]
    ranked = ranker.rank(divs, cats, top_n=1)
    assert 0.0 <= ranked[0].composite_score <= 1.0


def test_rank_propagates_direction_and_gap():
    divs = [_div("ARM", emotion_gap=45, direction="long_setup")]
    cats = [_cat("ARM", 70)]
    ranked = ranker.rank(divs, cats, top_n=1)
    assert ranked[0].direction == "long_setup"
    assert ranked[0].emotion_gap == 45.0
    assert ranked[0].catalyst_score == 70
