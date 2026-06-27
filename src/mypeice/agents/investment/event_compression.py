from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mypeice.agents.investment.world_model_store import WorldModelStore

if TYPE_CHECKING:
    from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker

MAX_FACTS_PER_DAY = 7

_MATERIALITY_TIER_RANK = {"tier1": 3, "tier2": 2, "tier3": 1}
_CONFIDENCE_RANK = {"high": 3, "moderate": 2, "low": 1}

_FACT_TYPE_MAP = {
    "earnings_miss": "single_name_shock",
    "earnings_beat": "single_name_shock",
    "earnings_guidance_cut": "single_name_shock",
    "earnings_guidance_raise": "single_name_shock",
    "macro_data": "macro_shift",
    "fed_commentary": "macro_shift",
    "sector_rotation": "relative_strength_rotation",
    "rs_dispersion": "sector_dispersion",
}

_EXPECTED_DIRECTION_MAP = {
    "bullish": "outperform",
    "bearish": "underperform",
    "neutral": "neutral",
}


class EventCompressionService:
    """Compress raw interpreted_events into ≤7 high-density compressed_facts per day."""

    def __init__(
        self,
        wm_store: WorldModelStore,
        hypothesis_tracker: "HypothesisTracker | None" = None,
    ) -> None:
        self.wm_store = wm_store
        self.hypothesis_tracker = hypothesis_tracker

    def compress_day(self, as_of: str) -> dict[str, Any]:
        events = self.wm_store.get_events_for_date(as_of)
        if not events:
            return {"as_of": as_of, "facts_saved": 0, "hypotheses_created": 0, "facts": []}

        scored = sorted(
            events,
            key=lambda e: (
                _MATERIALITY_TIER_RANK.get(e.get("materiality_tier", "tier3"), 1),
                _CONFIDENCE_RANK.get(e.get("confidence", "low"), 1),
            ),
            reverse=True,
        )

        groups = _group_events(scored)
        candidate_facts = [_group_to_fact(g, as_of) for g in groups[:MAX_FACTS_PER_DAY]]

        saved_fact_ids = []
        hypotheses_created = 0
        for fact in candidate_facts:
            fact_id = self.wm_store.save_compressed_fact(
                as_of=fact["as_of"],
                fact_type=fact["fact_type"],
                title=fact["title"],
                summary=fact["summary"],
                affected_tickers=fact["affected_tickers"],
                evidence_event_ids=fact["evidence_event_ids"],
                evidence_observation_ids=[],
                price_evidence={},
                confidence=fact["confidence"],
                materiality=fact["materiality"],
                market_channel=fact["market_channel"],
                direction=fact.get("direction", "neutral"),
            )
            saved_fact_ids.append(fact_id)

            if (
                self.hypothesis_tracker is not None
                and fact["materiality"] == "high"
                and fact["confidence"] in ("high", "moderate")
            ):
                self._create_hypothesis_candidate(fact, fact_id, as_of)
                hypotheses_created += 1

        facts = self.wm_store.get_compressed_facts_for_date(as_of)
        return {
            "as_of": as_of,
            "facts_saved": len(saved_fact_ids),
            "hypotheses_created": hypotheses_created,
            "facts": facts,
        }

    def _create_hypothesis_candidate(
        self, fact: dict[str, Any], fact_id: str, as_of: str
    ) -> None:
        assert self.hypothesis_tracker is not None
        direction = _EXPECTED_DIRECTION_MAP.get(
            fact.get("direction", "neutral"), "neutral"
        )
        invalidators = _default_invalidators(fact)
        self.hypothesis_tracker.create_hypothesis(
            as_of=as_of,
            title=fact["title"],
            thesis=fact["summary"],
            affected_tickers=fact["affected_tickers"],
            linked_fact_ids=[fact_id],
            linked_event_ids=fact["evidence_event_ids"],
            evidence={},
            expected_window_days=5,
            expected_direction=direction,
            confidence=fact["confidence"],
            invalidators=invalidators,
            created_by="event_compression",
        )


# ── internal helpers ──────────────────────────────────────────────────────────

def _group_events(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group events by shared tickers or same event_type on the same day."""
    groups: list[list[dict[str, Any]]] = []
    used: set[str] = set()

    for event in events:
        if event["id"] in used:
            continue
        group = [event]
        used.add(event["id"])
        event_tickers = set(event.get("affected_tickers") or [])
        event_type = event.get("event_type", "")

        for other in events:
            if other["id"] in used:
                continue
            other_tickers = set(other.get("affected_tickers") or [])
            same_type = other.get("event_type", "") == event_type
            overlap = bool(event_tickers & other_tickers)
            if overlap or same_type:
                group.append(other)
                used.add(other["id"])
        groups.append(group)

    return groups


def _group_to_fact(group: list[dict[str, Any]], as_of: str) -> dict[str, Any]:
    anchor = group[0]
    all_tickers: list[str] = []
    for e in group:
        all_tickers.extend(e.get("affected_tickers") or [])
    tickers = list(dict.fromkeys(all_tickers))  # dedup, preserve order

    event_type = anchor.get("event_type", "unknown")
    fact_type = _FACT_TYPE_MAP.get(event_type, "single_name_shock")
    if len(tickers) > 2 and event_type not in ("macro_data", "fed_commentary"):
        fact_type = "sector_dispersion"

    confidence = anchor.get("confidence", "low")
    materiality_tier = anchor.get("materiality_tier", "tier3")
    materiality = {"tier1": "high", "tier2": "medium", "tier3": "low"}.get(
        materiality_tier, "low"
    )
    direction = anchor.get("direction", "neutral")
    mechanism = anchor.get("expected_mechanism", "")
    title = _build_title(tickers, event_type, direction, mechanism)
    summary = _build_summary(group, tickers, direction)

    return {
        "as_of": as_of,
        "fact_type": fact_type,
        "title": title,
        "summary": summary,
        "affected_tickers": tickers[:10],
        "evidence_event_ids": [e["id"] for e in group],
        "confidence": confidence,
        "materiality": materiality,
        "market_channel": anchor.get("market_channel", "price"),
        "direction": direction,
    }


def _build_title(
    tickers: list[str], event_type: str, direction: str, mechanism: str
) -> str:
    ticker_str = "/".join(tickers[:3])
    if mechanism:
        return f"{ticker_str}: {mechanism[:80]}"
    return f"{ticker_str} {event_type} ({direction})"


def _build_summary(
    group: list[dict[str, Any]], tickers: list[str], direction: str
) -> str:
    lines = [f"Direction: {direction}. Tickers: {', '.join(tickers[:5])}."]
    for e in group[:3]:
        src = e.get("source_title", "")
        if src:
            lines.append(f"- {src[:100]}")
    return " ".join(lines)


def _default_invalidators(fact: dict[str, Any]) -> list[str]:
    tickers = fact.get("affected_tickers", [])
    ticker_str = "/".join(tickers[:2])
    if fact.get("fact_type") == "single_name_shock":
        return [
            f"{ticker_str} fully recovers within 2 sessions",
            "Sector or market context reverses sharply",
        ]
    if fact.get("fact_type") == "sector_dispersion":
        return [
            "Dispersion collapses — laggards reverse with volume",
            "Leaders sell off on heavy distribution",
        ]
    return [f"{ticker_str} reverses the move within 3 sessions"]
