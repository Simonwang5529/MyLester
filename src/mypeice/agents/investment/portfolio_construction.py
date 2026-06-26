from __future__ import annotations

from typing import Any

from mypeice.agents.investment.config import get_risk_profile

TOP1 = "top1"
TOP3 = "top3"
TOP5 = "top5"

RANKING_MODE_LEGACY = "LEGACY"
RANKING_MODE_HYBRID = "HYBRID"
RANKING_MODE_NEXTGEN = "NEXTGEN"

ALLOCATION_POLICY = "eligible_top3_equal_weight_v1"
SIZING_BASIS = "equal_weight_after_eligibility"
SCORE_USED_FOR = "eligibility_ordering_only"

# Maximum cluster positions. The eligible set is truncated, never rank-sized:
# Phase 7.5 showed rank order inside the eligible cluster has no deployable
# predictive value, so capital is split equally across at most 3 names.
TOP3_SLOTS = 3

# Score thresholds remain part of the eligibility gate (validate-first floors,
# candidate pool sizing). They no longer drive lane selection or sizing.
CONSTRUCTION_PROFILES: dict[str, dict[str, Any]] = {
    RANKING_MODE_LEGACY: {
        "top1_threshold": 82.0,
        "top1_gap": 5.0,
        "top3_threshold": 74.0,
        "top5_threshold": 66.0,
        "min_alloc_dollars": 25.0,
    },
    RANKING_MODE_HYBRID: {
        "top1_threshold": 86.0,
        "top1_gap": 18.0,
        "top3_threshold": 70.0,
        "top5_threshold": 62.0,
        "min_alloc_dollars": 20.0,
    },
    RANKING_MODE_NEXTGEN: {
        "top1_threshold": 90.0,
        "top1_gap": 18.0,
        "top3_threshold": 68.0,
        "top5_threshold": 58.0,
        "min_alloc_dollars": 20.0,
    },
}



def build_active_portfolio_construction(
    *,
    opportunities: list[dict[str, Any]],
    cash_available: float,
    ranking_mode: str = RANKING_MODE_LEGACY,
    risk_profile: dict[str, Any] | Any | None = None,
    total_equity: float | None = None,
    constructive_small_probe: bool = False,
    constructive_probe_multiplier: float = 0.25,
    constructive_probe_cap: int = 3,
) -> dict[str, Any]:
    normalized_mode = _normalize_ranking_mode(ranking_mode)
    profile = CONSTRUCTION_PROFILES[normalized_mode]
    risk_profile_data = _normalize_risk_profile(risk_profile)
    ranked = [dict(row) for row in opportunities]

    available_cash = max(0.0, float(cash_available or 0.0))
    account_equity = float(total_equity or available_cash or 0.0)
    risk_budget_ceiling = round(
        account_equity * float(risk_profile_data.get("monthly_deploy_pct") or 0.0),
        2,
    )
    risk_budget = (
        min(available_cash, risk_budget_ceiling)
        if risk_budget_ceiling > 0
        else available_cash
    )
    max_position_pct = float(risk_profile_data.get("max_position_pct") or 0.0)
    per_position_cap = (
        round(account_equity * max_position_pct, 2)
        if max_position_pct > 0
        else None
    )
    min_alloc_dollars = float(profile.get("min_alloc_dollars") or 0.0)

    eligible = [
        row
        for row in ranked
        if _is_deployable(
            row,
            profile=profile,
            constructive_small_probe=constructive_small_probe,
        )
    ]
    selected = eligible[:TOP3_SLOTS]
    probe_appendees: list[dict[str, Any]] = []
    if constructive_small_probe:
        probe_appendees = [
            row
            for row in eligible
            if row not in selected and _is_constructive_probe_candidate(row)
        ][: max(0, int(constructive_probe_cap))]

    cluster_size = len(selected)
    equal_share = _equal_share(
        risk_budget=risk_budget,
        cluster_size=cluster_size,
        per_position_cap=per_position_cap,
        min_alloc_dollars=min_alloc_dollars,
    )
    probe_multiplier = max(0.0, min(1.0, float(constructive_probe_multiplier)))
    probe_share = round(equal_share * probe_multiplier, 2)
    if probe_share < min_alloc_dollars:
        probe_share = 0.0

    allocations: dict[str, float] = {}
    observation_sized: set[str] = set()
    for row in selected:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if constructive_small_probe and _is_constructive_observation_row(row):
            share = probe_share
            observation_sized.add(ticker)
        else:
            share = equal_share
        allocations[ticker] = _capped_share(
            share,
            row=row,
            per_position_cap=per_position_cap,
            min_alloc_dollars=min_alloc_dollars,
        )
    for row in probe_appendees:
        ticker = str(row.get("ticker") or "").upper()
        if ticker and ticker not in allocations:
            allocations[ticker] = _capped_share(
                probe_share,
                row=row,
                per_position_cap=per_position_cap,
                min_alloc_dollars=min_alloc_dollars,
            )
            observation_sized.add(ticker)

    selected_tickers = {
        str(row.get("ticker") or "").upper() for row in selected + probe_appendees
    }
    requested_budget = sum(
        _requested_amount_with_cap(row, max_position_dollars=per_position_cap)
        for row in selected
    )
    allocated_total = _total([amount for amount in allocations.values()])

    risk_budget_reason_parts: list[str] = [
        f"allocation policy = {ALLOCATION_POLICY}",
        f"eligible cluster size = {len(eligible)} (trades at most {TOP3_SLOTS})",
        f"risk profile = {risk_profile_data.get('level', 'default')}",
        f"risk budget ceiling = ${risk_budget_ceiling:,.2f}",
        f"risk budget = ${risk_budget:,.2f}",
        f"equal share = ${equal_share:,.2f} across {cluster_size} selected",
        f"position cap = ${per_position_cap:,.2f}" if per_position_cap else "position cap = none",
        f"min size guard = ${min_alloc_dollars:,.2f}",
    ]

    total_risk_score = _total(
        [_risk_allocation_score(row) for row in selected]
    )
    ranking_score_total = _total([_score(row) for row in selected])
    for idx, row in enumerate(ranked, start=1):
        ticker = str(row.get("ticker") or "").upper()
        requested = _requested_amount_with_cap(
            row, max_position_dollars=per_position_cap
        )
        target = round(float(allocations.get(ticker) or 0.0), 2)
        selected_now = ticker in selected_tickers and target > 0.0
        deployable = _is_deployable(
            row,
            profile=profile,
            constructive_small_probe=constructive_small_probe,
        )

        risk_score = _risk_allocation_score(row) if deployable else 0.0
        risk_share = (
            round((risk_score / total_risk_score) * 100.0, 2)
            if total_risk_score > 0
            else 0.0
        )
        score = _score(row)
        score_share = (
            round((score / ranking_score_total) * 100.0, 2)
            if ranking_score_total > 0
            else 0.0
        )
        allocation_share = (
            round((target / risk_budget) * 100.0, 2) if risk_budget > 0 else 0.0
        )

        if not deployable:
            reason = "Deploy gate blocked: gate or decision prevents active capital."
            why_not_more = "Not deployable status."
        elif not selected_now:
            if ticker not in selected_tickers:
                reason = (
                    f"Cluster truncation: {ALLOCATION_POLICY} trades at most the "
                    f"first {TOP3_SLOTS} eligible names."
                )
                why_not_more = "Eligible but outside the truncated cluster."
            else:
                reason = (
                    "Equal share throttled to zero: risk budget or minimum "
                    "deploy floor leaves no allocatable size."
                )
                why_not_more = "Equal share below minimum deploy floor."
        elif ticker in observation_sized:
            reason = (
                f"Constructive observation probe: ${target:,.2f} = "
                f"{probe_multiplier:.2f} x equal share, outside conviction sizing."
            )
            why_not_more = "Observation-sized probe, never conviction-sized."
        else:
            reason = (
                f"Equal-weight allocation: ${target:,.2f} = risk budget / "
                f"{cluster_size} under {ALLOCATION_POLICY}."
            )
            why_not_more = (
                "Equal weight by policy; only the per-position cap, the risk "
                "budget, or the row's risk-layer ceiling can change this size."
            )

        sizing_info: dict[str, Any] = {
            "band": "equal_weight",
            "composite_confidence": None,
            "probe_multiplier": None,
            "basis": SIZING_BASIS,
        }
        if ticker in observation_sized:
            sizing_info.update(
                {
                    "band": "constructive_observation_probe",
                    "probe_multiplier": round(probe_multiplier, 4),
                    "constructive_small_probe": True,
                    "constructive_probe_multiplier": round(probe_multiplier, 4),
                }
            )

        position_size_multiplier = round(target / requested, 4) if requested > 0 else 0.0
        row["portfolio_construction"] = {
            "lane": TOP3,
            "ranking_mode": normalized_mode,
            "allocation_policy": ALLOCATION_POLICY,
            "sizing_basis": SIZING_BASIS,
            "score_used_for": SCORE_USED_FOR,
            "rank": idx,
            "selected": selected_now,
            "target_amount": target,
            "requested_amount": round(requested, 2),
            "position_size_multiplier": position_size_multiplier,
            "risk_score": round(risk_score, 4),
            "score_value": round(score, 4),
            "risk_budget_share": risk_share,
            "allocation_share_pct": allocation_share,
            "reason": reason,
            "allocation_reason": reason,
            "sizing_info": sizing_info,
            "allocation_rationale": {
                "why_selected": reason if selected_now else f"Not selected: {reason}",
                "why_not_more_cap": why_not_more,
                "requested_amount": round(requested, 2),
                "risk_profile_version": normalized_mode,
                "risk_score": round(risk_score, 4),
                "score_share_pct": score_share,
                "risk_share_pct": risk_share,
                "allocation_share_pct": allocation_share,
                "sizing_band": sizing_info.get("band"),
                "composite_confidence": sizing_info.get("composite_confidence"),
                "probe_multiplier": sizing_info.get("probe_multiplier"),
            },
        }
        row["construction_target_amount"] = target
        row["position_size_multiplier"] = position_size_multiplier
        row["portfolio_allocation_reason"] = reason

    selected_rows = [
        row
        for row in ranked
        if (row.get("portfolio_construction") or {}).get("selected")
    ]
    band_counts: dict[str, int] = {}
    for row in selected_rows:
        band = str(
            ((row.get("portfolio_construction") or {}).get("sizing_info") or {}).get("band")
            or "unknown"
        )
        band_counts[band] = band_counts.get(band, 0) + 1

    if allocated_total > 0 and risk_budget > 0:
        coverage_ratio = round(min(1.0, allocated_total / risk_budget) * 100.0, 2)
        risk_budget_reason_parts.append(
            f"coverage factor = {coverage_ratio:.2f}% against risk budget"
        )

    return {
        "ranking_mode": normalized_mode,
        "lane": TOP3,
        "allocation_policy": ALLOCATION_POLICY,
        "sizing_basis": SIZING_BASIS,
        "score_used_for": SCORE_USED_FOR,
        "selected_count": len(selected_rows),
        "sizing_engine": {
            "mode": normalized_mode,
            "band_distribution": band_counts,
            "avg_composite_confidence": None,
        },
        "deployable_budget": round(risk_budget, 2),
        "lane_budget_multiplier": 1.0,
        "requested_budget": round(requested_budget, 2),
        "unallocated_cash": round(max(0.0, available_cash - allocated_total), 2),
        "allocation_profile": {
            "mode": normalized_mode,
            "lane": TOP3,
            "allocation_policy": ALLOCATION_POLICY,
            "sizing_basis": SIZING_BASIS,
            "score_used_for": SCORE_USED_FOR,
            "eligible_count": len(eligible),
            "lane_slots": TOP3_SLOTS,
            "lane_planned_count": len(selected),
            "selected_count": len(
                [
                    row
                    for row in ranked
                    if str(row.get("ticker") or "").upper() in selected_tickers
                    and float((row.get("portfolio_construction") or {}).get("target_amount") or 0.0) > 0.0
                    and bool((row.get("portfolio_construction") or {}).get("selected"))
                ]
            ),
            "risk_profile_level": str(risk_profile_data.get("level") or "default"),
            "monthly_deploy_pct": float(risk_profile_data.get("monthly_deploy_pct") or 0.0),
            "risk_profile_max_position_pct": max_position_pct,
            "min_alloc_dollars": min_alloc_dollars,
            "per_position_cap": per_position_cap,
            "requested_budget": round(requested_budget, 2),
            "allocated_budget": round(allocated_total, 2),
            "allocation_guard_summary": risk_budget_reason_parts,
        },
        "opportunities": ranked,
    }


def construction_candidate_pool_size(ranking_mode: str) -> int:
    normalized_mode = _normalize_ranking_mode(ranking_mode)
    profile = CONSTRUCTION_PROFILES[normalized_mode]
    return 5 if float(profile.get("top5_threshold") or 0.0) > 0 else 3


def _capped_share(
    share: float,
    *,
    row: dict[str, Any],
    per_position_cap: float | None,
    min_alloc_dollars: float,
) -> float:
    """Clip the equal share by the row's risk-layer ceiling (never by score)."""
    risk_layer_cap = _requested_amount_with_cap(
        row, max_position_dollars=per_position_cap
    )
    capped = min(share, risk_layer_cap)
    if capped < min_alloc_dollars:
        return 0.0
    return round(capped, 2)


def _equal_share(
    *,
    risk_budget: float,
    cluster_size: int,
    per_position_cap: float | None,
    min_alloc_dollars: float,
) -> float:
    if cluster_size <= 0 or risk_budget <= 0:
        return 0.0
    share = round(risk_budget / cluster_size, 2)
    if per_position_cap is not None and per_position_cap >= 0:
        share = min(share, per_position_cap)
    if share < min_alloc_dollars:
        return 0.0
    return share


def _is_constructive_observation_row(row: dict[str, Any]) -> bool:
    return (
        _safe_text(row.get("active_capital_status"), "unknown").lower() == "validate_first"
        and _safe_text(row.get("entry_state"), "unknown").upper() == "CONSTRUCTIVE"
    )


def _normalize_ranking_mode(value: Any) -> str:
    text = str(value or "").strip().upper()
    if text in CONSTRUCTION_PROFILES:
        return text
    return RANKING_MODE_LEGACY


def _is_deployable(
    row: dict[str, Any],
    *,
    profile: dict[str, Any] | None = None,
    constructive_small_probe: bool = False,
) -> bool:
    if str(row.get("decision") or "") in {"avoid", "watch_cash", "observe_only"}:
        return False
    status = str(row.get("active_capital_status") or "").lower()
    if status in {"probe", "scale_candidate"}:
        return _requested_amount(row) > 0
    if status == "validate_first":
        if _requested_amount(row) <= 0:
            return False
        # Preserve the original safety path, but allow high-conviction
        # validate-first ideas to move forward when decision pressure is strong.
        decision = str(row.get("decision") or "").lower()
        if decision not in {"probe_entry", "validate_entry", "consider_buy", "buy_probe"}:
            return False
        score = _score(row)
        threshold = _validate_first_min_score(profile=profile)
        if constructive_small_probe and _safe_text(row.get("entry_state"), "unknown").upper() == "CONSTRUCTIVE":
            threshold = min(threshold, _constructive_validate_first_min_score(profile=profile))
        return score >= threshold
    return False


def _validate_first_min_score(profile: dict[str, Any] | None = None) -> float:
    normalized_profile = profile if profile is not None else CONSTRUCTION_PROFILES[RANKING_MODE_LEGACY]
    base = float(normalized_profile.get("top3_threshold") or 0.0)
    if base <= 0:
        return 0.0
    # Keep legacy-safe behavior while letting strong validate_first ideas pass.
    return max(55.0, base * 0.78)


def _constructive_validate_first_min_score(profile: dict[str, Any] | None = None) -> float:
    normalized_profile = profile if profile is not None else CONSTRUCTION_PROFILES[RANKING_MODE_LEGACY]
    base = float(normalized_profile.get("top3_threshold") or 0.0)
    if base <= 0:
        return 50.0
    return max(45.0, min(50.0, base * 0.72))


def _is_constructive_probe_candidate(row: dict[str, Any]) -> bool:
    return (
        _safe_text(row.get("entry_state"), "unknown").upper() == "CONSTRUCTIVE"
        and _safe_text(row.get("active_capital_status"), "unknown").lower() == "validate_first"
        and _safe_text(row.get("decision"), "unknown").lower() in {"watch", "validate_first", "validate_entry"}
    )


def _normalize_risk_profile(profile: dict[str, Any] | Any | None) -> dict[str, Any]:
    if profile is None:
        active_profile = get_risk_profile()
        return {
            "level": str(active_profile.level),
            "monthly_deploy_pct": float(active_profile.monthly_deploy_pct),
            "max_position_pct": float(active_profile.max_position_pct),
        }
    if hasattr(profile, "__dict__"):
        values = vars(profile).copy()
        return {
            "level": str(values.get("level", "aggressive")),
            "monthly_deploy_pct": float(values.get("monthly_deploy_pct") or 0.0),
            "max_position_pct": float(values.get("max_position_pct") or 0.0),
        }
    if isinstance(profile, dict):
        return {
            "level": str(profile.get("level", "aggressive")),
            "monthly_deploy_pct": float(profile.get("monthly_deploy_pct") or 0.0),
            "max_position_pct": float(profile.get("max_position_pct") or 0.0),
        }
    return {
        "level": "aggressive",
        "monthly_deploy_pct": 0.2,
        "max_position_pct": 0.2,
    }


def _score(row: dict[str, Any]) -> float:
    try:
        return float(row.get("final_ranking_score") or row.get("active_ranking_score") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _requested_amount(row: dict[str, Any]) -> float:
    return _requested_amount_with_cap(row)


def _requested_amount_with_cap(
    row: dict[str, Any],
    *,
    max_position_dollars: float | None = None,
) -> float:
    """Raw capital-plan amount for the row — deliberately score-free.

    This is the risk-layer ceiling (deployment throttle / capital flow gate
    output), so the equal-weight share can never exceed what the risk layer
    granted, while the ranking score still cannot scale position size.
    """
    if str(row.get("active_capital_status") or "") == "scale_candidate":
        requested = float(row.get("max_active_amount") or row.get("amount") or 0.0)
    else:
        requested = float(row.get("probe_amount") or row.get("amount") or 0.0)
    requested = max(0.0, requested)
    if max_position_dollars is not None and max_position_dollars >= 0:
        requested = min(requested, float(max_position_dollars))
    if requested <= 0.0:
        return 0.0
    return round(requested, 2)


def _risk_allocation_score(row: dict[str, Any]) -> float:
    """Diagnostic risk-quality score for reporting only — never sizes capital."""
    raw_score = _score(row)
    if raw_score <= 0:
        return 0.0

    normalized_score = max(0.0, min(1.0, raw_score / 100.0))
    evidence_profile = (
        row.get("evidence_profile")
        if isinstance(row.get("evidence_profile"), dict)
        else {}
    )
    signal_quality = _safe_text(evidence_profile.get("signal_quality"), "medium")
    thesis_directness = _safe_text(evidence_profile.get("thesis_directness"), "mixed")
    confirmation_score = _to_float(evidence_profile.get("confirmation_score"), 0.0)
    confidence = _to_float(row.get("confidence"), 0.0)

    signal_multiplier = {
        "very_strong": 1.20,
        "strong": 1.08,
        "medium": 1.00,
        "weak": 0.80,
        "generic_only": 0.65,
    }.get(signal_quality, 0.92)

    directness_multiplier = {
        "direct": 1.12,
        "indirect": 0.90,
        "mixed": 1.0,
        "unknown": 0.88,
    }.get(thesis_directness, 0.95)

    confirmation_multiplier = 0.8 + min(0.6, confirmation_score / 20.0)
    confidence_multiplier = 0.75 + min(0.5, confidence / 5.0)

    status = _safe_text(row.get("active_capital_status"), "observe")
    status_multiplier = {
        "scale_candidate": 1.0,
        "probe": 0.65,
        "validate_first": 0.30,
    }.get(status, 0.0)
    if _is_deployable(row):
        status_multiplier = max(status_multiplier, 0.55 if status == "probe" else status_multiplier)

    return max(
        0.0,
        min(
            1.0,
            normalized_score
            * signal_multiplier
            * directness_multiplier
            * confirmation_multiplier
            * confidence_multiplier
            * status_multiplier,
        ),
    )


def _safe_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip().lower()


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _total(values: list[float]) -> float:
    return sum(values)
