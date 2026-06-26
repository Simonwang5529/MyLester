from __future__ import annotations

import math
from typing import Any

from mypeice.agents.investment.thesis_engine.models import (
    EventLayer,
    ExpectationLayer,
    FundamentalsLayer,
    RegimeLayer,
    ThesisScores,
)


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    if math.isnan(value) or math.isinf(value):
        return low
    return max(low, min(high, value))


def score_growth(fundamentals: FundamentalsLayer) -> float:
    revenue = _growth_component(fundamentals.revenue_growth_ttm)
    eps = _growth_component(fundamentals.eps_growth_ttm)
    fcf = _growth_component(fundamentals.fcf_growth_ttm)
    return round(0.40 * revenue + 0.35 * eps + 0.25 * fcf, 2)


def score_profitability(fundamentals: FundamentalsLayer) -> float:
    gross = _margin_component(fundamentals.gross_margin, good=70.0)
    fcf = _margin_component(fundamentals.fcf_margin, good=30.0)
    growth_quality = _growth_component(fundamentals.fcf_growth_ttm)
    return round(0.45 * gross + 0.40 * fcf + 0.15 * growth_quality, 2)


def score_risk(
    fundamentals: FundamentalsLayer,
    *,
    volatility_score: float | None = None,
    liquidity_score: float | None = None,
    current_weight_pct: float | None = None,
) -> float:
    debt_penalty = 0.0
    if fundamentals.debt_ratio is not None:
        debt_penalty = clamp(float(fundamentals.debt_ratio) * 45.0, 0.0, 35.0)
    vol = clamp(volatility_score if volatility_score is not None else 50.0)
    liquidity = clamp(liquidity_score if liquidity_score is not None else 50.0)
    concentration_penalty = clamp(((current_weight_pct or 0.0) - 0.12) * 150.0, 0.0, 20.0)
    base = 70.0 - debt_penalty - concentration_penalty
    return round(clamp(0.55 * base + 0.30 * vol + 0.15 * liquidity), 2)


def score_valuation(fundamentals: FundamentalsLayer) -> float:
    pe = _inverse_multiple_component(fundamentals.pe, fair=30.0)
    peg = _inverse_multiple_component(fundamentals.peg, fair=1.5)
    growth_match = _valuation_growth_match(fundamentals)
    return round(0.45 * pe + 0.35 * peg + 0.20 * growth_match, 2)


def score_expectation(expectation: ExpectationLayer) -> float:
    rev = _surprise_component(expectation.rev_surprise_pct)
    eps = _surprise_component(expectation.eps_surprise_pct)
    if expectation.rev_surprise_pct is None and expectation.eps_surprise_pct is None:
        return 45.0 if expectation.surprise_confidence <= 0.0 else 50.0
    decay = _recency_decay(expectation.recency_days, half_life_days=45)
    confidence = max(0.25, expectation.surprise_confidence)
    return round(clamp((0.45 * rev + 0.55 * eps) * decay * confidence + 50.0 * (1 - confidence)), 2)


def score_event(events: EventLayer) -> float:
    if not events.top_events:
        return 45.0
    total = 0.0
    weight = 0.0
    for event in events.top_events:
        direction_weight = 1.0
        if str(event.direction).lower() in {"bearish", "negative"}:
            direction_weight = -1.0
        elif str(event.direction).lower() in {"mixed", "neutral"}:
            direction_weight = 0.25
        decay = _recency_decay(None, half_life_days=max(1, event.decay_days))
        contribution = 50.0 + direction_weight * 50.0 * event.confidence * event.relevance * decay
        total += clamp(contribution)
        weight += 1.0
    return round(total / max(1.0, weight), 2)


def score_regime(regime: RegimeLayer, *, sector_flow_score: float | None = None) -> float:
    label = str(regime.regime or "").lower()
    if "risk on" in label or "risk_on" in label:
        base = 72.0
    elif "risk off" in label or "risk_off" in label:
        base = 34.0
    else:
        base = 55.0
    strength_adjustment = (regime.regime_strength - 0.5) * 24.0
    sector_adjustment = ((sector_flow_score or 50.0) - 50.0) * 0.25
    return round(clamp(base + strength_adjustment + sector_adjustment), 2)


def score_snapshot_layers(
    fundamentals: FundamentalsLayer,
    expectation: ExpectationLayer,
    events: EventLayer,
    regime: RegimeLayer,
    *,
    evidence: dict[str, Any] | None = None,
) -> ThesisScores:
    evidence = evidence or {}
    return ThesisScores(
        growth=score_growth(fundamentals),
        profitability=score_profitability(fundamentals),
        risk=score_risk(
            fundamentals,
            volatility_score=_to_float(evidence.get("volatility_score")),
            liquidity_score=_to_float(evidence.get("liquidity_score")),
            current_weight_pct=_to_float(evidence.get("current_weight_pct")),
        ),
        valuation=score_valuation(fundamentals),
        expectation=score_expectation(expectation),
        event=score_event(events),
        regime=score_regime(regime, sector_flow_score=_to_float(evidence.get("sector_flow_score"))),
    )


def _growth_component(value: float | None) -> float:
    if value is None:
        return 50.0
    return clamp(50.0 + float(value) * 1.2)


def _margin_component(value: float | None, *, good: float) -> float:
    if value is None:
        return 50.0
    return clamp(50.0 + (float(value) - good * 0.5) * (50.0 / max(good * 0.8, 1.0)))


def _inverse_multiple_component(value: float | None, *, fair: float) -> float:
    if value is None or value <= 0:
        return 50.0
    return clamp(70.0 - ((float(value) - fair) / max(fair, 1.0)) * 35.0)


def _valuation_growth_match(fundamentals: FundamentalsLayer) -> float:
    growth = max(
        fundamentals.revenue_growth_ttm or 0.0,
        fundamentals.eps_growth_ttm or 0.0,
        fundamentals.fcf_growth_ttm or 0.0,
    )
    pe = fundamentals.pe
    if pe is None or pe <= 0 or growth <= 0:
        return 50.0
    return clamp(65.0 + (growth / pe - 0.5) * 40.0)


def _surprise_component(value: float | None) -> float:
    if value is None:
        return 50.0
    return clamp(50.0 + float(value) * 4.0)


def _recency_decay(days: int | None, *, half_life_days: int) -> float:
    if days is None:
        return 1.0
    return float(0.5 ** (max(0, days) / max(1, half_life_days)))


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
