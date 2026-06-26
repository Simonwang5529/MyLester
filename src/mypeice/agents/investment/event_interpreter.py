# src/mypeice/agents/investment/event_interpreter.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.world_model_store import WorldModelStore


_MONEY_TYPE_MAP: dict[str, str] = {
    "earnings": "institutional",
    "analyst_price_target": "institutional",
    "analyst_rating": "institutional",
    "sec_filing": "corp",
    "insider_trade": "smart_money",
    "macro_rates": "institutional",
    "macro_inflation": "institutional",
    "macro_jobs": "institutional",
    "regulation": "institutional",
    "litigation": "institutional",
    "short_pressure": "retail",
    "product_launch": "unknown",
    "competition": "unknown",
    "supply_chain": "unknown",
    "valuation": "unknown",
    "general_news": "unknown",
}

_TIME_HORIZON_MAP: dict[str, str] = {
    "earnings": "1-2d",
    "analyst_price_target": "1-2d",
    "analyst_rating": "1-2d",
    "sec_filing": "1-2w",
    "insider_trade": "1-2w",
    "macro_rates": "1-2w",
    "macro_inflation": "1-2w",
    "macro_jobs": "1-2w",
    "regulation": "1-3m",
    "litigation": "1-3m",
    "short_pressure": "intraday",
    "product_launch": "1-2w",
    "competition": "1-2w",
    "supply_chain": "1-2w",
    "valuation": "1-3m",
    "general_news": "1-2d",
}

_MECHANISM_MAP: dict[tuple[str, str], str] = {
    ("earnings", "bullish"): "gap_up",
    ("earnings", "bearish"): "gap_down",
    ("analyst_rating", "bullish"): "drift_up",
    ("analyst_rating", "bearish"): "drift_down",
    ("analyst_price_target", "bullish"): "drift_up",
    ("analyst_price_target", "bearish"): "drift_down",
    ("macro_rates", "bullish"): "sector_rotation",
    ("macro_rates", "bearish"): "sector_rotation",
    ("macro_inflation", "bearish"): "sector_rotation",
    ("regulation", "bearish"): "drift_down",
    ("insider_trade", "bullish"): "drift_up",
    ("short_pressure", "bearish"): "gap_down",
    ("product_launch", "bullish"): "drift_up",
}

_INVALIDATORS: dict[tuple[str, str], list[str]] = {
    ("earnings", "bullish"): [
        "Price fails to hold above event-day high on above-avg volume",
        "Guidance cut or revenue miss in follow-on commentary",
    ],
    ("earnings", "bearish"): [
        "Unexpected buyback or special dividend announcement",
        "CEO or CFO insider buy on the dip",
    ],
    ("analyst_rating", "bullish"): [
        "Subsequent downgrade from second analyst within 5 days",
        "Price fails to break above recent resistance on announcement day",
    ],
    ("macro_rates", "bullish"): [
        "Inflation re-accelerates above 0.3% MoM",
        "Fed minutes signal higher-for-longer",
    ],
    ("macro_rates", "bearish"): [
        "CPI comes in below 0.2% MoM",
        "Fed chair signals willingness to cut",
    ],
    ("regulation", "bearish"): [
        "Ruling reversed on appeal",
        "DOJ drops case or reaches minor settlement",
    ],
    ("insider_trade", "bullish"): [
        "Insider buy followed by secondary offering within 30 days",
        "Price breaks below insider's average purchase price",
    ],
    ("short_pressure", "bearish"): [
        "Short interest falls below 5% of float",
        "Stock goes ex-catalyst without price decline",
    ],
}

_DEFAULT_INVALIDATORS = [
    "Direction reverses within 2 bars on above-avg volume",
    "Key support level lost on close",
]


def _derive_money_type(event_type: str) -> str:
    return _MONEY_TYPE_MAP.get(event_type, "unknown")


def _derive_time_horizon(event_type: str) -> str:
    return _TIME_HORIZON_MAP.get(event_type, "1-2d")


def _derive_mechanism(event_type: str, direction: str) -> str:
    return _MECHANISM_MAP.get(
        (event_type, direction),
        "drift_up" if direction == "bullish" else "drift_down",
    )


def _derive_invalidators(event_type: str, direction: str) -> list[str]:
    return list(_INVALIDATORS.get((event_type, direction), _DEFAULT_INVALIDATORS))


_FAMILY_MAP: dict[str, str] = {
    "earnings": "corporate",
    "sec_filing": "corporate",
    "product_launch": "corporate",
    "insider_trade": "corporate",
    "competition": "corporate",
    "supply_chain": "corporate",
    "analyst_price_target": "analyst",
    "analyst_rating": "analyst",
    "valuation": "analyst",
    "macro_rates": "macro",
    "macro_inflation": "macro",
    "macro_jobs": "macro",
    "regulation": "regulatory",
    "litigation": "regulatory",
    "short_pressure": "technical",
    "general_news": "corporate",
}

_SUBTYPE_MAP: dict[tuple[str, str], str] = {
    ("earnings", "bullish"): "earnings.beat_and_raise",
    ("earnings", "bearish"): "earnings.miss_or_cut",
    ("earnings", "neutral"): "earnings.in_line",
    ("analyst_rating", "bullish"): "analyst.rating_upgrade",
    ("analyst_rating", "bearish"): "analyst.rating_downgrade",
    ("analyst_price_target", "bullish"): "analyst.pt_raise",
    ("analyst_price_target", "bearish"): "analyst.pt_cut",
    ("macro_rates", "bullish"): "macro.rate_cut_expectation",
    ("macro_rates", "bearish"): "macro.rate_hike_or_hold",
    ("regulation", "bearish"): "regulatory.restriction_or_ban",
    ("regulation", "bullish"): "regulatory.restriction_lifted",
    ("insider_trade", "bullish"): "insider.buy",
    ("insider_trade", "bearish"): "insider.sell",
    ("sec_filing", "neutral"): "sec.routine_filing",
}

_MATERIALITY_MAP: dict[str, str] = {
    "earnings": "tier1",
    "macro_rates": "tier1",
    "macro_inflation": "tier1",
    "macro_jobs": "tier1",
    "regulation": "tier1",
    "analyst_rating": "tier2",
    "analyst_price_target": "tier2",
    "insider_trade": "tier2",
    "product_launch": "tier2",
    "sec_filing": "tier2",
    "litigation": "tier2",
    "supply_chain": "tier2",
    "competition": "tier2",
    "short_pressure": "tier2",
    "valuation": "tier3",
    "general_news": "tier3",
}

_CHANNEL_MAP: dict[str, str] = {
    "earnings": "price",
    "analyst_rating": "price",
    "analyst_price_target": "price",
    "macro_rates": "price",
    "macro_inflation": "price",
    "macro_jobs": "price",
    "regulation": "price",
    "litigation": "price",
    "insider_trade": "flow",
    "sec_filing": "flow",
    "short_pressure": "volume",
    "product_launch": "price",
    "competition": "price",
    "supply_chain": "price",
    "valuation": "options",
    "general_news": "price",
}


def _derive_event_family(event_type: str) -> str:
    return _FAMILY_MAP.get(event_type, "corporate")


def _derive_event_subtype(event_type: str, direction: str) -> str:
    return _SUBTYPE_MAP.get((event_type, direction), f"{event_type}.{direction}")


def _derive_materiality_tier(event_type: str) -> str:
    return _MATERIALITY_MAP.get(event_type, "tier2")


def _derive_market_channel(event_type: str) -> str:
    return _CHANNEL_MAP.get(event_type, "price")


class EventInterpreter:
    """Collects raw events, classifies them, enriches with interpretation fields,
    and persists each as an interpreted_event in WorldModelStore."""

    def __init__(
        self,
        wm_store: WorldModelStore,
        event_collector: Any,
        classifier: EventClassifier | None = None,
    ) -> None:
        self.wm_store = wm_store
        self._collector = event_collector
        self._classifier = classifier or EventClassifier()

    def collect_and_interpret(
        self,
        as_of: str | None = None,
        tickers: list[str] | None = None,
    ) -> dict[str, Any]:
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        raw_events = self._collector.collect_all()
        if tickers:
            upper = {t.upper() for t in tickers}
            raw_events = [
                e for e in raw_events
                if str(e.get("ticker") or "").upper() in upper
                or any(str(t).upper() in upper for t in (e.get("affected_tickers") or []))
            ]

        classified = self._classifier.classify_many(raw_events)
        seen_ids: set[str] = set()
        saved = 0

        for ev in classified:
            affected = list(ev.get("affected_tickers") or [])
            if not affected:
                continue  # skip events with no identified tickers
            event_type = str(ev.get("event_type") or "general_news")
            direction = str(ev.get("direction") or "neutral")
            eid, was_inserted = self.wm_store.save_interpreted_event(
                as_of=today,
                event_type=event_type,
                affected_tickers=affected,
                direction=direction,
                confidence=str(ev.get("confidence") or "low"),
                time_horizon=_derive_time_horizon(event_type),
                money_type=_derive_money_type(event_type),
                expected_mechanism=_derive_mechanism(event_type, direction),
                invalidators=_derive_invalidators(event_type, direction),
                source_title=str(ev.get("title") or ""),
                source_url=str(ev.get("url") or ""),
                raw_json=ev,
                event_family=_derive_event_family(event_type),
                event_subtype=_derive_event_subtype(event_type, direction),
                materiality_tier=_derive_materiality_tier(event_type),
                market_channel=_derive_market_channel(event_type),
            )
            if was_inserted and eid not in seen_ids:
                seen_ids.add(eid)
                saved += 1

        return {
            "as_of": today,
            "events_found": len(classified),
            "events_saved": saved,
            "event_ids": list(seen_ids),
        }
