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


def _selection_features(
    row: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    return _nested_dict(
        evidence.get("selection_features"),
        unified.get("selection_features"),
        row.get("selection_features"),
    )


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


def _base(
    *,
    family: str,
    subtype: str,
    quality: float,
    components: dict[str, Any],
) -> dict[str, Any]:
    return {
        "setup_family": family,
        "setup_subtype": subtype,
        "setup_quality_score": round(max(0.0, min(1.0, quality)), 4),
        "setup_quality_components": components,
        "score_role": "coarse_filter_only",
        "selector_alpha_status": "not_validated_for_ranking",
    }


def classify_selector_setup_family(
    row: dict[str, Any],
    score: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
) -> dict[str, Any]:
    """Classify a selector row into an observation-only setup family.

    This function must not make execution decisions. Its output is research
    metadata for attribution and dashboard explanation.
    """
    features = _selection_features(row, evidence, unified)
    active_factors = _active_factor_values(row, evidence, unified)
    tier_evidence = _tier_evidence(row, evidence, unified)
    stage = str(
        features.get("setup_maturity_stage")
        or evidence.get("setup_maturity_stage")
        or unified.get("setup_maturity_stage")
        or ""
    ).upper()
    label = str(
        features.get("setup_maturity_label")
        or evidence.get("setup_maturity_label")
        or unified.get("setup_maturity_label")
        or ""
    ).upper()
    setup_maturity_as_of = (
        features.get("setup_maturity_as_of")
        or evidence.get("setup_maturity_as_of")
        or unified.get("setup_maturity_as_of")
    )
    setup_maturity_source = (
        features.get("setup_maturity_source")
        or evidence.get("setup_maturity_source")
        or unified.get("setup_maturity_source")
    )
    setup_maturity_components = {
        key: value
        for key, value in {
            "setup_maturity_stage": stage or None,
            "setup_maturity_label": label or None,
            "setup_maturity_as_of": setup_maturity_as_of,
            "setup_maturity_source": setup_maturity_source,
        }.items()
        if value is not None
    }
    theme_pass = bool(
        unified.get("theme_cluster_pass")
        or evidence.get("theme_cluster_pass")
        or row.get("theme_cluster_pass")
    )
    theme_score = _float_or_none(
        unified.get("theme_cluster_score")
        or evidence.get("theme_cluster_score")
        or row.get("theme_cluster_score")
    )
    selector_score = _float_or_none(
        row.get("selection_score_v2")
        or score.get("selection_score_v2")
        or unified.get("selection_score_v2")
        or evidence.get("selection_score_v2")
        or row.get("short_horizon_score")
        or unified.get("short_horizon_score")
    )
    stop_pct = _stop_distance(evidence.get("entry_price"), evidence.get("stop_price"))
    rs_score = _float_or_none(active_factors.get("rs_score") or tier_evidence.get("rs_score"))
    momentum = _float_or_none(active_factors.get("momentum") or tier_evidence.get("momentum_3d_score"))
    flow_score = _float_or_none(
        active_factors.get("flow_score")
        or active_factors.get("sector_flow")
        or active_factors.get("sector_flow_score")
        or tier_evidence.get("flow_score")
    )
    rotation_alignment = _float_or_none(active_factors.get("rotation_alignment"))
    extension_score = _float_or_none(active_factors.get("extension_score"))
    extension_penalty = _float_or_none(active_factors.get("extension_penalty"))
    event_quality = _float_or_none(active_factors.get("event_quality") or tier_evidence.get("event_score"))
    chasing_bucket = str(active_factors.get("chasing_penalty_bucket") or "none").lower()

    wide_stop_high_score = stop_pct is not None and stop_pct >= 0.15 and selector_score is not None and selector_score >= 80.0
    extended_or_chasing = (
        chasing_bucket not in {"", "none", "null"}
        or (extension_penalty is not None and extension_penalty >= 10.0)
        or (extension_score is not None and extension_score >= 40.0)
    )
    if wide_stop_high_score or extended_or_chasing:
        return _base(
            family="extended_momentum_risk",
            subtype="wide_stop_high_score" if wide_stop_high_score else "extended_or_chasing",
            quality=0.25,
            components={
                "stop_distance_pct": round(stop_pct, 6) if stop_pct is not None else None,
                "selector_score": selector_score,
                "extension_score": extension_score,
                "extension_penalty": extension_penalty,
                "chasing_penalty_bucket": chasing_bucket,
            },
        )

    if event_quality is not None and event_quality >= 70.0:
        return _base(
            family="episodic_pivot",
            subtype="event_quality_momentum",
            quality=(event_quality / 100.0),
            components={
                "event_quality": event_quality,
                "rs_score": rs_score,
                "momentum": momentum,
            },
        )

    if theme_pass or (
        rotation_alignment is not None
        and rotation_alignment >= 75.0
        and rs_score is not None
        and rs_score >= 60.0
        and momentum is not None
        and momentum >= 50.0
    ):
        return _base(
            family="theme_rotation",
            subtype="theme_cluster_confirmed" if theme_pass else "rotation_alignment_confirmed",
            quality=theme_score if theme_score is not None else (rotation_alignment or 65.0) / 100.0,
            components={
                "theme_cluster_pass": theme_pass,
                "theme_cluster_score": theme_score,
                "theme_cluster_reason": unified.get("theme_cluster_reason") or evidence.get("theme_cluster_reason"),
                "rotation_alignment": rotation_alignment,
                "rs_score": rs_score,
                "momentum": momentum,
            },
        )

    if stage == "STAGE_2_ADVANCE" and label in {"SETUP_READY", "EARLY"}:
        quality = 0.75 if label == "SETUP_READY" else 0.6
        return _base(
            family="stage2_pullback",
            subtype=f"stage2_{label.lower()}",
            quality=quality,
            components=setup_maturity_components,
        )

    if stage == "STAGE_2_ADVANCE" and label == "EXTENDED":
        return _base(
            family="extended_momentum_risk",
            subtype="stage2_extended_maturity",
            quality=0.25,
            components=setup_maturity_components,
        )

    if (
        rs_score is not None
        and rs_score >= 80.0
        and flow_score is not None
        and flow_score >= 60.0
        and (momentum is None or momentum < 70.0)
        and chasing_bucket in {"", "none", "null"}
        and (extension_penalty is None or extension_penalty < 10.0)
        and (extension_score is None or extension_score < 40.0)
    ):
        quality = (0.60 * rs_score + 0.30 * flow_score + 0.10 * (momentum or 50.0)) / 100.0
        return _base(
            family="rs_flow_pullback",
            subtype="strong_rs_flow_momentum_lag",
            quality=quality,
            components={
                "rs_score": rs_score,
                "flow_score": flow_score,
                "momentum": momentum,
                "extension_score": extension_score,
                "extension_penalty": extension_penalty,
                "chasing_penalty_bucket": chasing_bucket,
            },
        )

    if (
        rs_score is not None
        and rs_score >= 70.0
        and momentum is not None
        and momentum >= 70.0
        and chasing_bucket in {"", "none", "null"}
        and (extension_penalty is None or extension_penalty < 10.0)
        and (extension_score is None or extension_score < 40.0)
    ):
        quality = (0.45 * rs_score + 0.45 * momentum + 0.10 * (rotation_alignment or 50.0)) / 100.0
        return _base(
            family="momentum_breakout",
            subtype="rs_momentum_clean_extension",
            quality=quality,
            components={
                "rs_score": rs_score,
                "momentum": momentum,
                "rotation_alignment": rotation_alignment,
                "extension_score": extension_score,
                "extension_penalty": extension_penalty,
                "chasing_penalty_bucket": chasing_bucket,
            },
        )

    if bool(features.get("range_expansion_flag")) or bool(evidence.get("range_expansion_flag")):
        return _base(
            family="momentum_breakout",
            subtype="range_expansion",
            quality=0.65,
            components={
                "range_expansion_flag": True,
                "volume_surge": features.get("volume_surge") or evidence.get("volume_surge"),
            },
        )

    if bool(features.get("episodic_pivot_flag")) or bool(evidence.get("episodic_pivot_flag")):
        return _base(
            family="episodic_pivot",
            subtype="gap_volume_catalyst",
            quality=0.7,
            components={
                "episodic_pivot_flag": True,
                "gap_pct": features.get("gap_pct") or evidence.get("gap_pct"),
                "catalyst_type": features.get("catalyst_type") or evidence.get("catalyst_type"),
            },
        )

    if stage and label:
        return _base(
            family="unclassified",
            subtype="structural_stage_not_bullish_setup",
            quality=0.0,
            components=setup_maturity_components,
        )

    return _base(
        family="unclassified",
        subtype="insufficient_setup_evidence",
        quality=0.0,
        components={},
    )
