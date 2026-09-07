from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any
from uuid import uuid4

import pandas as pd

from .candidates import selector_observation_metadata
from .daily_shadow_report import build_daily_shadow_report
from .market_session_util import REGULAR_HOURS, detect_market_session_phase
from .shadow_protocol_mapper import map_grader_action_to_shadow_protocol
from .schwab_market_data import MarketDataQuote
from v3.agents.investment.lester_v1_audit_schema import (
    FinalAction,
    BlockerSeverity,
    add_blocker,
    apply_blocker_fields,
    build_lester_v1_execution_permissions,
    derive_action_type,
    require_lester_v1_permission,
    stable_hash,
)

VALID_CADENCES = {"3m", "5m", "15m", "30m", "snapshot_once", "end_of_day"}
SETUP_MATURITY_TRADE_FIELDS = (
    "setup_maturity_label",
    "setup_maturity_stage",
    "setup_maturity_as_of",
    "setup_maturity_source",
    "setup_maturity_reasons",
    "setup_maturity_observation_available",
    "setup_maturity_context",
)


@dataclass(frozen=True)
class ShadowLiveConfig:
    primary_execution_bucket: str = "TOP3"
    diagnostic_buckets: tuple[str, ...] = ("TOP1", "TOP5")
    cadence: str = "15m"
    quote_refresh_interval: int = 60
    decision_refresh_interval: int = 1800
    max_quote_age_seconds: int = 120
    slippage_bps: float = 10.0
    min_slippage_bps: float = 5.0
    max_slippage_bps: float = 20.0
    max_spread_bps: float = 150.0
    timestamp_bucket_minutes: int = 15
    trade_judgment_bucket_minutes: int = 30
    initial_probe_rank_mode: str = "first_cluster"
    probe_rank_limit: int = 5
    paper_account_notional: float = 10000.0
    core_position_cap_pct: float = 0.20
    extended_position_cap_pct: float = 0.15
    initial_position_pct: float = 0.20
    extended_alpha_initial_position_pct: float = 0.15
    extended_alpha_liquidity_threshold: float = 45.0
    strong_theme_cluster_score_threshold: float = 0.75
    enable_daily_initial_probe_bridge: bool = True
    allow_extended_raw_signal_shadow_probe: bool = False
    enable_extended_alpha_qualified_tier: bool = True
    reentry_cooldown_days: int = 0
    post_stop_cooldown_days: int = 0
    risk_off_pause_enabled: bool = True
    risk_off_signal: str = "qqq_200dma"
    risk_off_index_symbol: str = "QQQ"
    risk_off_ma_days: int = 200
    risk_off_confirm_days: int = 1
    risk_off_pause_adds: bool = True
    short_term_risk_off_enabled: bool = True
    short_term_risk_ma_days: int = 20
    short_term_risk_return_days: int = 3
    short_term_risk_drawdown_pct: float = -0.025
    short_term_risk_max_new_buys_per_day: int = 1
    short_term_risk_size_multiplier: float = 0.50
    risk_warning_pool_above_50dma_pct: float = 0.50
    risk_warning_pool_above_200dma_pct: float = 0.45
    risk_warning_qqq_sma200_buffer_pct: float = 0.02

    def __post_init__(self) -> None:
        if self.cadence not in VALID_CADENCES:
            raise ValueError(f"Unsupported Phase 13 cadence: {self.cadence}")
        if self.initial_probe_rank_mode not in {"top3", "first_cluster"}:
            raise ValueError(f"Unsupported initial probe rank mode: {self.initial_probe_rank_mode}")


@dataclass
class ShadowPositionLedger:
    open_positions: dict[str, dict[str, Any]]
    opened_dates: set[tuple[str, str]]
    closed_dates: set[tuple[str, str]]
    trade_keys: set[tuple[str, str, str, str, str, str]]
    judgment_keys: set[tuple[str, str, str, str]]
    closed_trades: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def empty(cls) -> "ShadowPositionLedger":
        return cls(open_positions={}, opened_dates=set(), closed_dates=set(), trade_keys=set(), judgment_keys=set())

    @classmethod
    def from_positions(
        cls,
        positions: dict[str, dict[str, Any]],
        *,
        opened_dates: set[tuple[str, str]] | None = None,
        closed_dates: set[tuple[str, str]] | None = None,
        trade_keys: set[tuple[str, str, str, str, str, str]] | None = None,
        judgment_keys: set[tuple[str, str, str, str]] | None = None,
        closed_trades: list[dict[str, Any]] | None = None,
    ) -> "ShadowPositionLedger":
        normalized = {str(k).upper(): dict(v) for k, v in positions.items()}
        inferred_opened_dates = {
            (str(row.get("entry_date") or ""), ticker)
            for ticker, row in normalized.items()
            if row.get("entry_date")
        }
        return cls(
            open_positions=normalized,
            opened_dates=opened_dates or inferred_opened_dates,
            closed_dates=closed_dates or set(),
            trade_keys=trade_keys or set(),
            judgment_keys=judgment_keys or set(),
            closed_trades=list(closed_trades or []),
        )


@dataclass
class ShadowRunResult:
    signal_rows: list[dict[str, Any]]
    paper_trades: list[dict[str, Any]]
    ledger: ShadowPositionLedger
    daily_report: dict[str, Any]


def simulate_shadow_run(
    candidates: list[dict[str, Any]],
    quotes: dict[str, MarketDataQuote],
    *,
    run_timestamp: datetime,
    ledger: ShadowPositionLedger,
    config: ShadowLiveConfig | None = None,
) -> ShadowRunResult:
    cfg = config or ShadowLiveConfig()
    run_ts = _utc(run_timestamp)
    execution_permissions = build_lester_v1_execution_permissions(cfg=cfg)
    trading_date = run_ts.date().isoformat()
    timestamp_bucket = _timestamp_bucket(run_ts, cfg.timestamp_bucket_minutes)
    trade_judgment_bucket = _timestamp_bucket(run_ts, cfg.trade_judgment_bucket_minutes)
    session_phase = detect_market_session_phase(run_ts)
    existing_judgment_keys = set(ledger.judgment_keys)
    rows: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    ranked = sorted(candidates, key=lambda row: int(row.get("rank") or 999999))

    for candidate in ranked:
        row = _base_signal_row(candidate, run_ts, trading_date, timestamp_bucket, trade_judgment_bucket, cfg, session_phase)
        row["execution_permissions"] = row.get("execution_permissions") or execution_permissions
        row["decision_context"] = row.get("decision_context") or {
            "decision_date": trading_date,
            "run_ts": run_ts.isoformat(),
            "asof_guard_passed": True,
        }
        row["signal_id"] = row.get("signal_id") or _stable_signal_id(row)
        ticker = row["ticker"]
        quote = quotes.get(ticker)
        side = "SELL" if row["signal_state"] == "EXIT" else "BUY"
        row["side"] = side
        if quote is not None:
            prior_blocked_reason = row.get("blocked_reason")
            quote_block_reason = _attach_quote(row, quote, cfg, session_phase)
            if quote_block_reason is not None:
                mapped_block_reason = (
                    _exit_specific_blocker(quote_block_reason) if side == "SELL" else quote_block_reason
                )
                if prior_blocked_reason is None:
                    row["blocked_reason"] = mapped_block_reason
                elif str(prior_blocked_reason) != str(mapped_block_reason):
                    add_blocker(
                        row,
                        stage="quote",
                        reason=str(mapped_block_reason),
                        severity=BlockerSeverity.DIAGNOSTIC,
                    )
        else:
            quote_block_reason = "missing_exit_quote" if side == "SELL" else "missing_quote"
            prior_blocked_reason = row.get("blocked_reason")
            if prior_blocked_reason is None:
                row["blocked_reason"] = quote_block_reason
                add_blocker(
                    row,
                    stage="quote",
                    reason=str(quote_block_reason),
                    severity="execution_block",
                )
            elif str(prior_blocked_reason) != quote_block_reason:
                add_blocker(
                    row,
                    stage="quote",
                    reason=quote_block_reason,
                    severity=BlockerSeverity.DIAGNOSTIC,
                )
        
        if row["blocked_reason"] is None:
            row["blocked_reason"] = _eligibility_block(
                row,
                side,
                trading_date,
                timestamp_bucket,
                trade_judgment_bucket,
                ledger,
                cfg,
                existing_judgment_keys,
            )
            if row["blocked_reason"] is not None:
                add_blocker(
                    row,
                    stage="simulator_eligibility",
                    reason=str(row["blocked_reason"]),
                    severity="execution_block" if side == "SELL" else "hard_block",
                )

        if row["blocked_reason"] is None:
            require_lester_v1_permission(
                row.get("execution_permissions"),
                "allow_paper_trade_creation",
                "shadow_paper_trade_creation",
            )
            trade = _make_trade(row, side, run_ts, cfg, ledger)
            if trade:
                row["paper_trade_created"] = True
                row["audit_final_action"] = (
                    FinalAction.PAPER_SELL.value if side == "SELL" else FinalAction.PAPER_BUY.value
                )
                row["simulated_entry_price"] = trade["simulated_fill_price"] if side == "BUY" else None
                trades.append(trade)
                require_lester_v1_permission(
                    row.get("execution_permissions"),
                    "allow_shadow_position_mutation",
                    "shadow_position_ledger",
                )
                _apply_trade_to_ledger(trade, ledger)
        if row["paper_trade_created"] is False:
            row["audit_final_action"] = (
                FinalAction.BLOCK.value if row.get("blocked_reason") else row.get("audit_final_action", FinalAction.WATCH.value)
            )
        apply_blocker_fields(row)
        if row.get("primary_blocker") is None and row.get("blocked_reason"):
            row["first_blocker"] = row["blocked_reason"]
            row["highest_severity_blocker"] = row["blocked_reason"]
            row["display_primary_blocker"] = row["blocked_reason"]
            row["primary_blocker"] = row["blocked_reason"]
        rows.append(row)
    _record_trade_judgments(trades, ledger)

    daily_report = build_daily_shadow_report(
        run_timestamp=run_ts,
        config=cfg,
        signal_rows=rows,
        paper_trades=trades,
        open_positions=ledger.open_positions,
        forward_outcomes=[],
    )
    return ShadowRunResult(signal_rows=rows, paper_trades=trades, ledger=ledger, daily_report=daily_report)


def _base_signal_row(
    candidate: dict[str, Any],
    run_ts: datetime,
    trading_date: str,
    timestamp_bucket: str,
    trade_judgment_bucket: str,
    cfg: ShadowLiveConfig,
    session_phase: str,
) -> dict[str, Any]:
    rank = int(candidate.get("rank") or candidate.get("final_rank") or 999999)
    add_allowed = bool(candidate.get("add_allowed") or candidate.get("small_trade_upgrade_state") == "ADD_ALLOWED")
    mapped = map_grader_action_to_shadow_protocol(
        grader_action=candidate.get("grader_action") or candidate.get("action") or "watch",
        grade=candidate.get("grade"),
        entry_state=candidate.get("entry_state"),
        session_state=candidate.get("session_state"),
        stop_price=candidate.get("stop_price"),
        entry_price=candidate.get("entry_price"),
        liquidity_score=_float_or_none(candidate.get("liquidity_score")),
        rank_overall=rank,
        probe_rank_limit=cfg.probe_rank_limit,
    )
    bridge = _resolve_initial_probe_bridge(candidate, cfg)
    if bridge["initial_probe_eligible"]:
        signal_state = "ACTIONABLE_SMALL_TRADE"
        protocol_name = "risky_bucket_followthrough_protocol"
        if cfg.initial_probe_rank_mode == "first_cluster" and bool(candidate.get("first_cluster_flag")) and rank > cfg.probe_rank_limit:
            mapping_rule = "daily_selected_first_cluster_to_initial_probe"
        elif _theme_cluster_pass(candidate, cfg) and rank > cfg.probe_rank_limit:
            mapping_rule = "daily_selected_strong_theme_cluster_to_initial_probe"
        elif rank <= cfg.probe_rank_limit:
            mapping_rule = "daily_selected_topN_to_initial_probe"
        else:
            mapping_rule = "daily_selected_top3_to_initial_probe"
        mapping_block_reason = None
        execution_tier = "initial_probe"
    elif (
        str(candidate.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"
        and str(candidate.get("protocol_name") or "risky_bucket_followthrough_protocol") == "risky_bucket_followthrough_protocol"
    ):
        signal_state = "ACTIONABLE_SMALL_TRADE"
        protocol_name = str(candidate.get("protocol_name") or "risky_bucket_followthrough_protocol")
        mapping_rule = candidate.get("mapping_rule") or "legacy_actionable_passthrough"
        mapping_block_reason = candidate.get("mapping_block_reason")
        execution_tier = candidate.get("execution_tier") or "probe"
    elif str(candidate.get("signal_state") or "") == "EXIT":
        signal_state = "EXIT"
        protocol_name = str(candidate.get("protocol_name") or "risky_bucket_followthrough_protocol")
        mapping_rule = candidate.get("mapping_rule") or "exit_passthrough"
        mapping_block_reason = candidate.get("mapping_block_reason")
        execution_tier = candidate.get("execution_tier") or "exit"
    else:
        signal_state = mapped.shadow_signal_state
        protocol_name = mapped.shadow_protocol_name
        mapping_rule = mapped.mapping_rule
        mapping_block_reason = mapped.mapping_block_reason
        execution_tier = mapped.execution_tier
    bucket = _diagnostic_bucket(rank)
    rank_bucket = _rank_bucket(rank)
    top3_equal_weight = _top3_equal_weight(rank)
    legacy_shadow_probe = _is_extended_raw_signal_shadow_probe(candidate, execution_tier, cfg)
    deployment = _resolve_deployment_class(candidate, bridge, cfg, legacy_shadow_probe=legacy_shadow_probe)
    position_pct = _deployment_initial_position_pct(candidate, bridge, deployment, cfg)
    if execution_tier == "winner_add":
        target_notional = _float_or_none(candidate.get("target_notional"))
        if target_notional is not None and target_notional > 0 and cfg.paper_account_notional:
            position_pct = max(0.0, target_notional / float(cfg.paper_account_notional))
    return {
        "signal_ledger_id": str(uuid4()),
        "signal_id": candidate.get("signal_id"),
        "run_id": run_ts.isoformat(),
        "timestamp": run_ts.isoformat(),
        "trading_date": trading_date,
        "timestamp_bucket": timestamp_bucket,
        "observation_bucket": timestamp_bucket,
        "trade_judgment_bucket": trade_judgment_bucket,
        "decision_timestamp": run_ts.isoformat(),
        "quote_refresh_interval": cfg.quote_refresh_interval,
        "decision_refresh_interval": cfg.decision_refresh_interval,
        "ticker": str(candidate.get("ticker") or "").upper(),
        "grade": candidate.get("grade"),
        "action": candidate.get("action"),
        "grader_action": str(candidate.get("grader_action") or candidate.get("action") or "watch").lower(),
        "score": candidate.get("score"),
        "entry_priority_score": candidate.get("entry_priority_score"),
        "liquidity_score": candidate.get("liquidity_score"),
        "daily_eligible": candidate.get("daily_eligible"),
        "entry_state": candidate.get("entry_state"),
        "session_state": candidate.get("session_state"),
        "intraday_vwap": candidate.get("intraday_vwap"),
        "vwap": candidate.get("vwap"),
        "day_vwap": candidate.get("day_vwap"),
        "quote_vwap": candidate.get("quote_vwap"),
        "market_confirmation": candidate.get("market_confirmation"),
        "entry_price": candidate.get("entry_price"),
        "stop_price": candidate.get("stop_price"),
        # The price a 60-second watcher saw a zone crossing print at, and which
        # mechanism opened the position. This row is built by whitelist, so a
        # field the fill path needs has to be named here or it is dropped in
        # normalisation and the crossing silently re-prices at this pass's ask.
        "zone_fill_price": candidate.get("zone_fill_price"),
        "zone_observed_at": candidate.get("zone_observed_at"),
        "entry_source": candidate.get("entry_source"),
        # Which policy opened this — the committee's own entry, or the small
        # authorized starter. Whitelisted here, on the trade and on the position
        # so an attribution never has to join back to a decision file to tell a
        # 5%-of-NAV starter apart from a 20% committee entry.
        "entry_policy_origin": candidate.get("entry_policy_origin"),
        "starter_fraction": _float_or_none(candidate.get("starter_fraction")),
        "committee_decision": candidate.get("committee_decision"),
        "committee_action": candidate.get("committee_action"),
        "actionable_threshold": candidate.get("actionable_threshold"),
        "signal_state": signal_state,
        "rank": rank,
        "rank_overall": rank,
        "first_cluster_flag": bool(candidate.get("first_cluster_flag")),
        "cluster_id": candidate.get("cluster_id"),
        "theme_cluster_pass": _theme_cluster_pass(candidate, cfg),
        "theme_cluster_score": _float_or_none(candidate.get("theme_cluster_score")),
        "theme_cluster_reason": candidate.get("theme_cluster_reason"),
        "rank_bucket": rank_bucket,
        "diagnostic_bucket": bucket,
        "primary_execution_bucket": cfg.primary_execution_bucket,
        "allocation_policy": "eligible_topN_equal_weight_v1" if rank <= cfg.probe_rank_limit else "diagnostic_only",
        "top3_equal_weight": top3_equal_weight,
        "protocol_name": protocol_name,
        "shadow_signal_state": signal_state,
        "shadow_protocol_name": protocol_name,
        "mapping_rule": mapping_rule,
        "mapping_block_reason": mapping_block_reason,
        "execution_tier": execution_tier,
        "selector_rank": candidate.get("selector_rank"),
        "raw_signal_source": candidate.get("raw_signal_source"),
        "daily_selected": bool(candidate.get("daily_selected", candidate.get("daily_eligible", False))),
        "initial_probe_eligible": bridge["initial_probe_eligible"],
        "initial_probe_block_reason": bridge["initial_probe_block_reason"],
        "initial_position_pct": position_pct,
        "position_cap_pct": position_pct,
        "paper_account_notional": float(cfg.paper_account_notional),
        "target_notional": round(float(cfg.paper_account_notional) * position_pct, 6),
        "deployment_class": deployment["deployment_class"],
        "deployment_block_reason": deployment["deployment_block_reason"],
        "setup_family": candidate.get("setup_family"),
        "setup_subtype": candidate.get("setup_subtype"),
        **selector_observation_metadata(candidate),
        "score_role": candidate.get("score_role"),
        "selector_alpha_status": candidate.get("selector_alpha_status"),
        "sector_bucket": candidate.get("sector_bucket"),
        "sector_flow_label": candidate.get("sector_flow_label"),
        "legacy_extended_raw_signal_bridge": legacy_shadow_probe,
        "shadow_only_probe": deployment["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED",
        "followthrough_add_eligible": bool(candidate.get("followthrough_add_eligible", add_allowed)),
        "followthrough_block_reason": candidate.get("followthrough_block_reason") if not add_allowed else None,
        "phase12e_compatibility_flag": bool(candidate.get("phase12e_compatibility_flag", bridge["initial_probe_eligible"])),
        "candidate_window_selected_at": candidate.get("candidate_window_selected_at"),
        "candidate_window_age_days": candidate.get("candidate_window_age_days"),
        "candidate_window_review_days": candidate.get("candidate_window_review_days"),
        "candidate_window_is_new": candidate.get("candidate_window_is_new"),
        "candidate_window_expires_at": candidate.get("candidate_window_expires_at"),
        "candidate_window_tier": candidate.get("candidate_window_tier"),
        "stale_candidate": candidate.get("stale_candidate"),
        "decision_stage": bridge["decision_stage"],
        "short_horizon_score": candidate.get("short_horizon_score"),
        "short_horizon_state": candidate.get("short_horizon_state"),
        "short_horizon_components": candidate.get("short_horizon_components"),
        "opportunity_mode": candidate.get("opportunity_mode"),
        "opportunity_tier": candidate.get("opportunity_tier"),
        "world_model_context": candidate.get("world_model_context"),
        "active_factor_values": candidate.get("active_factor_values"),
        "tier_payload": candidate.get("tier_payload"),
        "unified_score_payload": candidate.get("unified_score_payload"),
        "universe_tier": str(candidate.get("universe_tier") or "CORE").upper(),
        "core_layer": candidate.get("core_layer"),
        "top3_eligible": bool(candidate.get("top3_eligible", True)),
        "actionable_eligible": bool(candidate.get("actionable_eligible", True)),
        "paper_trade_eligible": bool(candidate.get("paper_trade_eligible", True)),
        "watch_only": bool(candidate.get("watch_only", False)),
        "promotion_candidate": bool(candidate.get("promotion_candidate", False)),
        "promotion_reason": candidate.get("promotion_reason"),
        "add_allowed": add_allowed,
        "add_source": candidate.get("add_source") if add_allowed else None,
        "winner_add_overlay": bool(candidate.get("winner_add_overlay", False)),
        "winner_add_current_return": candidate.get("winner_add_current_return"),
        "winner_add_current_notional": candidate.get("winner_add_current_notional"),
        "winner_add_gross_ceiling_pct": candidate.get("winner_add_gross_ceiling_pct"),
        "winner_add_position_cap_pct": candidate.get("winner_add_position_cap_pct"),
        "add_is_entry_time_sizing_permission": False,
        "add_live_audit_bucket": "ADD_ALLOWED" if add_allowed else "NON_ADD_ACTIONABLE",
        "same_day_add_blocked": add_allowed and execution_tier != "winner_add",
        "exit_trigger": candidate.get("exit_trigger"),
        "exit_reason": candidate.get("exit_reason"),
        "exit_size_pct": candidate.get("exit_size_pct"),
        "exit_decision": candidate.get("exit_decision"),
        "bid": None,
        "ask": None,
        "last": None,
        "mark": None,
        "quote_time": None,
        "freshness_seconds": None,
        "quote_age_seconds": None,
        "last_quote_update": None,
        "market_session": None,
        "session_phase": session_phase,
        "spread_bps": None,
        "slippage_bps": _effective_slippage(cfg)[0],
        "fill_price_source": None,
        "simulated_entry_price": None,
        "paper_trade_created": False,
        "paper_account_lane": candidate.get("paper_account_lane") or "lester_v1",
        "selector_policy": candidate.get("selector_policy") or "phase13_shadow_live",
        "audit_action_type": candidate.get("audit_action_type") or derive_action_type(candidate),
        "audit_final_action": candidate.get("audit_final_action") or FinalAction.WATCH.value,
        "primary_blocker": candidate.get("primary_blocker"),
        "first_blocker": candidate.get("first_blocker"),
        "highest_severity_blocker": candidate.get("highest_severity_blocker"),
        "display_primary_blocker": candidate.get("display_primary_blocker"),
        "blocker_stack": list(candidate.get("blocker_stack") or []),
        "broker_order_routed": False,
        "execution_permissions": candidate.get("execution_permissions"),
        "decision_context": candidate.get("decision_context"),
        "setup_family_account_selected": candidate.get("setup_family_account_selected"),
        "setup_maturity_as_of": candidate.get("setup_maturity_as_of"),
        "setup_maturity_source": candidate.get("setup_maturity_source"),
        "pre_start_selected_set_member": candidate.get("pre_start_selected_set_member"),
        "start_gate_status": candidate.get("start_gate_status"),
        "entry_selection_bypassed": candidate.get("entry_selection_bypassed"),
        "entry_selection_bypass_reason": candidate.get("entry_selection_bypass_reason"),
        "blocked_reason": candidate.get("blocked_reason"),
        "risk_off_paused": bool(candidate.get("risk_off_paused", False)),
        "risk_off_override": bool(candidate.get("risk_off_override", False)),
        "risk_off_state": candidate.get("risk_off_state"),
        "setup_maturity_label": candidate.get("setup_maturity_label"),
        "setup_maturity_stage": candidate.get("setup_maturity_stage"),
        "setup_maturity_reasons": candidate.get("setup_maturity_reasons") or [],
        "setup_maturity_observation_available": bool(candidate.get("setup_maturity_observation_available", False)),
        "setup_maturity_context": candidate.get("setup_maturity_context"),
        "v2_decision_layer": candidate.get("v2_decision_layer"),
        "v2_finrobot_bridge_enabled": bool(candidate.get("v2_finrobot_bridge_enabled", False)),
        "v2_finrobot_decision": candidate.get("v2_finrobot_decision"),
        "v2_finrobot_decision_reason": candidate.get("v2_finrobot_decision_reason"),
        "v2_finrobot_reasons": candidate.get("v2_finrobot_reasons") or [],
        "v2_finrobot_research_brief_path": candidate.get("v2_finrobot_research_brief_path"),
        "v2_finrobot_valuation_tier": candidate.get("v2_finrobot_valuation_tier"),
        "v2_finrobot_unresolved_gap_count": candidate.get("v2_finrobot_unresolved_gap_count"),
        "v3_tradingagents_status": candidate.get("v3_tradingagents_status"),
        "v3_decision_layer": candidate.get("v3_decision_layer"),
        "v3_tradingagents_decision": candidate.get("v3_tradingagents_decision"),
        "v3_tradingagents_decision_source": candidate.get("v3_tradingagents_decision_source"),
        "v3_tradingagents_judge_verdict": candidate.get("v3_tradingagents_judge_verdict"),
        "v3_tradingagents_judge_reason": candidate.get("v3_tradingagents_judge_reason"),
        "warnings": _effective_slippage(cfg)[1],
        "source": None,
    }


def _stable_signal_id(row: dict[str, Any]) -> str:
    return stable_hash(
        {
            "run_id": row.get("run_id"),
            "ticker": row.get("ticker"),
            "rank": row.get("rank"),
            "audit_action_type": row.get("audit_action_type"),
            "decision_timestamp": row.get("decision_timestamp"),
            "timestamp_bucket": row.get("timestamp_bucket"),
        }
    )


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _attach_quote(
    row: dict[str, Any],
    quote: MarketDataQuote,
    cfg: ShadowLiveConfig,
    session_phase: str,
) -> str | None:
    blocker_reason: str | None = None
    spread = quote.computed_spread_bps()
    row.update(
        {
            "bid": quote.bid,
            "ask": quote.ask,
            "last": quote.last,
            "mark": quote.mark,
            "quote_time": quote.quote_time_iso(),
            "freshness_seconds": quote.freshness_seconds,
            "quote_age_seconds": quote.freshness_seconds,
            "last_quote_update": quote.last_quote_update_iso(),
            "market_session": quote.market_session,
            "spread_bps": None if spread is None else round(spread, 6),
            "source": quote.source,
        }
    )
    _attach_intraday_confirmation_observation(row, quote)
    if quote.bid is None or quote.ask is None:
        blocker_reason = "missing_bid_ask"
    elif quote.quote_time is None:
        blocker_reason = "missing_quote_time"
    elif quote.freshness_seconds is None or quote.freshness_seconds > cfg.max_quote_age_seconds:
        blocker_reason = "stale_quote" if session_phase == REGULAR_HOURS else "after_hours_stale_quote"
    elif quote.market_session != "regular":
        blocker_reason = "outside_regular_session"
    if spread is not None and spread > cfg.max_spread_bps:
        row["warnings"].append("wide_spread")
    return blocker_reason


def _attach_intraday_confirmation_observation(row: dict[str, Any], quote: MarketDataQuote) -> None:
    mark = _float_or_none(row.get("mark"))
    open_price = _float_or_none(quote.open_price or row.get("open_price"))
    vwap = _float_or_none(
        row.get("intraday_vwap")
        or row.get("vwap")
        or row.get("day_vwap")
        or row.get("quote_vwap")
    )
    market_confirmation = row.get("market_confirmation")
    if not isinstance(market_confirmation, dict):
        market_confirmation = {}

    components: dict[str, bool | None] = {
        "reclaim_open": None if mark is None or open_price is None else mark >= open_price,
        "above_vwap": None if mark is None or vwap is None else mark >= vwap,
        "qqq_above_vwap": _bool_or_none(market_confirmation.get("qqq_above_vwap")),
        "smh_above_vwap": _bool_or_none(market_confirmation.get("smh_above_vwap")),
        "relative_strength_improving": _bool_or_none(market_confirmation.get("relative_strength_improving")),
        "ai_breadth_improving": _bool_or_none(market_confirmation.get("ai_breadth_improving")),
        "upper_25pct_day_range": _bool_or_none(market_confirmation.get("upper_25pct_day_range")),
        "volume_expansion_on_reclaim": _bool_or_none(market_confirmation.get("volume_expansion_on_reclaim")),
    }
    weights = {
        "reclaim_open": 2,
        "above_vwap": 1,
        "qqq_above_vwap": 1,
        "smh_above_vwap": 1,
        "relative_strength_improving": 1,
        "ai_breadth_improving": 1,
        "upper_25pct_day_range": 1,
        "volume_expansion_on_reclaim": 1,
    }
    required_components = {"reclaim_open", "above_vwap", "qqq_above_vwap", "smh_above_vwap"}
    score = sum(weight for key, weight in weights.items() if components.get(key) is True)
    score_max = sum(weight for key, weight in weights.items() if components.get(key) is not None)
    missing = [key for key in required_components if components.get(key) is None]
    row["intraday_confirmation_observation_only"] = True
    row["intraday_confirmation_score"] = score
    row["intraday_confirmation_score_max"] = score_max
    row["intraday_confirmation_bucket"] = _intraday_confirmation_bucket(score)
    row["intraday_confirmation_components"] = components
    row["intraday_confirmation_missing_components"] = missing


def _intraday_confirmation_bucket(score: int) -> str:
    if score >= 7:
        return "FULL_CONFIRMED_ENTRY"
    if score >= 5:
        return "PROBE_SMALL_ENTRY"
    if score >= 3:
        return "ACTIONABLE_SMALL_TRADE"
    return "WATCH"


def _bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y"}:
            return True
        if normalized in {"false", "0", "no", "n"}:
            return False
    return None


def _exit_specific_blocker(reason: Any) -> str:
    mapping = {
        "missing_quote": "missing_exit_quote",
        "missing_bid_ask": "missing_exit_bid_ask",
        "missing_quote_time": "missing_exit_quote_time",
        "stale_quote": "stale_exit_quote",
        "after_hours_stale_quote": "stale_exit_quote",
        "outside_regular_session": "stale_exit_quote",
    }
    return mapping.get(str(reason), str(reason))


def _eligibility_block(
    row: dict[str, Any],
    side: str,
    trading_date: str,
    timestamp_bucket: str,
    trade_judgment_bucket: str,
    ledger: ShadowPositionLedger,
    cfg: ShadowLiveConfig,
    existing_judgment_keys: set[tuple[str, str, str, str]],
) -> str | None:
    ticker = row["ticker"]
    if row.get("session_phase") != REGULAR_HOURS:
        return "outside_regular_trading_hours"
    if side == "BUY":
        if (
            row.get("deployment_class") == "EXTENDED_WATCH_ONLY"
            or row.get("deployment_class") not in {"CORE_DEPLOYABLE", "EXTENDED_ALPHA_QUALIFIED"}
        ):
            return "extended_watch_only"
        if (
            cfg.initial_probe_rank_mode == "top3"
            and row.get("top3_eligible") is False
            and row.get("deployment_class") == "CORE_DEPLOYABLE"
        ):
            return "not_top3_eligible"
        if row.get("actionable_eligible") is False and row.get("deployment_class") == "CORE_DEPLOYABLE":
            return "not_actionable_eligible"
        if row["signal_state"] != "ACTIONABLE_SMALL_TRADE":
            return "not_actionable_small_trade"
        if row["protocol_name"] != "risky_bucket_followthrough_protocol":
            return "unsupported_protocol"
        if row["rank"] > cfg.probe_rank_limit and not _execution_cluster_permission(row, cfg):
            row["initial_probe_block_reason"] = row.get("initial_probe_block_reason") or "rank_over_initial_probe_limit"
            return "diagnostic_only"
        if (trading_date, ticker) in ledger.opened_dates:
            row["initial_probe_block_reason"] = row.get("initial_probe_block_reason") or "same_day_duplicate_open"
            return "same_ticker_daily_open_limit"
        if _post_stop_cooldown_active(ticker, trading_date, ledger.closed_trades, cfg.post_stop_cooldown_days):
            return "post_stop_cooldown"
        if ticker in ledger.open_positions:
            if row.get("execution_tier") == "winner_add" and row.get("winner_add_overlay") is True:
                return None
            row["initial_probe_block_reason"] = row.get("initial_probe_block_reason") or "existing_same_ticker_position"
            return "duplicate_same_day_open"
        recent_exit_date = _recent_exit_date(ticker, trading_date, ledger, cfg)
        if recent_exit_date is not None:
            row["initial_probe_block_reason"] = row.get("initial_probe_block_reason") or f"recent_exit_cooldown:{recent_exit_date}"
            return "recent_exit_cooldown"
        judgment_key = (trading_date, trade_judgment_bucket, row["protocol_name"], side)
        if judgment_key in existing_judgment_keys:
            return "duplicate_trade_judgment_bucket"
    elif side == "SELL":
        if ticker not in ledger.open_positions:
            return "exit_position_not_found"
        open_position = ledger.open_positions.get(ticker, {})
        open_quantity = int(float(open_position.get("quantity") or 0))
        if open_quantity <= 0:
            return "invalid_exit_quantity"
    key = _trade_key_from_row(row, side=side, trading_date=trading_date, timestamp_bucket=timestamp_bucket)
    if key in ledger.trade_keys:
        return "duplicate_exit_decision_bucket" if side == "SELL" else "duplicate_same_day_open"
    return None


def _make_trade(
    row: dict[str, Any],
    side: str,
    run_ts: datetime,
    cfg: ShadowLiveConfig,
    ledger: ShadowPositionLedger,
) -> dict[str, Any] | None:
    slippage, _warnings = _effective_slippage(cfg)
    if side == "BUY":
        # A zone entry fills at the price that was actually printed when the
        # 60-second watcher saw the crossing, not at the ask this pass happens to
        # see: the pass runs every 30-60 minutes, so re-pricing here would replace
        # an observed trade with a price from up to an hour later — the very
        # defect the entry zone exists to remove.
        observed = row.get("zone_fill_price")
        if observed is not None and float(observed) > 0:
            fill = float(observed)
            source = "zone_observed_last"
        elif row["ask"] is None:
            return None
        else:
            fill = float(row["ask"]) * (1 + slippage / 10000.0)
            source = "ask_plus_slippage"
        target_notional = float(row["target_notional"])
        quantity = int(target_notional // fill)
        if quantity <= 0:
            row["blocked_reason"] = "target_notional_below_one_share"
            return None
    else:
        # The loss-side mirror of the zone entry above: a stop crossing the
        # 60-second watcher saw fills at the price that was printed when the
        # line broke, not at the bid this pass sees up to half an hour later.
        observed = row.get("zone_fill_price")
        if observed is not None and float(observed) > 0:
            fill = float(observed)
            source = "stop_observed_last"
        elif row["bid"] is None:
            row["blocked_reason"] = "missing_exit_price"
            add_blocker(
                row,
                stage="exit_execution",
                reason="missing_exit_price",
                severity="execution_block",
            )
            return None
        else:
            fill = float(row["bid"]) * (1 - slippage / 10000.0)
            source = "bid_minus_slippage"
        open_position = ledger.open_positions.get(row["ticker"], {})
        open_quantity = int(float(open_position.get("quantity") or 0))
        quantity = _exit_quantity(open_quantity, row.get("exit_size_pct"))
        if quantity <= 0:
            row["blocked_reason"] = "invalid_exit_quantity"
            add_blocker(
                row,
                stage="exit_execution",
                reason="invalid_exit_quantity",
                severity="execution_block",
            )
            return None
        target_notional = round(float(quantity) * fill, 6)
    realized_pnl = None
    realized_return = None
    entry_fill_price = None
    entry_timestamp = None
    entry_trade_id = None
    max_price_during_hold = None
    exit_capture_ratio = None
    peak_return_during_hold = None
    exit_giveback_from_peak = None
    entry_date = row["trading_date"] if side == "BUY" else None
    if side == "SELL":
        open_position = ledger.open_positions.get(row["ticker"], {})
        entry_fill_price = _float_or_none(open_position.get("entry_price"))
        entry_timestamp = open_position.get("entry_timestamp")
        entry_trade_id = open_position.get("paper_trade_id")
        entry_date = open_position.get("entry_date")
        max_price_during_hold = _position_peak_price(open_position, fill)
        if entry_fill_price not in (None, 0) and quantity > 0:
            realized_pnl = round((fill - float(entry_fill_price)) * quantity, 6)
            realized_return = round(fill / float(entry_fill_price) - 1.0, 6)
            if max_price_during_hold not in (None, 0):
                peak_return_during_hold = round(float(max_price_during_hold) / float(entry_fill_price) - 1.0, 6)
        if max_price_during_hold not in (None, 0):
            exit_capture_ratio = round(fill / float(max_price_during_hold), 6)
            exit_giveback_from_peak = round(1.0 - exit_capture_ratio, 6)
    return {
        "paper_trade_id": str(uuid4()),
        "signal_ledger_id": row["signal_ledger_id"],
        "signal_id": row["signal_id"],
        "ticker": row["ticker"],
        "side": side,
        "entry_date": entry_date,
        "exit_date": row["trading_date"] if side == "SELL" else None,
        "timestamp": run_ts.isoformat(),
        "timestamp_bucket": row["timestamp_bucket"],
        "observation_bucket": row["observation_bucket"],
        "trade_judgment_bucket": row["trade_judgment_bucket"],
        "decision_timestamp": row["decision_timestamp"],
        "quote_refresh_interval": row["quote_refresh_interval"],
        "decision_refresh_interval": row["decision_refresh_interval"],
        "rank": row["rank"],
        "rank_overall": row["rank_overall"],
        "first_cluster_flag": row["first_cluster_flag"],
        "cluster_id": row["cluster_id"],
        "rank_bucket": row["rank_bucket"],
        "allocation_policy": row["allocation_policy"],
        "top3_equal_weight": row["top3_equal_weight"],
        "protocol_name": row["protocol_name"],
        "execution_tier": row["execution_tier"],
        "initial_position_pct": row["initial_position_pct"],
        "position_cap_pct": row["position_cap_pct"],
        "paper_account_notional": row["paper_account_notional"],
        "target_notional": round(target_notional, 6),
        "quantity": quantity,
        "entry_source": row.get("entry_source"),
        "entry_policy_origin": row.get("entry_policy_origin"),
        "starter_fraction": row.get("starter_fraction"),
        "committee_decision": row.get("committee_decision"),
        "committee_action": row.get("committee_action"),
        "deployment_class": row["deployment_class"],
        "deployment_block_reason": row["deployment_block_reason"],
        "legacy_extended_raw_signal_bridge": row["legacy_extended_raw_signal_bridge"],
        "shadow_only_probe": row["shadow_only_probe"],
        "selector_rank": row.get("selector_rank"),
        "raw_signal_source": row["raw_signal_source"],
        "grade": row["grade"],
        "score": row["score"],
        "entry_priority_score": row.get("entry_priority_score"),
        "short_horizon_score": row["short_horizon_score"],
        "short_horizon_state": row.get("short_horizon_state"),
        "short_horizon_components": row.get("short_horizon_components"),
        "opportunity_mode": row.get("opportunity_mode"),
        "opportunity_tier": row.get("opportunity_tier"),
        "world_model_context": row.get("world_model_context"),
        "active_factor_values": row.get("active_factor_values"),
        "tier_payload": row.get("tier_payload"),
        "unified_score_payload": row.get("unified_score_payload"),
        "entry_price": row["entry_price"],
        "stop_price": row["stop_price"],
        "liquidity_score": row["liquidity_score"],
        "entry_state": row["entry_state"],
        "daily_selected": row["daily_selected"],
        "initial_probe_eligible": row["initial_probe_eligible"],
        "followthrough_add_eligible": row["followthrough_add_eligible"],
        "phase12e_compatibility_flag": row["phase12e_compatibility_flag"],
        "candidate_window_selected_at": row.get("candidate_window_selected_at"),
        "candidate_window_age_days": row.get("candidate_window_age_days"),
        "candidate_window_review_days": row.get("candidate_window_review_days"),
        "candidate_window_is_new": row.get("candidate_window_is_new"),
        "candidate_window_expires_at": row.get("candidate_window_expires_at"),
        "candidate_window_tier": row.get("candidate_window_tier"),
        "stale_candidate": row.get("stale_candidate"),
        "universe_tier": row["universe_tier"],
        "core_layer": row["core_layer"],
        "top3_eligible": row["top3_eligible"],
        "actionable_eligible": row["actionable_eligible"],
        "paper_trade_eligible": row["paper_trade_eligible"],
        "watch_only": row["watch_only"],
        "bid": row["bid"],
        "ask": row["ask"],
        "quote_age_seconds": row["quote_age_seconds"],
        "last_quote_update": row["last_quote_update"],
        "last": row["last"],
        "mark": row["mark"],
        "spread_bps": row["spread_bps"],
        "slippage_bps": slippage,
        "simulated_fill_price": round(fill, 6),
        "fill_price_source": source,
        "paper_trade_created": True,
        "paper_account_lane": row.get("paper_account_lane"),
        "selector_policy": row.get("selector_policy"),
        "audit_action_type": row.get("audit_action_type"),
        "audit_final_action": FinalAction.PAPER_SELL.value if side == "SELL" else FinalAction.PAPER_BUY.value,
        "primary_blocker": row.get("primary_blocker"),
        "first_blocker": row.get("first_blocker"),
        "highest_severity_blocker": row.get("highest_severity_blocker"),
        "display_primary_blocker": row.get("display_primary_blocker"),
        "blocker_stack": row.get("blocker_stack") or [],
        "broker_order_routed": False,
        "execution_permissions": row.get("execution_permissions"),
        "decision_context": row.get("decision_context"),
        "setup_family_account_selected": row.get("setup_family_account_selected"),
        "setup_family": row.get("setup_family"),
        "setup_subtype": row.get("setup_subtype"),
        **selector_observation_metadata(row),
        "score_role": row.get("score_role"),
        "selector_alpha_status": row.get("selector_alpha_status"),
        "sector_bucket": row.get("sector_bucket"),
        "sector_flow_label": row.get("sector_flow_label"),
        "pre_start_selected_set_member": row.get("pre_start_selected_set_member"),
        "start_gate_status": row.get("start_gate_status"),
        "entry_selection_bypassed": row.get("entry_selection_bypassed"),
        "entry_selection_bypass_reason": row.get("entry_selection_bypass_reason"),
        "risk_off_paused": row.get("risk_off_paused"),
        "risk_off_override": row.get("risk_off_override"),
        "risk_off_state": row.get("risk_off_state"),
        "v2_decision_layer": row.get("v2_decision_layer"),
        "v2_finrobot_bridge_enabled": row.get("v2_finrobot_bridge_enabled"),
        "v2_finrobot_decision": row.get("v2_finrobot_decision"),
        "v2_finrobot_decision_reason": row.get("v2_finrobot_decision_reason"),
        "v2_finrobot_reasons": row.get("v2_finrobot_reasons") or [],
        "v2_finrobot_research_brief_path": row.get("v2_finrobot_research_brief_path"),
        "v2_finrobot_valuation_tier": row.get("v2_finrobot_valuation_tier"),
        "v2_finrobot_unresolved_gap_count": row.get("v2_finrobot_unresolved_gap_count"),
        "v3_tradingagents_status": row.get("v3_tradingagents_status"),
        "v3_decision_layer": row.get("v3_decision_layer"),
        "v3_tradingagents_decision": row.get("v3_tradingagents_decision"),
        "v3_tradingagents_decision_source": row.get("v3_tradingagents_decision_source"),
        "v3_tradingagents_judge_verdict": row.get("v3_tradingagents_judge_verdict"),
        "v3_tradingagents_judge_reason": row.get("v3_tradingagents_judge_reason"),
        "add_live_audit_bucket": row["add_live_audit_bucket"],
        "winner_add_overlay": row.get("winner_add_overlay"),
        "winner_add_current_return": row.get("winner_add_current_return"),
        "winner_add_current_notional": row.get("winner_add_current_notional"),
        "winner_add_gross_ceiling_pct": row.get("winner_add_gross_ceiling_pct"),
        "winner_add_position_cap_pct": row.get("winner_add_position_cap_pct"),
        "exit_trigger": row["exit_trigger"],
        "exit_reason": row["exit_reason"],
        "exit_size_pct": row["exit_size_pct"],
        "exit_decision": row["exit_decision"],
        "entry_fill_price": entry_fill_price,
        "entry_timestamp": entry_timestamp,
        "matched_entry_trade_id": entry_trade_id,
        "realized_pnl": realized_pnl,
        "realized_return": realized_return,
        "max_price_during_hold": None if max_price_during_hold is None else round(float(max_price_during_hold), 6),
        "exit_capture_ratio": exit_capture_ratio,
        "exit_giveback_from_peak": exit_giveback_from_peak,
        "peak_return_during_hold": peak_return_during_hold,
        **{field: row.get(field) for field in SETUP_MATURITY_TRADE_FIELDS},
    }


def _position_peak_price(open_position: dict[str, Any], exit_fill: float) -> float | None:
    candidates: list[float] = []
    for value in (
        open_position.get("peak_price"),
        open_position.get("highest_mark"),
        open_position.get("current_mark"),
        open_position.get("entry_price"),
        exit_fill,
    ):
        parsed = _float_or_none(value)
        if parsed is not None and parsed > 0:
            candidates.append(parsed)
    mark_path = open_position.get("mark_path")
    if isinstance(mark_path, list):
        for row in mark_path:
            if not isinstance(row, dict):
                continue
            for key in ("high", "close"):
                parsed = _float_or_none(row.get(key))
                if parsed is not None and parsed > 0:
                    candidates.append(parsed)
    return max(candidates) if candidates else None


def _apply_trade_to_ledger(trade: dict[str, Any], ledger: ShadowPositionLedger) -> None:
    ticker = str(trade.get("ticker") or "").upper()
    side = str(trade.get("side") or "")
    trading_date = str(trade.get("entry_date") or trade.get("exit_date") or "")
    key = _trade_key_from_trade(trade)
    ledger.trade_keys.add(key)
    if side == "BUY":
        ledger.opened_dates.add((trading_date, ticker))
        if ticker in ledger.open_positions:
            if trade.get("execution_tier") == "winner_add" and trade.get("winner_add_overlay") is True:
                open_position = ledger.open_positions[ticker]
                existing_qty = int(float(open_position.get("quantity") or 0))
                add_qty = int(float(trade.get("quantity") or 0))
                existing_entry = _float_or_none(open_position.get("entry_price")) or 0.0
                add_fill = _float_or_none(trade.get("simulated_fill_price")) or 0.0
                new_qty = existing_qty + add_qty
                if new_qty <= 0:
                    return
                weighted_entry = (
                    (existing_qty * existing_entry) + (add_qty * add_fill)
                ) / new_qty
                open_position["quantity"] = new_qty
                open_position["entry_price"] = round(weighted_entry, 6)
                open_position["target_notional"] = round(
                    new_qty * round(weighted_entry, 6),
                    6,
                )
                open_position["current_mark"] = add_fill
                open_position["peak_price"] = max(
                    _float_or_none(open_position.get("peak_price")) or add_fill,
                    add_fill,
                )
                open_position["winner_add_count"] = int(open_position.get("winner_add_count") or 0) + 1
                open_position.setdefault("winner_add_trade_ids", []).append(trade.get("paper_trade_id"))
                open_position.setdefault("mark_path", []).append(
                    {
                        "date": str(trade.get("timestamp") or ""),
                        "close": add_fill,
                        "source": "winner_add_fill",
                    }
                )
                return
            return
        ledger.open_positions[ticker] = {
            "ticker": ticker,
            "quantity": trade["quantity"],
            "entry_date": trading_date,
            "entry_price": trade["simulated_fill_price"],
            "entry_timestamp": trade.get("timestamp"),
            "stop_price": trade.get("stop_price"),
            "liquidity_score": trade.get("liquidity_score"),
            "entry_state": trade.get("entry_state"),
            "grade": trade.get("grade"),
            "score": trade.get("score"),
            "short_horizon_score": trade.get("short_horizon_score"),
            "rank": trade.get("rank"),
            "raw_signal_source": trade.get("raw_signal_source"),
            "position_cap_pct": trade["position_cap_pct"],
            "paper_account_notional": trade["paper_account_notional"],
            "target_notional": trade["target_notional"],
            "entry_priority_score": trade.get("entry_priority_score"),
            "entry_source": trade.get("entry_source"),
            "entry_policy_origin": trade.get("entry_policy_origin"),
            "starter_fraction": trade.get("starter_fraction"),
            **{field: trade.get(field) for field in SETUP_MATURITY_TRADE_FIELDS},
            "paper_trade_id": trade["paper_trade_id"],
            "mark_path": [
                {
                    "date": str(trade.get("timestamp") or ""),
                    "close": trade["simulated_fill_price"],
                    "source": "paper_entry_fill",
                }
            ],
            "current_mark": trade["simulated_fill_price"],
            "peak_price": trade["simulated_fill_price"],
            "max_favorable_excursion": 0.0,
            "max_drawdown": 0.0,
        }
    elif side == "SELL":
        ledger.closed_dates.add((trading_date, ticker))
        ledger.closed_trades.append(
            {"ticker": ticker, "exit_date": trading_date, "exit_trigger": str(trade.get("exit_trigger") or "")}
        )
        open_position = ledger.open_positions.get(ticker)
        if not open_position:
            return
        remaining_quantity = int(float(open_position.get("quantity") or 0)) - int(float(trade.get("quantity") or 0))
        if remaining_quantity <= 0:
            ledger.open_positions.pop(ticker, None)
            return
        open_position["quantity"] = remaining_quantity
        open_position["target_notional"] = round(
            remaining_quantity * float(open_position.get("entry_price") or 0.0),
            6,
        )
        trigger = str(trade.get("exit_trigger") or "")
        if trigger == "early_protection":
            open_position["early_protection_taken"] = True
            entry_price = _float_or_none(open_position.get("entry_price"))
            existing_stop = _float_or_none(open_position.get("stop_price"))
            if entry_price is not None:
                open_position["stop_price"] = max(existing_stop or 0.0, entry_price)
        if trigger == "profit_protection":
            open_position["profit_protection_taken"] = True
            entry_price = _float_or_none(open_position.get("entry_price"))
            existing_stop = _float_or_none(open_position.get("stop_price"))
            if entry_price is not None:
                open_position["stop_price"] = max(existing_stop or 0.0, entry_price)
        if trigger == "winner_floor_guard":
            open_position["winner_floor_taken"] = True


def _trade_key_from_row(
    row: dict[str, Any],
    *,
    side: str,
    trading_date: str,
    timestamp_bucket: str,
) -> tuple[str, str, str, str, str, str]:
    return (
        trading_date,
        timestamp_bucket,
        str(row.get("ticker") or "").upper(),
        str(row.get("protocol_name") or ""),
        side,
        _trade_key_action(side, row),
    )


def _trade_key_from_trade(trade: dict[str, Any]) -> tuple[str, str, str, str, str, str]:
    side = str(trade.get("side") or "")
    # SELL trades carry the *original* entry_date plus today's exit_date; the
    # decision-bucket key must use today's date (what _trade_key_from_row's
    # `trading_date` always is) or a SELL on any position not opened today
    # never matches its own stored key, defeating the dedupe guard entirely.
    trading_date = str((trade.get("exit_date") if side == "SELL" else trade.get("entry_date")) or "")
    return (
        trading_date,
        str(trade.get("timestamp_bucket") or trade.get("timestamp") or ""),
        str(trade.get("ticker") or "").upper(),
        str(trade.get("protocol_name") or ""),
        side,
        _trade_key_action(side, trade),
    )


def _trade_key_action(side: str, row: dict[str, Any]) -> str:
    if side == "BUY":
        return "add" if row.get("execution_tier") == "winner_add" else "initial"
    return "exit"


def _exit_quantity(open_quantity: int, exit_size_pct: Any) -> int:
    if open_quantity <= 0:
        return 0
    size = _float_or_none(exit_size_pct)
    if size is None or size <= 0 or size >= 1:
        return open_quantity
    return max(1, min(open_quantity, int(open_quantity * size)))


def _record_trade_judgments(trades: list[dict[str, Any]], ledger: ShadowPositionLedger) -> None:
    for trade in trades:
        trading_date = str(trade.get("entry_date") or trade.get("exit_date") or "")
        side = str(trade.get("side") or "")
        if side != "BUY":
            continue
        ledger.judgment_keys.add(
            (
                trading_date,
                str(trade.get("trade_judgment_bucket") or ""),
                str(trade.get("protocol_name") or ""),
                side,
            )
        )


def _recent_exit_date(
    ticker: str,
    trading_date: str,
    ledger: ShadowPositionLedger,
    cfg: ShadowLiveConfig,
) -> str | None:
    cooldown_days = int(cfg.reentry_cooldown_days or 0)
    if cooldown_days <= 0:
        return None
    try:
        current_date = date.fromisoformat(trading_date)
    except ValueError:
        return None
    latest_exit: tuple[int, str] | None = None
    for exit_date, exit_ticker in ledger.closed_dates:
        if exit_ticker != ticker:
            continue
        try:
            parsed_exit = date.fromisoformat(exit_date)
        except ValueError:
            continue
        day_gap = (current_date - parsed_exit).days
        if 0 <= day_gap <= cooldown_days and (latest_exit is None or day_gap < latest_exit[0]):
            latest_exit = (day_gap, exit_date)
    return latest_exit[1] if latest_exit is not None else None


def _post_stop_cooldown_active(ticker: str, trading_date: str, closed_trades: list[dict], days: int) -> bool:
    if days <= 0:
        return False
    for row in closed_trades:
        if str(row.get("ticker") or "").upper() != ticker.upper():
            continue
        if str(row.get("exit_trigger") or "") != "hard_stop":
            continue
        exit_date = str(row.get("exit_date") or "")
        if not exit_date or exit_date > trading_date:
            continue
        # ponytail: pandas business days approximate trading days (US holidays
        # ignored); switch to the replay calendar if a holiday-adjacent window
        # ever decides a promotion gate.
        elapsed = len(pd.bdate_range(exit_date, trading_date)) - 1
        if elapsed <= days:
            return True
    return False


def _diagnostic_bucket(rank: int) -> str:
    if rank == 1:
        return "TOP1"
    if rank <= 3:
        return "TOP3"
    if rank <= 5:
        return "TOP5"
    return "OUTSIDE_TOP5"


def _rank_bucket(rank: int) -> str:
    if rank >= 1:
        return f"RANK{rank}"
    return "RANK_UNKNOWN"


def _top3_equal_weight(rank: int) -> float:
    if rank <= 3:
        return round(1 / 3, 6)
    return 0.0


def _effective_slippage(cfg: ShadowLiveConfig) -> tuple[float, list[str]]:
    warnings: list[str] = []
    slippage = float(cfg.slippage_bps)
    if slippage < cfg.min_slippage_bps:
        slippage = float(cfg.min_slippage_bps)
        warnings.append("slippage_clamped")
    if slippage > cfg.max_slippage_bps:
        slippage = float(cfg.max_slippage_bps)
        warnings.append("slippage_clamped")
    return slippage, warnings


def _resolve_initial_probe_bridge(candidate: dict[str, Any], cfg: ShadowLiveConfig) -> dict[str, Any]:
    if not cfg.enable_daily_initial_probe_bridge:
        return {
            "initial_probe_eligible": False,
            "initial_probe_block_reason": candidate.get("initial_probe_block_reason"),
            "initial_position_pct": float(candidate.get("initial_position_pct") or cfg.initial_position_pct),
            "decision_stage": candidate.get("decision_stage"),
        }
    stage = str(
        candidate.get("decision_stage")
        or candidate.get("ticker_stage")
        or candidate.get("intraday_stage")
        or ""
    ).strip().lower()
    eligible = bool(candidate.get("initial_probe_eligible"))
    reason = candidate.get("initial_probe_block_reason")
    if eligible and stage == "extension":
        eligible = False
        reason = "intraday_extension_blocks_initial_probe"
    elif eligible and stage == "repair":
        eligible = False
        reason = "intraday_repair_blocks_initial_probe"
    elif (
        not eligible
        and cfg.initial_probe_rank_mode == "first_cluster"
        and reason == "rank_over_initial_probe_limit"
        and candidate.get("first_cluster_flag") is True
    ):
        eligible = True
        reason = None
    elif (
        not eligible
        and reason == "rank_over_initial_probe_limit"
        and _theme_cluster_pass(candidate, cfg)
    ):
        eligible = True
        reason = None
    return {
        "initial_probe_eligible": eligible,
        "initial_probe_block_reason": reason,
        "initial_position_pct": float(candidate.get("initial_position_pct") or cfg.initial_position_pct),
        "decision_stage": stage.upper() if stage else candidate.get("decision_stage"),
    }


def _is_extended_raw_signal_shadow_probe(candidate: dict[str, Any], execution_tier: Any, cfg: ShadowLiveConfig) -> bool:
    return bool(
        cfg.allow_extended_raw_signal_shadow_probe
        and execution_tier == "initial_probe"
        and candidate.get("initial_probe_eligible") is True
        and _is_phase12e_raw_signal(candidate)
        and str(candidate.get("universe_tier") or "").upper() == "EXTENDED"
        and int(candidate.get("rank") or candidate.get("final_rank") or 999999) <= 3
    )


def _resolve_deployment_class(
    candidate: dict[str, Any],
    bridge: dict[str, Any],
    cfg: ShadowLiveConfig,
    *,
    legacy_shadow_probe: bool,
) -> dict[str, Any]:
    explicit = str(candidate.get("deployment_class") or "").upper()
    if explicit in {"CORE_DEPLOYABLE", "EXTENDED_WATCH_ONLY"}:
        return {"deployment_class": explicit, "deployment_block_reason": candidate.get("deployment_block_reason")}
    if explicit == "EXTENDED_ALPHA_QUALIFIED" and cfg.enable_extended_alpha_qualified_tier:
        return {"deployment_class": explicit, "deployment_block_reason": candidate.get("deployment_block_reason")}
    if candidate.get("paper_trade_eligible", True) is True and candidate.get("watch_only") is not True:
        return {"deployment_class": "CORE_DEPLOYABLE", "deployment_block_reason": None}
    if legacy_shadow_probe:
        return {"deployment_class": "EXTENDED_ALPHA_QUALIFIED", "deployment_block_reason": None}
    if _is_extended_alpha_qualified(candidate, bridge, cfg):
        return {"deployment_class": "EXTENDED_ALPHA_QUALIFIED", "deployment_block_reason": None}
    return {"deployment_class": "EXTENDED_WATCH_ONLY", "deployment_block_reason": _extended_alpha_block_reason(candidate, bridge, cfg)}


def _is_extended_alpha_qualified(candidate: dict[str, Any], bridge: dict[str, Any], cfg: ShadowLiveConfig) -> bool:
    return bool(
        cfg.enable_extended_alpha_qualified_tier
        and str(candidate.get("universe_tier") or "").upper() == "EXTENDED"
        and _is_phase12e_raw_signal(candidate)
        and _execution_cluster_permission(candidate, cfg)
        and bool(candidate.get("daily_selected", candidate.get("daily_eligible", False)))
        and bool(candidate.get("daily_eligible", candidate.get("daily_selected", False)))
        and bridge["initial_probe_eligible"] is True
        and candidate.get("entry_price") is not None
        and candidate.get("stop_price") is not None
        and (_float_or_none(candidate.get("liquidity_score")) or 0.0) >= cfg.extended_alpha_liquidity_threshold
    )


def _extended_alpha_block_reason(candidate: dict[str, Any], bridge: dict[str, Any], cfg: ShadowLiveConfig) -> str:
    if str(candidate.get("universe_tier") or "").upper() != "EXTENDED":
        return "not_extended_alpha_candidate"
    if not _is_phase12e_raw_signal(candidate):
        return "extended_missing_phase12e_raw_signal"
    if not _execution_cluster_permission(candidate, cfg):
        return "extended_not_in_first_or_strong_theme_cluster"
    if not bool(candidate.get("daily_selected", candidate.get("daily_eligible", False))):
        return "extended_not_daily_selected"
    if not bool(candidate.get("daily_eligible", candidate.get("daily_selected", False))):
        return "extended_not_daily_eligible"
    if bridge["initial_probe_eligible"] is not True:
        return bridge.get("initial_probe_block_reason") or "extended_initial_probe_not_eligible"
    if candidate.get("entry_price") is None or candidate.get("stop_price") is None:
        return "extended_missing_entry_or_stop_price"
    liquidity = _float_or_none(candidate.get("liquidity_score"))
    if liquidity is None or liquidity < cfg.extended_alpha_liquidity_threshold:
        return "extended_liquidity_below_threshold"
    return "extended_watch_only"


def _is_phase12e_raw_signal(candidate: dict[str, Any]) -> bool:
    return str(candidate.get("raw_signal_source") or "") in {"phase12e_raw_signal", "phase12e"}


def _theme_cluster_pass(candidate: dict[str, Any], cfg: ShadowLiveConfig) -> bool:
    explicit = candidate.get("theme_cluster_pass")
    if explicit is not None:
        return bool(explicit)
    score = _float_or_none(candidate.get("theme_cluster_score"))
    return score is not None and score >= float(cfg.strong_theme_cluster_score_threshold)


def _execution_cluster_permission(candidate: dict[str, Any], cfg: ShadowLiveConfig) -> bool:
    return bool(
        (cfg.initial_probe_rank_mode == "first_cluster" and candidate.get("first_cluster_flag") is True)
        or _theme_cluster_pass(candidate, cfg)
    )


def _deployment_initial_position_pct(
    candidate: dict[str, Any],
    bridge: dict[str, Any],
    deployment: dict[str, Any],
    cfg: ShadowLiveConfig,
) -> float:
    if deployment["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED":
        cap = float(cfg.extended_position_cap_pct)
        base = float(cfg.extended_alpha_initial_position_pct)
    else:
        cap = float(cfg.core_position_cap_pct)
        base = float(cfg.initial_position_pct)
    # Replay-only entry-risk sizing override. When present, it replaces the base
    # position pct but is always clamped into [0, deployment cap] so a challenger
    # can only ever size DOWN relative to the live profile, never above its cap.
    override = _float_or_none(candidate.get("entry_risk_position_pct"))
    size = base if override is None else override
    # A policy starter is a deliberately smaller bet than the committee's own
    # entries, and this is the first point at which "smaller than what" has an
    # answer: the deployment class was resolved one line ago. Upstream can only
    # carry the fraction — core 20% x 0.25 = 5% of NAV, extended 15% x 0.25 =
    # 3.75%. A pct computed before the class is known is a guess at which of the
    # two applies, and the row filled at the other one.
    fraction = _float_or_none(candidate.get("starter_fraction"))
    if fraction is not None and str(candidate.get("entry_policy_origin") or "") == "POLICY_STARTER":
        size *= fraction
    return max(0.0, min(cap, size))


def _timestamp_bucket(value: datetime, minutes: int) -> str:
    minute = (value.minute // minutes) * minutes
    bucket = value.replace(minute=minute, second=0, microsecond=0)
    return bucket.isoformat()


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
