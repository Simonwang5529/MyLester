from __future__ import annotations

from mypeice.agents.investment.sentiment_models import CatalystSignal, SentimentDivergenceResult

_LONG_SETUP_THRESHOLD = 20.0
_FADE_SETUP_THRESHOLD = -20.0


class SentimentDivergenceAgent:
    """Layer 3 — measures mismatch between narrative and price.

    Pure logic, no I/O. Caller provides premarket price action primitives.
    sentiment_score proxies from catalyst_score (no live social API).
    price_reaction_score is a weighted sum of premarket move, volume, gap, sector.
    emotion_gap = sentiment_score - price_reaction_score.
    """

    def analyze(
        self,
        catalyst: CatalystSignal,
        premarket_return_pct: float,
        relative_volume: float,
        gap_size_pct: float,
        sector_return_pct: float = 0.0,
    ) -> SentimentDivergenceResult:
        sentiment_score = float(catalyst.catalyst_score)
        price_reaction_score = _compute_price_reaction(
            premarket_return_pct, relative_volume, gap_size_pct, sector_return_pct,
        )
        emotion_gap = sentiment_score - price_reaction_score
        direction = _classify_direction(emotion_gap)
        return SentimentDivergenceResult(
            ticker=catalyst.ticker,
            as_of=catalyst.as_of,
            sentiment_score=round(sentiment_score, 2),
            price_reaction_score=round(price_reaction_score, 2),
            emotion_gap=round(emotion_gap, 2),
            direction=direction,
        )


def _compute_price_reaction(
    premarket_return_pct: float,
    relative_volume: float,
    gap_size_pct: float,
    sector_return_pct: float,
) -> float:
    # Up to 40 pts: size of the premarket move (caps at ±10%)
    move_pts = min(40.0, abs(premarket_return_pct) * 400)
    # Up to 30 pts: volume surge above baseline (3x → 30 pts)
    vol_pts = min(30.0, max(0.0, relative_volume - 1.0) * 15)
    # Up to 20 pts: gap size from prior close (10% gap → 20 pts)
    gap_pts = min(20.0, gap_size_pct * 200)
    # Up to 10 pts: sector momentum proxy (2% sector → 10 pts)
    sector_pts = min(10.0, abs(sector_return_pct) * 500)
    return min(100.0, move_pts + vol_pts + gap_pts + sector_pts)


def _classify_direction(emotion_gap: float) -> str:
    if emotion_gap > _LONG_SETUP_THRESHOLD:
        return "long_setup"
    if emotion_gap < _FADE_SETUP_THRESHOLD:
        return "fade_setup"
    return "neutral"
