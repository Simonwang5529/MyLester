"""Observation-only opportunity state snapshot for the fixed AI infra pool.

This is a composition layer over existing selector setup and leader-filter
classifiers. It does not introduce a new alpha score, does not route orders, and
does not promote forward attribution from sanity check into a success gate.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from mypeice.agents.investment.shadow_live.selector_leader_filter import (
    classify_selector_leader_filter,
)
from mypeice.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)

ACTIONABLE_SETUPS = {"momentum_breakout", "episodic_pivot", "theme_rotation"}


def classify_opportunity_state(
    row: dict[str, Any],
    *,
    universe_row: dict[str, Any] | None = None,
    theme_metadata: dict[str, Any] | None = None,
    setup_maturity: dict[str, Any] | None = None,
    market_regime: str | None = None,
    extension_features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    row = _with_setup_maturity(row, setup_maturity)
    row = _with_panel_feature_fallback(row, extension_features)
    universe = universe_row or {}
    theme = theme_metadata or {}
    tier_payload = _dict(row.get("tier_payload"))
    evidence = {**row, **tier_payload}

    setup = classify_selector_setup_family(row, tier_payload, evidence, tier_payload)
    leader = classify_selector_leader_filter(row, tier_payload, evidence, tier_payload)
    setup_state = str(setup.get("setup_family") or "unclassified")
    leader_status = str(leader.get("leader_filter_status") or "insufficient_features")
    leader_pass = bool(leader.get("leader_filter_pass"))
    components = _merge_component_fallbacks(
        _dict(extension_features),
        _dict(leader.get("leader_filter_components")),
    )

    extension_risk = _extension_risk(setup_state, components)
    risk_quality = _risk_quality(components.get("stop_distance_pct"))
    entry_quality = _entry_quality(
        setup_state=setup_state,
        leader_status=leader_status,
        leader_pass=leader_pass,
        extension_risk=extension_risk,
    )
    router_queue = _router_queue(
        setup_state=setup_state,
        leader_pass=leader_pass,
        extension_risk=extension_risk,
        entry_quality=entry_quality,
        market_regime=market_regime,
    )
    reasons = _reasons(
        setup_state=setup_state,
        leader_status=leader_status,
        leader_pass=leader_pass,
        extension_risk=extension_risk,
        risk_quality=risk_quality,
        router_queue=router_queue,
        market_regime=market_regime,
    )

    return {
        "ticker": ticker,
        "theme_family": str(theme.get("theme_family") or universe.get("theme_family") or "unclassified"),
        "theme_review_status": _theme_review_status(theme, universe),
        "pool_tier": _pool_tier(universe),
        "risk_cluster": theme.get("risk_cluster") or universe.get("risk_cluster"),
        "thesis_reason": theme.get("thesis_reason") or universe.get("thesis_reason"),
        "inclusion_status": theme.get("inclusion_status") or universe.get("inclusion_status") or "active",
        "theme_relative_strength": {
            "rs_score": components.get("rs_score"),
            "bucket": _rs_bucket(components.get("rs_score")),
        },
        "stage_state": _stage_state(row, evidence, tier_payload),
        "setup_state": setup_state,
        "setup_subtype": setup.get("setup_subtype"),
        "setup_quality_score": setup.get("setup_quality_score"),
        "entry_quality": entry_quality,
        "extension_risk": extension_risk,
        "risk_quality": risk_quality,
        "router_queue": router_queue,
        "market_regime": _normalize_market_regime(market_regime),
        "reasons": reasons,
        "components": {
            "setup": setup,
            "leader_filter": leader,
            "setup_maturity": _setup_maturity_component(row),
            "feature_sources": _dict(row.get("feature_fallback_sources")),
            "source_rank": row.get("rank"),
            "source_score": row.get("score"),
        },
        "execution_role": "observation_only",
        "allowed_downstream_uses": [
            "daily_observation_snapshot",
            "dashboard_explanation",
            "state_forward_sanity_check",
        ],
        "forbidden_downstream_uses": [
            "ranking_gate",
            "sizing",
            "broker_order",
            "autonomous_execution",
        ],
    }


def build_opportunity_state_snapshot(
    *,
    as_of: str,
    selector_rows: list[dict[str, Any]],
    universe_rows: list[dict[str, Any]],
    theme_metadata_by_ticker: dict[str, dict[str, Any]] | None = None,
    setup_maturity_by_ticker: dict[str, dict[str, Any]] | None = None,
    market_regime: str | None = None,
    extension_features_by_ticker: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    universe_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in universe_rows
        if row.get("ticker")
    }
    theme_by_ticker = {
        str(ticker).upper(): meta
        for ticker, meta in (theme_metadata_by_ticker or {}).items()
    }
    setup_by_ticker = {
        str(ticker).upper(): context
        for ticker, context in (setup_maturity_by_ticker or {}).items()
    }
    extension_by_ticker = {
        str(ticker).upper(): features
        for ticker, features in (extension_features_by_ticker or {}).items()
        if isinstance(features, dict)
    }
    enriched_selector_rows = [
        _with_panel_feature_fallback(
            _with_setup_maturity(row, setup_by_ticker.get(str(row.get("ticker") or "").upper(), {})),
            extension_by_ticker.get(str(row.get("ticker") or "").upper(), {}),
        )
        for row in selector_rows
        if row.get("ticker")
    ]
    rows = [
        classify_opportunity_state(
            row,
            universe_row=universe_by_ticker.get(str(row.get("ticker") or "").upper(), {}),
            theme_metadata=theme_by_ticker.get(str(row.get("ticker") or "").upper(), {}),
            market_regime=market_regime,
            extension_features=extension_by_ticker.get(str(row.get("ticker") or "").upper(), {}),
        )
        for row in enriched_selector_rows
    ]
    queue_counts = dict(sorted(Counter(row["router_queue"] for row in rows).items()))
    momentum_exception_watch = _momentum_exception_watch(rows)
    missing_theme = sum(1 for row in rows if row["theme_family"] == "unclassified")
    review_required = sum(1 for row in rows if row["theme_review_status"] in {"review_required", "draft_review_required", "pending_review"})
    theme_family_counts = dict(sorted(Counter(row["theme_family"] for row in rows).items()))
    return {
        "source_contract": "opportunity_state_snapshot_v0",
        "as_of": as_of,
        "success_guardrail": "forward_attribution_is_sanity_check_not_success_gate",
        "execution_guardrail": "observation_only_no_ranking_gate_sizing_or_broker_use",
        "claim_scope": "decision_support_and_opportunity_state_routing_not_alpha_selection",
        "coverage": {
            "ticker_count": len(rows),
            "missing_theme_family_count": missing_theme,
            "theme_family_coverage_rate": round((len(rows) - missing_theme) / len(rows), 6) if rows else 0.0,
            "review_required_theme_metadata_count": review_required,
        },
        "market_regime": _normalize_market_regime(market_regime),
        "input_coverage": _input_coverage(enriched_selector_rows),
        "extension_feature_sources": _extension_feature_sources(enriched_selector_rows),
        "router_queue_counts": queue_counts,
        "momentum_exception_watch": momentum_exception_watch,
        "theme_family_counts": theme_family_counts,
        "theme_queue_summary": _theme_queue_summary(rows),
        "rows": rows,
    }


def render_opportunity_state_snapshot_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Opportunity State Snapshot v0",
        "",
        f"- as_of: `{report.get('as_of')}`",
        f"- source_contract: `{report.get('source_contract')}`",
        f"- success_guardrail: `{report.get('success_guardrail')}`",
        f"- execution_guardrail: `{report.get('execution_guardrail')}`",
        f"- claim_scope: `{report.get('claim_scope')}`",
        "",
        "## Coverage",
        "",
        f"- ticker_count: `{(report.get('coverage') or {}).get('ticker_count')}`",
        f"- missing_theme_family_count: `{(report.get('coverage') or {}).get('missing_theme_family_count')}`",
        f"- theme_family_coverage_rate: `{(report.get('coverage') or {}).get('theme_family_coverage_rate')}`",
        f"- review_required_theme_metadata_count: `{(report.get('coverage') or {}).get('review_required_theme_metadata_count')}`",
        "",
        "## Input Coverage",
        "",
        "| field | present | total | coverage_rate |",
        "|---|---:|---:|---:|",
    ]
    for field, row in sorted((report.get("input_coverage") or {}).items()):
        lines.append(
            f"| {field} | {row.get('present_count')} | {row.get('total_count')} | {row.get('coverage_rate')} |"
        )
    source_counts = report.get("extension_feature_sources") or {}
    if source_counts:
        lines.extend([
            "",
            "## Extension Feature Sources",
            "",
            f"- selector_count: `{source_counts.get('selector_count')}`",
            f"- panel_fallback_count: `{source_counts.get('panel_fallback_count')}`",
            f"- missing_count: `{source_counts.get('missing_count')}`",
            f"- total_count: `{source_counts.get('total_count')}`",
        ])
    lines.extend([
        "",
        "## Router Queues",
        "",
        "| queue | count |",
        "|---|---:|",
    ])
    for queue, count in sorted((report.get("router_queue_counts") or {}).items()):
        lines.append(f"| {queue} | {count} |")
    theme_summary = report.get("theme_queue_summary") or {}
    if theme_summary:
        lines.extend([
            "",
            "## Theme Queue Summary",
            "",
            "| theme_family | queue | count |",
            "|---|---|---:|",
        ])
        for theme_family, queue_counts in sorted(theme_summary.items()):
            if not isinstance(queue_counts, dict):
                continue
            for queue, count in sorted(queue_counts.items()):
                lines.append(f"| {theme_family} | {queue} | {count} |")
    return "\n".join(lines) + "\n"


def _router_queue(
    *,
    setup_state: str,
    leader_pass: bool,
    extension_risk: str,
    entry_quality: str,
    market_regime: str | None,
) -> str:
    if extension_risk == "high" or setup_state == "extended_momentum_risk":
        return "extended_do_not_chase"
    if setup_state == "stage2_pullback":
        if _normalize_market_regime(market_regime) == "risk_off":
            return "structural_pullback_watch"
        if entry_quality == "entry_ready":
            return "entry_ready_pullback"
        return "structural_pullback_watch"
    if setup_state in ACTIONABLE_SETUPS and leader_pass:
        return "actionable_now"
    if setup_state in ACTIONABLE_SETUPS:
        return "watch_for_trigger"
    return "no_current_edge"


def _momentum_exception_watch(rows: list[dict[str, Any]], *, limit: int = 8) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    for row in rows:
        setup = _dict(_dict(row.get("components")).get("setup"))
        setup_maturity = _dict(_dict(row.get("components")).get("setup_maturity"))
        source_rank = row.get("components", {}).get("source_rank") if isinstance(row.get("components"), dict) else None
        setup_quality = row.get("setup_quality_score")
        maturity_label = str(setup_maturity.get("setup_label") or "").upper()
        maturity_reasons = [str(reason) for reason in (setup_maturity.get("reasons") or [])]
        maturity_extended = maturity_label == "EXTENDED" or any("extended" in reason.lower() for reason in maturity_reasons)
        if (
            row.get("router_queue") != "extended_do_not_chase"
            and row.get("extension_risk") != "high"
            and not maturity_extended
        ):
            continue
        if str(row.get("stage_state") or "") != "STAGE_2_ADVANCE":
            continue
        if str(row.get("setup_state") or "") not in {"momentum_breakout", "extended_momentum_risk"}:
            continue
        candidates.append({
            "ticker": row.get("ticker"),
            "source_rank": source_rank,
            "setup_state": row.get("setup_state"),
            "setup_subtype": row.get("setup_subtype"),
            "setup_quality_score": setup_quality,
            "stage_state": row.get("stage_state"),
            "extension_risk": row.get("extension_risk"),
            "entry_quality": row.get("entry_quality"),
            "router_queue": row.get("router_queue"),
            "reason": "extended momentum runner; observation-only missed-runner tracking, not a v1 buy permission",
            "forbidden_downstream_uses": row.get("forbidden_downstream_uses") or [],
            "components": {
                "setup": setup,
                "setup_maturity": setup_maturity,
            },
        })
    candidates.sort(
        key=lambda row: (
            _sort_number(row.get("source_rank"), 999999.0),
            -_sort_number(row.get("setup_quality_score"), 0.0),
            str(row.get("ticker") or ""),
        )
    )
    return {
        "status": "observation_only",
        "contract": "momentum_exception_watch_v0",
        "purpose": (
            "Track extended momentum runners that v1 intentionally avoids, so missed-runner "
            "cost can be measured separately from stage2_pullback validation."
        ),
        "execution_permission": False,
        "promotion_gate": (
            "Can become a separate micro-probe only after repeated PIT-confirmed missed-runner "
            "evidence; never mixed into stage2_pullback v1."
        ),
        "rows": candidates[:limit],
        "candidate_count": len(candidates),
    }


def _sort_number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _with_setup_maturity(row: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(context, dict) or not context:
        return dict(row)
    out = dict(row)
    stage = context.get("stage") or context.get("setup_maturity_stage")
    label = context.get("setup_label") or context.get("setup_maturity_label")
    if stage is not None:
        out["setup_maturity_stage"] = stage
    if label is not None:
        out["setup_maturity_label"] = label
    out["setup_maturity_reasons"] = context.get("reasons") or context.get("setup_maturity_reasons") or []
    out["setup_maturity_context"] = context
    out["setup_maturity_observation_available"] = bool(context.get("observation_only", True))
    return out


def _setup_maturity_component(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "stage": row.get("setup_maturity_stage"),
        "setup_label": row.get("setup_maturity_label"),
        "reasons": row.get("setup_maturity_reasons") or [],
        "observation_available": bool(row.get("setup_maturity_observation_available", False)),
    }


def _with_panel_feature_fallback(row: dict[str, Any], extension_features: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(row)
    active = dict(_dict(row.get("active_factor_values")))
    fallback = _dict(extension_features)
    source_map = dict(_dict(row.get("feature_fallback_sources")))
    fallback_fields = (
        "rs_score",
        "momentum",
        "liquidity_score",
        "liquidity",
        "event_quality",
        "rotation_alignment",
        "extension_score",
        "extension_penalty",
        "chasing_penalty_bucket",
        "price_vs_52w_high",
        "above_20dma",
        "above_50dma",
    )
    fallback_applied = False
    for field in fallback_fields:
        if active.get(field) in (None, "", "none", "null") and fallback.get(field) not in (None, "", "none", "null"):
            active[field] = fallback.get(field)
            source_map[field] = str(fallback.get("extension_feature_source") or "panel_fallback")
            fallback_applied = True
    out["active_factor_values"] = active
    for field in fallback_fields:
        if field in active and field not in source_map:
            source_map[field] = "selector"
    if row.get("entry_price") in (None, "") and fallback.get("entry_price_fallback") not in (None, ""):
        out["entry_price"] = fallback.get("entry_price_fallback")
        source_map["entry_price"] = str(fallback.get("extension_feature_source") or "panel_fallback")
        fallback_applied = True
    if row.get("stop_price") in (None, "") and fallback.get("stop_price_fallback") not in (None, ""):
        out["stop_price"] = fallback.get("stop_price_fallback")
        source_map["stop_price"] = str(fallback.get("extension_feature_source") or "panel_fallback")
        fallback_applied = True
    out["feature_fallback_sources"] = source_map
    out["extension_feature_source"] = (
        str(fallback.get("extension_feature_source") or "panel_fallback")
        if fallback_applied else "selector"
    )
    return out


def _merge_component_fallbacks(
    fallback: dict[str, Any],
    leader_components: dict[str, Any],
) -> dict[str, Any]:
    out = dict(fallback)
    for key, value in leader_components.items():
        if value not in (None, "", "none", "null"):
            out[key] = value
        else:
            out.setdefault(key, value)
    return out


def _input_coverage(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    fields = {
        "rs_score": lambda row: _active_or_tier(row, "rs_score", "rs_score"),
        "momentum": lambda row: _active_or_tier(row, "momentum", "momentum_3d_score"),
        "event_quality": lambda row: _active_or_tier(row, "event_quality", "event_score"),
        "rotation_alignment": lambda row: _dict(row.get("active_factor_values")).get("rotation_alignment"),
        "extension_score": lambda row: _dict(row.get("active_factor_values")).get("extension_score"),
        "extension_penalty": lambda row: _dict(row.get("active_factor_values")).get("extension_penalty"),
        "setup_maturity_stage": lambda row: row.get("setup_maturity_stage"),
        "setup_maturity_label": lambda row: row.get("setup_maturity_label"),
    }
    total = len(rows)
    out: dict[str, dict[str, Any]] = {}
    for field, getter in fields.items():
        present = sum(1 for row in rows if getter(row) not in (None, ""))
        out[field] = {
            "present_count": present,
            "total_count": total,
            "coverage_rate": round(present / total, 6) if total else 0.0,
        }
    return out


def _extension_feature_sources(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts = Counter(str(row.get("extension_feature_source") or "missing") for row in rows)
    return {
        "selector_count": counts.get("selector", 0),
        "panel_fallback_count": counts.get("panel_fallback", 0),
        "missing_count": counts.get("missing", 0),
        "total_count": len(rows),
    }


def _active_or_tier(row: dict[str, Any], active_key: str, tier_key: str) -> Any:
    active = _dict(row.get("active_factor_values"))
    tier_payload = _dict(row.get("tier_payload"))
    tier = _dict(tier_payload.get("opportunity_mode_evidence"))
    if active.get(active_key) is not None:
        return active.get(active_key)
    return tier.get(tier_key)


def _entry_quality(
    *,
    setup_state: str,
    leader_status: str,
    leader_pass: bool,
    extension_risk: str,
) -> str:
    if extension_risk == "high" or setup_state == "extended_momentum_risk":
        return "do_not_chase"
    if leader_pass:
        return "entry_ready"
    if leader_status == "insufficient_features":
        return "insufficient_features"
    return "not_ready"


def _extension_risk(setup_state: str, components: dict[str, Any]) -> str:
    bucket = str(components.get("chasing_penalty_bucket") or "none").lower()
    extension_score = _float_or_none(components.get("extension_score"))
    extension_penalty = _float_or_none(components.get("extension_penalty"))
    stop_distance = _float_or_none(components.get("stop_distance_pct"))
    if (
        setup_state == "extended_momentum_risk"
        or bucket not in {"", "none", "null"}
        or (extension_score is not None and extension_score >= 40.0)
        or (extension_penalty is not None and extension_penalty >= 10.0)
        or (stop_distance is not None and stop_distance >= 0.15)
    ):
        return "high"
    return "low"


def _risk_quality(stop_distance: Any) -> str:
    distance = _float_or_none(stop_distance)
    if distance is None:
        return "unknown"
    if distance <= 0.08:
        return "good"
    if distance <= 0.15:
        return "acceptable"
    return "poor"


def _reasons(
    *,
    setup_state: str,
    leader_status: str,
    leader_pass: bool,
    extension_risk: str,
    risk_quality: str,
    router_queue: str,
    market_regime: str | None,
) -> list[str]:
    out = [f"setup:{setup_state}", f"leader_filter:{leader_status}", f"risk_quality:{risk_quality}"]
    if leader_pass:
        out.append("leader_filter_pass")
    if extension_risk == "high":
        out.append("extension_risk")
    if (
        setup_state == "stage2_pullback"
        and router_queue == "structural_pullback_watch"
        and _normalize_market_regime(market_regime) == "risk_off"
    ):
        out.extend(["risk_off_pullback_downgrade", "dips_may_be_traps"])
    return sorted(set(out))


def _normalize_market_regime(value: str | None) -> str:
    text = str(value or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
    if text in {"riskoff", "risk_off", "defensive", "cautious"}:
        return "risk_off"
    if text in {"riskon", "risk_on", "aggressive"}:
        return "risk_on"
    if text in {"neutral"}:
        return "neutral"
    return "unknown"


def _stage_state(row: dict[str, Any], evidence: dict[str, Any], unified: dict[str, Any]) -> str:
    features = _dict(row.get("selection_features")) or _dict(evidence.get("selection_features")) or _dict(unified.get("selection_features"))
    return str(
        row.get("stage_state")
        or features.get("setup_maturity_stage")
        or evidence.get("setup_maturity_stage")
        or unified.get("setup_maturity_stage")
        or "unknown"
    )


def _pool_tier(universe_row: dict[str, Any]) -> str:
    tier = str(universe_row.get("universe_tier") or universe_row.get("pool_tier") or "unknown")
    return tier.lower()


def _theme_review_status(theme: dict[str, Any], universe: dict[str, Any]) -> str:
    status = (
        theme.get("taxonomy_review_status")
        or theme.get("theme_review_status")
        or universe.get("taxonomy_review_status")
        or universe.get("theme_review_status")
    )
    if status:
        return str(status)
    if theme.get("theme_family") or universe.get("theme_family"):
        return "unspecified"
    return "missing"


def _theme_queue_summary(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, Counter[str]] = {}
    for row in rows:
        theme_family = str(row.get("theme_family") or "unclassified")
        queue = str(row.get("router_queue") or "unknown")
        summary.setdefault(theme_family, Counter())[queue] += 1
    return {
        theme_family: dict(sorted(counts.items()))
        for theme_family, counts in sorted(summary.items())
    }


def _rs_bucket(value: Any) -> str:
    score = _float_or_none(value)
    if score is None:
        return "unknown"
    if score >= 70.0:
        return "leader"
    if score >= 50.0:
        return "neutral"
    return "laggard"


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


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
