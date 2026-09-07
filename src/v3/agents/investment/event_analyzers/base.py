from __future__ import annotations

from typing import Any, Protocol


class EventAnalyzer(Protocol):
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        ...


class GenericEventAnalyzer:
    def analyze(self, event: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        event_type = str(event.get("event_type") or "general_news")
        direction = str(event.get("direction") or "neutral")
        affected = list(event.get("affected_tickers") or [])
        return {
            "event_type": event_type,
            "canonical_event_type": event.get("canonical_event_type") or event_type,
            "direct_ticker": event.get("direct_ticker") or (affected[0] if affected else ""),
            "affected_tickers": affected,
            "fact_change": _fact_change(event, context),
            "expectation_context": "Expectation context unavailable; treat interpretation as provisional.",
            "price_reaction": str(context.get("price_reaction") or "not measured"),
            "market_interpretation": _market_interpretation(event_type, direction),
            "money_type": _money_type(event_type),
            "trade_quality": _trade_quality(direction),
            "time_horizon": _time_horizon(event_type),
            "invalidators": _invalidators(event_type, direction),
            "confidence": _confidence(event.get("confidence")),
            "should_persist": bool(affected),
        }


def _fact_change(event: dict[str, Any], context: dict[str, Any]) -> str:
    return str(
        context.get("fact_change")
        or event.get("summary")
        or event.get("title")
        or "Event detected, but no structured fact change was supplied."
    )


def _market_interpretation(event_type: str, direction: str) -> str:
    if direction == "bullish":
        return f"{event_type} may attract incremental risk appetite if price confirms."
    if direction == "bearish":
        return f"{event_type} may pressure positioning until invalidated by price recovery."
    return f"{event_type} is relevant, but directional read is not yet clear."


def _money_type(event_type: str) -> str:
    if event_type in {"earnings_report", "earnings_guidance", "analyst_rating", "price_target_change", "macro_release", "fed_speech", "regulatory_action"}:
        return "institutional"
    if event_type in {"insider_buy", "insider_sell"}:
        return "smart_money"
    if event_type in {"social_sentiment_spike", "price_reaction_anomaly"}:
        return "retail_or_fast_money"
    if event_type in {"sec_filing", "shelf_offering", "product_launch", "customer_win"}:
        return "corp"
    return "unknown"


def _time_horizon(event_type: str) -> str:
    if event_type in {"earnings_report", "earnings_guidance", "price_reaction_anomaly"}:
        return "intraday_to_1-2d"
    if event_type in {"analyst_rating", "price_target_change", "sec_filing", "shelf_offering", "product_launch", "customer_win", "competitor_move"}:
        return "1-2w"
    if event_type in {"macro_release", "fed_speech", "regulatory_action"}:
        return "1-3m"
    return "1-2w"


def _trade_quality(direction: str) -> str:
    if direction == "bullish":
        return "watch_for_confirmation"
    if direction == "bearish":
        return "risk_watch"
    return "watch_only"


def _invalidators(event_type: str, direction: str) -> list[str]:
    if direction == "bullish":
        return [
            "Price fails to confirm the event on above-average volume.",
            "Follow-on facts contradict the initial interpretation.",
        ]
    if direction == "bearish":
        return [
            "Price reclaims the pre-event level with volume.",
            "Follow-on facts reduce the event's practical impact.",
        ]
    return ["Directional price confirmation remains absent."]


def _confidence(value: Any) -> float:
    if isinstance(value, int | float):
        return max(0.0, min(1.0, float(value)))
    return {"high": 0.78, "medium": 0.58, "low": 0.35}.get(str(value or "").lower(), 0.45)
