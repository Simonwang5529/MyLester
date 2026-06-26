from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal


ReasoningLens = Literal[
    "market_story",
    "emotion_hunter",
    "dynamic_sleeve",
    "entry_timing",
    "earnings_reader",
    "decision_board",
]


@dataclass(frozen=True)
class SharedMarketContext:
    """Common fact layer consumed by different investment agents.

    Each module can emphasize a different objective, but it should see the same
    captured world facts: events, themes, portfolio context, macro stance,
    emotion leaders, earnings reads, and missing/slow probes.
    """

    as_of: str
    generated_at: str
    scope: str = "shared_market_context"
    macro: dict[str, Any] = field(default_factory=dict)
    portfolio: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    event_summary: dict[str, Any] = field(default_factory=dict)
    emotion: dict[str, Any] = field(default_factory=dict)
    earnings: dict[str, Any] = field(default_factory=dict)
    dynamic: dict[str, Any] = field(default_factory=dict)
    missing_probes: list[str] = field(default_factory=list)
    source_quality: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "generated_at": self.generated_at,
            "scope": self.scope,
            "macro": self.macro,
            "portfolio": self.portfolio,
            "events": self.events,
            "event_summary": self.event_summary,
            "emotion": self.emotion,
            "earnings": self.earnings,
            "dynamic": self.dynamic,
            "missing_probes": self.missing_probes,
            "source_quality": self.source_quality,
        }


_NOISE_EVENT_TYPES = frozenset({"general_news", "unknown", ""})


def build_shared_market_context(
    *,
    as_of: str | None = None,
    events: list[dict[str, Any]] | None = None,
    event_summary: dict[str, Any] | None = None,
    portfolio: dict[str, Any] | None = None,
    macro: dict[str, Any] | None = None,
    emotion: dict[str, Any] | None = None,
    earnings: dict[str, Any] | None = None,
    dynamic: dict[str, Any] | None = None,
    missing_probes: list[str] | None = None,
    source_quality: dict[str, Any] | None = None,
) -> SharedMarketContext:
    today = as_of or datetime.now(timezone.utc).date().isoformat()
    signal_events = [
        ev for ev in (events or [])
        if str(ev.get("event_type") or "").lower() not in _NOISE_EVENT_TYPES
    ]
    compact_events = [_compact_event(ev) for ev in signal_events[:40]]
    summary = event_summary or summarize_shared_events(compact_events)
    return SharedMarketContext(
        as_of=today,
        generated_at=datetime.now(timezone.utc).isoformat(),
        events=compact_events,
        event_summary=summary,
        portfolio=_compact_portfolio(portfolio or {}),
        macro=macro or {},
        emotion=_compact_emotion(emotion or {}),
        earnings=earnings or {},
        dynamic=dynamic or {},
        missing_probes=list(dict.fromkeys(missing_probes or [])),
        source_quality=source_quality or {},
    )


def apply_reasoning_lens(
    context: SharedMarketContext | dict[str, Any],
    lens: ReasoningLens,
) -> dict[str, Any]:
    """Return the shared facts plus objective-specific emphasis.

    This is not another data source. It is the contract that tells an LLM how to
    look at the same facts differently depending on where the answer is used.
    """
    base = context.to_dict() if isinstance(context, SharedMarketContext) else dict(context)
    return {
        "shared_context": base,
        "lens": lens,
        "objective": _lens_objective(lens),
        "emphasize": _lens_emphasis(lens),
        "hard_rules": _lens_hard_rules(lens),
    }


def summarize_shared_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    tickers: Counter[str] = Counter()
    event_types: Counter[str] = Counter()
    directions: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    themes: Counter[str] = Counter()
    for ev in events:
        event_types[str(ev.get("event_type") or "unknown")] += 1
        directions[str(ev.get("direction") or "neutral")] += 1
        sources[str(ev.get("source") or ev.get("source_type") or "unknown")] += 1
        for ticker in ev.get("affected_tickers") or ev.get("tickers") or []:
            tickers[str(ticker).upper()] += 1
        theme = ev.get("theme") or ev.get("sector")
        if theme:
            themes[str(theme)] += 1
    return {
        "event_count": len(events),
        "ticker_counts": dict(tickers.most_common(12)),
        "event_type_counts": dict(event_types.most_common(12)),
        "direction_counts": dict(directions.most_common()),
        "source_counts": dict(sources.most_common(12)),
        "theme_counts": dict(themes.most_common(12)),
    }


def _compact_event(ev: dict[str, Any]) -> dict[str, Any]:
    # Interpreted events (from DB) use source_title as the primary title.
    # Raw story events use title/headline.
    source_title = str(ev.get("source_title") or "")
    title = str(
        source_title
        or ev.get("title")
        or ev.get("headline")
        or ""
    )[:220]
    # Source: interpret DB events as "interpreted_events"; raw events use their own source field.
    is_interpreted = bool(ev.get("id") and ev.get("as_of"))
    source = "interpreted_events" if is_interpreted else (ev.get("source") or ev.get("source_type"))
    # published_at: use explicit field, then fall back to as_of for interpreted events
    published_at = ev.get("published_at") or ev.get("as_of")
    return {
        "title": title,
        "source_title": source_title[:220],
        "source": source,
        "source_url": str(ev.get("source_url") or ev.get("url") or ""),
        "published_at": published_at,
        "event_type": ev.get("event_type"),
        "direction": ev.get("direction"),
        "impact_score": ev.get("impact_score"),
        "confidence": ev.get("confidence"),
        "affected_tickers": [
            str(t).upper()
            for t in (ev.get("affected_tickers") or ev.get("tickers") or [])[:8]
        ],
        "theme": ev.get("theme") or ev.get("sector"),
        "expected_mechanism": str(ev.get("expected_mechanism") or "")[:300],
        "url": ev.get("url"),
    }


def _compact_portfolio(portfolio: dict[str, Any]) -> dict[str, Any]:
    positions = []
    for pos in portfolio.get("positions", [])[:20]:
        positions.append(
            {
                "ticker": str(pos.get("ticker") or "").upper(),
                "weight": pos.get("weight"),
                "current_value": pos.get("current_value"),
                "pnl_pct": pos.get("pnl_pct") or pos.get("unrealized_pnl_pct"),
                "holding_days": pos.get("holding_days"),
            }
        )
    compact = {
        "total_value": portfolio.get("total_value"),
        "cash_available": portfolio.get("cash_available"),
        "total_pnl_pct": portfolio.get("total_pnl_pct"),
        "positions": positions,
    }
    compact["portfolio_state"] = _portfolio_state(compact)
    return compact


def _portfolio_state(portfolio: dict[str, Any]) -> dict[str, Any]:
    positions = portfolio.get("positions") or []
    weights = [
        float(pos.get("weight") or 0.0)
        for pos in positions
        if pos.get("weight") is not None
    ]
    holding_days = [
        int(pos.get("holding_days") or 0)
        for pos in positions
        if pos.get("holding_days") is not None
    ]
    total_value = float(portfolio.get("total_value") or 0.0)
    cash_available = float(portfolio.get("cash_available") or 0.0)
    cash_ratio = cash_available / (total_value + cash_available) if total_value + cash_available > 0 else 0.0
    max_weight = max(weights) if weights else 0.0
    overweight_tickers = [
        str(pos.get("ticker") or "").upper()
        for pos in positions
        if float(pos.get("weight") or 0.0) > 0.20
    ]
    recent_position_ratio = (
        sum(1 for days in holding_days if days <= 3) / len(holding_days)
        if holding_days else 0.0
    )
    cooling_reasons: list[str] = []
    if max_weight > 0.20:
        cooling_reasons.append("one_or_more_positions_above_20pct_cap")
    if recent_position_ratio >= 0.5:
        cooling_reasons.append("most_positions_are_recently_changed")
    if cash_ratio >= 0.30 and cooling_reasons:
        cooling_reasons.append("large_cash_balance_should_not_override_risk_cooldown")
    return {
        "cash_ratio": round(cash_ratio, 4),
        "max_position_weight": round(max_weight, 4),
        "overweight_tickers": overweight_tickers,
        "recent_position_ratio": round(recent_position_ratio, 4),
        "cooling_state": "cooldown" if cooling_reasons else "normal",
        "cooling_reasons": cooling_reasons,
    }


def _compact_emotion(emotion: dict[str, Any]) -> dict[str, Any]:
    return {
        "top_10_emotion_candidates": emotion.get("top_10_emotion_candidates", [])[:10],
        "best_3_opportunities": emotion.get("best_3_opportunities", [])[:3],
        "opening_risk_level": emotion.get("opening_risk_level"),
        "final_recommendation": emotion.get("final_recommendation"),
        "timed_out_tickers": emotion.get("timed_out_tickers", [])[:20],
    }


def _lens_objective(lens: ReasoningLens) -> str:
    return {
        "market_story": "Explain what happened in the world and market without trading advice.",
        "emotion_hunter": "Find 1-3 day emotion dislocations and decide whether a fast trade is allowed.",
        "dynamic_sleeve": "Decide which high-momentum themes deserve ongoing dynamic tracking or deployment.",
        "entry_timing": "Translate approved candidates into same-day or near-term entry triggers.",
        "earnings_reader": "Interpret earnings, guidance, expectations, and second-order implications.",
        "decision_board": "Convert shared facts into portfolio-aware action recommendations.",
    }[lens]


def _lens_emphasis(lens: ReasoningLens) -> list[str]:
    return {
        "market_story": ["facts", "source coverage", "themes", "causal narrative"],
        "emotion_hunter": ["attention acceleration", "fresh catalyst", "crowding", "intraday risk"],
        "dynamic_sleeve": ["durable catalyst", "theme persistence", "liquidity", "position sizing"],
        "entry_timing": ["price location", "volume confirmation", "earnings timing", "risk/reward"],
        "earnings_reader": ["consensus expectation", "guidance", "margin/revenue drivers", "read-throughs"],
        "decision_board": ["portfolio role", "macro regime", "stage", "risk budget"],
    }[lens]


def _lens_hard_rules(lens: ReasoningLens) -> list[str]:
    common = [
        "Use shared facts; do not invent catalysts.",
        "Separate evidence strength from trade action.",
        "Surface missing or slow probes explicitly.",
    ]
    per_lens = {
        "market_story": ["Do not provide buy/sell/position-sizing instructions."],
        "emotion_hunter": ["Always rank the strongest candidates, but trade action may be stand_down."],
        "dynamic_sleeve": ["Do not buy solely because a name is moving; require persistence and liquidity."],
        "entry_timing": ["No entry without a trigger and invalidation level."],
        "earnings_reader": ["Distinguish reported facts from market interpretation."],
        "decision_board": ["Respect portfolio caps, cooling state, and risk budget."],
    }
    return common + per_lens[lens]
