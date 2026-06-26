from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_discovery_payload_from_recovery_v4(
    row: dict[str, Any],
    *,
    as_of: str,
    candidate_source: str = "price_only",
) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    status = str(row.get("status") or "NO_TRADE")
    explanation = str(row.get("explanation") or "")
    decline_reason = row.get("decline_reason") or {}

    reasons = [explanation] if explanation else []
    origin = str(decline_reason.get("origin") or "").strip()
    if origin:
        reasons.append(f"decline_origin={origin}")

    return {
        "ticker": ticker,
        "as_of": as_of,
        "discovery_family": "recovery",
        "candidate_source": candidate_source,
        "discovery_engine": "recovery_v4",
        "discovery_engine_status": "STABLE_FOR_DISCOVERY",
        "discovery_state": status,
        "discovery_confidence": _recovery_confidence(row),
        "discovery_rank_within_engine": None,
        "discovery_reasons": reasons,
        "discovery_metrics": {
            "stop_falling_signals": int(row.get("stop_falling_signals") or 0),
            "damage": row.get("damage") or {},
            "decline_reason": decline_reason,
            "relative_strength": row.get("relative_strength") or {},
        },
        "source_provenance": {
            "engine_version": "v4",
            "role": "stop_falling_candidate_discovery_only",
        },
    }


def build_discovery_payload_from_alpha_radar(
    row: dict[str, Any],
    *,
    as_of: str,
) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    score = _float_or_none(row.get("score"))
    reasons: list[str] = []
    if row.get("has_catalyst"):
        reasons.append("radar_detected_catalyst")
    if row.get("near_breakout"):
        reasons.append("near_breakout")

    return {
        "ticker": ticker,
        "as_of": as_of,
        "discovery_family": "flow_stable",
        "candidate_source": "alpha_radar",
        "discovery_engine": "alpha_radar",
        "discovery_engine_status": "ACTIVE_DISCOVERY",
        "discovery_state": _alpha_radar_state(row),
        "discovery_confidence": _scale_0_100_to_0_1(score),
        "discovery_rank_within_engine": None,
        "discovery_reasons": reasons,
        "discovery_metrics": {
            "radar_score": score,
            "intraday_volume_ratio": _float_or_none(
                row.get("intraday_volume_ratio") or row.get("volume_ratio")
            ),
        },
        "source_provenance": {
            "has_catalyst": bool(row.get("has_catalyst")),
            "near_breakout": bool(row.get("near_breakout")),
        },
    }


def build_context_payload(
    *,
    ticker: str,
    as_of: str,
    event_rows: list[dict[str, Any]] | None = None,
    macro_context: dict[str, Any] | None = None,
    thesis_profile: dict[str, Any] | None = None,
    catalyst_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    events = event_rows or []
    macro = macro_context or {}
    thesis = thesis_profile or {}
    catalyst = catalyst_context or {}

    event_ids = [str(row.get("id")) for row in events if row.get("id")]
    support_level = _event_support_level(events)
    alignment = _event_alignment(events)
    support_reasons, opposition_reasons = _event_reason_buckets(events)

    return {
        "ticker": str(ticker).upper(),
        "as_of": as_of,
        "catalyst_present": bool(catalyst.get("catalyst_present")),
        "catalyst_type": catalyst.get("catalyst_type"),
        "catalyst_score": _float_or_none(catalyst.get("catalyst_score")),
        "catalyst_freshness_hours": _float_or_none(catalyst.get("catalyst_freshness_hours")),
        "event_ids": event_ids,
        "event_support_level": support_level,
        "event_alignment": alignment,
        "event_recency_days": _event_recency_days(events),
        "market_regime": macro.get("market_regime"),
        "regime_support": macro.get("regime_support"),
        "macro_context_flags": list(macro.get("macro_context_flags") or []),
        "thesis_score": _float_or_none(thesis.get("thesis_score")),
        "thesis_confidence": _float_or_none(thesis.get("thesis_confidence")),
        "thesis_recommendation": thesis.get("thesis_recommendation"),
        "context_flags": _context_flags(catalyst, macro, thesis, support_level),
        "support_reasons": support_reasons,
        "opposition_reasons": opposition_reasons,
    }


def _recovery_confidence(row: dict[str, Any]) -> float:
    signals = int(row.get("stop_falling_signals") or 0)
    confidence = min(0.95, max(0.2, 0.2 + signals * 0.18))
    status = str(row.get("status") or "")
    if status == "HIGH_QUALITY_RECOVERY":
        confidence = min(0.95, confidence + 0.15)
    elif status == "FALSE_BOUNCE":
        confidence = max(0.2, confidence - 0.15)
    return round(confidence, 2)


def _alpha_radar_state(row: dict[str, Any]) -> str:
    if bool(row.get("near_breakout")) and bool(row.get("has_catalyst")):
        return "FLOW_BREAKOUT_SETUP"
    if bool(row.get("has_catalyst")):
        return "FLOW_CATALYST_WATCH"
    return "FLOW_DISCOVERY"


def _scale_0_100_to_0_1(value: float | None) -> float | None:
    if value is None:
        return None
    return round(max(0.0, min(1.0, value / 100.0)), 2)


def _event_support_level(events: list[dict[str, Any]]) -> str:
    if not events:
        return "none"
    directions = {str(row.get("direction") or "").lower() for row in events}
    if directions & {"positive", "bullish", "supportive"}:
        return "confirmed"
    if directions & {"negative", "bearish", "opposed"}:
        return "opposed"
    return "mixed"


def _event_alignment(events: list[dict[str, Any]]) -> str:
    if not events:
        return "no_event_support"
    directions = {str(row.get("direction") or "").lower() for row in events}
    if directions & {"negative", "bearish", "opposed"} and not directions & {
        "positive",
        "bullish",
        "supportive",
    }:
        return "opposes_opportunity"
    if directions & {"positive", "bullish", "supportive"}:
        return "supports_opportunity"
    return "mixed_alignment"


def _event_reason_buckets(events: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    support: list[str] = []
    oppose: list[str] = []
    for row in events:
        event_type = str(row.get("event_type") or "event")
        direction = str(row.get("direction") or "").lower()
        if direction in {"positive", "bullish", "supportive"}:
            support.append(f"{event_type}_support")
        elif direction in {"negative", "bearish", "opposed"}:
            oppose.append(f"{event_type}_opposition")
    return support, oppose


def _event_recency_days(events: list[dict[str, Any]]) -> int | None:
    timestamps = []
    for row in events:
        raw = row.get("as_of") or row.get("released_at")
        if not raw:
            continue
        try:
            parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamps.append(parsed)
        except Exception:
            continue
    if not timestamps:
        return None
    latest = max(timestamps)
    now = datetime.now(timezone.utc)
    return max(0, int((now - latest).total_seconds() // 86400))


def _context_flags(
    catalyst: dict[str, Any],
    macro: dict[str, Any],
    thesis: dict[str, Any],
    support_level: str,
) -> list[str]:
    flags: list[str] = []
    if support_level == "confirmed":
        flags.append("event_backed")
    regime = str(macro.get("market_regime") or "")
    if regime:
        flags.append(f"regime_{regime.lower().replace(' ', '_')}")
    if catalyst.get("catalyst_present"):
        flags.append("catalyst_present")
    if thesis.get("thesis_score") is not None:
        flags.append("thesis_available")
    return flags


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
