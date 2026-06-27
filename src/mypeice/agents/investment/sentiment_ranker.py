from __future__ import annotations

from mypeice.agents.investment.sentiment_models import (
    CatalystSignal,
    PremarketRank,
    SentimentDivergenceResult,
)


class PremarketRanker:
    """Layer 4 — ranks divergence candidates by composite score.

    Run at 09:15 ET. Composite = 50% normalized emotion_gap + 50% normalized
    catalyst_score. Returns top-N ranked as PremarketRank list.
    """

    def rank(
        self,
        divergences: list[SentimentDivergenceResult],
        catalysts: list[CatalystSignal],
        top_n: int = 5,
    ) -> list[PremarketRank]:
        cat_by_ticker = {c.ticker: c for c in catalysts}
        scored: list[tuple[float, SentimentDivergenceResult]] = []
        for div in divergences:
            cat = cat_by_ticker.get(div.ticker)
            composite = _composite_score(div.emotion_gap, cat.catalyst_score if cat else 0)
            scored.append((composite, div))

        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:top_n]

        result = []
        for rank_num, (composite, div) in enumerate(top, start=1):
            cat = cat_by_ticker.get(div.ticker)
            result.append(PremarketRank(
                ticker=div.ticker,
                as_of=div.as_of,
                rank=rank_num,
                composite_score=round(composite, 4),
                emotion_gap=div.emotion_gap,
                catalyst_score=cat.catalyst_score if cat else 0,
                direction=div.direction,
            ))
        return result


def _composite_score(emotion_gap: float, catalyst_score: int) -> float:
    # emotion_gap is roughly -100..100; normalize to 0..1
    gap_norm = (emotion_gap + 100.0) / 200.0
    cat_norm = catalyst_score / 100.0
    return max(0.0, min(1.0, 0.5 * gap_norm + 0.5 * cat_norm))
