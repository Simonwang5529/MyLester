from __future__ import annotations

from typing import Any

from mypeice.agents.investment.opportunity_mode import SIGNIFICANT_OPPORTUNITY
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier
from mypeice.agents.investment.position_permission import resolve_position_permission
from mypeice.agents.investment.systemic_pullback_detector import detect_systemic_pullback

_CAPITAL_PRESERVATION_EXPOSURE_CAP = 0.005


def qualify_opportunity_risk(
    *,
    ticker: str,
    as_of: str,
    unified_score_output: dict[str, Any],
    context_payload: dict[str, Any],
    selection_features: dict[str, Any],
    risk_inputs: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    market_regime = str(context_payload.get("market_regime") or "Neutral")
    earnings_risk = risk_inputs.get("earnings_risk") or {}
    macro_risk = risk_inputs.get("macro_risk") or {}
    liquidity_score = _float_or_default(selection_features.get("liquidity_score"), 50.0)
    current_weight_pct = _float_or_default(risk_inputs.get("current_weight_pct"), 0.0)
    max_position_pct = _float_or_default(risk_inputs.get("max_position_pct"), 0.0)
    session_state = str(selection_features.get("session_state") or "")
    systemic_pullback = risk_inputs.get("systemic_pullback") or detect_systemic_pullback(
        risk_inputs.get("systemic_pullback_inputs")
    )
    tier_payload = resolve_opportunity_tier(
        ticker=ticker,
        unified_score_output=unified_score_output,
        context_payload=context_payload,
        selection_features=selection_features,
        risk_inputs={**risk_inputs, "systemic_pullback": systemic_pullback},
    )

    blocked = False
    block_reason: str | None = None
    verdict = "allowed"
    touchability = "touch_allowed"
    cap_mode = "normal"
    exposure_cap: float | None = None
    review_required = False

    if str(earnings_risk.get("level") or "").lower() == "high":
        blocked = True
        block_reason = "earnings_risk"
        reasons.append("earnings_risk")

    if not blocked and liquidity_score < 35.0:
        blocked = True
        block_reason = "liquidity_risk"
        reasons.append("liquidity_risk")

    if not blocked and max_position_pct > 0 and current_weight_pct > max_position_pct:
        blocked = True
        block_reason = "portfolio_concentration_risk"
        reasons.append("portfolio_concentration_risk")

    if blocked:
        verdict = "blocked"
        touchability = "do_not_touch"
        review_required = True
        return _with_permission(
            {
                "ticker": str(ticker).upper(),
                "as_of": as_of,
                "risk_verdict": verdict,
                "risk_touchability": touchability,
                "risk_cap_mode": cap_mode,
                "risk_exposure_cap": exposure_cap,
                "risk_blocked": True,
                "risk_block_reason": block_reason,
                "risk_review_required": review_required,
                "risk_reasons": reasons,
                **tier_payload,
                "systemic_pullback": systemic_pullback,
            }
        )

    if (
        tier_payload["opportunity_mode"] == SIGNIFICANT_OPPORTUNITY
        and not tier_payload["opportunity_mode_eligible"]
    ):
        reasons.append("significant_confluence_missing")
        return _with_permission(
            {
                "ticker": str(ticker).upper(),
                "as_of": as_of,
                "risk_verdict": "blocked",
                "risk_touchability": "do_not_touch",
                "risk_cap_mode": cap_mode,
                "risk_exposure_cap": exposure_cap,
                "risk_blocked": True,
                "risk_block_reason": "significant_confluence_missing",
                "risk_review_required": True,
                "risk_reasons": list(dict.fromkeys(reasons)),
                **tier_payload,
                "systemic_pullback": systemic_pullback,
            }
        )

    if market_regime == "Risk Off":
        verdict = "restricted"
        touchability = "touch_with_cap"
        cap_mode = "capital_preservation"
        exposure_cap = _CAPITAL_PRESERVATION_EXPOSURE_CAP
        reasons.append("macro_risk")

    if str(macro_risk.get("level") or "").lower() == "high":
        verdict = "restricted"
        touchability = "touch_with_cap"
        review_required = True
        reasons.append("macro_risk")

    if session_state == "opening_window" and verdict == "allowed":
        verdict = "restricted"
        touchability = "touch_with_cap"
        review_required = True
        reasons.append("session_risk")

    return _with_permission(
        {
            "ticker": str(ticker).upper(),
            "as_of": as_of,
            "risk_verdict": verdict,
            "risk_touchability": touchability,
            "risk_cap_mode": cap_mode,
            "risk_exposure_cap": exposure_cap,
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_review_required": review_required,
            "risk_reasons": list(dict.fromkeys(reasons)),
            **tier_payload,
            "systemic_pullback": systemic_pullback,
        }
    )


def _float_or_default(value: Any, default: float) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _with_permission(payload: dict[str, Any]) -> dict[str, Any]:
    risk_grade = _risk_grade(payload)
    permission_payload = resolve_position_permission(
        opportunity_tier=str(payload.get("opportunity_tier") or "TIER_4_NOISE"),
        risk_verdict=str(payload.get("risk_verdict") or "blocked"),
        risk_grade=risk_grade,
        core_universe_flag=bool(payload.get("core_universe_flag")),
        pullback_ladder_stage=int(payload.get("pullback_ladder_stage") or 0),
    )
    return {
        **payload,
        "risk_grade": risk_grade,
        **permission_payload,
    }


def _risk_grade(payload: dict[str, Any]) -> str:
    if bool(payload.get("risk_blocked")):
        return "HIGH"
    reasons = set(payload.get("risk_reasons") or [])
    if "macro_risk" in reasons or "session_risk" in reasons:
        return "MEDIUM"
    if str(payload.get("risk_verdict") or "").lower() == "restricted":
        return "MEDIUM"
    return "LOW"
