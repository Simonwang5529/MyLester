from __future__ import annotations

import json
import re
from typing import Any, Callable


ReasoningCall = Callable[[list[dict[str, str]]], str]


def make_llm_call() -> ReasoningCall | None:
    """Return a ReasoningCall wired to the background LLM, or None if unavailable."""
    try:
        from mypeice.agents.investment.ai_synthesis import _call  # noqa: PLC0415
    except ImportError:
        return None

    def _call_wrapper(messages: list[dict[str, str]]) -> str:
        system = next((m["content"] for m in messages if m.get("role") == "system"), "")
        user = next((m["content"] for m in messages if m.get("role") == "user"), "")
        return _call(system, user, max_tokens=400) or ""

    return _call_wrapper


class EventReasoner:
    """Reason over structured event facts without creating trade orders."""

    def __init__(self, llm_call: ReasoningCall | None = None) -> None:
        self._llm_call = llm_call

    def reason(self, payload: dict[str, Any]) -> dict[str, Any]:
        structured = _structured_payload(payload)
        if self._llm_call is None:
            return _fallback_reasoning(structured)
        try:
            raw = self._llm_call(
                [
                    {
                        "role": "system",
                        "content": (
                            "You interpret market events from structured facts. "
                            "Return JSON only. Do not output orders, buy/sell commands, "
                            "or position sizes. Unknowns must remain unknown."
                        ),
                    },
                    {"role": "user", "content": json.dumps(structured, default=str)},
                ]
            )
            parsed = json.loads(raw)
        except Exception:
            return _fallback_reasoning(structured)
        return _sanitize_reasoning(parsed, structured)


def _structured_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "raw_observations": list(payload.get("raw_observations") or []),
        "detected_event": dict(payload.get("detected_event") or {}),
        "analyzer_output": dict(payload.get("analyzer_output") or {}),
        "market_data": dict(payload.get("market_data") or {}),
        "portfolio_context": dict(payload.get("portfolio_context") or {}),
        "world_model_memory": dict(payload.get("world_model_memory") or {}),
    }


def _fallback_reasoning(payload: dict[str, Any]) -> dict[str, Any]:
    analyzer = payload["analyzer_output"]
    detected = payload["detected_event"]
    missing = _missing_data(payload)
    interpretation = str(
        analyzer.get("market_interpretation")
        or f"{detected.get('event_type', 'event')} detected, but interpretation is incomplete."
    )
    return {
        "interpretation": interpretation,
        "reasoning_steps": [
            "Use only structured observations and analyzer output.",
            "Separate fact change from market interpretation.",
            "Require persisted world-model context before downstream event-aware claims.",
        ],
        "assumptions": [],
        "missing_data": missing,
        "confidence": _confidence(analyzer.get("confidence"), missing),
        "should_persist": bool(analyzer.get("should_persist", detected.get("affected_tickers"))),
    }


def _sanitize_reasoning(parsed: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    fallback = _fallback_reasoning(payload)
    interpretation = str(parsed.get("interpretation") or fallback["interpretation"])
    if _contains_order_language(interpretation):
        interpretation = fallback["interpretation"]
    steps = [str(s) for s in parsed.get("reasoning_steps") or fallback["reasoning_steps"]]
    assumptions = [str(s) for s in parsed.get("assumptions") or []]
    missing = [str(s) for s in parsed.get("missing_data") or fallback["missing_data"]]
    return {
        "interpretation": interpretation,
        "reasoning_steps": [s for s in steps if not _contains_order_language(s)],
        "assumptions": assumptions,
        "missing_data": missing,
        "confidence": _confidence(parsed.get("confidence"), missing),
        "should_persist": bool(parsed.get("should_persist", fallback["should_persist"])),
    }


def _missing_data(payload: dict[str, Any]) -> list[str]:
    missing = []
    if not payload["raw_observations"]:
        missing.append("raw_observations")
    if not payload["market_data"]:
        missing.append("market_data")
    if not payload["portfolio_context"]:
        missing.append("portfolio_context")
    if not payload["world_model_memory"]:
        missing.append("world_model_memory")
    analyzer = payload["analyzer_output"]
    if not analyzer.get("expectation_context") or "unavailable" in str(analyzer.get("expectation_context")).lower():
        missing.append("expectation_context")
    return missing


def _confidence(value: Any, missing: list[str]) -> float:
    try:
        base = float(value)
    except (TypeError, ValueError):
        base = 0.5
    penalty = min(0.35, len(missing) * 0.05)
    return round(max(0.0, min(1.0, base - penalty)), 2)


_ORDER_PATTERN = re.compile(
    r"\b(buy|sell|short|order|position\s+size|allocate\s+\$|deploy\s+\$)\b",
    re.IGNORECASE,
)


def _contains_order_language(text: str) -> bool:
    return bool(_ORDER_PATTERN.search(text))
