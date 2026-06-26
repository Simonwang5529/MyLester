from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import uuid

from mypeice.agents.investment.storage import InvestmentStore


FACTOR_CATEGORIES = {
    "Price": {
        "relative_strength",
        "relative_strength_rank",
        "momentum",
        "trend",
        "extension_score",
    },
    "Flow": {
        "sector_flow",
        "industry_flow",
        "volume_expansion",
        "liquidity",
        "capital_flow_score",
    },
    "Macro": {
        "risk_off_score",
        "regime_confidence",
        "macro_shock",
        "rates_sensitivity",
    },
    "Event": {
        "rotation_alignment",
        "event_quality",
        "catalyst_quality",
        "news_freshness",
    },
    "Thesis": {
        "thesis_score",
    },
    "Experience": {
        "experience_score",
        "failure_score",
        "survivor_score",
        "failure_memory_score",
        "pattern_expectation_score",
        "pattern_confidence",
    },
    "Routing": {"regime_fit_score"},
}

FACTOR_DEFINITIONS = {
    "relative_strength": {"category": "Price", "description": "Relative strength rank-based score"},
    "momentum": {"category": "Price", "description": "Momentum score"},
    "trend": {"category": "Price", "description": "Short-horizon trend score"},
    "rotation_alignment": {"category": "Event", "description": "Style/rotation alignment confidence"},
    "sector_flow": {"category": "Flow", "description": "Sector flow score"},
    "industry_flow": {"category": "Flow", "description": "Industry flow score"},
    "extension_score": {"category": "Price", "description": "Setup extension score"},
    "risk_off_score": {"category": "Macro", "description": "Market-risk regime score"},
    "event_quality": {"category": "Event", "description": "Catalyst/event quality score"},
    "news_freshness": {"category": "Event", "description": "Recency of catalyst information"},
    "thesis_score": {"category": "Thesis", "description": "Thesis quality / conviction score"},
    "volume_expansion": {"category": "Flow", "description": "Volume expansion score"},
    "regime_confidence": {"category": "Macro", "description": "Regime confidence"},
    "experience_score": {"category": "Experience", "description": "Experience / execution confidence"},
    "failure_score": {"category": "Experience", "description": "Outcome-informed failure risk score"},
    "survivor_score": {"category": "Experience", "description": "Survival/consistency score from past signals"},
    "failure_memory_score": {"category": "Experience", "description": "Net failure-memory ranking score"},
    "pattern_expectation_score": {"category": "Experience", "description": "Shadow score implied by learned experience patterns"},
    "pattern_confidence": {"category": "Experience", "description": "Confidence of the learned pattern expectation"},
    "regime_fit_score": {"category": "Routing", "description": "Shadow regime-router fitness score for the active market regime"},
    "relative_strength_rank": {"category": "Price", "description": "Rank based relative-strength fallback"},
    "relative_strength_delta": {"category": "Price", "description": "Recent RS delta"},
    "predictive_signal_score": {"category": "Experience", "description": "Predictive signal strength"},
    "thesis_directness_score": {"category": "Experience", "description": "Thesis directness"},
    "confirmation_score": {"category": "Experience", "description": "Evidence confirmation"},
    "profit_quality_score": {"category": "Price", "description": "Profit-quality score"},
    "upside_quality": {"category": "Price", "description": "Upside expectation"},
    "catalyst_quality": {"category": "Event", "description": "Catalyst quality"},
    "capital_flow_score": {"category": "Flow", "description": "Overall capital-flow score"},
    "liquidity": {"category": "Flow", "description": "Liquidity quality"},
}

OPPORTUNITY_RANKING_WEIGHTS = {
    "relative_strength": 0.40,
    "rotation_alignment": 0.20,
    "sector_flow": 0.20,
    "event_quality": 0.12,
    "experience_score": 0.08,
}

ACTIVE_OPPORTUNITY_WEIGHTS = {
    "capital_flow_score": 0.20,
    "predictive_signal_score": 0.16,
    "thesis_score": 0.14,
    "thesis_directness_score": 0.09,
    "confirmation_score": 0.09,
    "profit_quality_score": 0.10,
    "upside_quality": 0.08,
    "catalyst_quality": 0.06,
    "failure_memory_score": 0.08,
}


def _to_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _coerce_factor(value: Any) -> float | None:
    parsed = _to_float(value)
    if parsed is None:
        return None
    if -1000.0 <= parsed <= 1000.0 and abs(parsed) < 1.5:
        # percent-like input may come in as decimal
        parsed = parsed * 100.0
    return _clamp(parsed)


def _coerce_delta(value: Any, *, scale: float = 5.0) -> float | None:
    parsed = _to_float(value)
    if parsed is None:
        return None
    return _clamp(50.0 + parsed * scale, 0.0, 100.0)


def _coerce_delta_from_rank(rank: int | None) -> float | None:
    if rank is None:
        return None
    if rank <= 5:
        return 90.0
    if rank <= 10:
        return 80.0
    if rank <= 20:
        return 65.0
    if rank <= 35:
        return 50.0
    return 35.0


def _read(obj: Any, key: str, default: Any = None) -> Any:
    if hasattr(obj, key):
        value = getattr(obj, key)
    elif isinstance(obj, dict):
        value = obj.get(key, default)
    else:
        value = default
    return default if value is None else value


def _value_or_default(value: Any, default: float) -> float:
    parsed = _coerce_factor(value)
    return default if parsed is None else parsed


def build_factor_payload(
    values: dict[str, float | None],
    *,
    source: str,
    timestamp: str | None = None,
) -> list[dict[str, Any]]:
    """Convert factor values into the public schema payload."""
    normalized_ts = (
        str(timestamp)
        if timestamp
        else datetime.now(timezone.utc).isoformat()
    )
    payload = []
    for name in sorted(values):
        raw = values.get(name)
        normalized = _coerce_factor(raw)
        if normalized is None:
            continue
        payload.append({
            "name": name,
            "value": normalized,
            "normalized": normalized,
            "source": source,
            "timestamp": normalized_ts,
        })
    return payload


def opportunity_factors_from_evidence(
    evidence: Any,
    *,
    source: str = "opportunity_engine",
    timestamp: str | None = None,
) -> dict[str, float]:
    """Map opportunity evidence to canonical factor values."""
    rs_rank = _read(evidence, "rs_rank")
    adjusted_rs = _read(evidence, "adjusted_rs_score")
    rs_score = _read(evidence, "rs_score")
    sector_relative = _read(evidence, "sector_relative_strength")
    industry_relative = _read(evidence, "industry_relative_strength")
    sector_flow = _read(evidence, "sector_flow_score")
    catalyst = _read(evidence, "catalyst_score")
    alpha = _read(evidence, "alpha_score")
    alpha_fallback = _read(evidence, "alpha_fallback_score")
    regime = _read(evidence, "market_regime", default="Neutral")
    volume_expansion = _read(evidence, "volume_ratio_1d")
    relative_strength = _coerce_factor(_value_or_default(adjusted_rs, _value_or_default(rs_score, _value_or_default(rs_rank, 50))))
    if adjusted_rs is None:
        if rs_score is not None:
            relative_strength = _coerce_factor(rs_score)
        elif rs_rank is not None:
            relative_strength = _coerce_delta_from_rank(int(rs_rank))

    rotation_alignment = _coerce_delta(
        sector_relative if sector_relative is not None else industry_relative
    )
    if rotation_alignment is None:
        rotation_alignment = 50.0

    event_quality = _coerce_factor(catalyst)
    if event_quality is None:
        event_quality = 50.0

    sector_flow_score = _coerce_factor(sector_flow)
    if sector_flow_score is None:
        sector_flow_score = 50.0

    experience_score = _coerce_factor(
        _value_or_default(
            alpha,
            _value_or_default(alpha_fallback, 50.0),
        )
    )
    if experience_score is None:
        experience_score = 50.0

    if str(regime).lower() == "risk off":
        risk_off_score = 28.0
    elif str(regime).lower() == "risk on":
        risk_off_score = 82.0
    else:
        risk_off_score = 55.0

    return {
        "relative_strength": relative_strength,
        "rotation_alignment": rotation_alignment,
        "sector_flow": sector_flow_score,
        "industry_flow": _coerce_delta(
            _read(evidence, "industry_relative_strength"),
            scale=5.0,
        ) or 50.0,
        "extension_score": _value_or_default(_read(evidence, "extension_score"), 50.0),
        "risk_off_score": risk_off_score,
        "event_quality": event_quality,
        "volume_expansion": _coerce_delta(volume_expansion, scale=20.0),
        "regime_confidence": _coerce_factor(_read(evidence, "prediction_confidence")) or 55.0,
        "experience_score": experience_score,
        "source": source,
        "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
    }


def active_opportunity_factors(row: dict[str, Any], *, source: str = "weekly_plan") -> dict[str, float]:
    evidence = (
        row.get("evidence_profile")
        if isinstance(row.get("evidence_profile"), dict)
        else {}
    )
    capital_flow = (
        row.get("capital_flow")
        if isinstance(row.get("capital_flow"), dict)
        else {}
    )
    style_rotation = (
        row.get("style_rotation")
        if isinstance(row.get("style_rotation"), dict)
        else {}
    )
    experience = (
        row.get("experience_replay_probe")
        if isinstance(row.get("experience_replay_probe"), dict)
        else {}
    )
    replay_shadow_score = _coerce_factor(row.get("active_ranking_score_replay_shadow"))
    memory_gate = (
        row.get("memory_gate")
        if isinstance(row.get("memory_gate"), dict)
        else row.get("failure_memory_gate")
        if isinstance(row.get("failure_memory_gate"), dict)
        else {}
    )
    decision_payload = (
        experience.get("decision")
        if isinstance(experience.get("decision"), dict)
        else {}
    )
    thesis_payload = row.get("thesis") if isinstance(row.get("thesis"), dict) else {}
    replay_delta = _to_float(decision_payload.get("score_delta"))
    replay_confidence = _to_float(decision_payload.get("confidence"), default=0.0)
    if replay_shadow_score is not None:
        replay_score = replay_shadow_score
    elif replay_delta is not None:
        replay_score = _clamp(50.0 + replay_delta * 12.0 * max(0.0, min(replay_confidence, 1.0)))
    else:
        replay_score = 50.0
    thesis_score = _coerce_factor(row.get("thesis_score"))
    if thesis_score is None:
        thesis_score = _coerce_factor(thesis_payload.get("composite_score"))
    if thesis_score is None:
        thesis_score = _coerce_factor(evidence.get("thesis_score"))
    if thesis_score is None:
        thesis_score = _coerce_factor(evidence.get("thesis_directness_score")) or 50.0
    failure_score = _coerce_factor(row.get("failure_score"))
    if failure_score is None:
        failure_score = _coerce_factor(memory_gate.get("failure_score"))
    if failure_score is None:
        failure_score = _coerce_factor(evidence.get("failure_score"))
    survivor_score = _coerce_factor(row.get("survivor_score"))
    if survivor_score is None:
        survivor_score = _coerce_factor(memory_gate.get("survivor_score"))
    if survivor_score is None:
        survivor_score = _coerce_factor(evidence.get("survivor_score"))
    failure_memory_score = _coerce_factor(row.get("failure_memory_score"))
    if failure_memory_score is None and failure_score is not None and survivor_score is not None:
        failure_memory_score = _clamp(50.0 + (survivor_score - failure_score) * 0.5)
    if failure_memory_score is None and survivor_score is not None:
        failure_memory_score = survivor_score
    if failure_memory_score is None and failure_score is not None:
        failure_memory_score = _clamp(100.0 - failure_score)
    return {
        "capital_flow_score": _coerce_factor(capital_flow.get("score")) or 50.0,
        "predictive_signal_score": _coerce_factor(evidence.get("predictive_signal_score")) or 50.0,
        "thesis_score": thesis_score,
        "thesis_directness_score": _coerce_factor(evidence.get("thesis_directness_score")) or 50.0,
        "confirmation_score": _coerce_factor(evidence.get("confirmation_score")) or 50.0,
        "profit_quality_score": _coerce_factor(row.get("profit_quality_score")) or 50.0,
        "upside_quality": _coerce_factor(row.get("upside_quality")) or 50.0,
        "catalyst_quality": _coerce_factor(row.get("catalyst_quality")) or 30.0,
        "rotation_alignment": 80.0 if str(style_rotation.get("status") or "").lower() in {"strong", "neutral", "valid"} else 40.0,
        "sector_flow": _coerce_factor(
            (capital_flow.get("factors") or {}).get("sector_rotation", {}).get("score")
            or capital_flow.get("theme_rotation_score")
            or capital_flow.get("sector_rotation_score")
        ) or 50.0,
        "experience_score": replay_score,
        "failure_score": failure_score if failure_score is not None else 50.0,
        "survivor_score": survivor_score if survivor_score is not None else 50.0,
        "failure_memory_score": failure_memory_score if failure_memory_score is not None else 50.0,
        "source": source,
    }


def canonical_active_factor_values(
    row: dict[str, Any],
    *,
    source: str = "weekly_plan",
) -> dict[str, float]:
    """Return the standardized factor snapshot used by ranking, sizing, and replay.

    Existing `active_factor_values` remain the highest-priority source, while
    parallel row-level fields are folded into the same canonical map here so
    downstream code no longer needs its own fallback tree.
    """
    base = active_opportunity_factors(row, source=source)
    existing = (
        row.get("active_factor_values")
        if isinstance(row.get("active_factor_values"), dict)
        else {}
    )
    merged: dict[str, float] = {**base}
    for name, value in existing.items():
        normalized = _coerce_factor(value)
        if normalized is not None:
            merged[str(name)] = normalized

    pattern = (
        row.get("pattern_expectation")
        if isinstance(row.get("pattern_expectation"), dict)
        else {}
    )
    router_shadow = (
        row.get("regime_router_shadow")
        if isinstance(row.get("regime_router_shadow"), dict)
        else {}
    )
    capital_flow = (
        row.get("capital_flow")
        if isinstance(row.get("capital_flow"), dict)
        else {}
    )
    components = (
        capital_flow.get("components")
        if isinstance(capital_flow.get("components"), dict)
        else {}
    )

    if "relative_strength" not in merged:
        merged["relative_strength"] = _value_or_default(
            components.get("relative_strength"),
            50.0,
        )
    if "momentum" not in merged:
        merged["momentum"] = _value_or_default(
            row.get("profit_quality_score"),
            _value_or_default(row.get("active_ranking_score"), 50.0),
        )
    if "liquidity" not in merged:
        merged["liquidity"] = _value_or_default(
            components.get("volume_confirmation"),
            50.0,
        )
    if "event_quality" not in merged:
        merged["event_quality"] = _value_or_default(
            row.get("catalyst_quality"),
            50.0,
        )
    if "pattern_expectation_score" not in merged:
        sample_count = pattern.get("sample_count")
        if sample_count is None:
            merged["pattern_expectation_score"] = _value_or_default(
                pattern.get("shadow_projected_score"),
                _value_or_default(row.get("active_ranking_score_replay_shadow"), 50.0),
            )
        elif int(sample_count) > 0:
            merged["pattern_expectation_score"] = _value_or_default(
                pattern.get("shadow_projected_score"),
                _value_or_default(row.get("active_ranking_score_replay_shadow"), 50.0),
            )
        else:
            merged["pattern_expectation_score"] = 50.0
    if "pattern_confidence" not in merged:
        sample_count = pattern.get("sample_count")
        if sample_count is None:
            confidence = _to_float(pattern.get("confidence"))
            merged["pattern_confidence"] = _clamp(confidence * 100.0) if confidence is not None else 50.0
        elif int(sample_count) > 0:
            confidence = _to_float(pattern.get("confidence"))
            merged["pattern_confidence"] = _clamp(confidence * 100.0) if confidence is not None else 50.0
        else:
            merged["pattern_confidence"] = 0.0

    # If the pattern confidence is zero, any prior pattern expectation should be
    # treated as non-evidence to avoid stale high scores from older layer outputs
    # leaking into the live ranking path.
    pattern_confidence = _to_float(merged.get("pattern_confidence"))
    if pattern_confidence is not None and pattern_confidence <= 0.0:
        merged["pattern_expectation_score"] = 50.0
    if "regime_fit_score" not in merged:
        merged["regime_fit_score"] = _value_or_default(router_shadow.get("router_score"), 50.0)
    if "regime_confidence" not in merged:
        merged["regime_confidence"] = 55.0
    if "confirmation_score" not in merged:
        merged["confirmation_score"] = _value_or_default(
            ((row.get("evidence_profile") or {}).get("confirmation_score")),
            50.0,
        )
    if "predictive_signal_score" not in merged:
        merged["predictive_signal_score"] = _value_or_default(
            ((row.get("evidence_profile") or {}).get("predictive_signal_score")),
            50.0,
        )
    if "thesis_directness_score" not in merged:
        merged["thesis_directness_score"] = _value_or_default(
            ((row.get("evidence_profile") or {}).get("thesis_directness_score")),
            50.0,
        )

    merged["source"] = source
    return merged


_ENTRY_STATE_FAILURE_PROXY: dict[str, float] = {
    "CONFIRMED": 62.0,
    "SCALE": 58.0,
    "CONSTRUCTIVE": 55.0,
    "PROBE": 50.0,
    "INVALID_PROBE": 44.0,
    "INVALID": 40.0,
}


def _replay_failure_memory_score(row: dict[str, Any]) -> float:
    fs = _to_float(row.get("failure_score"), default=0.0) or 0.0
    ss = _to_float(row.get("survivor_score"), default=0.0) or 0.0
    if abs(fs) > 1.0 or abs(ss) > 1.0:
        return _clamp(50.0 + (ss - fs) * 0.5)
    entry_state = str(row.get("entry_state") or "").upper()
    return _ENTRY_STATE_FAILURE_PROXY.get(entry_state, 50.0)


def replay_active_factor_values(
    row: dict[str, Any],
    *,
    world_snapshot: dict[str, Any],
    context_profile: dict[str, Any],
    router_shadow: dict[str, Any],
    source: str = "replay",
) -> dict[str, float]:
    """Shared replay factor builder so replay and ranking use one factor module."""
    capital_flow = (
        row.get("capital_flow")
        if isinstance(row.get("capital_flow"), dict)
        else {}
    )
    factors = (
        capital_flow.get("factors")
        if isinstance(capital_flow.get("factors"), dict)
        else {}
    )
    components = (
        capital_flow.get("components")
        if isinstance(capital_flow.get("components"), dict)
        else {}
    )
    price_features = (
        row.get("price_features")
        if isinstance(row.get("price_features"), dict)
        else {}
    )
    predictive = _clamp(
        50.0 + ((_to_float(price_features.get("return_21d")) or 0.0) * 120.0),
        0.0,
        100.0,
    )
    regime_confidence = 55.0
    market_regime = str(world_snapshot.get("market_regime") or "")
    if market_regime == "Risk On":
        regime_confidence = 80.0
    elif market_regime == "Risk Off":
        regime_confidence = 30.0

    row_with_seed = {
        **row,
        "active_factor_values": {
            **(
                row.get("active_factor_values")
                if isinstance(row.get("active_factor_values"), dict)
                else {}
            ),
            "relative_strength": float(
                _to_float(components.get("relative_strength"))
                or _to_float(capital_flow.get("relative_strength_score"))
                or 50.0
            ),
            "capital_flow_score": float(_to_float(capital_flow.get("score")) or 50.0),
            "sector_flow": float(
                _to_float((factors.get("sector_rotation") or {}).get("score"))
                or _to_float(components.get("sector_rotation"))
                or _to_float(components.get("theme_rotation"))
                or 50.0
            ),
            "industry_flow": float(_to_float(components.get("theme_rotation")) or 50.0),
            "momentum": float(predictive),
            "liquidity": float(_to_float(components.get("volume_confirmation")) or 50.0),
            "predictive_signal_score": float(predictive),
            "rotation_alignment": float(_to_float(row.get("rotation_alignment_score")) or 50.0),
            "event_quality": float(_value_or_default(row.get("event_quality"), 50.0)),
            "catalyst_quality": float(_value_or_default(row.get("catalyst_quality"), 30.0)),
            "profit_quality_score": float(_value_or_default(row.get("profit_quality_score"), 50.0)),
            "upside_quality": float(_value_or_default(row.get("upside_quality"), 50.0)),
            "extension_score": float(_value_or_default(row.get("extension_score"), 0.0)),
            "experience_score": float(_value_or_default(row.get("active_ranking_score_replay_shadow"), 50.0)),
            "pattern_expectation_score": float(_value_or_default(row.get("active_ranking_score_replay_shadow"), 50.0)),
            "pattern_confidence": float(
                round(min(100.0, (int(context_profile.get("sample_count") or 0) / 15.0) * 100.0), 3)
            ),
            "failure_score": float(_value_or_default(row.get("failure_score"), 50.0)),
            "survivor_score": float(_value_or_default(row.get("survivor_score"), 50.0)),
            "failure_memory_score": float(_replay_failure_memory_score(row)),
            "regime_fit_score": float(_to_float(router_shadow.get("router_score")) or 50.0),
            "regime_confidence": float(regime_confidence),
        },
    }
    return canonical_active_factor_values(row_with_seed, source=source)


def score_factors(
    factor_values: dict[str, float | None],
    weights: dict[str, float],
    *,
    normalize: bool = True,
) -> tuple[float, dict[str, float]]:
    available: dict[str, float] = {
        name: _coerce_factor(value) for name, value in factor_values.items()
        if name in weights and value is not None
    }
    if not available:
        return 0.0, {}
    total_weight = sum(weights[name] for name in available.keys())
    if total_weight <= 0:
        return 0.0, {}
    score = 0.0
    contributions: dict[str, float] = {}
    for name, value in available.items():
        normalized_value = _coerce_factor(value)
        if normalized_value is None:
            continue
        effective_weight = weights[name] / total_weight
        points = normalized_value * effective_weight
        if normalize:
            contributions[name] = round(_clamp(points), 2)
        else:
            contributions[name] = round(_coerce_factor(value), 2)
        score += points
    if normalize:
        score = _clamp(round(score, 2), 0.0, 100.0)
    return score, contributions


def score_active_opportunity(
    row: dict[str, Any],
) -> tuple[float, dict[str, float], dict[str, float]]:
    """
    Score active opportunities for weekly plan ranking and keep per-factor attribution.
    Backward-compatible with historical multipliers while exposing transparent factors.
    """
    row_factors = canonical_active_factor_values(row)
    flow_score = row_factors.get("capital_flow_score", 50.0)
    predictive = row_factors.get("predictive_signal_score", 50.0)
    thesis = row_factors.get("thesis_score", 50.0)
    directness = row_factors.get("thesis_directness_score", 50.0)
    confirmation = row_factors.get("confirmation_score", 50.0)
    profit = row_factors.get("profit_quality_score", 50.0)
    upside = row_factors.get("upside_quality", 50.0)
    catalyst = row_factors.get("catalyst_quality", 50.0)
    failure_memory = row_factors.get("failure_memory_score", 50.0)
    indirect_penalty = 12.0 if row.get("evidence_profile", {}).get("thesis_directness") == "indirect" else 0.0
    low_signal_penalty = 10.0 if row.get("evidence_profile", {}).get("signal_quality") == "generic_only" else 0.0
    flow_penalty = 18.0 if (
        isinstance(row.get("capital_flow"), dict)
        and str((row.get("capital_flow") or {}).get("verdict") or "") in {"distribution", "outflow"}
    ) else 0.0

    score, components = score_factors(
        {
            "capital_flow_score": flow_score,
            "predictive_signal_score": predictive,
            "thesis_score": thesis,
            "thesis_directness_score": directness,
            "confirmation_score": confirmation,
            "profit_quality_score": profit,
            "upside_quality": upside,
            "catalyst_quality": catalyst,
            "failure_memory_score": failure_memory,
        },
        ACTIVE_OPPORTUNITY_WEIGHTS,
        normalize=True,
    )
    score = _clamp(
        round(
            score
            - indirect_penalty
            - low_signal_penalty
            - flow_penalty,
            2,
        ),
        0.0,
        100.0,
    )
    contribution = {
        "capital_flow_score": round(components.get("capital_flow_score", 0.0), 2),
        "predictive_signal_score": round(components.get("predictive_signal_score", 0.0), 2),
        "thesis_score": round(components.get("thesis_score", 0.0), 2),
        "thesis_directness_score": round(components.get("thesis_directness_score", 0.0), 2),
        "confirmation_score": round(components.get("confirmation_score", 0.0), 2),
        "profit_quality_score": round(components.get("profit_quality_score", 0.0), 2),
        "upside_quality": round(components.get("upside_quality", 0.0), 2),
        "catalyst_quality": round(components.get("catalyst_quality", 0.0), 2),
        "failure_memory_score": round(components.get("failure_memory_score", 0.0), 2),
        "indirect_penalty": -round(indirect_penalty, 2),
        "generic_signal_penalty": -round(low_signal_penalty, 2),
        "distribution_penalty": -round(flow_penalty, 2),
    }
    return score, contribution, row_factors


def build_factor_payloads(
    factor_values: dict[str, float | None],
    *,
    source: str,
    timestamp: str | None = None,
) -> list[dict[str, Any]]:
    return build_factor_payload(factor_values, source=source, timestamp=timestamp)


@dataclass(frozen=True)
class FactorSnapshot:
    as_of: str
    ticker: str
    source: str
    factors: list[dict[str, Any]]
    context: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "as_of": self.as_of,
            "source": self.source,
            "factors": self.factors,
            "context": self.context,
        }


class FactorRegistryStore:
    """SQLite-backed single truth storage for factor snapshots."""

    def __init__(self, store: InvestmentStore | None = None) -> None:
        self._store = store or InvestmentStore()
        self._migrate()

    def _migrate(self) -> None:
        with self._store.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS factor_snapshots (
                    id TEXT PRIMARY KEY,
                    as_of TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    source TEXT NOT NULL,
                    factors_json TEXT NOT NULL,
                    context_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE(as_of, ticker, source)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_factor_snapshots_as_of_ticker "
                "ON factor_snapshots(as_of, ticker)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_factor_snapshots_ticker "
                "ON factor_snapshots(ticker, as_of)"
            )

    def save(
        self,
        *,
        as_of: str,
        ticker: str,
        source: str,
        factor_values: dict[str, float],
        context: dict[str, Any] | None = None,
    ) -> str:
        snapshot_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        sanitized = {
            str(name): _coerce_factor(value)
            for name, value in factor_values.items()
            if _coerce_factor(value) is not None
        }
        payload = build_factor_payloads(
            sanitized,
            source=source,
            timestamp=created_at,
        )
        with self._store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO factor_snapshots
                (id, as_of, ticker, source, factors_json, context_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    as_of,
                    str(ticker or "").upper(),
                    source,
                    _json_dumps(payload),
                    _json_dumps(context or {}),
                    created_at,
                ),
            )
        return snapshot_id

    def save_many(
        self,
        *,
        as_of: str,
        source: str,
        context: dict[str, Any] | None,
        rows: dict[str, dict[str, float]],
    ) -> int:
        saved = 0
        for ticker, values in rows.items():
            if not ticker or not isinstance(values, dict):
                continue
            self.save(as_of=as_of, ticker=ticker, source=source, factor_values=values, context=context)
            saved += 1
        return saved

    def get_latest(
        self,
        *,
        ticker: str,
    ) -> list[dict[str, Any]]:
        if not ticker:
            return []
        rows = self._query_rows("ticker = ?", [str(ticker).upper()], order_desc=True, limit=1)
        return rows

    def get_history(
        self,
        *,
        ticker: str | None = None,
        as_of: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if ticker:
            return self._query_rows("ticker = ?", [str(ticker).upper()], as_of=as_of, order_desc=True, limit=limit)
        if as_of:
            return self._query_rows("as_of <= ?", [as_of], order_desc=True, limit=limit)
        return self._query_rows(None, None, order_desc=True, limit=limit)

    def get_latest_context(self, *, ticker: str | None = None, as_of: str | None = None) -> dict[str, Any]:
        if not as_of and ticker:
            rows = self.get_latest(ticker=ticker)
            return rows[:1][0] if rows else {}
        rows = self.get_history(ticker=ticker, as_of=as_of, limit=1)
        return rows[:1][0] if rows else {}

    def get_latest_by_time(self, *, as_of: str | None = None) -> list[dict[str, Any]]:
        with self._store.connect() as conn:
            if as_of:
                row = conn.execute(
                    """
                    SELECT * FROM factor_snapshots
                    WHERE as_of <= ?
                    ORDER BY as_of DESC, created_at DESC
                    LIMIT 1
                    """,
                    (as_of,),
                ).fetchall()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM factor_snapshots
                    ORDER BY as_of DESC, created_at DESC
                    LIMIT 1
                    """,
                ).fetchall()
        return [self._decode(dict(r)) for r in row]

    def get_latest_all(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._store.connect() as conn:
            rows = conn.execute(
                """
                SELECT fs.*
                FROM factor_snapshots fs
                INNER JOIN (
                    SELECT ticker, MAX(as_of) AS as_of, MAX(created_at) AS created_at
                    FROM factor_snapshots
                    GROUP BY ticker
                ) latest
                ON fs.ticker = latest.ticker
                AND fs.as_of = latest.as_of
                ORDER BY fs.ticker
                LIMIT ?
                """,
                (max(1, min(int(limit), 5000)),),
            ).fetchall()
        return [self._decode(dict(r)) for r in rows]

    def get_factor_registry_context(self) -> dict[str, Any]:
        return {
            "factor_registry_version": "2026-06-06",
            "definitions": FACTOR_DEFINITIONS,
            "categories": FACTOR_CATEGORIES,
            "opportunity_weights": OPPORTUNITY_RANKING_WEIGHTS,
            "active_weights": {
                "capital_flow_score": ACTIVE_OPPORTUNITY_WEIGHTS["capital_flow_score"],
                "predictive_signal_score": ACTIVE_OPPORTUNITY_WEIGHTS["predictive_signal_score"],
                "thesis_directness_score": ACTIVE_OPPORTUNITY_WEIGHTS["thesis_directness_score"],
                "confirmation_score": ACTIVE_OPPORTUNITY_WEIGHTS["confirmation_score"],
                "profit_quality_score": ACTIVE_OPPORTUNITY_WEIGHTS["profit_quality_score"],
                "upside_quality": ACTIVE_OPPORTUNITY_WEIGHTS["upside_quality"],
                "catalyst_quality": ACTIVE_OPPORTUNITY_WEIGHTS["catalyst_quality"],
            },
        }

    def _query_rows(
        self,
        where_clause: str | None,
        params: list[str] | None,
        *,
        as_of: str | None = None,
        order_desc: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        limit_i = max(1, min(int(limit), 5000))
        where = []
        args: list[str] = []
        if where_clause:
            where.append(where_clause)
            args.extend(params or [])
        if as_of:
            where.append("as_of <= ?")
            args.append(as_of)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        direction = "DESC" if order_desc else "ASC"
        query = (
            f"SELECT * FROM factor_snapshots{where_sql} "
            f"ORDER BY as_of {direction}, created_at {direction} LIMIT {limit_i}"
        )
        with self._store.connect() as conn:
            rows = conn.execute(query, args).fetchall()
        return [self._decode(dict(row)) for row in rows]

    def _decode(self, row: dict[str, Any]) -> dict[str, Any]:
        factors_raw = row.get("factors_json") or "[]"
        context_raw = row.get("context_json") or "{}"
        factors = _json_loads(factors_raw) if isinstance(factors_raw, str) else []
        context = _json_loads(context_raw) if isinstance(context_raw, str) else {}
        factor_map: dict[str, float] = {}
        if isinstance(factors, list):
            for item in factors:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                value = item.get("value")
                if isinstance(name, str) and isinstance(value, (int, float)):
                    factor_map[name] = float(value)
        if isinstance(factors, list):
            row["factors"] = factors
        else:
            row["factors"] = []
        row["context"] = context if isinstance(context, dict) else {}
        row["factor_map"] = factor_map
        row.pop("factors_json", None)
        row.pop("context_json", None)
        return row


def _json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, default=str)


def _json_loads(value: Any) -> Any:
    import json
    if not value:
        return {} if value == "{}" else []
    try:
        return json.loads(value)
    except Exception:
        return {} if value == "{}" else []
