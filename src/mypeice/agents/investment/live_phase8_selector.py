from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, is_dataclass
from typing import Any

from mypeice.agents.investment.opportunity_adapter import build_context_payload
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier


def build_live_phase8_selector_payload(
    *,
    ticker: str,
    evidence: Any,
    graded: Any,
    as_of: str,
    selector_rank: int | None,
    account_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize current live scorecard evidence into the Phase8 selector contract."""
    evidence_dict = _to_dict(evidence)
    graded_dict = _to_dict(graded)
    context_payload = _context_from_evidence(ticker=ticker, evidence=evidence_dict, as_of=as_of)
    selection_features = _selection_features_from_evidence(evidence_dict)
    unified_score_payload = _unified_score_payload(ticker=ticker, graded=graded_dict)
    risk_inputs = {
        "earnings_risk": {"level": "low", "reason": "live selector default: no earnings overlay block"},
        "macro_risk": _macro_risk_from_context(context_payload),
        "current_weight_pct": _float_or_default(evidence_dict.get("current_weight_pct"), 0.0),
        "max_position_pct": 0.10,
    }
    tier_payload = resolve_opportunity_tier(
        ticker=ticker,
        unified_score_output=unified_score_payload,
        context_payload=context_payload,
        selection_features=selection_features,
        risk_inputs=risk_inputs,
    )
    unified_score_payload = {**unified_score_payload, **tier_payload}
    payload = {
        "selector_model": "phase8_live_resolve_opportunity_tier",
        "selector_source": "live_opportunity_scorecard_evidence",
        "ticker": str(ticker or "").upper(),
        "as_of": as_of,
        "selector_rank": selector_rank,
        "account_context": dict(account_context or {}),
        "unified_score_payload": unified_score_payload,
        "context_payload": context_payload,
        "world_model_context": _world_model_context(context_payload),
        "selection_features": selection_features,
        "active_factor_values": _active_factor_values(selection_features, evidence_dict),
        "risk_inputs": risk_inputs,
        "tier_payload": tier_payload,
    }
    payload["input_hash"] = _input_hash(payload)
    return payload


def merge_live_phase8_selector_into_evidence(
    evidence: Any,
    *,
    ticker: str,
    graded: Any,
    as_of: str,
    selector_rank: int | None,
    account_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    evidence_dict = _to_dict(evidence)
    payload = build_live_phase8_selector_payload(
        ticker=ticker,
        evidence=evidence_dict,
        graded=graded,
        as_of=as_of,
        selector_rank=selector_rank,
        account_context=account_context,
    )
    tier_payload = payload["tier_payload"]
    evidence_dict.update(
        {
            "raw_signal_source": "live_phase8_selector",
            "selector_rank": selector_rank,
            "short_horizon_state": tier_payload.get("short_horizon_state"),
            "short_horizon_score": tier_payload.get("short_horizon_score"),
            "short_horizon_components": tier_payload.get("short_horizon_components"),
            "opportunity_mode": tier_payload.get("opportunity_mode"),
            "opportunity_tier": tier_payload.get("opportunity_tier"),
            "small_trade_upgrade_state": tier_payload.get("small_trade_upgrade_state"),
            "unified_score_payload": payload["unified_score_payload"],
            "tier_payload": tier_payload,
            "context_payload": payload["context_payload"],
            "world_model_context": payload["world_model_context"],
            "selection_features": payload["selection_features"],
            "active_factor_values": payload["active_factor_values"],
            "phase8_live_selector_payload": payload,
        }
    )
    return evidence_dict


def _context_from_evidence(*, ticker: str, evidence: dict[str, Any], as_of: str) -> dict[str, Any]:
    # Pure-computation mode: thesis, catalyst, and news-driven signals are excluded.
    # market_regime is retained — it is derived from QQQ price/SMA20 (pure data).
    market_regime = evidence.get("market_regime") or "Neutral"
    return build_context_payload(
        ticker=ticker,
        as_of=as_of,
        event_rows=[],
        macro_context={
            "market_regime": market_regime,
            "regime_support": "mixed" if market_regime == "Risk Off" else "supports",
            "macro_context_flags": [f"regime_{market_regime.lower().replace(' ', '_')}"],
        },
        thesis_profile={},
        catalyst_context={"catalyst_present": False},
    )


def _selection_features_from_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    raw_features = {
        "rs_rank": evidence.get("rs_rank"),
        "rs_score": evidence.get("rs_score"),
        "adjusted_rs_score": evidence.get("adjusted_rs_score"),
        "momentum_score": evidence.get("momentum_score"),
        "sector_flow_score": evidence.get("sector_flow_score"),
        "sector_relative_strength": evidence.get("sector_relative_strength"),
        "industry_relative_strength": evidence.get("industry_relative_strength"),
        "trend_1w_pct": evidence.get("trend_1w_pct"),
        "trend_1m_pct": evidence.get("trend_1m_pct"),
        "return_5d": evidence.get("trend_1w_pct"),
        "return_21d": evidence.get("return_21d") or evidence.get("trend_1m_pct"),
        "liquidity_score": evidence.get("liquidity_score"),
        "volatility_score": evidence.get("volatility_score"),
        "alpha_score": evidence.get("alpha_score"),
        "alpha_fallback_score": evidence.get("alpha_fallback_score"),
        "momentum_3d_score": _momentum_3d_score(evidence),
        "flow_score": evidence.get("sector_flow_score"),
        "capital_flow_score": evidence.get("capital_flow_score"),
        "rotation_alignment_score": evidence.get("rotation_alignment_score") or evidence.get("rotation_alignment"),
        "observed_1d_performance": evidence.get("trend_1w_pct"),
        "entry_state": evidence.get("entry_state"),
        "session_state": evidence.get("session_state"),
    }
    return {key: value for key, value in raw_features.items() if value is not None}


def _unified_score_payload(*, ticker: str, graded: dict[str, Any]) -> dict[str, Any]:
    ranking_score = graded.get("ranking_score")
    return {
        "ticker": str(ticker or "").upper(),
        "opportunity_score": ranking_score,
        "opportunity_grade": graded.get("grade"),
        "grade": graded.get("grade"),
        "ranking_score": ranking_score,
        "factor_contribution": graded.get("factor_contribution") or {},
        "score_reasons": list(graded.get("why") or []),
        "score_constraints": graded.get("why_not_higher"),
        "score_missing_evidence": list(graded.get("missing_evidence") or []),
    }


def _active_factor_values(selection_features: dict[str, Any], evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    # Data-driven factors only — news/LLM factors (thesis, event_quality) excluded.
    return {
        "momentum": selection_features.get("momentum_3d_score"),
        "rs_score": selection_features.get("adjusted_rs_score") or selection_features.get("rs_score"),
        "flow_score": selection_features.get("flow_score") or selection_features.get("sector_flow_score"),
        "capital_flow_score": selection_features.get("capital_flow_score"),
        "rotation_alignment": selection_features.get("rotation_alignment_score"),
        "liquidity": selection_features.get("liquidity_score"),
        "volatility_score": selection_features.get("volatility_score"),
    }


def _world_model_context(context_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "recent_events": [
            {
                "id": event_id,
                "direction": "positive" if context_payload.get("event_alignment") == "supports_opportunity" else "neutral",
            }
            for event_id in context_payload.get("event_ids") or []
        ],
        "market_regime": context_payload.get("market_regime"),
        "context_flags": list(context_payload.get("context_flags") or []),
    }


def _macro_risk_from_context(context_payload: dict[str, Any]) -> dict[str, Any]:
    if str(context_payload.get("market_regime") or "") == "Risk Off":
        return {"level": "high", "reason": "Risk Off regime active."}
    return {"level": "low", "reason": "no macro restriction"}


def _momentum_3d_score(evidence: dict[str, Any]) -> float | None:
    # Primary: 21-day price return (decimal fraction), matches factor_registry formula.
    r21 = _float_or_none(evidence.get("return_21d"))
    if r21 is not None:
        return round(max(0.0, min(100.0, 50.0 + r21 * 120.0)), 2)
    # Fallback: rank-delta proxy (coarser, only available with 3+ prior scorecards).
    delta = evidence.get("rs_delta_3d")
    if delta is not None:
        return round(max(0.0, min(100.0, 50.0 + float(delta) * 5.0)), 2)
    return _float_or_none(evidence.get("alpha_score") or evidence.get("alpha_fallback_score"))


def _to_dict(value: Any) -> dict[str, Any]:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, dict):
        return dict(value)
    return {
        key: getattr(value, key)
        for key in dir(value)
        if not key.startswith("_") and not callable(getattr(value, key))
    }


def _input_hash(payload: dict[str, Any]) -> str:
    source = {
        key: payload.get(key)
        for key in ("ticker", "as_of", "selector_rank", "unified_score_payload", "context_payload", "selection_features", "risk_inputs")
    }
    encoded = json.dumps(source, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _float_or_default(value: Any, default: float) -> float:
    parsed = _float_or_none(value)
    return default if parsed is None else parsed
