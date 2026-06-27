from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_divergence import SentimentDivergenceAgent
from mypeice.agents.investment.sentiment_models import CatalystSignal

AS_OF = "2026-06-02"


def _catalyst(ticker: str = "TSLA", score: int = 75) -> CatalystSignal:
    return CatalystSignal(
        ticker=ticker, as_of=AS_OF,
        catalyst_score=score, reason="test",
        news_intensity=2, analyst_intensity=2,
        earnings_surprise_prob=1, social_activity_spike=1,
    )


agent = SentimentDivergenceAgent()


def test_long_setup_when_sentiment_much_higher_than_price():
    # High catalyst score, small premarket move → narrative stronger than price
    result = agent.analyze(
        catalyst=_catalyst(score=80),
        premarket_return_pct=0.005,   # +0.5% premarket — tiny
        relative_volume=1.1,
        gap_size_pct=0.005,
        sector_return_pct=0.002,
    )
    assert result.direction == "long_setup"
    assert result.emotion_gap > 20


def test_fade_setup_when_price_already_exploded():
    # Modest catalyst, large premarket surge → price overreacted
    result = agent.analyze(
        catalyst=_catalyst(score=30),
        premarket_return_pct=0.12,    # +12% premarket
        relative_volume=4.0,
        gap_size_pct=0.12,
        sector_return_pct=0.01,
    )
    assert result.direction == "fade_setup"
    assert result.emotion_gap < -20


def test_neutral_when_balanced():
    result = agent.analyze(
        catalyst=_catalyst(score=50),
        premarket_return_pct=0.03,
        relative_volume=2.0,
        gap_size_pct=0.03,
        sector_return_pct=0.005,
    )
    assert result.direction == "neutral"
    assert -20 <= result.emotion_gap <= 20


def test_emotion_gap_formula():
    result = agent.analyze(
        catalyst=_catalyst(score=60),
        premarket_return_pct=0.02,
        relative_volume=1.5,
        gap_size_pct=0.02,
        sector_return_pct=0.003,
    )
    assert result.emotion_gap == pytest.approx(
        result.sentiment_score - result.price_reaction_score, abs=0.01
    )


def test_scores_bounded_0_to_100():
    result = agent.analyze(
        catalyst=_catalyst(score=100),
        premarket_return_pct=0.30,
        relative_volume=10.0,
        gap_size_pct=0.30,
        sector_return_pct=0.05,
    )
    assert 0 <= result.sentiment_score <= 100
    assert 0 <= result.price_reaction_score <= 100


def test_ticker_and_date_propagated():
    result = agent.analyze(
        catalyst=_catalyst(ticker="CRDO", score=70),
        premarket_return_pct=0.01,
        relative_volume=1.2,
        gap_size_pct=0.01,
        sector_return_pct=0.001,
    )
    assert result.ticker == "CRDO"
    assert result.as_of == AS_OF
