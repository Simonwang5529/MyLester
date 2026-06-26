from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EntryStateInputs:
    flow_score: float | None
    relative_strength_score: float
    relative_volume_score: float
    recovery_score: float
    price_above_vwap: bool
    vwap_distance_pct: float | None
    orb_breakout: bool
    minutes_above_vwap: float
    sector_rotation_score: float | None
    portfolio_value: float = 100_000.0


@dataclass(frozen=True)
class EntryStateResult:
    state: str            # INVALID | CONSTRUCTIVE | PROBE | CONFIRMED | SCALE
    deployment_limit: float
    action: str           # no_deploy | watch | deploy_probe | deploy_confirmed | deploy_scale
    entry_score: float    # display only — not used for deployment
    downgrade_reason: str | None


_STATE_ORDER = ["INVALID", "CONSTRUCTIVE", "PROBE", "CONFIRMED", "SCALE"]

_REC_FLOORS = {
    "CONSTRUCTIVE": 50.0,
    "PROBE": 70.0,
    "CONFIRMED": 75.0,
    "SCALE": 75.0,
}

_RS_FLOORS = {
    "CONSTRUCTIVE": 60.0,
    "PROBE": 80.0,
    "CONFIRMED": 80.0,
    "SCALE": 80.0,
}


def evaluate_entry_state(inputs: EntryStateInputs) -> EntryStateResult:
    flow = inputs.flow_score if inputs.flow_score is not None else 50.0
    sector = inputs.sector_rotation_score if inputs.sector_rotation_score is not None else 0.0

    state = _resolve_state(inputs, flow, sector)
    downgrade_reason = _check_downgrade(inputs, state)
    if downgrade_reason:
        state = _downgrade(state)

    return EntryStateResult(
        state=state,
        deployment_limit=_deployment_limit(state, inputs.portfolio_value),
        action=_action(state),
        entry_score=round(_entry_score(inputs), 1),
        downgrade_reason=downgrade_reason,
    )


def _resolve_state(inputs: EntryStateInputs, flow: float, sector: float) -> str:
    rs = inputs.relative_strength_score
    rv = inputs.relative_volume_score
    rec = inputs.recovery_score
    pvwap = inputs.price_above_vwap
    mav = inputs.minutes_above_vwap

    # INVALID — hard floors; flow floor only applies when flow_score is explicitly provided
    if rec < 30 or rs < 40:
        return "INVALID"
    if inputs.flow_score is not None and inputs.flow_score < 60:
        return "INVALID"

    # CONSTRUCTIVE — minimum viable set
    if not (rec >= 50 and rs >= 60 and pvwap):
        return "INVALID"

    # PROBE — stronger conditions
    if not (flow >= 70 and rec >= 70 and rs >= 80 and pvwap):
        return "CONSTRUCTIVE"

    # CONFIRMED — PROBE conditions met + time above VWAP
    if not (mav >= 30 and rs >= 80 and rec >= 75):
        return "PROBE"

    # SCALE — exceptional flow + volume + sector rotation
    if not (flow >= 85 and rv >= 80 and sector >= 80):
        return "CONFIRMED"

    return "SCALE"


# Redundant with _resolve_state in pure-function mode; preserved for explicit downgrade_reason reporting.
def _check_downgrade(inputs: EntryStateInputs, state: str) -> str | None:
    if state == "INVALID":
        return None
    if not inputs.price_above_vwap:
        return "price_below_vwap"
    rec_floor = _REC_FLOORS.get(state, 0.0)
    if inputs.recovery_score < rec_floor:
        return "recovery_score_drop"
    rs_floor = _RS_FLOORS.get(state, 0.0)
    if inputs.relative_strength_score < rs_floor:
        return "relative_strength_collapse"
    return None


def _downgrade(state: str) -> str:
    idx = _STATE_ORDER.index(state)
    return _STATE_ORDER[max(0, idx - 1)]


def _deployment_limit(state: str, portfolio_value: float) -> float:
    if state == "PROBE":
        return min(portfolio_value * 0.005, 250.0)
    if state == "CONFIRMED":
        return min(portfolio_value * 0.01, 500.0)
    if state == "SCALE":
        return min(portfolio_value * 0.02, 1000.0)
    return 0.0


def _action(state: str) -> str:
    return {
        "INVALID": "no_deploy",
        "CONSTRUCTIVE": "watch",
        "PROBE": "deploy_probe",
        "CONFIRMED": "deploy_confirmed",
        "SCALE": "deploy_scale",
    }.get(state, "no_deploy")


def _entry_score(inputs: EntryStateInputs) -> float:
    vwap_score = 50.0 + (inputs.vwap_distance_pct if inputs.vwap_distance_pct is not None else 0.0) * 1000.0
    vwap_score = max(0.0, min(100.0, vwap_score))
    return (
        0.35 * inputs.recovery_score
        + 0.25 * inputs.relative_strength_score
        + 0.20 * vwap_score
        + 0.20 * inputs.relative_volume_score
    )
