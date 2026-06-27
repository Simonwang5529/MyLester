"""Layer 2 market interpretation engine.

Layer 1 says what happened. This layer asks how the market is likely
interpreting those facts, without producing buy/sell/size instructions.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.watchlist import SOURCE_EVENT_TICKERS, THEME_TICKER_MAP
from mypeice.agents.investment.world_model_store import WorldModelStore


_AI_INFRA_TERMS = (
    "ai", "artificial intelligence", "data center", "datacenter", "hyperscaler",
    "custom silicon", "asic", "networking", "ethernet", "accelerator", "gpu",
    "optical", "power", "cooling",
)
_AI_INFRA_TICKERS = frozenset(
    list(SOURCE_EVENT_TICKERS)
    + THEME_TICKER_MAP.get("ai_infrastructure", [])
    + THEME_TICKER_MAP.get("semiconductors", [])
    + ["ARM", "ANET"]
)


class MarketInterpretationEngine:
    """Interpret events into market-view fields used by trading agents."""

    def __init__(self, wm_store: WorldModelStore | None = None, data_provider: Any | None = None) -> None:
        self._store = wm_store
        self._data_provider = data_provider

    def interpret_ticker(
        self,
        ticker: str,
        *,
        as_of: str | None = None,
        events: list[dict[str, Any]] | None = None,
        observations: list[dict[str, Any]] | None = None,
        consensus: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        flow: dict[str, Any] | None = None,
        price_reaction: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        symbol = str(ticker or "").upper().strip()
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        loaded_events = events
        loaded_observations = observations
        if self._store is not None and loaded_events is None:
            loaded_events = self._store.get_events_for_tickers([symbol], as_of=today, days_back=7)
        if self._store is not None and loaded_observations is None:
            loaded_observations = self._store.get_observations(symbol, limit=20)
        if self._data_provider is not None:
            if consensus is None:
                try:
                    consensus = self._data_provider.consensus(symbol, as_of=today)
                except Exception:
                    consensus = None
            if options is None:
                try:
                    options = self._data_provider.options(symbol, as_of=today)
                except Exception:
                    options = None
            if flow is None:
                try:
                    flow = self._data_provider.flow(symbol, as_of=today)
                except Exception:
                    flow = None

        event_rows = loaded_events or []
        observation_rows = loaded_observations or []
        # Derive price_reaction and consensus from event raw_json when not provided externally
        if price_reaction is None:
            price_reaction = _price_reaction_from_events(event_rows)
        if consensus is None:
            consensus = _consensus_from_events(event_rows)
        all_text = _joined_text(event_rows, observation_rows)
        narrative = _narrative(symbol, all_text, event_rows)
        expectation = _expectation_level(event_rows, observation_rows, consensus)
        expected_move = _expected_move(options)
        positioning = _positioning(flow, event_rows)
        surprise = _surprise_profile(event_rows, price_reaction)
        risk = _risk_level(expectation, expected_move, positioning, event_rows)
        missing = _missing_probes(consensus, options, flow, price_reaction)

        rule_market_view = _market_view(expectation, expected_move, positioning, surprise, narrative)
        llm = _llm_enrich(
            symbol,
            all_text,
            {
                "expectation": expectation["level"],
                "positioning": positioning["stance"],
                "surprise": surprise["profile"],
                "risk": risk,
                "events_count": len(event_rows),
                "missing_probes": missing,
            },
        )

        return {
            "ticker": symbol,
            "layer": "market_interpretation",
            "as_of": today,
            "objective": "Explain how the market may be interpreting Layer 1 facts; do not issue trade instructions.",
            "expectation": expectation["level"],
            "expectation_basis": expectation["basis"],
            "expected_move": expected_move["label"],
            "expected_move_pct": expected_move["pct"],
            "positioning": positioning["stance"],
            "positioning_basis": positioning["basis"],
            "narrative": narrative["theme"],
            "narrative_stage": narrative["stage"],
            "narrative_basis": narrative["basis"],
            "surprise_profile": surprise["profile"],
            "surprise_basis": surprise["basis"],
            "risk": risk,
            "market_view": rule_market_view,
            "missing_probes": missing,
            "llm_enriched": bool(llm),
            "llm_suggestions": llm or {},
            "inputs_used": {
                "events": len(event_rows),
                "observations": len(observation_rows),
                "has_consensus": bool(consensus),
                "has_options": bool(options),
                "has_flow": bool(flow),
                "has_price_reaction": bool(price_reaction),
            },
        }

    def bulk_interpret(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        symbols = _unique_tickers(tickers)
        if not symbols:
            return {}

        today = as_of or datetime.now(timezone.utc).date().isoformat()
        events_by_symbol: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in symbols}
        observations_by_symbol: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in symbols}
        if self._store is not None:
            all_events = self._store.get_events_for_tickers(symbols, as_of=today, days_back=7)
            symbol_set = set(symbols)
            for event in all_events:
                for affected in event.get("affected_tickers") or []:
                    symbol = str(affected).upper()
                    if symbol in symbol_set:
                        events_by_symbol[symbol].append(event)
            observations_by_symbol = self._store.get_observations_for_tickers(
                symbols,
                limit=20,
            )
            for symbol in symbols:
                observations_by_symbol.setdefault(symbol, [])

        return {
            symbol: self.interpret_ticker(
                symbol,
                as_of=today,
                events=events_by_symbol[symbol],
                observations=observations_by_symbol[symbol],
            )
            for symbol in symbols
        }

    def interpret_events(
        self,
        events: list[dict[str, Any]],
        *,
        as_of: str | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        tickers = _top_event_tickers(events, limit=limit)
        return {
            "layer": "market_interpretation",
            "as_of": as_of or datetime.now(timezone.utc).date().isoformat(),
            "scope": "event_batch",
            "ticker_interpretations": {
                ticker: self.interpret_ticker(
                    ticker,
                    as_of=as_of,
                    events=[ev for ev in events if ticker in _event_tickers(ev)],
                    observations=[],
                )
                for ticker in tickers
            },
        }


def _joined_text(events: list[dict[str, Any]], observations: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for ev in events:
        parts.append(str(ev.get("source_title") or ev.get("title") or ""))
        raw = ev.get("raw_json")
        if isinstance(raw, str):
            parts.append(raw)
        elif isinstance(raw, dict):
            parts.append(json.dumps(raw, default=str))
    for obs in observations:
        parts.append(str(obs.get("title") or ""))
        parts.append(str(obs.get("summary") or ""))
    return " ".join(parts).lower()


def _narrative(symbol: str, text: str, events: list[dict[str, Any]]) -> dict[str, Any]:
    if symbol in _AI_INFRA_TICKERS or any(term in text for term in _AI_INFRA_TERMS):
        theme = "AI Infrastructure"
    else:
        counts = Counter(str(ev.get("event_type") or "general_news") for ev in events)
        theme = counts.most_common(1)[0][0] if counts else "Unknown"

    event_count = len(events)
    if event_count >= 4:
        stage = "crowded_or_accelerating"
    elif event_count >= 2:
        stage = "forming"
    else:
        stage = "early_or_unconfirmed"
    return {
        "theme": theme,
        "stage": stage,
        "basis": f"{event_count} recent interpreted events; theme inferred from ticker/text.",
    }


def _expectation_level(
    events: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    consensus: dict[str, Any] | None,
) -> dict[str, Any]:
    if consensus:
        level = str(consensus.get("expectation_level") or "").lower()
        if level in {"low", "normal", "high", "very_high", "extreme"}:
            return {"level": level, "basis": "consensus input provided"}
    event_types = {str(ev.get("event_type") or "") for ev in events}
    text = _joined_text(events, observations)
    if "earnings" in event_types and any(term in text for term in ("record", "ai", "guidance", "beat", "raise")):
        return {"level": "high", "basis": "earnings/event flow is active but no consensus feed is connected"}
    if "earnings" in event_types:
        return {"level": "unknown_high_risk", "basis": "earnings event present but consensus feed is missing"}
    if len(events) >= 4:
        return {"level": "elevated", "basis": "multiple recent events imply attention is elevated"}
    return {"level": "unknown", "basis": "no consensus or dense event evidence"}


def _expected_move(options: dict[str, Any] | None) -> dict[str, Any]:
    if not options:
        return {"label": "unknown", "pct": None}
    pct = _float_or_none(options.get("expected_move_pct") or options.get("implied_move_pct"))
    if pct is None:
        return {"label": "unknown", "pct": None}
    return {"label": f"+/-{pct:g}%", "pct": pct}


def _positioning(flow: dict[str, Any] | None, events: list[dict[str, Any]]) -> dict[str, Any]:
    if flow:
        put_call = _float_or_none(flow.get("put_call_ratio"))
        call_volume = _float_or_none(flow.get("call_volume_ratio"))
        if put_call is not None and put_call < 0.65:
            return {"stance": "bullish", "basis": "low put/call ratio input"}
        if put_call is not None and put_call > 1.25:
            return {"stance": "bearish", "basis": "high put/call ratio input"}
        if call_volume is not None and call_volume >= 1.5:
            return {"stance": "bullish", "basis": "elevated call volume input"}
        return {"stance": "neutral", "basis": "flow input did not show a strong skew"}
    directions = Counter(str(ev.get("direction") or "neutral") for ev in events)
    if directions["bullish"] > directions["bearish"] and directions["bullish"] >= 2:
        return {"stance": "bullish_attention", "basis": "event direction skew is bullish; options flow missing"}
    if directions["bearish"] > directions["bullish"] and directions["bearish"] >= 2:
        return {"stance": "bearish_attention", "basis": "event direction skew is bearish; options flow missing"}
    return {"stance": "unknown", "basis": "capital-flow feed is missing"}


def _surprise_profile(
    events: list[dict[str, Any]],
    price_reaction: dict[str, Any] | None,
) -> dict[str, Any]:
    fundamental = _fundamental_direction(events)
    reaction = _float_or_none((price_reaction or {}).get("reaction_pct"))
    if reaction is None:
        return {
            "profile": "not_measured",
            "basis": "price reaction input is missing",
        }
    if fundamental == "positive" and reaction <= -3:
        return {
            "profile": "positive_fundamental_negative_price_reaction",
            "basis": f"bullish fundamental signal with {reaction:g}% price reaction",
        }
    if fundamental == "negative" and reaction >= 3:
        return {
            "profile": "negative_fundamental_positive_price_reaction",
            "basis": f"bearish fundamental signal with {reaction:g}% price reaction",
        }
    if fundamental == "positive" and reaction >= 3:
        return {"profile": "positive_confirmed_by_price", "basis": "fundamentals and price reaction agree"}
    if fundamental == "negative" and reaction <= -3:
        return {"profile": "negative_confirmed_by_price", "basis": "fundamentals and price reaction agree"}
    return {"profile": "mixed_or_small_reaction", "basis": "reaction is not large enough to classify"}


def _risk_level(
    expectation: dict[str, Any],
    expected_move: dict[str, Any],
    positioning: dict[str, Any],
    events: list[dict[str, Any]],
) -> str:
    score = 0
    if expectation["level"] in {"high", "very_high", "extreme", "unknown_high_risk"}:
        score += 2
    move = expected_move.get("pct")
    if move is None and any(str(ev.get("event_type")) == "earnings" for ev in events):
        score += 2
    elif isinstance(move, (int, float)) and move >= 7:
        score += 2
    if positioning["stance"] in {"bullish", "bullish_attention", "bearish", "bearish_attention"}:
        score += 1
    if len(events) >= 4:
        score += 1
    return "extreme" if score >= 5 else "high" if score >= 3 else "normal" if score >= 1 else "unknown"


def _market_view(
    expectation: dict[str, Any],
    expected_move: dict[str, Any],
    positioning: dict[str, Any],
    surprise: dict[str, Any],
    narrative: dict[str, Any],
) -> str:
    if surprise["profile"] == "positive_fundamental_negative_price_reaction":
        return "Fundamentals read positive, but the market rejected the event; watch for expectation reset or distribution."
    if expectation["level"] in {"high", "very_high", "extreme", "unknown_high_risk"} and positioning["stance"] in {"bullish", "bullish_attention"}:
        return "Good news may already be partly priced in; confirmation needs price/volume follow-through."
    if narrative["stage"] == "forming":
        return f"The {narrative['theme']} narrative is forming; market may still be choosing the best vehicle."
    if expected_move["pct"] is not None:
        return "Options-implied move is available; compare any reaction against the priced move before judging surprise."
    return "Interpretation is incomplete; key consensus/options/flow probes are missing."


def _missing_probes(
    consensus: dict[str, Any] | None,
    options: dict[str, Any] | None,
    flow: dict[str, Any] | None,
    price_reaction: dict[str, Any] | None,
) -> list[str]:
    missing = []
    if not consensus:
        missing.append("consensus_expectations")
    if not options:
        missing.append("options_expected_move")
    if not flow:
        missing.append("capital_flow")
    if not price_reaction:
        missing.append("price_reaction")
    return missing


def _fundamental_direction(events: list[dict[str, Any]]) -> str:
    directions = Counter(str(ev.get("direction") or "neutral") for ev in events)
    if directions["bullish"] > directions["bearish"]:
        return "positive"
    if directions["bearish"] > directions["bullish"]:
        return "negative"
    return "neutral"


def _top_event_tickers(events: list[dict[str, Any]], *, limit: int) -> list[str]:
    counts: Counter[str] = Counter()
    for ev in events:
        for ticker in _event_tickers(ev):
            counts[ticker] += 1
    return [ticker for ticker, _ in counts.most_common(limit)]


def _event_tickers(event: dict[str, Any]) -> list[str]:
    return [
        str(t).upper()
        for t in (event.get("affected_tickers") or event.get("tickers") or [])
        if str(t or "").strip()
    ]


def _unique_tickers(tickers: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for ticker in tickers:
        symbol = str(ticker or "").upper().strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return result


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_REACTION_TYPE_TO_PCT: dict[str, float] = {
    "beat_and_raise_selloff": -3.5,
    "negative_reaction": -5.0,
    "positive_reaction": 4.0,
}


def _price_reaction_from_events(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Derive a price_reaction dict from the most recent earnings event's raw_json analysis."""
    for ev in events:
        if str(ev.get("event_type") or "") not in {
            "earnings_report", "earnings_guidance", "earnings", "price_reaction_anomaly",
        }:
            continue
        raw = ev.get("raw_json")
        if isinstance(raw, str):
            try:
                import json as _json
                raw = _json.loads(raw)
            except Exception:
                raw = {}
        analysis = (raw if isinstance(raw, dict) else {}).get("event_analysis") or {}
        reaction_type = str(analysis.get("reaction_type") or "")
        pct = _REACTION_TYPE_TO_PCT.get(reaction_type)
        if pct is not None:
            return {
                "reaction_pct": pct,
                "source": "event_analysis",
                "reaction_type": reaction_type,
            }
    return None


def _llm_enrich(
    ticker: str,
    all_text: str,
    rule_signals: dict[str, Any],
) -> dict[str, Any] | None:
    """Ask LLM to synthesize narrative and market_view from rule signals + raw event text.

    Returns enriched fields or None when LLM is unavailable.
    """
    try:
        from mypeice.agents.investment.ai_synthesis import _call  # noqa: PLC0415
    except ImportError:
        return None

    system = (
        "You are a market interpretation analyst. Given rule-based signals and raw event text "
        "for a ticker, synthesize: "
        "(1) narrative_theme: a 2-4 word label for the market narrative, "
        "(2) narrative_stage: one of early_or_unconfirmed / forming / crowded_or_accelerating, "
        "(3) market_view: one sentence explaining how the market is likely interpreting the "
        "current situation — do NOT give buy/sell advice, "
        "(4) narrative_basis: one short sentence explaining what drove your labels. "
        "Return JSON only with keys: narrative_theme, narrative_stage, market_view, narrative_basis."
    )
    user = (
        f"Ticker: {ticker}\n"
        f"Rule-based signals: {json.dumps(rule_signals)}\n"
        f"Event text (first 1500 chars): {all_text[:1500]}\n"
        "Return JSON only."
    )
    raw = _call(system, user, max_tokens=200)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return {
            "narrative_theme": str(parsed.get("narrative_theme") or ""),
            "narrative_stage": str(parsed.get("narrative_stage") or ""),
            "market_view": str(parsed.get("market_view") or ""),
            "narrative_basis": str(parsed.get("narrative_basis") or ""),
        }
    except (json.JSONDecodeError, KeyError, TypeError):
        return None


def _consensus_from_events(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Derive consensus expectation_level from event_analysis.expectation_context in raw_json."""
    for ev in events:
        raw = ev.get("raw_json")
        if isinstance(raw, str):
            try:
                import json as _json
                raw = _json.loads(raw)
            except Exception:
                raw = {}
        analysis = (raw if isinstance(raw, dict) else {}).get("event_analysis") or {}
        exp_ctx = str(analysis.get("expectation_context") or "")
        if "expectation_level=" in exp_ctx:
            level = exp_ctx.split("expectation_level=")[-1].split(";")[0].strip().lower()
            if level in {"low", "normal", "high", "extreme", "very_high"}:
                return {
                    "expectation_level": level,
                    "eps_estimate": None,
                    "source": "event_analysis",
                }
    return None
