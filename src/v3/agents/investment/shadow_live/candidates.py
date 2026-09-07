from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from v3.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from v3.agents.investment.factor_registry import opportunity_factors_from_evidence
from v3.agents.investment.universe_bridge import (
    dynamic_bridge_tickers,
    load_current_universe,
)
from v3.agents.investment.universe_split import (
    build_universe_eligibility,
)
from v3.agents.investment.shadow_live.daily_selector_artifact import (
    _sector_bucket_from_score,
    _sector_flow_label,
    _sector_flow_score_from_row,
)
from v3.agents.investment.shadow_live.shadow_protocol_mapper import (
    map_grader_action_to_shadow_protocol,
)
from v3.agents.investment.shadow_live.selector_leader_filter import (
    classify_selector_leader_filter,
)
from v3.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)

_REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_PHASE12E_RAW_SIGNAL_PATHS = (
    _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "phase12e_percent_sizing_report.json",
    _REPO_ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "phase12e_percent_sizing_report.json",
    _REPO_ROOT / "runtime" / "core_extended_split_2024_2026" / "phase12e_percent_sizing_report.json",
    _REPO_ROOT / "outputs" / "reports" / "phase12e_percent_sizing_report.json",
)
SETUP_MATURITY_SHADOW_PATH = _REPO_ROOT / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json"

PHASE12E_3D_TOP3_SELECTOR = "phase12e_3d_top3"
PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR = "phase12e_old_saturation_cap_v2"
PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR = "phase12e_topn_candidate_window"
PHASE12E_TOPN_CANDIDATE_WINDOW_N = 15
PHASE12E_SELECTOR_MODES = {
    PHASE12E_3D_TOP3_SELECTOR,
    PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR,
    PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR,
}
SUPPORTED_SELECTOR_MODES = {"first_cluster", *PHASE12E_SELECTOR_MODES}


def selector_observation_metadata(row: dict[str, Any]) -> dict[str, Any]:
    return {"setup_quality_score": row.get("setup_quality_score")}

EXECUTION_READY_CANDIDATE_FIELDS = (
    "ticker",
    "rank",
    "grade",
    "action",
    "grader_action",
    "signal_state",
    "protocol_name",
    "shadow_signal_state",
    "shadow_protocol_name",
    "mapping_rule",
    "mapping_block_reason",
    "execution_tier",
    "add_allowed",
    "add_source",
    "score",
    "selector_score",
    "selector_raw_score",
    "selector_recent_deterioration_penalty",
    "selector_row_as_of",
    "selector_row_fresh",
    "selector_freshness_block_reason",
    "selector_evolution_mode",
    "selector_filter_tags",
    "selector_rank",
    "short_horizon_score",
    "short_horizon_state",
    "short_horizon_components",
    "opportunity_mode",
    "opportunity_tier",
    "context_payload",
    "world_model_context",
    "selection_features",
    "active_factor_values",
    "risk_inputs",
    "tier_payload",
    "unified_score_payload",
    "phase8_live_selector_payload",
    "raw_signal_source",
    "raw_signal_entry_date",
    "risk_bucket",
    "liquidity_score",
    "daily_selected",
    "daily_eligible",
    "initial_probe_eligible",
    "initial_probe_block_reason",
    "followthrough_add_eligible",
    "followthrough_block_reason",
    "phase12e_compatibility_flag",
    "first_cluster_flag",
    "cluster_id",
    "theme_cluster_pass",
    "theme_cluster_score",
    "theme_cluster_reason",
    "setup_family",
    "setup_subtype",
    "setup_quality_score",
    "setup_quality_components",
    "score_role",
    "selector_alpha_status",
    "setup_maturity_label",
    "setup_maturity_stage",
    "setup_maturity_as_of",
    "setup_maturity_source",
    "sector_bucket",
    "sector_flow_label",
    "leader_filter_pass",
    "leader_filter_status",
    "leader_filter_score",
    "leader_filter_reasons",
    "leader_filter_components",
    "leader_filter_role",
    "leader_filter_alpha_status",
    "initial_position_pct",
    "add_position_pct",
    "decision_stage",
    "entry_state",
    "session_state",
    "entry_price",
    "stop_price",
    "actionable_threshold",
    "universe_tier",
    "core_layer",
    "top3_eligible",
    "actionable_eligible",
    "paper_trade_eligible",
    "watch_only",
    "promotion_candidate",
    "promotion_reason",
    "core_deployable_eligible",
    "deployment_class",
    "deployment_block_reason",
    "exit_trigger",
    "exit_reason",
    "exit_size_pct",
    "exit_decision",
)


def build_phase13_candidates(
    *,
    limit: int = 5,
    include_diagnostics: bool = False,
    store: OpportunityScorecardStore | None = None,
    current_universe: dict[str, Any] | str | Path | None = None,
    phase12e_raw_signal_path: str | Path | None = None,
    selector_mode: str = "first_cluster",
    selector_lock_path: str | Path | None = None,
    as_of: str | date | None = None,
    emit_selection_trace: bool = False,
) -> dict[str, Any]:
    if selector_mode not in SUPPORTED_SELECTOR_MODES:
        raise ValueError(f"Unsupported selector_mode: {selector_mode}")
    is_phase12e_selector = selector_mode in PHASE12E_SELECTOR_MODES
    selector_as_of = _selector_decision_date(_parse_selector_date(as_of) or date.today())
    scorecard_store = store or OpportunityScorecardStore()
    rows = scorecard_store.get_candidates()
    universe_payload = _universe_payload(current_universe)
    raw_signals = _load_phase12e_raw_signals(phase12e_raw_signal_path)
    setup_maturity = _load_setup_maturity_shadow(SETUP_MATURITY_SHADOW_PATH)
    explicit_raw_signal_path = phase12e_raw_signal_path is not None
    first_cluster_ranks = _first_cluster_ranks(rows, universe_payload)
    ranked_rows = _phase12e_3d_ranked_rows(rows, as_of=selector_as_of) if is_phase12e_selector else list(rows)
    selector_lock = _resolve_phase12e_selector_lock(
        rows=ranked_rows,
        selector_mode=selector_mode,
        selector_lock_path=selector_lock_path,
        as_of=as_of,
    )
    daily_scan_set = {
        str(t or "").upper() for t in (selector_lock.get("daily_scan_symbols") or [])
    }
    scan_selected_set = {
        str(t or "").upper() for t in (selector_lock.get("scan_selected_symbols") or [])
    }
    locked_order = selector_lock.get("selected_symbols") if selector_lock.get("active") else None
    fresh_locked_order = (
        _fresh_selected_symbols(ranked_rows, locked_order, as_of=selector_as_of)
        if is_phase12e_selector and locked_order
        else locked_order
    )
    phase12e_top3 = (
        set(fresh_locked_order or _phase12e_top3_ordered_symbols(ranked_rows, selector_mode=selector_mode, as_of=selector_as_of))
        if is_phase12e_selector
        else set()
    )
    phase12e_rank = (
        _phase12e_selector_ranks(ranked_rows, selector_mode=selector_mode, selected_symbols=fresh_locked_order, as_of=selector_as_of)
        if is_phase12e_selector
        else {}
    )
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    selection_trace: list[dict[str, Any]] = []
    for row in ranked_rows:
        ticker = str(row.get("ticker") or "").upper()
        raw_signal = raw_signals.get(ticker, {})
        score = _json(row.get("score_json"))
        evidence = _json(row.get("evidence_json"))
        maturity_features = _setup_maturity_features(ticker, setup_maturity)
        if maturity_features:
            selection_features = {
                **maturity_features,
                **(evidence.get("selection_features") if isinstance(evidence.get("selection_features"), dict) else {}),
            }
            evidence = {**evidence, "selection_features": selection_features}
        execution = evidence.get("execution_qualification_payload") or evidence.get("execution") or {}
        unified = evidence.get("unified_score_payload") or evidence.get("tier_payload") or evidence.get("risk_output") or {}
        add_state = (
            row.get("small_trade_upgrade_state")
            or unified.get("small_trade_upgrade_state")
            or execution.get("small_trade_upgrade_state")
        )
        grader_action = (
            row.get("action")
            or unified.get("action")
            or execution.get("action")
            or "watch"
        )
        mapped = map_grader_action_to_shadow_protocol(
            grader_action=grader_action,
            grade=row.get("grade"),
            entry_state=score.get("entry_state") or evidence.get("entry_state"),
            session_state=score.get("session_state") or evidence.get("session_state"),
            stop_price=evidence.get("stop_price"),
            entry_price=evidence.get("entry_price"),
            liquidity_score=_float_or_none(evidence.get("liquidity_score")),
            rank_overall=int(row.get("rank_overall") or len(candidates) + len(skipped) + 1),
            probe_rank_limit=5,
        )
        rank = int(row.get("rank_overall") or len(candidates) + len(skipped) + 1)
        short_horizon_score = _first_float(
            row.get("short_horizon_score"),
            score.get("short_horizon_score"),
            unified.get("short_horizon_score"),
            evidence.get("short_horizon_score"),
            raw_signal.get("short_horizon_score"),
        )
        selector_score_v2 = _first_float(
            row.get("selection_score_v2"),
            score.get("selection_score_v2"),
            unified.get("selection_score_v2"),
            evidence.get("selection_score_v2"),
            raw_signal.get("selection_score_v2"),
            short_horizon_score,
        )
        raw_selector_score_v2 = selector_score_v2
        recent_deterioration_penalty = _row_recent_deterioration_penalty(row) if is_phase12e_selector else 0.0
        if selector_score_v2 is not None and recent_deterioration_penalty > 0:
            selector_score_v2 = round(max(0.0, selector_score_v2 - recent_deterioration_penalty), 2)
        short_horizon_state = _first_present(
            row.get("short_horizon_state"),
            score.get("short_horizon_state"),
            unified.get("short_horizon_state"),
            evidence.get("short_horizon_state"),
        )
        short_horizon_components = _first_present(
            row.get("short_horizon_components"),
            score.get("short_horizon_components"),
            unified.get("short_horizon_components"),
            evidence.get("short_horizon_components"),
        )
        opportunity_mode = _first_present(
            row.get("opportunity_mode"),
            score.get("opportunity_mode"),
            unified.get("opportunity_mode"),
            evidence.get("opportunity_mode"),
        )
        opportunity_tier = _first_present(
            row.get("opportunity_tier"),
            score.get("opportunity_tier"),
            unified.get("opportunity_tier"),
            evidence.get("opportunity_tier"),
        )
        raw_signal_source = _first_present(
            evidence.get("raw_signal_source"),
            unified.get("raw_signal_source"),
            raw_signal.get("raw_signal_source"),
        )
        active_factor_values = _row_active_factor_values(row)
        initial_position_pct = (
            0.15
            if is_phase12e_selector
            else (_first_float(raw_signal.get("initial_position_pct"), 0.02) or 0.02)
        )
        raw_add_allowed = raw_signal.get("add_allowed")
        followthrough_add_eligible = bool(
            add_state == "ADD_ALLOWED"
            or (explicit_raw_signal_path and raw_add_allowed is True)
        )
        liquidity_score = _float_or_none(evidence.get("liquidity_score"))
        row_as_of = _row_selector_as_of(row)
        selector_row_fresh = (
            _row_is_fresh_for_selector(row, as_of=selector_as_of)
            if is_phase12e_selector
            else True
        )
        freshness_block_reason = None if selector_row_fresh else "stale_selector_row"
        daily_selected = (
            ticker in phase12e_top3
            if is_phase12e_selector
            else bool(row.get("selected") == 1 or row.get("selected") is True)
        )
        if is_phase12e_selector and not selector_row_fresh:
            daily_selected = False
        raw_scan_hit_today = ticker in daily_scan_set
        scan_selected_today = ticker in scan_selected_set
        first_cluster_flag = daily_selected if is_phase12e_selector else rank in first_cluster_ranks
        theme_cluster = _theme_cluster_gate_fields(
            row=row,
            score=score,
            evidence=evidence,
            unified=unified,
            execution=execution,
        )
        setup_family = classify_selector_setup_family(
            row=row,
            score=score,
            evidence={
                **evidence,
                "theme_cluster_pass": theme_cluster["theme_cluster_pass"],
                "theme_cluster_score": theme_cluster["theme_cluster_score"],
                "theme_cluster_reason": theme_cluster["theme_cluster_reason"],
            },
            unified=unified,
        )
        leader_filter = classify_selector_leader_filter(
            row=row,
            score=score,
            evidence=evidence,
            unified=unified,
        )
        selection_features = (
            evidence.get("selection_features")
            if isinstance(evidence.get("selection_features"), dict)
            else {}
        )
        sector_flow_score = _sector_flow_score_from_row(
            {
                "active_factor_values": active_factor_values,
                "selection_features": selection_features,
            }
        )
        selector_rank = phase12e_rank.get(ticker, rank) if is_phase12e_selector else rank
        bridge = _initial_probe_bridge(
            daily_selected=daily_selected,
            rank=selector_rank if is_phase12e_selector else rank,
            cluster_permission=first_cluster_flag or bool(theme_cluster["theme_cluster_pass"]),
            short_horizon_score=short_horizon_score,
            liquidity_score=liquidity_score,
            daily_eligible=daily_selected,
            entry_price=evidence.get("entry_price"),
            stop_price=evidence.get("stop_price"),
            decision_stage=(
                evidence.get("decision_stage")
                or evidence.get("ticker_stage")
                or unified.get("decision_stage")
                or unified.get("ticker_stage")
            ),
            initial_position_pct=initial_position_pct,
        )
        if (first_cluster_flag or bool(theme_cluster["theme_cluster_pass"])) and bridge["initial_probe_block_reason"] == "rank_over_initial_probe_limit":
            bridge["initial_probe_eligible"] = True
            bridge["initial_probe_block_reason"] = None
        if is_phase12e_selector and not selector_row_fresh:
            bridge["initial_probe_eligible"] = False
            bridge["initial_probe_block_reason"] = "stale_selector_row"
            mapped_signal_state = "WATCH"
            mapped_protocol_name = "diagnostic_only"
            mapped_rule = "selector_row_freshness_guard"
            mapped_block_reason = "stale_selector_row"
            mapped_execution_tier = "watch"
        elif bridge["initial_probe_eligible"]:
            mapped_signal_state = "ACTIONABLE_SMALL_TRADE"
            mapped_protocol_name = "risky_bucket_followthrough_protocol"
            if is_phase12e_selector:
                mapped_rule = f"{selector_mode}_to_initial_probe"
            elif first_cluster_flag and rank > 3:
                mapped_rule = "daily_selected_first_cluster_to_initial_probe"
            elif bool(theme_cluster["theme_cluster_pass"]) and rank > 3:
                mapped_rule = "daily_selected_strong_theme_cluster_to_initial_probe"
            else:
                mapped_rule = "daily_selected_top3_to_initial_probe"
            mapped_block_reason = None
            mapped_execution_tier = "initial_probe"
        elif (
            row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"
            and row.get("protocol_name") == "risky_bucket_followthrough_protocol"
        ):
            mapped_signal_state = "ACTIONABLE_SMALL_TRADE"
            mapped_protocol_name = "risky_bucket_followthrough_protocol"
            mapped_rule = "legacy_phase12_actionable_passthrough"
            mapped_block_reason = None
            mapped_execution_tier = "probe"
        else:
            mapped_signal_state = mapped.shadow_signal_state
            mapped_protocol_name = mapped.shadow_protocol_name
            mapped_rule = mapped.mapping_rule
            mapped_block_reason = mapped.mapping_block_reason
            mapped_execution_tier = mapped.execution_tier
        candidate = normalize_execution_ready_candidate(
            {
            "ticker": ticker,
            "rank": selector_rank if is_phase12e_selector else rank,
            "rank_overall": selector_rank if is_phase12e_selector else rank,
            "first_cluster_flag": first_cluster_flag,
            "cluster_id": "first_valid_cluster" if first_cluster_flag else None,
            "theme_cluster_pass": theme_cluster["theme_cluster_pass"],
            "theme_cluster_score": theme_cluster["theme_cluster_score"],
            "theme_cluster_reason": theme_cluster["theme_cluster_reason"],
            "setup_family": setup_family["setup_family"],
            "setup_subtype": setup_family["setup_subtype"],
            "setup_quality_score": setup_family["setup_quality_score"],
            "setup_quality_components": setup_family["setup_quality_components"],
            "score_role": setup_family["score_role"],
            "selector_alpha_status": setup_family["selector_alpha_status"],
            "setup_maturity_label": selection_features.get("setup_maturity_label"),
            "setup_maturity_stage": selection_features.get("setup_maturity_stage"),
            "setup_maturity_as_of": selection_features.get("setup_maturity_as_of"),
            "setup_maturity_source": selection_features.get("setup_maturity_source"),
            "sector_bucket": (
                _sector_bucket_from_score(sector_flow_score)
                if sector_flow_score is not None
                else None
            ),
            "sector_flow_label": (
                _sector_flow_label(sector_flow_score)
                if sector_flow_score is not None
                else None
            ),
            "leader_filter_pass": leader_filter["leader_filter_pass"],
            "leader_filter_status": leader_filter["leader_filter_status"],
            "leader_filter_score": leader_filter["leader_filter_score"],
            "leader_filter_reasons": leader_filter["leader_filter_reasons"],
            "leader_filter_components": leader_filter["leader_filter_components"],
            "leader_filter_role": leader_filter["leader_filter_role"],
            "leader_filter_alpha_status": leader_filter["leader_filter_alpha_status"],
            "grade": row.get("grade"),
            "action": row.get("action"),
            "grader_action": str(grader_action or "watch").lower(),
            "signal_state": mapped_signal_state,
            "protocol_name": mapped_protocol_name,
            "shadow_signal_state": mapped_signal_state,
            "shadow_protocol_name": mapped_protocol_name,
            "mapping_rule": mapped_rule,
            "mapping_block_reason": mapped_block_reason,
            "execution_tier": mapped_execution_tier,
            "add_allowed": add_state == "ADD_ALLOWED",
            "add_source": "followthrough_observation" if add_state == "ADD_ALLOWED" else None,
            "score": _first_float(score.get("ranking_score"), short_horizon_score),
            "selector_score": selector_score_v2 if is_phase12e_selector else None,
            "selection_score_v2": selector_score_v2 if is_phase12e_selector else None,
            "selector_raw_score": raw_selector_score_v2 if is_phase12e_selector else None,
            "selector_recent_deterioration_penalty": recent_deterioration_penalty if is_phase12e_selector else None,
            "selector_row_as_of": row_as_of.isoformat() if row_as_of is not None else None,
            "selector_row_fresh": selector_row_fresh if is_phase12e_selector else None,
            "selector_freshness_block_reason": freshness_block_reason,
            "selector_evolution_mode": _phase12e_selector_evolution_mode(selector_mode) if is_phase12e_selector else None,
            "selector_filter_tags": _phase12e_selector_filter_tags(row) if is_phase12e_selector else None,
            "selector_rank": selector_rank
            if is_phase12e_selector
            else _first_present(evidence.get("selector_rank"), unified.get("selector_rank"), raw_signal.get("rank")),
            "short_horizon_score": short_horizon_score,
            "short_horizon_state": short_horizon_state,
            "short_horizon_components": short_horizon_components,
            "opportunity_mode": opportunity_mode,
            "opportunity_tier": opportunity_tier,
            "context_payload": evidence.get("context_payload"),
            "world_model_context": evidence.get("world_model_context"),
            "selection_features": evidence.get("selection_features"),
            "active_factor_values": active_factor_values or evidence.get("active_factor_values"),
            "risk_inputs": evidence.get("risk_inputs"),
            "tier_payload": evidence.get("tier_payload"),
            "unified_score_payload": evidence.get("unified_score_payload"),
            "phase8_live_selector_payload": evidence.get("phase8_live_selector_payload"),
            "raw_signal_source": _phase12e_live_raw_signal_source(selector_mode) if is_phase12e_selector else raw_signal_source,
            "raw_signal_entry_date": None if is_phase12e_selector else raw_signal.get("entry_date"),
            "risk_bucket": _live_phase12e_risk_bucket(short_horizon_score)
            if is_phase12e_selector
            else raw_signal.get("risk_bucket"),
            "liquidity_score": liquidity_score,
            "daily_selected": daily_selected,
            "daily_eligible": daily_selected,
            "raw_scan_hit_today": raw_scan_hit_today,
            "scan_selected_today": scan_selected_today,
            "initial_probe_eligible": bridge["initial_probe_eligible"],
            "initial_probe_block_reason": bridge["initial_probe_block_reason"],
            "followthrough_add_eligible": followthrough_add_eligible,
            "followthrough_block_reason": None if followthrough_add_eligible else "add_not_allowed",
            "phase12e_compatibility_flag": bridge["initial_probe_eligible"],
            "initial_position_pct": bridge["initial_position_pct"],
            "add_position_pct": _first_float(raw_signal.get("add_position_pct"), 0.0),
            "decision_stage": bridge["decision_stage"],
            "entry_state": evidence.get("entry_state") or score.get("entry_state"),
            "session_state": evidence.get("session_state") or score.get("session_state"),
            "entry_price": _float_or_none(evidence.get("entry_price")),
            "stop_price": _float_or_none(evidence.get("stop_price")),
            "actionable_threshold": 58.0,
            }
        )
        candidate.update(_eligibility_fields(candidate["ticker"], universe_payload))
        candidate["core_deployable_eligible"] = bool(
            candidate.get("paper_trade_eligible") is True
            and candidate.get("watch_only") is not True
        )
        deployment = _deployment_class(candidate)
        candidate["deployment_class"] = deployment["deployment_class"]
        candidate["deployment_block_reason"] = deployment["deployment_block_reason"]
        shadow_input_eligible = (
            candidate["ticker"]
            and candidate["signal_state"] == "ACTIONABLE_SMALL_TRADE"
            and candidate["protocol_name"] == "risky_bucket_followthrough_protocol"
            and candidate.get("deployment_class") in {"CORE_DEPLOYABLE", "EXTENDED_ALPHA_QUALIFIED"}
        )
        selected_for_shadow_input = bool(shadow_input_eligible and len(candidates) < limit)
        if emit_selection_trace:
            selection_trace.append(
                _selector_supply_trace_row(
                    candidate,
                    as_of=selector_as_of,
                    selected_for_shadow_input=selected_for_shadow_input,
                    shadow_input_eligible=bool(shadow_input_eligible),
                )
            )
        if selected_for_shadow_input:
            candidates.append(candidate)
        else:
            reason = "missing_actionable_state_or_protocol"
            if shadow_input_eligible:
                reason = "not_selected_by_priority"
            elif candidate["ticker"] and candidate.get("universe_tier") == "OUT_OF_UNIVERSE":
                reason = "outside_current_universe"
            elif candidate["ticker"] and candidate.get("deployment_class") == "EXTENDED_WATCH_ONLY":
                reason = "extended_watch_only"
            elif candidate["ticker"] and candidate.get("actionable_eligible") is False:
                reason = "not_core_actionable_eligible"
            skipped_row = {
                "ticker": candidate["ticker"],
                "rank": candidate["rank"],
                "reason": reason,
                "signal_state": candidate["signal_state"],
                "protocol_name": candidate["protocol_name"],
                "universe_tier": candidate.get("universe_tier"),
            }
            skipped.append(skipped_row)
            if (
                include_diagnostics
                and candidate["ticker"]
                and reason != "outside_current_universe"
                and len(candidates) < limit
            ):
                diagnostic = {
                    "ticker": candidate["ticker"],
                    "rank": candidate["rank"],
                    "signal_state": "WATCH" if reason == "extended_watch_only" else candidate["signal_state"] or "WATCH",
                    "original_signal_state": candidate["signal_state"],
                    "protocol_name": candidate["protocol_name"] or "diagnostic_only",
                    "add_allowed": False,
                    "diagnostic_reason": skipped_row["reason"],
                    "daily_selected": candidate.get("daily_selected"),
                    "short_horizon_score": candidate.get("short_horizon_score"),
                    "short_horizon_state": candidate.get("short_horizon_state"),
                    "short_horizon_components": candidate.get("short_horizon_components"),
                    "opportunity_mode": candidate.get("opportunity_mode"),
                    "opportunity_tier": candidate.get("opportunity_tier"),
                    "context_payload": candidate.get("context_payload"),
                    "world_model_context": candidate.get("world_model_context"),
                    "selection_features": candidate.get("selection_features"),
                    "active_factor_values": candidate.get("active_factor_values"),
                    "risk_inputs": candidate.get("risk_inputs"),
                    "tier_payload": candidate.get("tier_payload"),
                    "unified_score_payload": candidate.get("unified_score_payload"),
                    "phase8_live_selector_payload": candidate.get("phase8_live_selector_payload"),
                    "selector_score": candidate.get("selector_score"),
                    "selector_raw_score": candidate.get("selector_raw_score"),
                    "selector_recent_deterioration_penalty": candidate.get("selector_recent_deterioration_penalty"),
                    "selector_row_as_of": candidate.get("selector_row_as_of"),
                    "selector_row_fresh": candidate.get("selector_row_fresh"),
                    "selector_freshness_block_reason": candidate.get("selector_freshness_block_reason"),
                    "selector_evolution_mode": candidate.get("selector_evolution_mode"),
                    "selector_filter_tags": candidate.get("selector_filter_tags"),
                    "selector_rank": candidate.get("selector_rank"),
                    "raw_signal_source": candidate.get("raw_signal_source"),
                    "raw_signal_entry_date": candidate.get("raw_signal_entry_date"),
                    "risk_bucket": candidate.get("risk_bucket"),
                    "initial_probe_eligible": candidate.get("initial_probe_eligible"),
                    "initial_probe_block_reason": candidate.get("initial_probe_block_reason"),
                    "rank_overall": candidate.get("rank_overall"),
                    "first_cluster_flag": candidate.get("first_cluster_flag"),
                    "cluster_id": candidate.get("cluster_id"),
                    "theme_cluster_pass": candidate.get("theme_cluster_pass"),
                    "theme_cluster_score": candidate.get("theme_cluster_score"),
                    "theme_cluster_reason": candidate.get("theme_cluster_reason"),
                    "setup_family": candidate.get("setup_family"),
                    "setup_subtype": candidate.get("setup_subtype"),
                    "setup_quality_score": candidate.get("setup_quality_score"),
                    "setup_quality_components": candidate.get("setup_quality_components"),
                    "score_role": candidate.get("score_role"),
                    "selector_alpha_status": candidate.get("selector_alpha_status"),
                    "setup_maturity_label": candidate.get("setup_maturity_label"),
                    "setup_maturity_stage": candidate.get("setup_maturity_stage"),
                    "setup_maturity_as_of": candidate.get("setup_maturity_as_of"),
                    "setup_maturity_source": candidate.get("setup_maturity_source"),
                    "sector_bucket": candidate.get("sector_bucket"),
                    "sector_flow_label": candidate.get("sector_flow_label"),
                    "leader_filter_pass": candidate.get("leader_filter_pass"),
                    "leader_filter_status": candidate.get("leader_filter_status"),
                    "leader_filter_score": candidate.get("leader_filter_score"),
                    "leader_filter_reasons": candidate.get("leader_filter_reasons"),
                    "leader_filter_components": candidate.get("leader_filter_components"),
                    "leader_filter_role": candidate.get("leader_filter_role"),
                    "leader_filter_alpha_status": candidate.get("leader_filter_alpha_status"),
                    "initial_position_pct": candidate.get("initial_position_pct"),
                    "add_position_pct": candidate.get("add_position_pct"),
                    "followthrough_add_eligible": False,
                    "followthrough_block_reason": candidate.get("followthrough_block_reason"),
                    "phase12e_compatibility_flag": candidate.get("phase12e_compatibility_flag"),
                    "deployment_class": candidate.get("deployment_class"),
                    "deployment_block_reason": candidate.get("deployment_block_reason"),
                    "core_deployable_eligible": candidate.get("core_deployable_eligible"),
                }
                diagnostic.update(_eligibility_fields(candidate["ticker"], universe_payload))
                candidates.append(diagnostic)
        if len(candidates) >= limit and not emit_selection_trace:
            break
    if include_diagnostics:
        existing = {row["ticker"] for row in candidates if row.get("ticker")}
        retained_lock_symbols = {
            str(t or "").upper() for t in (selector_lock.get("retained_symbols") or [])
        }
        retained_lock_windows = selector_lock.get("symbols") if isinstance(selector_lock.get("symbols"), dict) else {}
        for ticker in dynamic_bridge_tickers(universe_payload):
            if ticker in existing:
                continue
            eligibility = _eligibility_fields(ticker, universe_payload)
            deployment_class = (
                "CORE_DEPLOYABLE"
                if eligibility.get("paper_trade_eligible") is True and eligibility.get("watch_only") is not True
                else "EXTENDED_WATCH_ONLY"
            )
            # A ticker still inside its lock window but with no fresh scorecard row
            # gets an honest reason instead of the generic bridge label, so the
            # surface does not read as "not actionable" when the real cause is a
            # missing fresh scored candidate.
            is_retained_unscored = ticker in retained_lock_symbols
            bridge_reason = (
                "retained_lock_missing_fresh_scorecard_row"
                if is_retained_unscored
                else "dynamic_universe_bridge"
            )
            diagnostic = {
                "ticker": ticker,
                "rank": len(candidates) + len(skipped) + 1,
                "signal_state": "WATCH",
                "protocol_name": "dynamic_universe_bridge",
                "add_allowed": False,
                "diagnostic_reason": bridge_reason,
                "grader_action": "watch",
                "shadow_signal_state": "WATCH",
                "shadow_protocol_name": "diagnostic_only",
                "mapping_rule": "dynamic_universe_bridge",
                "mapping_block_reason": bridge_reason if is_retained_unscored else None,
                "execution_tier": "watch",
                "deployment_class": deployment_class,
                "deployment_block_reason": bridge_reason,
            }
            if is_retained_unscored:
                diagnostic.update(
                    _retained_lock_setup_provenance(
                        ticker,
                        retained_lock_windows.get(ticker),
                        store=scorecard_store,
                    )
                )
            diagnostic.update(eligibility)
            candidates.append(diagnostic)
            if emit_selection_trace:
                selection_trace.append(
                    _selector_supply_trace_row(
                        diagnostic,
                        as_of=selector_as_of,
                        selected_for_shadow_input=False,
                        shadow_input_eligible=False,
                    )
                )
            existing.add(ticker)
    quote_request_tickers = [
        row["ticker"]
        for row in candidates
        if row.get("ticker")
    ]
    return {
        "source": "opportunity_candidate_snapshots",
        "selector_mode": selector_mode,
        "selector_model": selector_mode if is_phase12e_selector else "phase13_shadow_live_first_cluster",
        "stored_rows": len(rows),
        "candidate_count": len(candidates),
        "skipped_count": len(skipped),
        "candidates": candidates,
        "skipped_preview": skipped[:10],
        "shadow_live_quote_request_tickers": quote_request_tickers,
        "selector_lock": selector_lock,
        "selection_trace": selection_trace,
        "selection_trace_count": len(selection_trace),
    }


def _retained_lock_setup_provenance(
    ticker: str,
    window: Any,
    *,
    store: Any,
) -> dict[str, Any]:
    if not isinstance(window, dict):
        return {
            "fresh_scorecard_row": False,
            "setup_source": "selector_lock",
        }
    selected_at = window.get("selected_at")
    provenance: dict[str, Any] = {
        "fresh_scorecard_row": False,
        "setup_source": "lock_time_candidates",
        "setup_source_as_of": selected_at,
        "selector_lock_selected_at": selected_at,
        "selector_lock_review_window_trading_days": window.get("review_window_trading_days"),
    }
    lock_row = _lock_time_candidate_row(ticker, selected_at, store=store)
    if lock_row:
        provenance["selector_lock_original_rank"] = lock_row.get("rank_overall") or lock_row.get("rank")
        provenance["selector_lock_original_grade"] = lock_row.get("grade")
        provenance["selector_lock_original_action"] = lock_row.get("action")
    return provenance


def _lock_time_candidate_row(ticker: str, as_of: Any, *, store: Any) -> dict[str, Any] | None:
    if not as_of:
        return None
    try:
        rows = store.get_candidates(str(as_of))
    except TypeError:
        return None
    except Exception:
        return None
    target = str(ticker or "").upper()
    for row in rows or []:
        if str(row.get("ticker") or "").upper() == target:
            return row
    return None


def _selector_supply_trace_row(
    candidate: dict[str, Any],
    *,
    as_of: date,
    selected_for_shadow_input: bool,
    shadow_input_eligible: bool,
) -> dict[str, Any]:
    if selected_for_shadow_input:
        disposition = "unknown"
    elif shadow_input_eligible:
        disposition = "not_selected_by_priority"
    else:
        disposition = "watch_only_or_ineligible"
    return {
        "trace_schema": "selector_supply_trace_v1",
        "as_of": as_of.isoformat(),
        "timestamp": as_of.isoformat(),
        "ticker": candidate.get("ticker"),
        "rank": candidate.get("rank"),
        "rank_overall": candidate.get("rank_overall"),
        "selector_rank": candidate.get("selector_rank"),
        "score": candidate.get("score"),
        "selector_score": candidate.get("selector_score"),
        "selection_score_v2": candidate.get("selection_score_v2"),
        "short_horizon_score": candidate.get("short_horizon_score"),
        "daily_selected": bool(candidate.get("daily_selected")),
        "daily_eligible": bool(candidate.get("daily_eligible")),
        "initial_probe_eligible": bool(candidate.get("initial_probe_eligible")),
        "selected_for_shadow_input": bool(selected_for_shadow_input),
        "shadow_input_eligible": bool(shadow_input_eligible),
        "watch_only": bool(candidate.get("watch_only")),
        "signal_state": candidate.get("signal_state"),
        "protocol_name": candidate.get("protocol_name"),
        "execution_tier": candidate.get("execution_tier"),
        "deployment_class": candidate.get("deployment_class"),
        "deployment_block_reason": candidate.get("deployment_block_reason"),
        "initial_probe_block_reason": candidate.get("initial_probe_block_reason"),
        "mapping_rule": candidate.get("mapping_rule"),
        "mapping_block_reason": candidate.get("mapping_block_reason"),
        "setup_family": candidate.get("setup_family"),
        "setup_subtype": candidate.get("setup_subtype"),
        "setup_quality_score": candidate.get("setup_quality_score"),
        "setup_quality_components": candidate.get("setup_quality_components"),
        "score_role": candidate.get("score_role"),
        "selector_alpha_status": candidate.get("selector_alpha_status"),
        "setup_maturity_label": candidate.get("setup_maturity_label"),
        "setup_maturity_stage": candidate.get("setup_maturity_stage"),
        "setup_maturity_as_of": candidate.get("setup_maturity_as_of"),
        "setup_maturity_source": candidate.get("setup_maturity_source"),
        "sector_bucket": candidate.get("sector_bucket"),
        "sector_flow_label": candidate.get("sector_flow_label"),
        "leader_filter_pass": candidate.get("leader_filter_pass"),
        "leader_filter_status": candidate.get("leader_filter_status"),
        "leader_filter_score": candidate.get("leader_filter_score"),
        "leader_filter_reasons": candidate.get("leader_filter_reasons"),
        "leader_filter_components": candidate.get("leader_filter_components"),
        "leader_filter_role": candidate.get("leader_filter_role"),
        "leader_filter_alpha_status": candidate.get("leader_filter_alpha_status"),
        "active_factor_values": candidate.get("active_factor_values"),
        "selection_features": candidate.get("selection_features"),
        "raw_signal_source": candidate.get("raw_signal_source"),
        "terminal_stage": "selector_supply",
        "terminal_disposition": disposition,
        "executed_buy": False,
    }


def normalize_execution_ready_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(candidate)
    for field in EXECUTION_READY_CANDIDATE_FIELDS:
        normalized.setdefault(field, None)
    return normalized


def _json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _load_phase12e_raw_signals(path: str | Path | None) -> dict[str, dict[str, Any]]:
    paths = [Path(path)] if path is not None else list(DEFAULT_PHASE12E_RAW_SIGNAL_PATHS)
    for candidate_path in paths:
        if not candidate_path.exists():
            continue
        payload = _json(candidate_path.read_text(encoding="utf-8"))
        rows = _phase12e_ledger_rows(payload)
        by_ticker: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            ticker = str(row.get("ticker") or "").upper()
            score = _float_or_none(row.get("short_horizon_score"))
            if not ticker or score is None:
                continue
            safe = {
                "ticker": ticker,
                "entry_date": row.get("entry_date"),
                "rank": row.get("rank"),
                "short_horizon_score": score,
                "risk_bucket": row.get("risk_bucket"),
                "initial_position_pct": _float_or_none(row.get("initial_position_pct")),
                "add_position_pct": _float_or_none(row.get("add_position_pct")),
                "add_allowed": bool(row.get("add_allowed")),
                "raw_signal_source": "phase12e_raw_signal",
            }
            previous = by_ticker.get(ticker)
            if previous is None or str(safe.get("entry_date") or "") >= str(previous.get("entry_date") or ""):
                by_ticker[ticker] = safe
        return by_ticker
    return {}


def _load_setup_maturity_shadow(path: str | Path) -> dict[str, dict[str, Any]]:
    candidate_path = Path(path)
    if not candidate_path.exists():
        return {}
    payload = _json(candidate_path.read_text(encoding="utf-8"))
    if payload.get("observation_only") is not True or payload.get("selector_gate_enabled") is True:
        return {}
    rows = payload.get("setups")
    if not isinstance(rows, list):
        return {}
    as_of = payload.get("as_of")
    by_ticker: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        stage = row.get("stage")
        label = row.get("setup_label")
        if not ticker or not stage or not label:
            continue
        by_ticker[ticker] = {
            "setup_maturity_stage": stage,
            "setup_maturity_label": label,
            "setup_maturity_as_of": as_of,
            "setup_maturity_source": "setup_maturity_shadow",
        }
    return by_ticker


def _setup_maturity_features(
    ticker: str,
    maturity_by_ticker: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    return maturity_by_ticker.get(str(ticker or "").upper(), {})


def _phase12e_ledger_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    ledgers = payload.get("trade_ledgers")
    if isinstance(ledgers, dict):
        preferred = ledgers.get("top3_2pct")
        if isinstance(preferred, list):
            return [row for row in preferred if isinstance(row, dict)]
        for rows in ledgers.values():
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    rows = payload.get("trade_ledger") or payload.get("trades") or payload.get("rows")
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, dict)]
    return []


def _universe_payload(value: dict[str, Any] | str | Path | None) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if value is None:
        return None
    return load_current_universe(value)


def _eligibility_fields(ticker: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    symbol = str(ticker or "").upper()
    if isinstance(payload, dict):
        rows = payload.get("universe") or []
        if isinstance(rows, list):
            saw_rows = False
            for row in rows:
                if not isinstance(row, dict):
                    continue
                saw_rows = True
                if str(row.get("ticker") or "").upper() != symbol:
                    continue
                return {
                    "universe_tier": row.get("universe_tier"),
                    "core_layer": row.get("core_layer"),
                    "top3_eligible": bool(row.get("top3_eligible")),
                    "actionable_eligible": bool(row.get("actionable_eligible")),
                    "paper_trade_eligible": bool(row.get("paper_trade_eligible")),
                    "watch_only": bool(row.get("watch_only")),
                    "promotion_candidate": bool(row.get("promotion_candidate")),
                    "promotion_reason": row.get("promotion_reason"),
                }
            if saw_rows:
                return {
                    "universe_tier": "OUT_OF_UNIVERSE",
                    "core_layer": None,
                    "top3_eligible": False,
                    "actionable_eligible": False,
                    "paper_trade_eligible": False,
                    "watch_only": True,
                    "promotion_candidate": False,
                    "promotion_reason": None,
                }
    return build_universe_eligibility(symbol).as_dict()


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _first_float(*values: Any) -> float | None:
    for value in values:
        converted = _float_or_none(value)
        if converted is not None:
            return converted
    return None


def _initial_probe_bridge(
    *,
    daily_selected: bool,
    rank: int,
    short_horizon_score: float | None,
    liquidity_score: float | None,
    daily_eligible: bool,
    entry_price: Any,
    stop_price: Any,
    decision_stage: Any,
    initial_position_pct: float = 0.02,
    cluster_permission: bool = False,
) -> dict[str, Any]:
    stage = str(decision_stage or "").strip().lower()
    if not daily_selected:
        reason = "not_daily_selected"
    elif rank > 3 and not cluster_permission:
        reason = "rank_over_initial_probe_limit"
    elif short_horizon_score is None or short_horizon_score < 58.0:
        reason = "short_horizon_below_initial_probe_threshold"
    elif liquidity_score is None or liquidity_score < 45.0:
        reason = "liquidity_below_initial_probe_threshold"
    elif not daily_eligible:
        reason = "not_daily_eligible"
    elif entry_price is None or stop_price is None:
        reason = "missing_entry_or_stop_price"
    elif stage == "extension":
        reason = "intraday_extension_blocks_initial_probe"
    elif stage == "repair":
        reason = "intraday_repair_blocks_initial_probe"
    else:
        reason = None
    return {
        "initial_probe_eligible": reason is None,
        "initial_probe_block_reason": reason,
        "initial_position_pct": float(initial_position_pct),
        "decision_stage": stage.upper() if stage else None,
    }


def _first_cluster_ranks(rows: list[dict[str, Any]], universe_payload: dict[str, Any] | None) -> set[int]:
    ranked: list[tuple[int, bool]] = []
    for idx, row in enumerate(rows, start=1):
        ticker = str(row.get("ticker") or "").upper().strip()
        eligibility = _eligibility_fields(ticker, universe_payload)
        if eligibility.get("universe_tier") == "OUT_OF_UNIVERSE":
            continue
        rank = int(row.get("rank_overall") or idx)
        selected = bool(row.get("selected") == 1 or row.get("selected") is True)
        ranked.append((rank, selected))
    ranked.sort(key=lambda item: item[0])
    selected_ranks = [rank for rank, selected in ranked if selected]
    if not selected_ranks:
        return set()
    start = min(selected_ranks)
    cluster: set[int] = set()
    for rank, selected in ranked:
        if rank < start:
            continue
        if selected:
            cluster.add(rank)
            continue
        if cluster:
            break
    return cluster


def _phase12e_3d_ranked_rows(rows: list[dict[str, Any]], *, as_of: date | None = None) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            0 if _row_is_fresh_for_selector(row, as_of=as_of) else 1,
            -(_row_adjusted_selector_score(row) or -1.0),
            int(row.get("rank_overall") or 999999),
            str(row.get("ticker") or "").upper(),
        ),
    )


def _phase12e_3d_top3_symbols(rows: list[dict[str, Any]]) -> set[str]:
    return set(_phase12e_3d_top3_ordered_symbols(rows))


def _phase12e_top3_ordered_symbols(rows: list[dict[str, Any]], *, selector_mode: str, as_of: date | None = None) -> list[str]:
    if selector_mode == PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR:
        return _phase12e_old_saturation_cap_v2_ordered_symbols(rows, as_of=as_of)
    if selector_mode == PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR:
        return _phase12e_3d_topn_ordered_symbols(rows, n=PHASE12E_TOPN_CANDIDATE_WINDOW_N, as_of=as_of)
    return _phase12e_3d_top3_ordered_symbols(rows, as_of=as_of)


def _phase12e_3d_top3_ordered_symbols(rows: list[dict[str, Any]], *, as_of: date | None = None) -> list[str]:
    return _phase12e_3d_topn_actionable_ordered_symbols(rows, n=3, as_of=as_of)


def _phase12e_3d_topn_ordered_symbols(rows: list[dict[str, Any]], *, n: int, as_of: date | None = None) -> list[str]:
    """Top-N ranked symbols for broad daily candidate discovery.

    This mode intentionally builds candidate supply. Entry quality remains owned
    by the downstream execution checks.
    """
    selected: list[str] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if not _row_is_fresh_for_selector(row, as_of=as_of):
            continue
        if _row_short_horizon_score(row) is None:
            continue
        selected.append(ticker)
        if len(selected) >= n:
            break
    return selected


def _phase12e_3d_topn_actionable_ordered_symbols(rows: list[dict[str, Any]], *, n: int, as_of: date | None = None) -> list[str]:
    """Top-N ACTIONABLE symbols in ranked order for legacy top3 selection."""
    selected: list[str] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if not _row_is_fresh_for_selector(row, as_of=as_of):
            continue
        if _row_short_horizon_state(row) != "ACTIONABLE_SMALL_TRADE":
            continue
        if _row_short_horizon_score(row) is None:
            continue
        selected.append(ticker)
        if len(selected) >= n:
            break
    return selected


def _phase12e_old_saturation_cap_v2_ordered_symbols(rows: list[dict[str, Any]], *, as_of: date | None = None) -> list[str]:
    selected: list[str] = []
    saturated_count = 0
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if not _row_is_fresh_for_selector(row, as_of=as_of):
            continue
        if _row_short_horizon_state(row) != "ACTIONABLE_SMALL_TRADE":
            continue
        if _row_short_horizon_score(row) is None:
            continue
        saturated = _row_is_saturated_momentum_rotation(row)
        if saturated and saturated_count >= 1:
            continue
        selected.append(ticker)
        if saturated:
            saturated_count += 1
        if len(selected) >= 3:
            break
    return selected


def _phase12e_selector_ranks(
    rows: list[dict[str, Any]],
    *,
    selector_mode: str,
    selected_symbols: list[str] | None = None,
    as_of: date | None = None,
) -> dict[str, int]:
    if selected_symbols:
        return _phase12e_3d_selector_ranks(rows, selected_symbols=selected_symbols)
    selected = _phase12e_top3_ordered_symbols(rows, selector_mode=selector_mode, as_of=as_of)
    selected_set = set(selected)
    other = [
        str(row.get("ticker") or "").upper()
        for row in rows
        if row.get("ticker") and str(row.get("ticker") or "").upper() not in selected_set
    ]
    return {ticker: idx for idx, ticker in enumerate(selected + other, start=1)}


def _fresh_selected_symbols(rows: list[dict[str, Any]], selected_symbols: list[str] | None, *, as_of: date | None) -> list[str]:
    if not selected_symbols:
        return []
    row_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in rows
        if row.get("ticker")
    }
    fresh: list[str] = []
    for raw_ticker in selected_symbols:
        ticker = str(raw_ticker or "").upper()
        if not ticker:
            continue
        row = row_by_ticker.get(ticker)
        if row is None or _row_is_fresh_for_selector(row, as_of=as_of):
            fresh.append(ticker)
    return fresh


def _phase12e_3d_selector_ranks(
    rows: list[dict[str, Any]],
    *,
    selected_symbols: list[str] | None = None,
) -> dict[str, int]:
    if selected_symbols:
        locked = [str(ticker or "").upper() for ticker in selected_symbols if ticker]
        locked_set = set(locked)
        other = [
            row
            for row in rows
            if str(row.get("ticker") or "").upper() not in locked_set
        ]
        ordered_symbols = locked + [
            str(row.get("ticker") or "").upper()
            for row in other
            if row.get("ticker")
        ]
        return {ticker: idx for idx, ticker in enumerate(ordered_symbols, start=1)}
    actionable = [
        row
        for row in rows
        if _row_short_horizon_state(row) == "ACTIONABLE_SMALL_TRADE"
        and _row_short_horizon_score(row) is not None
    ]
    other = [row for row in rows if row not in actionable]
    ordered = actionable + other
    return {
        str(row.get("ticker") or "").upper(): idx
        for idx, row in enumerate(ordered, start=1)
        if row.get("ticker")
    }


def _resolve_phase12e_selector_lock(
    *,
    rows: list[dict[str, Any]],
    selector_mode: str,
    selector_lock_path: str | Path | None,
    as_of: str | date | None,
) -> dict[str, Any]:
    if selector_mode not in PHASE12E_SELECTOR_MODES:
        return {"source": "disabled", "active": False}
    rebalance_as_of = _selector_decision_date(_parse_selector_date(as_of) or date.today())
    daily_scan_symbols = _phase12e_top3_ordered_symbols(rows, selector_mode=selector_mode)
    if selector_lock_path is None:
        return {
            "source": "stateless_daily_scan",
            "active": False,
            "rebalance_date": rebalance_as_of.isoformat(),
            "selected_symbols": daily_scan_symbols,
            "daily_scan_symbols": daily_scan_symbols,
            "retained_symbols": [],
            "expired_symbols": [],
            "lock_days": 3,
            "review_policy": "daily_scan_with_per_candidate_3_trading_day_window",
            "scan_selected_symbols": sorted(daily_scan_symbols),
        }
    path = Path(selector_lock_path)
    existing = _load_selector_lock(path)
    lock_days = int(existing.get("lock_days") or 3) if existing else 3
    retained_symbols, expired_symbols, symbol_windows = _candidate_lock_windows(
        existing,
        selector_mode=selector_mode,
        as_of=rebalance_as_of,
        lock_days=lock_days,
    )
    daily_set = set(daily_scan_symbols)
    selected = daily_scan_symbols + [ticker for ticker in retained_symbols if ticker not in daily_set]
    symbol_windows, scan_selected_symbols = _merge_candidate_window_episodes(
        daily_scan_symbols=daily_scan_symbols,
        retained_symbols=retained_symbols,
        symbol_windows=symbol_windows,
        as_of=rebalance_as_of,
        lock_days=lock_days,
    )
    for ticker in expired_symbols:
        if ticker not in daily_set:
            symbol_windows.pop(ticker, None)
    payload = {
        "source": "candidate_window_merge",
        "selector_mode": selector_mode,
        "rebalance_date": rebalance_as_of.isoformat(),
        "selected_symbols": selected,
        "daily_scan_symbols": daily_scan_symbols,
        "retained_symbols": [ticker for ticker in retained_symbols if ticker not in daily_set],
        "expired_symbols": [ticker for ticker in expired_symbols if ticker not in daily_set],
        "symbols": {ticker: symbol_windows[ticker] for ticker in selected if ticker in symbol_windows},
        "lock_days": 3,
        "review_policy": "daily_scan_with_per_candidate_3_trading_day_window",
        "scan_selected_symbols": sorted(scan_selected_symbols),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return {
        "source": "candidate_window_merge",
        "active": True,
        "path": str(path),
        **payload,
    }


def _load_selector_lock(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _selector_lock_is_active(
    payload: dict[str, Any],
    *,
    selector_mode: str,
    as_of: date,
) -> bool:
    if not payload or payload.get("selector_mode") != selector_mode:
        return False
    selected_symbols = _clean_symbol_list(payload.get("selected_symbols"))
    if not selected_symbols:
        return False
    rebalance_date = _parse_selector_date(payload.get("rebalance_date"))
    if rebalance_date is None:
        return False
    lock_days = int(payload.get("lock_days") or 3)
    return 0 <= _business_days_elapsed(rebalance_date, as_of) < lock_days


def _candidate_lock_windows(
    payload: dict[str, Any],
    *,
    selector_mode: str,
    as_of: date,
    lock_days: int,
) -> tuple[list[str], list[str], dict[str, dict[str, Any]]]:
    if not payload or payload.get("selector_mode") != selector_mode:
        return [], [], {}
    symbols_payload = payload.get("symbols")
    symbol_windows: dict[str, dict[str, Any]] = {}
    if isinstance(symbols_payload, dict):
        for raw_ticker, raw_window in symbols_payload.items():
            ticker = str(raw_ticker or "").upper().strip()
            if not ticker:
                continue
            window = raw_window if isinstance(raw_window, dict) else {}
            selected_at = _parse_selector_date(window.get("selected_at"))
            if selected_at is None:
                continue
            symbol_windows[ticker] = {
                "selected_at": selected_at.isoformat(),
                "review_window_trading_days": int(window.get("review_window_trading_days") or lock_days),
            }
    if not symbol_windows:
        legacy_date = _parse_selector_date(payload.get("rebalance_date"))
        if legacy_date is not None:
            for ticker in _clean_symbol_list(payload.get("selected_symbols")):
                symbol_windows[ticker] = {
                    "selected_at": legacy_date.isoformat(),
                    "review_window_trading_days": lock_days,
                }
    retained: list[str] = []
    expired: list[str] = []
    for ticker in _clean_symbol_list(payload.get("selected_symbols")):
        window = symbol_windows.get(ticker)
        selected_at = _parse_selector_date(window.get("selected_at") if isinstance(window, dict) else None)
        if selected_at is None:
            expired.append(ticker)
            continue
        ticker_lock_days = int((window or {}).get("review_window_trading_days") or lock_days)
        if 0 <= _business_days_elapsed(selected_at, as_of) < ticker_lock_days:
            retained.append(ticker)
        else:
            expired.append(ticker)
    return retained, expired, symbol_windows


def _merge_candidate_window_episodes(
    *,
    daily_scan_symbols: list[str],
    retained_symbols: list[str],
    symbol_windows: dict[str, dict[str, Any]],
    as_of: date,
    lock_days: int,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Merge today's raw scan into per-ticker episode windows (window-continuity).

    A ticker already in ``retained_symbols`` keeps its existing ``selected_at``
    (no daily reset). A raw scan hit that is not retained opens a new episode
    anchored to ``as_of``. Returns the updated windows and the set of tickers
    that opened a new episode today (``scan_selected``).
    """
    retained_set = {str(t or "").upper() for t in retained_symbols}
    windows = dict(symbol_windows)
    scan_selected: set[str] = set()
    for raw_ticker in daily_scan_symbols:
        ticker = str(raw_ticker or "").upper()
        if not ticker:
            continue
        if ticker in retained_set:
            continue
        windows[ticker] = {
            "selected_at": as_of.isoformat(),
            "review_window_trading_days": lock_days,
        }
        scan_selected.add(ticker)
    return windows, scan_selected


def _business_days_elapsed(start: date, end: date) -> int:
    if end < start:
        return -1
    elapsed = 0
    current = start
    while current < end:
        current += timedelta(days=1)
        if current.weekday() < 5:
            elapsed += 1
    return elapsed


def _selector_decision_date(value: date) -> date:
    current = value
    while current.weekday() >= 5:
        current -= timedelta(days=1)
    return current


def _parse_selector_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def _clean_symbol_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(ticker or "").upper() for ticker in value if str(ticker or "").strip()]


def _row_short_horizon_score(row: dict[str, Any]) -> float | None:
    score = _json(row.get("score_json"))
    evidence = _json(row.get("evidence_json"))
    unified = evidence.get("unified_score_payload") or evidence.get("tier_payload") or evidence.get("risk_output") or {}
    return _first_float(
        row.get("selection_score_v2"),
        score.get("selection_score_v2"),
        unified.get("selection_score_v2"),
        evidence.get("selection_score_v2"),
        row.get("short_horizon_score"),
        score.get("short_horizon_score"),
        unified.get("short_horizon_score"),
        evidence.get("short_horizon_score"),
    )


def _row_adjusted_selector_score(row: dict[str, Any]) -> float | None:
    base = _row_short_horizon_score(row)
    if base is None:
        return None
    penalty = _row_recent_deterioration_penalty(row)
    return round(max(0.0, base - penalty), 6)


def _row_selector_as_of(row: dict[str, Any]) -> date | None:
    score = _json(row.get("score_json"))
    evidence = _json(row.get("evidence_json"))
    context = evidence.get("context_payload") if isinstance(evidence.get("context_payload"), dict) else {}
    phase8_payload = (
        evidence.get("phase8_live_selector_payload")
        if isinstance(evidence.get("phase8_live_selector_payload"), dict)
        else {}
    )
    phase8_context = (
        phase8_payload.get("context_payload")
        if isinstance(phase8_payload.get("context_payload"), dict)
        else {}
    )
    return _parse_selector_date(
        _first_present(
            row.get("as_of"),
            row.get("date"),
            row.get("signal_date"),
            score.get("as_of"),
            context.get("as_of"),
            phase8_payload.get("as_of"),
            phase8_context.get("as_of"),
            evidence.get("as_of"),
        )
    )


def _row_is_fresh_for_selector(row: dict[str, Any], *, as_of: date | None) -> bool:
    row_as_of = _row_selector_as_of(row)
    if row_as_of is None or as_of is None:
        return True
    elapsed = _business_days_elapsed(row_as_of, as_of)
    return 0 <= elapsed <= 1


def _row_recent_deterioration_penalty(row: dict[str, Any]) -> float:
    features = _row_selector_metric_values(row)
    one_day = _as_return_fraction(
        _first_float(
            features.get("return_1d"),
            features.get("ticker_return_1d"),
            features.get("one_day_return"),
            features.get("intraday_return_pct"),
            features.get("current_day_return"),
            features.get("return_since_open"),
        )
    )
    two_day = _as_return_fraction(
        _first_float(
            features.get("return_2d"),
            features.get("ticker_return_2d"),
            features.get("two_day_return"),
        )
    )
    five_day = _as_return_fraction(
        _first_float(
            features.get("return_5d"),
            features.get("trend_1w_pct"),
        )
    )
    benchmark_one_day = _as_return_fraction(
        _first_float(
            features.get("benchmark_return_1d"),
            features.get("qqq_return_1d"),
            features.get("QQQ_return_1d"),
            features.get("market_return_1d"),
        )
    )
    benchmark_two_day = _as_return_fraction(
        _first_float(
            features.get("benchmark_return_2d"),
            features.get("qqq_return_2d"),
            features.get("QQQ_return_2d"),
            features.get("market_return_2d"),
        )
    )
    penalty = 0.0
    if one_day is not None:
        if one_day <= -0.06:
            penalty += 6.0
        elif one_day <= -0.035:
            penalty += 3.0
    if two_day is not None:
        if two_day <= -0.08:
            penalty += 5.0
        elif two_day <= -0.05:
            penalty += 3.0
    if one_day is not None and benchmark_one_day is not None:
        relative = one_day - benchmark_one_day
        if relative <= -0.04:
            penalty += 6.0
        elif relative <= -0.025:
            penalty += 3.0
    if two_day is not None and benchmark_two_day is not None:
        relative = two_day - benchmark_two_day
        if relative <= -0.06:
            penalty += 4.0
        elif relative <= -0.04:
            penalty += 2.0
    if five_day is not None and five_day >= 0.08 and one_day is not None and one_day <= -0.04:
        penalty += 3.0
    return round(min(12.0, penalty), 2)


def _row_selector_metric_values(row: dict[str, Any]) -> dict[str, Any]:
    score = _json(row.get("score_json"))
    evidence = _json(row.get("evidence_json"))
    unified = evidence.get("unified_score_payload") or evidence.get("tier_payload") or evidence.get("risk_output") or {}
    output: dict[str, Any] = {}
    for candidate in (
        row,
        score,
        unified if isinstance(unified, dict) else None,
        evidence.get("selection_features"),
        evidence.get("active_factor_values"),
        evidence,
    ):
        if isinstance(candidate, dict):
            output.update(candidate)
    return output


def _as_return_fraction(value: float | None) -> float | None:
    if value is None:
        return None
    # Selector artifacts historically mix fractions and percentage points.
    return value / 100.0 if abs(value) > 1.0 else value


def _row_short_horizon_state(row: dict[str, Any]) -> str | None:
    score = _json(row.get("score_json"))
    evidence = _json(row.get("evidence_json"))
    unified = evidence.get("unified_score_payload") or evidence.get("tier_payload") or evidence.get("risk_output") or {}
    state = _first_present(
        row.get("short_horizon_state"),
        score.get("short_horizon_state"),
        unified.get("short_horizon_state"),
        evidence.get("short_horizon_state"),
    )
    return str(state) if state is not None else None


def _phase12e_selector_evolution_mode(selector_mode: str) -> str:
    if selector_mode == PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR:
        return "old_saturation_cap_v2"
    return "current"


def _phase12e_live_raw_signal_source(selector_mode: str) -> str:
    if selector_mode == PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR:
        return "live_phase12e_old_saturation_cap_v2_selector"
    return "live_phase12e_3d_top3_selector"


def _phase12e_selector_filter_tags(row: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    if _row_is_saturated_momentum_rotation(row):
        tags.append("saturated_momentum_rotation")
    return tags


def _row_is_saturated_momentum_rotation(row: dict[str, Any]) -> bool:
    values = _row_active_factor_values(row)
    rotation = _first_float(
        values.get("rotation_alignment"),
        values.get("old_evolution_rotation_alignment"),
        values.get("rotation"),
    )
    momentum = _first_float(
        values.get("momentum"),
        values.get("momentum_score"),
        values.get("old_evolution_momentum_score"),
    )
    relative_strength = _first_float(
        values.get("relative_strength"),
        values.get("rs_score"),
        values.get("relative_strength_score"),
        values.get("old_evolution_rs_score"),
    )
    if rotation is None or momentum is None or relative_strength is None:
        return False
    return rotation >= 95.0 and momentum >= 99.0 and relative_strength >= 99.0


def _row_active_factor_values(row: dict[str, Any]) -> dict[str, Any]:
    score = _json(row.get("score_json"))
    evidence = _json(row.get("evidence_json"))
    unified = evidence.get("unified_score_payload") or evidence.get("tier_payload") or evidence.get("risk_output") or {}
    candidates = (
        row.get("active_factor_values"),
        evidence.get("active_factor_values"),
        unified.get("active_factor_values") if isinstance(unified, dict) else None,
        score.get("active_factor_values"),
        evidence.get("selection_features"),
    )
    merged: dict[str, Any] = {}
    for candidate in candidates:
        if isinstance(candidate, dict):
            merged.update(candidate)
    if "rotation_alignment" not in merged or "relative_strength" not in merged:
        try:
            factors = opportunity_factors_from_evidence(evidence)
        except Exception:
            factors = {}
        if factors:
            merged.setdefault("rotation_alignment", factors.get("rotation_alignment"))
            merged.setdefault("relative_strength", factors.get("relative_strength"))
            merged.setdefault("sector_flow", factors.get("sector_flow"))
            merged.setdefault("event_quality", factors.get("event_quality"))
    return merged


def _live_phase12e_risk_bucket(score: float | None) -> str:
    value = float(score or 0.0)
    if value >= 85.0:
        return "very_high_momentum"
    if value >= 75.0:
        return "normal"
    return "watch"


def _deployment_class(candidate: dict[str, Any]) -> dict[str, Any]:
    if candidate.get("core_deployable_eligible") is True:
        return {"deployment_class": "CORE_DEPLOYABLE", "deployment_block_reason": None}
    if _is_extended_alpha_qualified(candidate):
        return {"deployment_class": "EXTENDED_ALPHA_QUALIFIED", "deployment_block_reason": None}
    return {
        "deployment_class": "EXTENDED_WATCH_ONLY",
        "deployment_block_reason": _extended_alpha_block_reason(candidate),
    }


def _is_extended_alpha_qualified(candidate: dict[str, Any]) -> bool:
    return bool(
        str(candidate.get("universe_tier") or "").upper() == "EXTENDED"
        and _is_phase12e_raw_signal(candidate)
        and _execution_cluster_permission(candidate)
        and candidate.get("daily_selected") is True
        and candidate.get("daily_eligible") is True
        and candidate.get("initial_probe_eligible") is True
        and candidate.get("entry_price") is not None
        and candidate.get("stop_price") is not None
        and (_float_or_none(candidate.get("liquidity_score")) or 0.0) >= 45.0
    )


def _extended_alpha_block_reason(candidate: dict[str, Any]) -> str:
    if str(candidate.get("universe_tier") or "").upper() != "EXTENDED":
        return "not_extended_alpha_candidate"
    if not _is_phase12e_raw_signal(candidate):
        return "extended_missing_phase12e_raw_signal"
    if not _execution_cluster_permission(candidate):
        return "extended_not_in_first_or_strong_theme_cluster"
    if candidate.get("daily_selected") is not True:
        return "extended_not_daily_selected"
    if candidate.get("daily_eligible") is not True:
        return "extended_not_daily_eligible"
    if candidate.get("initial_probe_eligible") is not True:
        return candidate.get("initial_probe_block_reason") or "extended_initial_probe_not_eligible"
    if candidate.get("entry_price") is None or candidate.get("stop_price") is None:
        return "extended_missing_entry_or_stop_price"
    liquidity = _float_or_none(candidate.get("liquidity_score"))
    if liquidity is None or liquidity < 45.0:
        return "extended_liquidity_below_threshold"
    return "extended_watch_only"


def _is_phase12e_raw_signal(candidate: dict[str, Any]) -> bool:
    return str(candidate.get("raw_signal_source") or "") in {
        "phase12e_raw_signal",
        "phase12e",
        "live_phase8_selector",
        "live_phase12e_3d_top3_selector",
        "live_phase12e_old_saturation_cap_v2_selector",
    }


def _theme_cluster_gate_fields(
    *,
    row: dict[str, Any],
    score: dict[str, Any],
    evidence: dict[str, Any],
    unified: dict[str, Any],
    execution: dict[str, Any],
) -> dict[str, Any]:
    explicit_pass = _first_present(
        row.get("theme_cluster_pass"),
        score.get("theme_cluster_pass"),
        evidence.get("theme_cluster_pass"),
        unified.get("theme_cluster_pass"),
        execution.get("theme_cluster_pass"),
    )
    score_value = _first_float(
        row.get("theme_cluster_score"),
        score.get("theme_cluster_score"),
        evidence.get("theme_cluster_score"),
        unified.get("theme_cluster_score"),
        execution.get("theme_cluster_score"),
    )
    reason = _first_present(
        row.get("theme_cluster_reason"),
        score.get("theme_cluster_reason"),
        evidence.get("theme_cluster_reason"),
        unified.get("theme_cluster_reason"),
        execution.get("theme_cluster_reason"),
    )
    passed = bool(explicit_pass) if explicit_pass is not None else score_value is not None and score_value >= 0.75
    return {
        "theme_cluster_pass": passed,
        "theme_cluster_score": score_value,
        "theme_cluster_reason": reason,
    }


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _execution_cluster_permission(candidate: dict[str, Any]) -> bool:
    return bool(candidate.get("first_cluster_flag") is True or candidate.get("theme_cluster_pass") is True)
