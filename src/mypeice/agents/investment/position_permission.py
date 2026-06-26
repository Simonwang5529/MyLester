from __future__ import annotations

from typing import Any

NONE = "NONE"
MICRO = "MICRO"
SMALL = "SMALL"
NORMAL = "NORMAL"
LARGE = "LARGE"
PYRAMID_ALLOWED = "PYRAMID_ALLOWED"

_ORDER = [NONE, MICRO, SMALL, NORMAL, LARGE, PYRAMID_ALLOWED]

_BASE_MAX_POSITION_PCT = {
    NONE: 0.0,
    MICRO: 0.001,
    SMALL: 0.01,
    NORMAL: 0.025,
    LARGE: 0.05,
    PYRAMID_ALLOWED: 0.20,
}


def resolve_position_permission(
    *,
    opportunity_tier: str,
    risk_verdict: str,
    risk_grade: str,
    core_universe_flag: bool,
    pullback_ladder_stage: int | None = None,
) -> dict[str, Any]:
    permission = _base_permission(
        opportunity_tier=opportunity_tier,
        risk_grade=risk_grade,
        core_universe_flag=core_universe_flag,
        pullback_ladder_stage=pullback_ladder_stage,
    )
    permission = _apply_risk_verdict(permission, risk_verdict)

    return {
        "position_permission": permission,
        "max_position_pct": _BASE_MAX_POSITION_PCT[permission],
        "max_positions": 3 if permission == SMALL else None,
        "tight_stop_required": permission == SMALL,
        "permission_reason": _permission_reason(opportunity_tier, permission),
    }


def permission_rank(permission: str | None) -> int:
    if permission in _ORDER:
        return _ORDER.index(str(permission))
    return 0


def _base_permission(
    *,
    opportunity_tier: str,
    risk_grade: str,
    core_universe_flag: bool,
    pullback_ladder_stage: int | None,
) -> str:
    tier = str(opportunity_tier or "").upper()

    if tier == "TIER_4_NOISE":
        return NONE
    if tier == "TIER_3_WATCH":
        return MICRO
    if tier == "TIER_2_DAILY_TRADE":
        return SMALL
    if tier == "TIER_1_SIGNIFICANT":
        return SMALL
    if tier == "TIER_0_SYSTEMIC_PULLBACK":
        return SMALL
    return NONE


def _apply_risk_verdict(permission: str, risk_verdict: str) -> str:
    verdict = str(risk_verdict or "").lower()
    if verdict == "blocked":
        return NONE
    if verdict == "restricted" and permission_rank(permission) > permission_rank(NORMAL):
        return NORMAL
    return permission


def _permission_reason(opportunity_tier: str, permission: str) -> str:
    return f"{str(opportunity_tier or 'UNKNOWN').lower()}_maps_to_{permission.lower()}"
