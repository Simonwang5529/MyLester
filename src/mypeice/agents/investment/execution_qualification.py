from __future__ import annotations

from typing import Any

from mypeice.agents.investment.opportunity_mode import (
    DAILY_ACTIVE_PROFIT,
    DAILY_ACTIVE_PROFIT_EXPOSURE_CAP,
    SIGNIFICANT_OPPORTUNITY,
    mode_exposure_cap,
)
from mypeice.agents.investment.position_permission import MICRO, NONE

RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL = "risky_bucket_followthrough_protocol"
ADD_ALLOWED = "ADD_ALLOWED"


def qualify_execution(
    *,
    ticker: str,
    as_of: str,
    risk_output: dict[str, Any],
    execution_inputs: dict[str, Any],
) -> dict[str, Any]:
    allocation_planned_amount = _float_or_default(
        execution_inputs.get("allocation_planned_amount")
        if execution_inputs.get("allocation_planned_amount") is not None
        else execution_inputs.get("planned_amount"),
        0.0,
    )
    planned_amount = allocation_planned_amount
    first_tranche_pct = _float_or_default(execution_inputs.get("first_tranche_pct"), 0.25)
    distance_to_upper_pct = _float_or_none(execution_inputs.get("distance_to_upper_pct"))
    entry_zone = execution_inputs.get("entry_zone") or {"type": "unknown"}
    opportunity_mode = _resolve_mode(risk_output, execution_inputs)
    mode_eligible = _resolve_mode_eligible(risk_output, execution_inputs)
    permission_fields = _permission_fields(risk_output)
    mode_fields = {
        **_mode_fields(opportunity_mode=opportunity_mode, mode_eligible=mode_eligible),
        **permission_fields,
    }
    protocol_fields = _risk_protocol_fields(
        risk_output=risk_output,
        execution_inputs=execution_inputs,
        opportunity_mode=opportunity_mode,
    )

    if bool(risk_output.get("risk_blocked")):
        return {
            "ticker": str(ticker).upper(),
            "as_of": as_of,
            "execution_status": "watch_only",
            "actionable_today": False,
            "next_execution_window": "regular_intraday",
            "entry_status": "watch_only",
            "entry_blocked": True,
            "entry_block_reason": risk_output.get("risk_block_reason"),
            "same_day_plan": {
                "actionable_today": False,
                "today_action": "watch",
                "today_trigger": "Risk layer blocked fresh execution.",
            },
            "entry_zone": entry_zone,
            "planned_amount": 0.0,
            "allocation_planned_amount": round(allocation_planned_amount, 2),
            "first_tranche_pct": 0.0,
            "first_tranche_amount": 0.0,
            "execution_reasons": [str(risk_output.get("risk_block_reason") or "risk_blocked")],
            "invalidation": None,
            **protocol_fields,
            **mode_fields,
        }

    if _is_watch_only_permission(permission_fields):
        return {
            "ticker": str(ticker).upper(),
            "as_of": as_of,
            "execution_status": "watch_only",
            "actionable_today": False,
            "next_execution_window": "regular_intraday",
            "entry_status": "watch_only",
            "entry_blocked": True,
            "entry_block_reason": "opportunity_tier_watch_only",
            "same_day_plan": {
                "actionable_today": False,
                "today_action": "watch",
                "today_trigger": "Opportunity tier permits monitoring only.",
            },
            "entry_zone": entry_zone,
            "planned_amount": 0.0,
            "allocation_planned_amount": round(allocation_planned_amount, 2),
            "first_tranche_pct": 0.0,
            "first_tranche_amount": 0.0,
            "execution_reasons": ["opportunity_tier_watch_only"],
            "invalidation": None,
            **protocol_fields,
            **mode_fields,
        }

    if not mode_eligible:
        return {
            "ticker": str(ticker).upper(),
            "as_of": as_of,
            "execution_status": "watch_only",
            "actionable_today": False,
            "next_execution_window": "regular_intraday",
            "entry_status": "watch_only",
            "entry_blocked": True,
            "entry_block_reason": "opportunity_mode_not_eligible",
            "same_day_plan": {
                "actionable_today": False,
                "today_action": "watch",
                "today_trigger": "Opportunity mode eligibility is incomplete.",
            },
            "entry_zone": entry_zone,
            "planned_amount": 0.0,
            "allocation_planned_amount": round(allocation_planned_amount, 2),
            "first_tranche_pct": 0.0,
            "first_tranche_amount": 0.0,
            "execution_reasons": ["opportunity_mode_not_eligible"],
            "invalidation": None,
            **protocol_fields,
            **mode_fields,
        }

    if allocation_planned_amount <= 0:
        return {
            "ticker": str(ticker).upper(),
            "as_of": as_of,
            "execution_status": "watch_only",
            "actionable_today": False,
            "next_execution_window": "regular_intraday",
            "entry_status": "watch_only",
            "entry_blocked": True,
            "entry_block_reason": "no_buy_plan",
            "same_day_plan": {
                "actionable_today": False,
                "today_action": "watch",
                "today_trigger": "No active buy plan amount is available.",
            },
            "entry_zone": entry_zone,
            "planned_amount": 0.0,
            "allocation_planned_amount": round(allocation_planned_amount, 2),
            "first_tranche_pct": 0.0,
            "first_tranche_amount": 0.0,
            "execution_reasons": ["no_buy_plan"],
            "invalidation": None,
            **protocol_fields,
            **mode_fields,
        }

    if distance_to_upper_pct is None or distance_to_upper_pct > 3.0:
        return {
            "ticker": str(ticker).upper(),
            "as_of": as_of,
            "execution_status": "wait_pullback",
            "actionable_today": False,
            "next_execution_window": "regular_intraday",
            "entry_status": "watch_only",
            "entry_blocked": True,
            "entry_block_reason": "entry_zone_too_far",
            "same_day_plan": {
                "actionable_today": False,
                "today_action": "wait_pullback",
                "today_trigger": "Price is too far above the intended entry zone.",
            },
            "entry_zone": entry_zone,
            "planned_amount": 0.0,
            "allocation_planned_amount": round(allocation_planned_amount, 2),
            "first_tranche_pct": 0.0,
            "first_tranche_amount": 0.0,
            "execution_reasons": ["entry_zone_too_far"],
            "invalidation": None,
            **protocol_fields,
            **mode_fields,
        }

    exposure_cap = _float_or_none(risk_output.get("risk_exposure_cap"))
    account_value = _float_or_default(execution_inputs.get("account_value"), 0.0)
    if exposure_cap is not None and account_value > 0:
        planned_amount = min(planned_amount, round(exposure_cap * account_value, 2))

    mode_cap = mode_exposure_cap(opportunity_mode)
    if mode_cap is not None and account_value > 0:
        planned_amount = min(planned_amount, round(mode_cap * account_value, 2))
    permission_cap = _float_or_none(permission_fields.get("max_position_pct"))
    if permission_cap is not None and account_value > 0:
        planned_amount = min(planned_amount, round(permission_cap * account_value, 2))
    if opportunity_mode == DAILY_ACTIVE_PROFIT:
        first_tranche_pct = min(first_tranche_pct, 0.20)
        first_tranche_pct *= _float_or_default(
            protocol_fields.get("initial_tranche_multiplier"),
            1.0,
        )

    first_tranche_amount = round(planned_amount * first_tranche_pct, 2)
    return {
        "ticker": str(ticker).upper(),
        "as_of": as_of,
        "execution_status": "ready_now",
        "actionable_today": True,
        "next_execution_window": "now",
        "entry_status": "buy_now",
        "entry_blocked": False,
        "entry_block_reason": None,
        "same_day_plan": {
            "actionable_today": True,
            "today_action": "buy_now",
            "today_trigger": "Price is close enough to the entry zone for a starter tranche.",
        },
        "entry_zone": entry_zone,
        "planned_amount": round(planned_amount, 2),
        "allocation_planned_amount": round(allocation_planned_amount, 2),
        "first_tranche_pct": round(first_tranche_pct, 2),
        "first_tranche_amount": first_tranche_amount,
        "execution_reasons": [],
        "invalidation": None,
        **protocol_fields,
        **mode_fields,
    }


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _float_or_default(value: Any, default: float) -> float:
    parsed = _float_or_none(value)
    return default if parsed is None else parsed


def _resolve_mode(risk_output: dict[str, Any], execution_inputs: dict[str, Any]) -> str | None:
    raw = execution_inputs.get("opportunity_mode") or risk_output.get("opportunity_mode")
    if raw is None:
        return None
    mode = str(raw).strip().upper()
    if mode in {DAILY_ACTIVE_PROFIT, SIGNIFICANT_OPPORTUNITY}:
        return mode
    return None


def _resolve_mode_eligible(
    risk_output: dict[str, Any],
    execution_inputs: dict[str, Any],
) -> bool:
    raw = execution_inputs.get("opportunity_mode_eligible")
    if raw is None:
        raw = risk_output.get("opportunity_mode_eligible")
    if raw is None:
        return True
    return bool(raw)


def _mode_fields(*, opportunity_mode: str | None, mode_eligible: bool) -> dict[str, Any]:
    sizing_rule = None
    if opportunity_mode == DAILY_ACTIVE_PROFIT:
        sizing_rule = "small_tactical"
    elif opportunity_mode == SIGNIFICANT_OPPORTUNITY:
        sizing_rule = "confluence"
    return {
        "opportunity_mode": opportunity_mode,
        "opportunity_mode_eligible": mode_eligible,
        "mode_sizing_rule": sizing_rule,
        "mode_exposure_cap": (
            DAILY_ACTIVE_PROFIT_EXPOSURE_CAP
            if opportunity_mode == DAILY_ACTIVE_PROFIT
            else None
        ),
    }


def _permission_fields(risk_output: dict[str, Any]) -> dict[str, Any]:
    return {
        "opportunity_tier": risk_output.get("opportunity_tier"),
        "position_permission": risk_output.get("position_permission"),
        "risk_grade": risk_output.get("risk_grade"),
        "max_position_pct": risk_output.get("max_position_pct"),
        "max_positions": risk_output.get("max_positions"),
        "tight_stop_required": risk_output.get("tight_stop_required"),
        "pullback_ladder_stage": risk_output.get("pullback_ladder_stage"),
        "core_universe_flag": risk_output.get("core_universe_flag"),
    }


def _is_watch_only_permission(permission_fields: dict[str, Any]) -> bool:
    permission = permission_fields.get("position_permission")
    if permission is None:
        return False
    if str(permission) in {NONE, MICRO}:
        return True
    tier = permission_fields.get("opportunity_tier")
    return str(tier or "") in {"TIER_4_NOISE", "TIER_3_WATCH"}


def _risk_protocol_fields(
    *,
    risk_output: dict[str, Any],
    execution_inputs: dict[str, Any],
    opportunity_mode: str | None,
) -> dict[str, Any]:
    if opportunity_mode != DAILY_ACTIVE_PROFIT:
        return {
            "risk_bucket": "normal",
            "initial_tranche_multiplier": 1.0,
            "add_allowed": False,
            "same_day_add_allowed": False,
            "invalidation_stop_type": None,
            "protocol_name": None,
        }

    volatility_bucket = _normalized_bucket(
        execution_inputs.get("volatility_bucket")
        if execution_inputs.get("volatility_bucket") is not None
        else risk_output.get("volatility_bucket")
    )
    if volatility_bucket == "unknown":
        volatility_bucket = _volatility_bucket_from_score(
            execution_inputs.get("volatility_score")
            if execution_inputs.get("volatility_score") is not None
            else risk_output.get("volatility_score")
        )

    market_cap_bucket = _normalized_bucket(
        execution_inputs.get("market_cap_bucket")
        if execution_inputs.get("market_cap_bucket") is not None
        else risk_output.get("market_cap_bucket")
    )
    if market_cap_bucket == "unknown":
        market_cap_bucket = _market_cap_bucket_from_sector(
            execution_inputs.get("sector")
            if execution_inputs.get("sector") is not None
            else risk_output.get("sector")
        )

    very_high_volatility = volatility_bucket == "very_high"
    small_cap = market_cap_bucket == "small_cap"
    if very_high_volatility and small_cap:
        risk_bucket = "very_high_volatility_small_cap"
        initial_tranche_multiplier = 0.25
    elif very_high_volatility:
        risk_bucket = "very_high_volatility"
        initial_tranche_multiplier = 0.33
    elif small_cap:
        risk_bucket = "small_cap"
        initial_tranche_multiplier = 0.50
    else:
        risk_bucket = "normal"
        initial_tranche_multiplier = 1.0

    add_allowed = str(
        execution_inputs.get("small_trade_upgrade_state")
        or risk_output.get("small_trade_upgrade_state")
        or ""
    ).upper() == ADD_ALLOWED

    return {
        "risk_bucket": risk_bucket,
        "initial_tranche_multiplier": initial_tranche_multiplier,
        "add_allowed": add_allowed,
        "same_day_add_allowed": False,
        "invalidation_stop_type": (
            "wide_fixed_invalidation_stop"
            if risk_bucket != "normal"
            else "standard_fixed_invalidation_stop"
        ),
        "protocol_name": RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL,
    }


def _normalized_bucket(value: Any) -> str:
    if value is None:
        return "unknown"
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return normalized or "unknown"


def _market_cap_bucket_from_sector(value: Any) -> str:
    normalized = _normalized_bucket(value)
    if normalized == "small_cap":
        return "small_cap"
    return "unknown"


def _volatility_bucket_from_score(value: Any) -> str:
    score = _float_or_none(value)
    if score is None:
        return "unknown"
    if score <= 35:
        return "very_high"
    if score <= 50:
        return "high"
    if score >= 75:
        return "low"
    return "medium"
