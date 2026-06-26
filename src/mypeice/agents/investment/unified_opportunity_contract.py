from __future__ import annotations

from typing import Any

from mypeice.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence

_SELECTION_FEATURE_WHITELIST = {
    "rs_rank",
    "rs_score",
    "adjusted_rs_score",
    "sector_flow_score",
    "sector_relative_strength",
    "industry_relative_strength",
    "liquidity_score",
    "volatility_score",
    "alpha_score",
    "alpha_fallback_score",
    "momentum_score",
    "momentum_3d_score",
    "flow_score",
    "event_score",
    "execution_score",
    "rs_delta_1d",
    "rs_delta_3d",
    "rs_delta_5d",
    "entry_state",
    "session_state",
}


def build_unified_scoring_input(
    *,
    discovery_payload: dict[str, Any],
    context_payload: dict[str, Any],
    selection_features: dict[str, Any],
) -> dict[str, Any]:
    ticker = str(
        discovery_payload.get("ticker")
        or context_payload.get("ticker")
        or ""
    ).upper()
    as_of = str(
        discovery_payload.get("as_of")
        or context_payload.get("as_of")
        or ""
    )
    filtered_features = {
        key: value
        for key, value in selection_features.items()
        if key in _SELECTION_FEATURE_WHITELIST
    }
    return {
        "ticker": ticker,
        "as_of": as_of,
        "discovery_payload": dict(discovery_payload),
        "context_payload": dict(context_payload),
        "selection_features": filtered_features,
    }


def build_opportunity_evidence_from_unified_input(
    unified_input: dict[str, Any],
) -> OpportunityEvidence:
    discovery = unified_input.get("discovery_payload") or {}
    context = unified_input.get("context_payload") or {}
    selection = unified_input.get("selection_features") or {}
    ticker = str(unified_input.get("ticker") or discovery.get("ticker") or "").upper()

    candidate_source = str(discovery.get("candidate_source") or "adapter")
    source_reason = _join_reasons(discovery.get("discovery_reasons") or [])
    source_confidence = _float_or_default(discovery.get("discovery_confidence"), 0.5)

    catalyst_type = str(context.get("catalyst_type") or "none")
    planner_label = "long_candidate" if catalyst_type != "none" else "unavailable"

    return OpportunityEvidence(
        ticker=ticker,
        sources=[
            CandidateSource(
                source=candidate_source,
                reason=source_reason or "adapter_translated_candidate",
                confidence=source_confidence,
            )
        ],
        portfolio_role="new_candidate",
        holding_horizon="not_held",
        current_weight_pct=0.0,
        market_regime=str(context.get("market_regime") or "Neutral"),
        session_state=str(selection.get("session_state") or "regular_intraday"),
        rs_rank=_int_or_none(selection.get("rs_rank")),
        rs_class=_rs_class_from_discovery(discovery, selection),
        rs_score=_float_or_none(selection.get("rs_score")),
        trend_1w_pct=None,
        trend_1m_pct=None,
        planner_label=planner_label,
        entry_state=str(selection.get("entry_state") or "invalid"),
        alpha_score=_float_or_none(selection.get("alpha_score")),
        prediction_confidence=_float_or_none(discovery.get("discovery_confidence")),
        catalyst_score=_float_or_default(context.get("catalyst_score"), 50.0),
        catalyst_freshness_hours=_float_or_none(context.get("catalyst_freshness_hours")),
        catalyst_type=catalyst_type,
        event_ids=[str(v) for v in (context.get("event_ids") or [])],
        liquidity_score=_float_or_default(selection.get("liquidity_score"), 50.0),
        avg_dollar_volume=None,
        volatility_score=_float_or_default(selection.get("volatility_score"), 50.0),
        entry_price=None,
        stop_price=None,
        sector=None,
        industry=None,
        classification_source=None,
        classification_confidence=None,
        classification_review_needed=False,
        sector_flow_score=_float_or_none(selection.get("sector_flow_score")),
        sector_relative_strength=_float_or_none(selection.get("sector_relative_strength")),
        industry_relative_strength=_float_or_none(selection.get("industry_relative_strength")),
        adjusted_rs_score=_float_or_none(selection.get("adjusted_rs_score")),
        rs_delta_1d=_int_or_none(selection.get("rs_delta_1d")),
        rs_delta_3d=_int_or_none(selection.get("rs_delta_3d")),
        rs_delta_5d=_int_or_none(selection.get("rs_delta_5d")),
        alpha_fallback_score=_float_or_none(selection.get("alpha_fallback_score")),
        thesis_score=_float_or_none(context.get("thesis_score")),
        thesis_confidence=_float_or_none(context.get("thesis_confidence")),
        thesis_recommendation=_str_or_none(context.get("thesis_recommendation")),
        thesis_eps_growth_ttm=None,
        rank_reason=[str(v) for v in (discovery.get("discovery_reasons") or [])],
    )


def _join_reasons(values: list[Any]) -> str:
    parts = [str(v).strip() for v in values if str(v).strip()]
    return "; ".join(parts)


def _rs_class_from_discovery(discovery: dict[str, Any], selection: dict[str, Any]) -> str:
    rs_rank = _int_or_none(selection.get("rs_rank"))
    if rs_rank is not None and rs_rank <= 5:
        return "strong"
    family = str(discovery.get("discovery_family") or "")
    if family == "recovery":
        return "neutral"
    return "neutral"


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


def _int_or_none(value: Any) -> int | None:
    try:
        if value is None:
            return None
        return int(value)
    except Exception:
        return None


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
