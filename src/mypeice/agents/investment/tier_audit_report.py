from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


def build_tier_audit_report(shadow_payload: dict[str, Any]) -> dict[str, Any]:
    candidates = [_candidate_row(candidate) for candidate in shadow_payload.get("candidates", [])]
    tier_counts = Counter(row["opportunity_tier"] for row in candidates)
    permission_counts = Counter(row["position_permission"] for row in candidates)
    return {
        "as_of": shadow_payload.get("as_of"),
        "generated_from": "shadow_opportunity_tier_audit",
        "candidate_count": len(candidates),
        "tier_counts": dict(tier_counts),
        "permission_counts": dict(permission_counts),
        "candidates": candidates,
    }


def write_tier_audit_report(
    *,
    shadow_payload: dict[str, Any],
    output_path: str | Path,
) -> dict[str, Any]:
    report = build_tier_audit_report(shadow_payload)
    Path(output_path).write_text(json.dumps(report, indent=2))
    return report


def _candidate_row(candidate: dict[str, Any]) -> dict[str, Any]:
    discovery = candidate.get("discovery_payload") or {}
    context = candidate.get("context_payload") or {}
    score = candidate.get("unified_score_payload") or {}
    risk = candidate.get("risk_qualification_payload") or {}
    execution = candidate.get("execution_qualification_payload") or {}
    tier = score.get("opportunity_tier") or risk.get("opportunity_tier")
    permission = risk.get("position_permission") or execution.get("position_permission")

    return {
        "ticker": candidate.get("ticker"),
        "opportunity_tier": tier,
        "position_permission": permission,
        "risk_grade": risk.get("risk_grade"),
        "max_position_pct": risk.get("max_position_pct"),
        "execution_status": execution.get("execution_status"),
        "planned_amount": execution.get("planned_amount"),
        "answers": {
            "why_was_it_discovered": discovery.get("discovery_engine"),
            "why_is_it_supported": _support_sources(context),
            "what_tier_is_it": tier,
            "how_much_trust_does_it_deserve": permission,
            "can_we_act_now": execution.get("actionable_today", False),
            "how_much_capital_is_allowed": risk.get("max_position_pct"),
        },
    }


def _support_sources(context: dict[str, Any]) -> list[str]:
    sources: list[str] = []
    if context.get("event_ids"):
        sources.append("event")
    if context.get("market_regime"):
        sources.append("macro")
    if context.get("thesis_score") is not None:
        sources.append("thesis")
    return sources
