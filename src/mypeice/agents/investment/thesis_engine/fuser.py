from __future__ import annotations

from mypeice.agents.investment.thesis_engine.models import (
    DataQuality,
    RegimeLayer,
    ThesisNarrative,
    ThesisScores,
)
from mypeice.agents.investment.thesis_engine.scorers import clamp


def fuse_thesis(
    ticker: str,
    scores: ThesisScores,
    data_quality: DataQuality,
    regime: RegimeLayer,
    *,
    has_persisted_events: bool,
    portfolio_role: str,
) -> ThesisNarrative:
    composite = (
        0.28 * scores.growth
        + 0.20 * scores.profitability
        + 0.18 * scores.risk
        + 0.14 * scores.valuation
        + 0.12 * scores.expectation
        + 0.08 * scores.event
        + 0.10 * scores.regime
    )
    flags: list[str] = []

    if scores.event > 55 and not has_persisted_events:
        composite -= 4.0
        flags.append("event_score_without_persisted_world_model_event")

    regime_label = str(regime.regime or "").lower()
    if "risk off" in regime_label or "risk_off" in regime_label:
        if scores.risk < 58 or scores.valuation < 55:
            composite = min(composite, 72.0)
            flags.append("risk_off_caps_high_risk_or_expensive_name")
        if portfolio_role == "active_profit":
            flags.append("risk_off_prefers_probe_or_watch_over_full_entry")

    if data_quality.freshness_score < 0.60 or data_quality.source_confidence < 0.55:
        composite = min(composite, 68.0)
        flags.append("data_quality_caps_recommendation")

    confidence = clamp(
        100.0 * (0.55 * data_quality.source_confidence + 0.45 * data_quality.freshness_score),
        0.0,
        100.0,
    ) / 100.0
    confidence = round(confidence, 3)
    composite = round(clamp(composite), 2)
    recommendation = _recommendation(composite, confidence, flags)
    conviction = round(clamp((composite - 45.0) / 45.0 * confidence, 0.0, 1.0), 3)

    return ThesisNarrative(
        bull_case=_bull_case(ticker, scores, has_persisted_events),
        bear_case=_bear_case(scores, data_quality, regime),
        contradiction_flags=flags,
        most_dangerous_scenario=_dangerous_scenario(scores, regime),
        composite_score=composite,
        confidence=confidence,
        recommendation=recommendation,
        conviction=conviction,
    )


def _recommendation(score: float, confidence: float, flags: list[str]) -> str:
    if score >= 78 and confidence >= 0.72 and "data_quality_caps_recommendation" not in flags:
        return "buy"
    if score >= 64 and confidence >= 0.52:
        return "probe"
    if score <= 38:
        return "avoid"
    return "watch"


def _bull_case(ticker: str, scores: ThesisScores, has_persisted_events: bool) -> str:
    drivers: list[str] = []
    if scores.growth >= 65:
        drivers.append("growth quality is above the current candidate baseline")
    if scores.profitability >= 65:
        drivers.append("profitability supports the setup")
    if scores.regime >= 65:
        drivers.append("market regime is constructive")
    if has_persisted_events and scores.event >= 55:
        drivers.append("persisted world-model events add a catalyst")
    if not drivers:
        drivers.append("the setup is mostly neutral and needs stronger confirmation")
    return f"{ticker} bull case: " + "; ".join(drivers) + "."


def _bear_case(scores: ThesisScores, data_quality: DataQuality, regime: RegimeLayer) -> str:
    risks: list[str] = []
    if scores.valuation < 55:
        risks.append("valuation does not give much margin for error")
    if scores.risk < 55:
        risks.append("risk/liquidity inputs are not strong enough for aggressive sizing")
    if "risk off" in str(regime.regime or "").lower():
        risks.append("macro regime can compress high-beta setups quickly")
    if data_quality.missing_fields:
        risks.append("important data fields are missing")
    if not risks:
        risks.append("the main risk is ordinary thesis decay without a fresh confirming catalyst")
    return "; ".join(risks) + "."


def _dangerous_scenario(scores: ThesisScores, regime: RegimeLayer) -> str:
    if "risk off" in str(regime.regime or "").lower():
        return "Risk-off broad tape plus weak follow-through turns the setup into a liquidity exit."
    if scores.event >= 65 and scores.expectation < 55:
        return "Catalyst enthusiasm fades because expectations were already priced in."
    if scores.valuation < 50:
        return "Multiple compression overwhelms otherwise decent operating evidence."
    return "The name stalls while stronger candidates absorb active-profit capital."
