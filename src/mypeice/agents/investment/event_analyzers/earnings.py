from __future__ import annotations

from typing import Any

from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


class EarningsAnalyzer(GenericEventAnalyzer):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        base = super().analyze(event, context)
        text = _event_text(event)
        reaction = str(context.get("price_reaction") or event.get("price_reaction") or "").lower()
        expectation_level = _expectation_level(text, context)
        fundamental_quality = _fundamental_quality(text)
        reaction_type = _reaction_type(text, reaction)
        source_quality = _source_trade_quality(expectation_level, reaction_type)
        sympathy = _sympathy_watchlist(event, context)
        base.update(
            {
                "event_type": "earnings_report" if base["event_type"] == "earnings" else base["event_type"],
                "fact_change": _fact_change(text),
                "expectation_context": f"expectation_level={expectation_level}",
                "fundamental_quality": fundamental_quality,
                "expectation_level": expectation_level,
                "surprise_quality": _surprise_quality(fundamental_quality, expectation_level),
                "reaction_type": reaction_type,
                "source_trade_quality": source_quality,
                "sympathy_watchlist": sympathy,
                "decision_hint": _decision_hint(source_quality, sympathy),
                "market_interpretation": _market_interpretation(
                    fundamental_quality,
                    expectation_level,
                    reaction_type,
                ),
                "money_type": "sympathy_rotation" if sympathy else "event_catalyst",
                "trade_quality": source_quality,
                "time_horizon": "intraday_to_1-2d",
                "invalidators": [
                    "Source ticker reclaims VWAP/open with volume.",
                    "AI infrastructure or relevant peer group fails to confirm.",
                    "Broad market turns risk-off before confirmation.",
                ],
                "confidence": max(float(base.get("confidence") or 0.0), 0.62),
            }
        )
        return base


def _event_text(event: dict[str, Any]) -> str:
    return " ".join(str(event.get(key) or "") for key in ("title", "summary", "raw_text")).lower()


def _fact_change(text: str) -> str:
    positives = []
    if "beat" in text or "beats" in text:
        positives.append("reported above-expectation earnings")
    if "guidance" in text or "raise" in text or "raises" in text:
        positives.append("updated guidance")
    if "ai" in text or "data center" in text:
        positives.append("reinforced AI/data-center demand")
    return "; ".join(positives) or "earnings event changed the near-term fact pattern"


def _expectation_level(text: str, context: dict[str, Any]) -> str:
    explicit = str(context.get("expectation_level") or "").lower()
    if explicit in {"low", "normal", "high", "extreme"}:
        return explicit
    if any(term in text for term in ("priced in", "crowded", "high expectations", "extreme expectation")):
        return "extreme"
    if any(term in text for term in ("run-up", "rally into earnings", "strong setup")):
        return "high"
    return "unknown"


def _fundamental_quality(text: str) -> str:
    positive_hits = sum(term in text for term in ("beat", "beats", "raise", "raises", "strong", "above"))
    negative_hits = sum(term in text for term in ("miss", "cuts", "weak", "below"))
    if positive_hits >= 2 and positive_hits > negative_hits:
        return "strong"
    if negative_hits > positive_hits:
        return "weak"
    return "mixed"


def _reaction_type(text: str, reaction: str) -> str:
    selloff = any(term in f"{text} {reaction}" for term in ("selloff", "sells off", "down after", "gap down", "falls"))
    beat_raise = ("beat" in text or "beats" in text) and ("guidance" in text or "raise" in text or "raises" in text)
    if beat_raise and selloff:
        return "beat_and_raise_selloff"
    if selloff:
        return "negative_reaction"
    if any(term in f"{text} {reaction}" for term in ("gap up", "rallies", "surges", "spikes")):
        return "positive_reaction"
    return "reaction_unconfirmed"


def _surprise_quality(fundamental_quality: str, expectation_level: str) -> str:
    if fundamental_quality == "strong" and expectation_level in {"high", "extreme"}:
        return "good_but_not_enough"
    if fundamental_quality == "strong":
        return "positive_surprise"
    if fundamental_quality == "weak":
        return "negative_surprise"
    return "mixed"


def _source_trade_quality(expectation_level: str, reaction_type: str) -> str:
    if expectation_level in {"high", "extreme"} and reaction_type in {"beat_and_raise_selloff", "negative_reaction"}:
        return "poor_chase_risk"
    if reaction_type == "positive_reaction":
        return "watch_for_confirmation"
    return "watch_not_chase"


def _sympathy_watchlist(event: dict[str, Any], context: dict[str, Any]) -> list[str]:
    explicit = context.get("sympathy_watchlist")
    if isinstance(explicit, list):
        return [str(t).upper() for t in explicit if t]
    affected = [str(t).upper() for t in event.get("affected_tickers") or []]
    theme = str(event.get("theme") or "").lower()
    if "ai" in theme or any(t in affected for t in ("AVGO", "NVDA", "AMD", "TSM")):
        return [t for t in ("NVDA", "VRT", "ANET", "TSM", "MRVL") if t not in affected[:1]]
    return []


def _decision_hint(source_quality: str, sympathy: list[str]) -> str:
    if source_quality == "poor_chase_risk" and sympathy:
        return "do_not_chase_source_watch_sympathy"
    if source_quality == "poor_chase_risk":
        return "do_not_chase_source"
    return "validate_before_action"


def _market_interpretation(
    fundamental_quality: str,
    expectation_level: str,
    reaction_type: str,
) -> str:
    if fundamental_quality == "strong" and expectation_level in {"high", "extreme"} and reaction_type == "beat_and_raise_selloff":
        return "Fundamentals improved, but crowded expectations and sell-the-news reaction dominate the first read."
    if fundamental_quality == "strong":
        return "Fundamentals improved; price confirmation decides whether institutions add risk."
    if fundamental_quality == "weak":
        return "Earnings facts weakened the setup; rallies need proof before trust."
    return "Earnings read is mixed; avoid treating the headline as sufficient."
