from __future__ import annotations

from typing import Any

DAILY_ACTIVE_PROFIT = "DAILY_ACTIVE_PROFIT"
SIGNIFICANT_OPPORTUNITY = "SIGNIFICANT_OPPORTUNITY"

DAILY_ACTIVE_PROFIT_EXPOSURE_CAP = 0.0025

_RS_POSITIVE_THRESHOLD = 55.0
_FLOW_POSITIVE_THRESHOLD = 55.0
_MOMENTUM_POSITIVE_THRESHOLD = 55.0

_SIGNIFICANT_RS_THRESHOLD = 65.0
_SIGNIFICANT_FLOW_THRESHOLD = 60.0
_SIGNIFICANT_MOMENTUM_THRESHOLD = 65.0
_SIGNIFICANT_EVENT_THRESHOLD = 55.0


def resolve_opportunity_mode(
    *,
    unified_score_output: dict[str, Any] | None = None,
    context_payload: dict[str, Any] | None = None,
    selection_features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    unified = unified_score_output or {}
    context = context_payload or {}
    features = selection_features or {}

    metrics = _mode_metrics(unified=unified, context=context, features=features)
    daily_positive = (
        metrics["rs_positive"]
        and metrics["flow_positive"]
        and metrics["momentum_positive"]
    )
    significant_confluence = (
        metrics["significant_rs"]
        and metrics["significant_flow"]
        and metrics["significant_momentum"]
        and metrics["event_or_catalyst"]
    )

    requested_mode = _normalize_mode(unified.get("opportunity_mode"))
    mode = requested_mode
    if mode is None:
        mode = SIGNIFICANT_OPPORTUNITY if significant_confluence else DAILY_ACTIVE_PROFIT

    eligible = significant_confluence if mode == SIGNIFICANT_OPPORTUNITY else daily_positive
    missing = []
    if mode == SIGNIFICANT_OPPORTUNITY:
        missing = [
            name
            for name, present in (
                ("momentum", metrics["significant_momentum"]),
                ("rs", metrics["significant_rs"]),
                ("flow", metrics["significant_flow"]),
                ("event_or_catalyst", metrics["event_or_catalyst"]),
            )
            if not present
        ]
    else:
        missing = [
            name
            for name, present in (
                ("momentum_3d", metrics["momentum_positive"]),
                ("rs_3d", metrics["rs_positive"]),
                ("flow", metrics["flow_positive"]),
            )
            if not present
        ]

    return {
        "opportunity_mode": mode,
        "opportunity_mode_eligible": eligible,
        "opportunity_mode_sizing_rule": (
            "confluence" if mode == SIGNIFICANT_OPPORTUNITY else "small_tactical"
        ),
        "opportunity_mode_missing_confluence": missing,
        "opportunity_mode_evidence": metrics,
    }


def mode_exposure_cap(opportunity_mode: str | None) -> float | None:
    if opportunity_mode == DAILY_ACTIVE_PROFIT:
        return DAILY_ACTIVE_PROFIT_EXPOSURE_CAP
    return None


def _mode_metrics(
    *,
    unified: dict[str, Any],
    context: dict[str, Any],
    features: dict[str, Any],
) -> dict[str, Any]:
    rs_score = _first_float(
        features.get("adjusted_rs_score"),
        features.get("rs_score"),
        unified.get("rs_score"),
    )
    rs_delta_3d = _first_float(features.get("rs_delta_3d"), unified.get("rs_delta_3d"))
    flow_score = _first_float(
        features.get("flow_score"),
        features.get("sector_flow_score"),
        unified.get("flow_score"),
        unified.get("sector_flow_score"),
    )
    momentum_3d_score = _first_float(
        features.get("momentum_3d_score"),
        features.get("momentum_score"),
        unified.get("momentum_3d_score"),
        unified.get("momentum_score"),
        rs_delta_3d,
    )
    event_score = _first_float(
        features.get("event_score"),
        context.get("event_score"),
        context.get("catalyst_score"),
        unified.get("event_score"),
    )
    event_ids = context.get("event_ids") or unified.get("event_ids") or []
    catalyst_present = bool(context.get("catalyst_present")) or bool(event_ids)

    rs_positive = _gte(rs_score, _RS_POSITIVE_THRESHOLD) or _gt(rs_delta_3d, 0.0)
    flow_positive = _gte(flow_score, _FLOW_POSITIVE_THRESHOLD)
    momentum_positive = _gte(momentum_3d_score, _MOMENTUM_POSITIVE_THRESHOLD) or _gt(rs_delta_3d, 0.0)
    event_or_catalyst = catalyst_present or _gte(event_score, _SIGNIFICANT_EVENT_THRESHOLD)

    return {
        "rs_score": rs_score,
        "rs_delta_3d": rs_delta_3d,
        "flow_score": flow_score,
        "momentum_3d_score": momentum_3d_score,
        "event_score": event_score,
        "event_or_catalyst": event_or_catalyst,
        "rs_positive": rs_positive,
        "flow_positive": flow_positive,
        "momentum_positive": momentum_positive,
        "significant_rs": _gte(rs_score, _SIGNIFICANT_RS_THRESHOLD),
        "significant_flow": _gte(flow_score, _SIGNIFICANT_FLOW_THRESHOLD),
        "significant_momentum": _gte(momentum_3d_score, _SIGNIFICANT_MOMENTUM_THRESHOLD),
    }


def _normalize_mode(value: Any) -> str | None:
    if value is None:
        return None
    mode = str(value).strip().upper()
    if mode in {DAILY_ACTIVE_PROFIT, SIGNIFICANT_OPPORTUNITY}:
        return mode
    return None


def _first_float(*values: Any) -> float | None:
    for value in values:
        parsed = _float_or_none(value)
        if parsed is not None:
            return parsed
    return None


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _gte(value: float | None, threshold: float) -> bool:
    return value is not None and value >= threshold


def _gt(value: float | None, threshold: float) -> bool:
    return value is not None and value > threshold
