"""Session-aware gate over active-profit opportunities.

Composes two independent verdicts:

* Setup layer: does this opportunity's evidence justify deploying capital?
  (Encoded in ``opportunity["decision"]`` upstream.)
* Session layer: is *now* a sensible moment to execute, regardless of setup?
  (Encoded in ``session_context["session_mode"]``.)

Final ``allowed_action_now`` is the more conservative of the two. v0 has no
intraday confirmation signals — so any session that requires "did price hold
above VWAP / opening range" falls back to validate-only.
"""

from __future__ import annotations

from typing import Any

PLAN_ONLY = "plan_only"
VALIDATE_ONLY = "validate_only"
DEPLOY = "deploy"

_ACTION_RANK = {PLAN_ONLY: 0, VALIDATE_ONLY: 1, DEPLOY: 2}

_SESSION_RULES: dict[str, dict[str, str]] = {
    "pre_market": {
        "session_action": VALIDATE_ONLY,
        "session_verdict": "wait_for_open_confirmation",
        "next_execution_window": "regular_intraday",
    },
    "opening_window": {
        "session_action": VALIDATE_ONLY,
        "session_verdict": "wait_first_30min",
        "next_execution_window": "regular_intraday",
    },
    "regular_intraday": {
        "session_action": DEPLOY,
        "session_verdict": "executable_if_setup_qualified",
        "next_execution_window": "now",
    },
    "power_hour": {
        # v0: no day-structure check, so we collapse to validate.
        "session_action": VALIDATE_ONLY,
        "session_verdict": "defer_to_next_open",
        "next_execution_window": "regular_intraday",
    },
    "after_hours": {
        "session_action": VALIDATE_ONLY,
        "session_verdict": "defer_to_next_open",
        "next_execution_window": "regular_intraday",
    },
    "overnight": {
        "session_action": PLAN_ONLY,
        "session_verdict": "prepare_next_open_plan",
        "next_execution_window": "regular_intraday",
    },
}

_FALLBACK_RULE = {
    "session_action": VALIDATE_ONLY,
    "session_verdict": "unknown_session_mode",
    "next_execution_window": "regular_intraday",
}


def setup_action_from_decision(decision: str) -> str:
    """Map an upstream ``opportunity["decision"]`` to a session-comparable action."""
    if decision == "consider_buy":
        return DEPLOY
    return VALIDATE_ONLY


def _floor(a: str, b: str) -> str:
    return a if _ACTION_RANK[a] <= _ACTION_RANK[b] else b


def apply_session_gate(
    opportunity: dict[str, Any],
    session_context: dict[str, Any],
) -> dict[str, Any]:
    """Return a copy of ``opportunity`` with session-aware fields attached."""
    mode = str(session_context.get("session_mode") or "")
    rule = _SESSION_RULES.get(mode, _FALLBACK_RULE)
    setup_action = setup_action_from_decision(str(opportunity.get("decision") or ""))
    session_action = rule["session_action"]
    session_verdict = rule["session_verdict"]
    next_window = rule["next_execution_window"]
    intraday = opportunity.get("intraday_flow") if isinstance(opportunity.get("intraday_flow"), dict) else None
    intraday_verdict = str((intraday or {}).get("verdict") or "")
    if mode == "regular_intraday" and intraday:
        if intraday_verdict in {"accumulation_confirmed", "constructive_above_vwap"}:
            session_verdict = intraday_verdict
            next_window = "now"
        elif intraday_verdict in {"below_vwap_wait", "mixed_no_edge", "intraday_unavailable"}:
            session_action = VALIDATE_ONLY
            session_verdict = intraday_verdict
            next_window = "wait_for_intraday_confirmation"
        elif intraday_verdict == "above_vwap_unconfirmed":
            session_action = VALIDATE_ONLY
            session_verdict = intraday_verdict
            next_window = "wait_for_opening_range_or_rs"
    allowed_now = _floor(setup_action, session_action)
    return {
        **opportunity,
        "session_mode": mode,
        "session_verdict": session_verdict,
        "allowed_action_now": allowed_now,
        "next_execution_window": next_window,
    }
