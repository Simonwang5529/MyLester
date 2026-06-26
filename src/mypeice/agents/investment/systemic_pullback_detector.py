from __future__ import annotations

from typing import Any


def detect_systemic_pullback(market_inputs: dict[str, Any] | None) -> dict[str, Any]:
    inputs = market_inputs or {}
    spy_drawdown = abs(_float_or_default(inputs.get("spy_drawdown_pct"), 0.0))
    qqq_drawdown = abs(_float_or_default(inputs.get("qqq_drawdown_pct"), 0.0))
    max_drawdown = max(spy_drawdown, qqq_drawdown)

    stage = _stage_from_drawdown(max_drawdown)
    recovery_evidence = bool(inputs.get("recovery_evidence"))
    macro_structurally_broken = bool(inputs.get("macro_structurally_broken"))
    pyramid_allowed = stage >= 4 and recovery_evidence and not macro_structurally_broken

    return {
        "systemic_pullback_active": stage > 0,
        "pullback_ladder_stage": stage,
        "spy_drawdown_pct": round(spy_drawdown, 2),
        "qqq_drawdown_pct": round(qqq_drawdown, 2),
        "vix_shock": bool(inputs.get("vix_shock")),
        "liquidity_stress": bool(inputs.get("liquidity_stress")),
        "macro_panic": bool(inputs.get("macro_panic")),
        "recovery_evidence": recovery_evidence,
        "macro_structurally_broken": macro_structurally_broken,
        "pyramid_allowed": pyramid_allowed,
        "position_permission_hint": _permission_hint(stage, pyramid_allowed),
    }


def _stage_from_drawdown(drawdown_pct: float) -> int:
    if drawdown_pct >= 15.0:
        return 4
    if drawdown_pct >= 12.0:
        return 3
    if drawdown_pct >= 8.0:
        return 2
    if drawdown_pct >= 5.0:
        return 1
    return 0


def _permission_hint(stage: int, pyramid_allowed: bool) -> str:
    if stage <= 0:
        return "NONE"
    if stage == 1:
        return "MICRO"
    if stage == 2:
        return "NORMAL"
    if stage == 3:
        return "LARGE"
    return "PYRAMID_ALLOWED" if pyramid_allowed else "LARGE"


def _float_or_default(value: Any, default: float) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default
