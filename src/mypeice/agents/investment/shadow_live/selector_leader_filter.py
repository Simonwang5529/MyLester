from __future__ import annotations

from typing import Any


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed != parsed:
        return None
    return parsed


def _nested_dict(*values: Any) -> dict[str, Any]:
    for value in values:
        if isinstance(value, dict):
            return value
    return {}


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _active_factor_values(
    row: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    return _nested_dict(
        row.get("active_factor_values"),
        evidence.get("active_factor_values"),
        unified.get("active_factor_values"),
    )


def _selection_features(
    row: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    return _nested_dict(
        row.get("selection_features"),
        evidence.get("selection_features"),
        unified.get("selection_features"),
    )


def _tier_evidence(
    row: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    tier_payload = _nested_dict(
        row.get("tier_payload"),
        evidence.get("tier_payload"),
        unified.get("tier_payload"),
    )
    return _nested_dict(
        tier_payload.get("opportunity_mode_evidence"),
        row.get("opportunity_mode_evidence"),
        evidence.get("opportunity_mode_evidence"),
        unified.get("opportunity_mode_evidence"),
    )


def _stop_distance(entry_price: Any, stop_price: Any) -> float | None:
    entry = _float_or_none(entry_price)
    stop = _float_or_none(stop_price)
    if entry is None or stop is None or entry <= 0.0:
        return None
    return abs(entry - stop) / entry


def classify_selector_leader_filter(
    row: dict[str, Any],
    score: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    """Observation-only leader filter.

    The output is a pass/fail/insufficient label for research attribution. It
    must not change rank, execution eligibility, position sizing, or gates.
    """

    active = _active_factor_values(row, evidence, unified)
    features = _selection_features(row, evidence, unified)
    tier = _tier_evidence(row, evidence, unified)
    rs_score = _float_or_none(_first_present(
        active.get("rs_score"),
        active.get("relative_strength"),
        active.get("adjusted_rs_score"),
        tier.get("rs_score"),
        features.get("rs_score"),
    ))
    momentum = _float_or_none(_first_present(
        active.get("momentum"),
        active.get("momentum_3d_score"),
        tier.get("momentum_3d_score"),
        features.get("momentum_3d_score"),
    ))
    flow_score = _float_or_none(_first_present(
        active.get("flow_score"),
        active.get("sector_flow"),
        active.get("sector_flow_score"),
        tier.get("flow_score"),
        features.get("flow_score"),
    ))
    liquidity = _float_or_none(_first_present(
        active.get("liquidity_score"),
        active.get("liquidity"),
        evidence.get("liquidity_score"),
    ))
    rotation_alignment = _float_or_none(active.get("rotation_alignment"))
    extension_score = _float_or_none(active.get("extension_score"))
    extension_penalty = _float_or_none(active.get("extension_penalty"))
    chasing_bucket = str(active.get("chasing_penalty_bucket") or "none").lower()
    stop_pct = _stop_distance(evidence.get("entry_price"), evidence.get("stop_price"))

    price_vs_52w_high = _float_or_none(_first_present(
        active.get("price_vs_52w_high"),
        features.get("price_vs_52w_high"),
        evidence.get("price_vs_52w_high"),
    ))
    distance_to_52w_high_pct = _float_or_none(_first_present(
        active.get("distance_to_52w_high_pct"),
        features.get("distance_to_52w_high_pct"),
        evidence.get("distance_to_52w_high_pct"),
    ))
    above_20dma = _bool_or_none(_first_present(active.get("above_20dma"), features.get("above_20dma")))
    above_50dma = _bool_or_none(_first_present(active.get("above_50dma"), features.get("above_50dma")))

    missing_core = [
        name
        for name, value in (
            ("rs_score", rs_score),
            ("momentum", momentum),
            ("liquidity", liquidity),
        )
        if value is None
    ]

    extension_risk = (
        chasing_bucket not in {"", "none", "null"}
        or (extension_penalty is not None and extension_penalty >= 10.0)
        or (extension_score is not None and extension_score >= 40.0)
        or (stop_pct is not None and stop_pct >= 0.15)
    )
    reasons: list[str] = []
    if rs_score is not None and rs_score >= 70.0:
        reasons.append("rs_leader")
    if momentum is not None and momentum >= 60.0:
        reasons.append("positive_momentum")
    if flow_score is not None and flow_score >= 50.0:
        reasons.append("flow_support")
    if rotation_alignment is not None and rotation_alignment >= 60.0:
        reasons.append("rotation_support")
    if liquidity is not None and liquidity >= 40.0:
        reasons.append("liquidity_ok")
    if extension_risk:
        reasons.append("extension_or_stop_risk")

    component_scores = [
        _scale(rs_score, 50.0, 90.0),
        _scale(momentum, 40.0, 90.0),
        _scale(flow_score, 30.0, 90.0),
        _scale(liquidity, 30.0, 80.0),
    ]
    clean_scores = [value for value in component_scores if value is not None]
    leader_score = sum(clean_scores) / len(clean_scores) if clean_scores else 0.0
    if rotation_alignment is not None:
        leader_score = 0.85 * leader_score + 0.15 * _scale(rotation_alignment, 40.0, 90.0)
    if extension_risk:
        leader_score = min(leader_score, 0.49)

    if missing_core:
        status = "insufficient_features"
        passed = False
        reasons.append("missing_core_features")
    else:
        passed = (
            rs_score is not None
            and rs_score >= 70.0
            and momentum is not None
            and momentum >= 60.0
            and liquidity is not None
            and liquidity >= 40.0
            and not extension_risk
        )
        status = "pass" if passed else "fail"

    return {
        "leader_filter_pass": passed,
        "leader_filter_status": status,
        "leader_filter_score": round(max(0.0, min(1.0, leader_score)), 4),
        "leader_filter_reasons": sorted(set(reasons)),
        "leader_filter_components": {
            "rs_score": rs_score,
            "momentum": momentum,
            "flow_score": flow_score,
            "liquidity": liquidity,
            "rotation_alignment": rotation_alignment,
            "extension_score": extension_score,
            "extension_penalty": extension_penalty,
            "chasing_penalty_bucket": chasing_bucket,
            "stop_distance_pct": round(stop_pct, 6) if stop_pct is not None else None,
            "price_vs_52w_high": price_vs_52w_high,
            "distance_to_52w_high_pct": distance_to_52w_high_pct,
            "above_20dma": above_20dma,
            "above_50dma": above_50dma,
            "missing_core_features": missing_core,
        },
        "leader_filter_role": "observation_only_filter_label",
        "leader_filter_alpha_status": "not_validated_for_ranking",
    }


def _scale(value: float | None, low: float, high: float) -> float | None:
    if value is None:
        return None
    if high <= low:
        return None
    return max(0.0, min(1.0, (value - low) / (high - low)))


def _bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    lowered = str(value).strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    return None
