from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path
from typing import Any

from mypeice.agents.investment.execution_qualification import qualify_execution
from mypeice.agents.investment.opportunity_adapter import (
    build_context_payload,
    build_discovery_payload_from_alpha_radar,
    build_discovery_payload_from_recovery_v4,
)
from mypeice.agents.investment.opportunity_evidence import OpportunityEvidence
from mypeice.agents.investment.opportunity_grader import OpportunityGrader
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier
from mypeice.agents.investment.risk_qualification import qualify_opportunity_risk
from mypeice.agents.investment.unified_opportunity_contract import (
    build_opportunity_evidence_from_unified_input,
    build_unified_scoring_input,
)

LEGACY_SHADOW_OUTPUT_PATH = Path("shadow_output.json")
DEFAULT_SHADOW_OUTPUT_PATH = Path("runtime") / "shadow_live" / "shadow_output.json"


def build_shadow_pipeline_snapshot(
    *,
    evidence_records: list[OpportunityEvidence],
    account_context: dict[str, Any],
    radar_by_ticker: dict[str, dict[str, Any]] | None = None,
    output_path: str | Path = DEFAULT_SHADOW_OUTPUT_PATH,
) -> dict[str, Any]:
    radar_rows = {str(k).upper(): v for k, v in (radar_by_ticker or {}).items()}
    as_of = str(account_context.get("as_of") or "")
    account_value = float(account_context.get("account_value") or 0.0)
    cash_available = float(account_context.get("cash_available") or 0.0)

    discovery_payloads: dict[str, dict[str, Any]] = {}
    context_payloads: dict[str, dict[str, Any]] = {}
    unified_inputs: dict[str, dict[str, Any]] = {}
    bridged_evidence: list[OpportunityEvidence] = []

    for evidence in evidence_records:
        ticker = evidence.ticker.upper()
        radar = radar_rows.get(ticker, {})
        discovery = _build_discovery_payload(evidence, as_of=as_of, radar_row=radar)
        context = _build_context_from_evidence(evidence, as_of=as_of)
        unified_input = build_unified_scoring_input(
            discovery_payload=discovery,
            context_payload=context,
            selection_features=_selection_features_from_evidence(evidence),
        )
        bridged = build_opportunity_evidence_from_unified_input(unified_input)
        bridged = replace(
            bridged,
            entry_price=evidence.entry_price,
            stop_price=evidence.stop_price,
            avg_dollar_volume=evidence.avg_dollar_volume,
            trend_1w_pct=evidence.trend_1w_pct,
            trend_1m_pct=evidence.trend_1m_pct,
            sector=evidence.sector,
            industry=evidence.industry,
            classification_source=evidence.classification_source,
            classification_confidence=evidence.classification_confidence,
            classification_review_needed=evidence.classification_review_needed,
            rs_delta_1d=evidence.rs_delta_1d,
            rs_delta_3d=evidence.rs_delta_3d,
            rs_delta_5d=evidence.rs_delta_5d,
            thesis_eps_growth_ttm=evidence.thesis_eps_growth_ttm,
        )
        discovery_payloads[ticker] = discovery
        context_payloads[ticker] = context
        unified_inputs[ticker] = unified_input
        bridged_evidence.append(bridged)

    grader = OpportunityGrader()
    scorecard = grader.grade(
        bridged_evidence,
        {
            "account_value": account_value,
            "cash_available": cash_available,
            "as_of": as_of,
        },
    ) if bridged_evidence else None

    graded_by_ticker = _graded_map(scorecard)
    candidates: list[dict[str, Any]] = []
    for evidence in evidence_records:
        ticker = evidence.ticker.upper()
        graded = graded_by_ticker.get(ticker)
        if graded is None:
            continue
        unified_score_payload = {
            "ticker": ticker,
            "opportunity_score": graded.ranking_score,
            "opportunity_grade": graded.grade,
            "grade": graded.grade,
            "ranking_score": graded.ranking_score,
            "factor_contribution": graded.factor_contribution,
            "score_reasons": list(graded.why),
            "score_constraints": graded.why_not_higher,
            "score_missing_evidence": list(graded.missing_evidence),
        }
        risk_inputs = {
            "earnings_risk": {"level": "low", "reason": "shadow default: no earnings overlay wired yet"},
            "macro_risk": _macro_risk_from_context(context_payloads[ticker]),
            "current_weight_pct": evidence.current_weight_pct,
            "max_position_pct": 0.10,
        }
        tier_payload = resolve_opportunity_tier(
            ticker=ticker,
            unified_score_output=unified_score_payload,
            context_payload=context_payloads[ticker],
            selection_features=unified_inputs[ticker]["selection_features"],
            risk_inputs=risk_inputs,
        )
        unified_score_payload.update(tier_payload)
        risk_payload = qualify_opportunity_risk(
            ticker=ticker,
            as_of=as_of,
            unified_score_output=unified_score_payload,
            context_payload=context_payloads[ticker],
            selection_features=unified_inputs[ticker]["selection_features"],
            risk_inputs=risk_inputs,
        )
        execution_payload = qualify_execution(
            ticker=ticker,
            as_of=as_of,
            risk_output=risk_payload,
            execution_inputs={
                "planned_amount": round(graded.target_position_pct * account_value, 2),
                "allocation_planned_amount": round(graded.target_position_pct * account_value, 2),
                "entry_zone": _entry_zone_from_evidence(evidence),
                "distance_to_upper_pct": _distance_to_entry_zone_upper_pct(evidence),
                "account_value": account_value,
                "first_tranche_pct": 0.25 if graded.grade in {"S", "A"} else 0.35,
                "opportunity_mode": risk_payload.get("opportunity_mode"),
                "opportunity_mode_eligible": risk_payload.get("opportunity_mode_eligible"),
                "short_horizon_state": risk_payload.get("short_horizon_state"),
                "small_trade_upgrade_state": risk_payload.get("small_trade_upgrade_state"),
                "volatility_score": unified_inputs[ticker]["selection_features"].get("volatility_score"),
                "market_cap_bucket": radar.get("market_cap_bucket"),
                "sector": evidence.sector,
            },
        )
        candidates.append({
            "ticker": ticker,
            "discovery_payload": discovery_payloads[ticker],
            "context_payload": context_payloads[ticker],
            "unified_score_payload": unified_score_payload,
            "risk_qualification_payload": risk_payload,
            "execution_qualification_payload": execution_payload,
            "decision_provenance": _decision_provenance(
                discovery_payload=discovery_payloads[ticker],
                context_payload=context_payloads[ticker],
                unified_score_payload=unified_score_payload,
                risk_payload=risk_payload,
                execution_payload=execution_payload,
            ),
        })

    payload = {
        "as_of": as_of,
        "generated_from": "current_scorecard_shadow_pipeline",
        "mode": "shadow",
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(json.dumps(payload, indent=2, default=_json_default))
    return payload


def _build_discovery_payload(
    evidence: OpportunityEvidence,
    *,
    as_of: str,
    radar_row: dict[str, Any],
) -> dict[str, Any]:
    if radar_row:
        return build_discovery_payload_from_alpha_radar(radar_row, as_of=as_of)
    source = evidence.sources[0].source if evidence.sources else "unknown"
    if source == "recovery_v4":
        return build_discovery_payload_from_recovery_v4(
            {
                "ticker": evidence.ticker,
                "status": "RECOVERY_SETUP",
                "stop_falling_signals": 2,
                "damage": {},
                "decline_reason": {"origin": "unknown"},
                "relative_strength": {},
            },
            as_of=as_of,
            candidate_source="price_only",
        )
    reason = evidence.sources[0].reason if evidence.sources else "candidate surfaced"
    confidence = evidence.sources[0].confidence if evidence.sources else 0.5
    return {
        "ticker": evidence.ticker,
        "as_of": as_of,
        "discovery_family": "discovery",
        "candidate_source": source,
        "discovery_engine": source,
        "discovery_engine_status": "ACTIVE_DISCOVERY",
        "discovery_state": "DISCOVERED",
        "discovery_confidence": confidence,
        "discovery_rank_within_engine": None,
        "discovery_reasons": [reason],
        "discovery_metrics": {},
        "source_provenance": {},
    }


def _build_context_from_evidence(evidence: OpportunityEvidence, *, as_of: str) -> dict[str, Any]:
    return build_context_payload(
        ticker=evidence.ticker,
        as_of=as_of,
        event_rows=[
            {
                "id": event_id,
                "event_type": evidence.catalyst_type,
                "direction": "positive" if evidence.catalyst_score >= 50 else "neutral",
                "as_of": as_of,
            }
            for event_id in evidence.event_ids
        ],
        macro_context={
            "market_regime": evidence.market_regime,
            "regime_support": "mixed" if evidence.market_regime == "Risk Off" else "supports",
            "macro_context_flags": [f"regime_{evidence.market_regime.lower().replace(' ', '_')}"],
        },
        thesis_profile={
            "thesis_score": evidence.thesis_score,
            "thesis_confidence": evidence.thesis_confidence,
            "thesis_recommendation": evidence.thesis_recommendation,
        },
        catalyst_context={
            "catalyst_present": evidence.catalyst_type != "none",
            "catalyst_type": evidence.catalyst_type,
            "catalyst_score": evidence.catalyst_score,
            "catalyst_freshness_hours": evidence.catalyst_freshness_hours,
        },
    )


def _selection_features_from_evidence(evidence: OpportunityEvidence) -> dict[str, Any]:
    return {
        "rs_rank": evidence.rs_rank,
        "rs_score": evidence.rs_score,
        "adjusted_rs_score": evidence.adjusted_rs_score,
        "sector_flow_score": evidence.sector_flow_score,
        "sector_relative_strength": evidence.sector_relative_strength,
        "industry_relative_strength": evidence.industry_relative_strength,
        "liquidity_score": evidence.liquidity_score,
        "volatility_score": evidence.volatility_score,
        "alpha_score": evidence.alpha_score,
        "alpha_fallback_score": evidence.alpha_fallback_score,
        "momentum_3d_score": _momentum_3d_score_from_evidence(evidence),
        "flow_score": evidence.sector_flow_score,
        "event_score": evidence.catalyst_score,
        "rs_delta_1d": evidence.rs_delta_1d,
        "rs_delta_3d": evidence.rs_delta_3d,
        "rs_delta_5d": evidence.rs_delta_5d,
        "entry_state": evidence.entry_state,
        "session_state": evidence.session_state,
    }


def _graded_map(scorecard: Any) -> dict[str, Any]:
    if scorecard is None:
        return {}
    graded = (
        list(scorecard.s_opportunities)
        + list(scorecard.a_opportunities)
        + list(scorecard.b_opportunities)
        + list(scorecard.c_watch)
    )
    return {opp.ticker.upper(): opp for opp in graded}


def _macro_risk_from_context(context_payload: dict[str, Any]) -> dict[str, Any]:
    regime = str(context_payload.get("market_regime") or "")
    if regime == "Risk Off":
        return {"level": "high", "reason": "Risk Off regime active."}
    return {"level": "low", "reason": "no macro restriction"}


def _entry_zone_from_evidence(evidence: OpportunityEvidence) -> dict[str, Any]:
    if evidence.entry_price is None:
        return {"type": "unknown"}
    lower = evidence.stop_price if evidence.stop_price is not None else evidence.entry_price
    upper = evidence.entry_price
    return {
        "type": "scale_in_zone",
        "lower": round(float(lower), 4),
        "upper": round(float(upper), 4),
    }


def _distance_to_entry_zone_upper_pct(evidence: OpportunityEvidence) -> float | None:
    if evidence.entry_price is None or evidence.stop_price is None:
        return None
    upper = float(evidence.entry_price)
    lower = float(evidence.stop_price)
    if upper <= 0:
        return None
    distance = max(0.0, (upper - lower) / upper * 100.0)
    return round(min(distance, 3.0), 2)


def _momentum_3d_score_from_evidence(evidence: OpportunityEvidence) -> float | None:
    if evidence.rs_delta_3d is None:
        return None
    return round(max(0.0, min(100.0, 50.0 + float(evidence.rs_delta_3d) * 5.0)), 2)


def _decision_provenance(
    *,
    discovery_payload: dict[str, Any],
    context_payload: dict[str, Any],
    unified_score_payload: dict[str, Any],
    risk_payload: dict[str, Any],
    execution_payload: dict[str, Any],
) -> dict[str, Any]:
    supported_by: list[str] = []
    if context_payload.get("event_ids"):
        supported_by.append("event_layer")
    if context_payload.get("market_regime"):
        supported_by.append("macro_layer")
    if context_payload.get("thesis_score") is not None:
        supported_by.append("thesis_layer")

    score_sources: list[str] = []
    if discovery_payload.get("discovery_family"):
        score_sources.append(str(discovery_payload["discovery_family"]))
    if context_payload.get("event_ids"):
        score_sources.append("event")
    score_sources.append("rs")

    blocked_by = "risk_layer" if risk_payload.get("risk_blocked") else None
    if blocked_by is None and execution_payload.get("entry_blocked"):
        blocked_by = "execution_layer"

    return {
        "discovered_by": discovery_payload.get("discovery_engine"),
        "supported_by": supported_by,
        "opportunity_mode": unified_score_payload.get("opportunity_mode"),
        "opportunity_tier": unified_score_payload.get("opportunity_tier"),
        "position_permission": risk_payload.get("position_permission"),
        "risk_bucket": execution_payload.get("risk_bucket"),
        "execution_protocol": execution_payload.get("protocol_name"),
        "opportunity_score_source": list(dict.fromkeys(score_sources)),
        "blocked_by": blocked_by,
        "execution_status": execution_payload.get("execution_status"),
    }


def _json_default(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
