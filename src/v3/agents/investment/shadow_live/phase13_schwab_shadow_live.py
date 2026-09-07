#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from typing import Any
from zoneinfo import ZoneInfo

_ROOT = Path(__file__).resolve().parents[5]

from v3.config_env import load_dotenv_if_present  # noqa: E402

load_dotenv_if_present(_ROOT / ".env")

from v3.agents.investment.shadow_live.forward_outcome_tracker import (  # noqa: E402
    compute_forward_outcomes,
)
from v3.agents.investment.shadow_live.daily_shadow_report import (  # noqa: E402
    refresh_daily_health_metrics,
)
from v3.agents.investment.exit_engine import ExitEngine, ExitEngineConfig, ExitPosition  # noqa: E402
from v3.agents.investment.shadow_live.paper_execution_simulator import (  # noqa: E402
    ShadowLiveConfig,
    simulate_shadow_run,
)
from v3.agents.investment.shadow_live.execution_gate import (  # noqa: E402
    DEFAULT_PORTFOLIO_EXECUTION_GATE,
    ExecutionGateState,
    PortfolioExecutionGate,
    apply_portfolio_execution_gate,
    record_execution_gate_blocks,
)
from v3.agents.investment.shadow_live.lester_engine_profile import (  # noqa: E402
    LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
    LESTER_ENGINE_TIME_STOP_DAYS,
    lester_engine_profile_payload,
    lester_execution_gate,
    lester_shadow_live_config,
)
from v3.agents.investment.shadow_live.realtime_signal_logger import (  # noqa: E402
    append_csv,
    append_jsonl,
    write_json,
)
from v3.agents.investment.shadow_live.risk_off_signal import compute_risk_off_state  # noqa: E402
from v3.agents.investment.shadow_live.atr_proxy_summary import (  # noqa: E402
    summarize_atr_proxy_challenger,
)
from v3.agents.investment.shadow_live.pp_conditioned_summary import (  # noqa: E402
    summarize_pp_conditioned_challenger,
)
from v3.agents.investment.shadow_live.schwab_market_data import (  # noqa: E402
    MarketDataQuote,
    SchwabMarketDataAdapter,
    ensure_market_data_only,
    normalize_quotes,
)
from v3.agents.investment.shadow_live.shadow_position_ledger import (  # noqa: E402
    load_position_ledger,
    save_position_ledger,
)
from v3.agents.investment.shadow_live.trade_email_notification import (  # noqa: E402
    ShadowTradeEmailNotifier,
)
from v3.agents.investment.lester_v2_finrobot_decision import (  # noqa: E402
    apply_v2_finrobot_decision_bridge,
)
from v3.agents.investment.lester_v1_audit_schema import (  # noqa: E402
    ActionType,
    AuditPermissionError,
    BlockerSeverity,
    FinalAction,
    add_blocker,
    apply_blocker_fields,
    assert_selector_artifact_asof_safe,
    build_decision_context,
    build_lester_v1_execution_permissions,
    compute_file_sha256,
    derive_action_type,
    is_risk_reducing_action,
    require_lester_v1_permission,
    resolve_primary_blocker,
    stable_hash,
    summarize_blockers,
    write_shadow_signal_ledger_row,
)

DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13"
DEFAULT_SETUP_MATURITY_ARTIFACT = _ROOT / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json"
QUOTE_CACHE_NAME = "shadow_quote_cache.json"
COMPLETION_VERDICT = "SHADOW_LIVE_READY_FOR_30D_OBSERVATION"
OVERLAP_BLOCKED_VERDICT = "SHADOW_LIVE_OVERLAP_BLOCKED"
RUN_LOCK_NAME = ".phase13_snapshot.lock"
STALE_RUN_LOCK_SECONDS = 30 * 60
DEFAULT_ATR_PROXY_CHALLENGER = "observe"
DEFAULT_PP_CONDITIONED_CHALLENGER = "off"  # retired 2026-06-30: pro-cyclical, not promotable
DEFAULT_V2_FINROBOT_RESEARCH_BRIEF_DIR = _ROOT / "runtime" / "research_evidence" / "briefs"
BUYDAY_ENTRY_ENGINE_MODES = {"vwap_only", "orb_vwap", "vwap_soft"}
VWAP_SOFT_TOLERANCE_PCT = 0.003
SIGNAL_LEDGER_REQUIRED_FIELDS = [
    "timestamp",
    "ticker",
    "signal_state",
    "rank",
    "bid",
    "ask",
    "quote_time",
    "freshness_seconds",
]
SIGNAL_LEDGER_QUOTE_FIELDS = {"bid", "ask", "quote_time", "freshness_seconds"}
SIGNAL_LEDGER_QUOTE_BLOCKERS = {
    "missing_quote",
    "missing_exit_quote",
    "missing_bid_ask",
    "missing_exit_bid_ask",
    "missing_quote_time",
    "missing_exit_quote_time",
    "stale_quote",
    "stale_exit_quote",
    "after_hours_stale_quote",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one Phase 13 shadow-live snapshot.")
    parser.add_argument("--candidates-json", required=True)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--cadence", default="30m")
    parser.add_argument("--buyday-entry-engine", choices=("off", "vwap_only", "orb_vwap", "vwap_soft"), default=LESTER_ENGINE_BUYDAY_ENTRY_ENGINE)
    parser.add_argument(
        "--atr-proxy-challenger",
        choices=("off", "observe"),
        default=DEFAULT_ATR_PROXY_CHALLENGER,
        help="Observation-only ATR proxy exit challenger; never materializes SELL/trim candidates.",
    )
    parser.add_argument(
        "--pp-conditioned-challenger",
        choices=("off", "observe"),
        default=DEFAULT_PP_CONDITIONED_CHALLENGER,
        help=(
            "Observation-only profit-protection conditioned exit challenger; records "
            "pp_conditioned_* evidence and never changes the ExitDecision."
        ),
    )
    parser.add_argument(
        "--v2-finrobot-decision-bridge",
        choices=("off", "paper"),
        default=os.getenv("MYPEICE_V2_FINROBOT_DECISION_BRIDGE", "off"),
        help="Opt-in Lester V2 FinRobot research bridge for paper decision gating.",
    )
    parser.add_argument(
        "--v2-research-brief-dir",
        default=str(DEFAULT_V2_FINROBOT_RESEARCH_BRIEF_DIR),
        help="Directory containing {TICKER}_research_brief.json for the V2 FinRobot bridge.",
    )
    parser.add_argument("--setup-maturity-artifact", default=str(DEFAULT_SETUP_MATURITY_ARTIFACT))
    parser.add_argument("--disable-execution-gate", action="store_true")
    args = parser.parse_args()

    candidates = json.loads(Path(args.candidates_json).read_text(encoding="utf-8"))
    from v3.agents.investment.brokers.schwab import SchwabBrokerClient

    schwab_client = SchwabBrokerClient(profile="market_data")
    result = run_phase13_snapshot(
        candidates=candidates,
        market_data_client=SchwabMarketDataAdapter(schwab_client),
        output_dir=args.output_dir,
        config=lester_shadow_live_config() if args.cadence == "30m" else ShadowLiveConfig(
            cadence=args.cadence,
            initial_probe_rank_mode="first_cluster",
            allow_extended_raw_signal_shadow_probe=False,
        ),
        execution_gate=None if args.disable_execution_gate else lester_execution_gate(),
        time_stop_days=LESTER_ENGINE_TIME_STOP_DAYS,
        buyday_entry_engine=None if args.buyday_entry_engine == "off" else args.buyday_entry_engine,
        atr_proxy_challenger=args.atr_proxy_challenger,
        pp_conditioned_challenger=args.pp_conditioned_challenger,
        v2_finrobot_decision_bridge=args.v2_finrobot_decision_bridge,
        v2_research_brief_dir=args.v2_research_brief_dir,
        setup_maturity_artifact_path=args.setup_maturity_artifact,
    )
    print(json.dumps(result, indent=2, default=str))


def run_phase13_snapshot(
    *,
    candidates: list[dict[str, Any]],
    market_data_client: Any,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    run_timestamp: datetime | None = None,
    config: ShadowLiveConfig | None = None,
    execution_gate: PortfolioExecutionGate | None = DEFAULT_PORTFOLIO_EXECUTION_GATE,
    trade_email_notifier: Any | None = None,
    time_stop_days: int | None = None,
    risk_off_state: dict[str, Any] | None = None,
    buyday_entry_engine: str | None = None,
    buyday_entry_histories: dict[str, list[dict[str, Any]]] | None = None,
    setup_maturity_artifact_path: str | Path | None = DEFAULT_SETUP_MATURITY_ARTIFACT,
    exit_benchmark_path: list[dict[str, Any]] | None = None,
    exit_events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    atr_proxy_challenger: str = DEFAULT_ATR_PROXY_CHALLENGER,
    pp_conditioned_challenger: str = DEFAULT_PP_CONDITIONED_CHALLENGER,
    v2_finrobot_decision_bridge: str = "off",
    v2_research_brief_dir: str | Path = DEFAULT_V2_FINROBOT_RESEARCH_BRIEF_DIR,
    scheduled_for: datetime | None = None,
    trigger_source: str = "direct",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    run_ts = _utc(run_timestamp or datetime.now(timezone.utc))
    lock_path = _acquire_run_lock(out, run_ts=run_ts)
    if lock_path is None:
        return _overlap_blocked_result(
            output_dir=out,
            run_timestamp=run_ts,
            scheduled_for=scheduled_for,
            trigger_source=trigger_source,
        )
    try:
        return _run_phase13_snapshot_unlocked(
            candidates=candidates,
            market_data_client=market_data_client,
            output_dir=out,
            run_timestamp=run_ts,
            config=config,
            execution_gate=execution_gate,
            trade_email_notifier=trade_email_notifier,
            time_stop_days=time_stop_days,
            risk_off_state=risk_off_state,
            buyday_entry_engine=buyday_entry_engine,
            buyday_entry_histories=buyday_entry_histories,
            setup_maturity_artifact_path=setup_maturity_artifact_path,
        exit_benchmark_path=exit_benchmark_path,
        exit_events_by_ticker=exit_events_by_ticker,
        atr_proxy_challenger=atr_proxy_challenger,
        pp_conditioned_challenger=pp_conditioned_challenger,
        v2_finrobot_decision_bridge=v2_finrobot_decision_bridge,
        v2_research_brief_dir=v2_research_brief_dir,
        scheduled_for=scheduled_for,
        trigger_source=trigger_source,
    )
    finally:
        _release_run_lock(lock_path)


def _run_phase13_snapshot_unlocked(
    *,
    candidates: list[dict[str, Any]],
    market_data_client: Any,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    run_timestamp: datetime | None = None,
    config: ShadowLiveConfig | None = None,
    execution_gate: PortfolioExecutionGate | None = DEFAULT_PORTFOLIO_EXECUTION_GATE,
    trade_email_notifier: Any | None = None,
    time_stop_days: int | None = None,
    risk_off_state: dict[str, Any] | None = None,
    buyday_entry_engine: str | None = None,
    buyday_entry_histories: dict[str, list[dict[str, Any]]] | None = None,
    setup_maturity_artifact_path: str | Path | None = DEFAULT_SETUP_MATURITY_ARTIFACT,
    exit_benchmark_path: list[dict[str, Any]] | None = None,
    exit_events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    atr_proxy_challenger: str = DEFAULT_ATR_PROXY_CHALLENGER,
    pp_conditioned_challenger: str = DEFAULT_PP_CONDITIONED_CHALLENGER,
    v2_finrobot_decision_bridge: str = "off",
    v2_research_brief_dir: str | Path = DEFAULT_V2_FINROBOT_RESEARCH_BRIEF_DIR,
    scheduled_for: datetime | None = None,
    trigger_source: str = "direct",
) -> dict[str, Any]:
    ensure_market_data_only(market_data_client)
    started_monotonic = perf_counter()
    cfg = normalize_shadow_live_config(config or ShadowLiveConfig())
    run_ts = _utc(run_timestamp or datetime.now(timezone.utc))
    out = Path(output_dir)
    execution_permissions = build_lester_v1_execution_permissions(cfg=cfg)
    ledger_path = out / "shadow_positions.json"
    ledger = load_position_ledger(ledger_path)
    tickers = sorted(
        {
            str(row.get("ticker") or "").upper()
            for row in candidates
            if row.get("ticker")
        }
        | set(ledger.open_positions)
    )
    raw_quotes = market_data_client.get_quotes(tickers)
    fresh_quotes = normalize_quotes(raw_quotes, now=run_ts)
    cached_quotes = load_phase13_quote_cache(out, now=run_ts)
    quotes = _freshest_quotes(cached_quotes, fresh_quotes)
    if fresh_quotes:
        write_phase13_quote_cache(
            out,
            quotes,
            run_timestamp=run_ts,
            config=cfg,
        )
    require_lester_v1_permission(
        execution_permissions,
        "allow_shadow_position_mutation",
        "shadow_position_mark_update",
    )
    _update_open_position_mark_paths(
        ledger=ledger,
        quotes=quotes,
        run_timestamp=run_ts,
        config=cfg,
    )
    setup_maturity_context = _load_setup_maturity_trade_context(setup_maturity_artifact_path)
    candidates = _annotate_candidates_with_setup_maturity(candidates, setup_maturity_context)
    run_input_manifest = _build_lester_v1_run_input_manifest(
        output_dir=out,
        run_timestamp=run_ts,
        config=cfg,
        quotes=quotes,
    )
    decision_context = build_decision_context(
        decision_ts=run_ts,
        selector_artifact_path=run_input_manifest["selector_artifact"]["path"],
        selector_artifact_generated_at=run_input_manifest["selector_artifact"]["asof"],
        quotes_asof=run_input_manifest["quote_snapshot"]["asof"],
        asof_guard_passed=True,
        replay_override_enabled=bool(run_input_manifest["replay_override"]["enabled"]),
        replay_override_reason=run_input_manifest["replay_override"]["reason"],
    )
    decision_context["run_input_manifest_hash"] = run_input_manifest["manifest_hash"]
    candidates = _prepare_lester_v1_audit_rows(
        candidates,
        run_timestamp=run_ts,
        execution_permissions=execution_permissions,
        decision_context=decision_context,
    )
    candidates = _apply_setup_maturity_soft_block(
        candidates,
        artifact_meta=setup_maturity_context.get("_artifact"),
        run_date=run_ts.date(),
    )
    candidates = _annotate_intraday_market_confirmation(
        candidates,
        quotes=quotes,
        market_data_client=market_data_client,
        run_timestamp=run_ts,
    )
    candidates = _apply_open_price_entry_filter(candidates, quotes=quotes)
    buyday_entry_stats = None
    if buyday_entry_engine:
        histories = buyday_entry_histories
        if histories is None:
            histories = _load_live_buyday_entry_histories(candidates, market_data_client)
        candidates, buyday_entry_stats = _apply_live_buyday_entry_engine(
            candidates,
            run_timestamp=run_ts,
            histories=histories,
            mode=buyday_entry_engine,
        )
    v2_finrobot_decision_report = None
    if v2_finrobot_decision_bridge != "off":
        candidates, v2_finrobot_decision_report = apply_v2_finrobot_decision_bridge(
            candidates,
            research_brief_dir=v2_research_brief_dir,
            as_of=run_ts.isoformat(),
            mode=v2_finrobot_decision_bridge,
        )
    candidates, risk_off_regime = _apply_risk_off_entry_pause(
        candidates,
        cfg=cfg,
        run_timestamp=run_ts,
        state=risk_off_state,
        override_active=_risk_off_override_active(out),
        cache_dir=out,
    )
    cfg, execution_gate = _risk_adjusted_execution_controls(
        cfg=cfg,
        execution_gate=execution_gate,
        risk_off_regime=risk_off_regime,
    )
    exit_candidates, exit_reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes=quotes,
        run_timestamp=run_ts,
        max_quote_age_seconds=cfg.max_quote_age_seconds,
        time_stop_days=time_stop_days,
        benchmark_path=exit_benchmark_path if exit_benchmark_path is not None else _exit_benchmark_path(market_data_client, cfg),
        events_by_ticker=_merge_exit_events(
            ledger.open_positions,
            risk_off_regime=risk_off_regime,
            provided=exit_events_by_ticker,
        ),
        atr_proxy_enabled=atr_proxy_challenger == "observe",
        profit_protection_conditioned_enabled=pp_conditioned_challenger == "observe",
    )
    gate_state = ExecutionGateState(
        daily_new_buys=_daily_new_buy_counts_from_trade_ledger(
            out / "shadow_paper_trades.jsonl",
            as_of=run_ts,
        )
    )
    gated_candidates, gate_blocks = apply_portfolio_execution_gate(
        candidates,
        quotes=quotes,
        ledger=ledger,
        config=cfg,
        gate=execution_gate,
        gate_state=gate_state,
        run_timestamp=run_ts,
    )
    gate_block_signal_rows = _portfolio_gate_block_signal_rows(
        gate_blocks,
        quotes=quotes,
        execution_permissions=execution_permissions,
        decision_context=decision_context,
        run_timestamp=run_ts,
    )
    result = simulate_shadow_run(
        [*exit_candidates, *gated_candidates],
        quotes,
        run_timestamp=run_ts,
        ledger=ledger,
        config=cfg,
    )
    result.signal_rows = _finalize_lester_v1_signal_rows(
        result.signal_rows,
        execution_permissions=execution_permissions,
        decision_context=decision_context,
    )
    result.signal_rows.extend(gate_block_signal_rows)
    result.signal_rows.extend(
        _exit_review_audit_signal_rows(
            exit_reviews,
            run_timestamp=run_ts,
            execution_permissions=execution_permissions,
            decision_context=decision_context,
        )
    )
    result.paper_trades = _finalize_lester_v1_trade_rows(
        result.paper_trades,
        execution_permissions=execution_permissions,
        decision_context=decision_context,
    )
    record_execution_gate_blocks(gate_blocks, gate_state)
    outcomes = compute_forward_outcomes(result.paper_trades, {}, as_of=run_ts.date())
    result.daily_report["realized_forward_1d_count"] = sum(
        1 for row in outcomes if row.get("forward_1d_state") == "REALIZED"
    )
    result.daily_report["pending_forward_3d_count"] = sum(
        1 for row in outcomes if str(row.get("forward_3d_state") or "").startswith("PENDING")
    )
    result.daily_report = refresh_daily_health_metrics(
        result.daily_report,
        signal_rows=result.signal_rows,
        forward_outcomes=outcomes,
        bridge_report=_latest_bridge_report(),
    )

    signal_ledger_path = out / "shadow_signal_ledger.jsonl"
    _assert_shadow_signal_ledger_rows(result.signal_rows, signal_ledger_path)
    for row in result.signal_rows:
        write_shadow_signal_ledger_row(row, signal_ledger_path)
    if result.paper_trades:
        require_lester_v1_permission(
            execution_permissions,
            "allow_paper_trade_creation",
            "shadow_paper_trades",
        )
    append_jsonl(out / "shadow_paper_trades.jsonl", result.paper_trades)
    append_csv(
        out / "shadow_paper_trades.csv",
        result.paper_trades,
        fieldnames=[
            "paper_trade_id",
            "signal_ledger_id",
            "timestamp",
            "ticker",
            "side",
            "timestamp_bucket",
            "observation_bucket",
            "trade_judgment_bucket",
            "decision_timestamp",
            "rank",
            "rank_bucket",
            "allocation_policy",
            "top3_equal_weight",
            "protocol_name",
            "deployment_class",
            "deployment_block_reason",
            "legacy_extended_raw_signal_bridge",
            "execution_tier",
            "initial_position_pct",
            "position_cap_pct",
            "paper_account_notional",
            "target_notional",
            "quantity",
            "shadow_only_probe",
            "raw_signal_source",
            "daily_selected",
            "initial_probe_eligible",
            "followthrough_add_eligible",
            "phase12e_compatibility_flag",
            "universe_tier",
            "core_layer",
            "top3_eligible",
            "actionable_eligible",
            "paper_trade_eligible",
            "watch_only",
            "bid",
            "ask",
            "quote_age_seconds",
            "last_quote_update",
            "last",
            "mark",
            "spread_bps",
            "slippage_bps",
            "simulated_fill_price",
            "fill_price_source",
            "entry_fill_price",
            "entry_timestamp",
            "matched_entry_trade_id",
            "realized_pnl",
            "realized_return",
            "max_price_during_hold",
            "exit_capture_ratio",
            "exit_giveback_from_peak",
            "peak_return_during_hold",
            "exit_trigger",
            "exit_reason",
            "exit_size_pct",
            "add_live_audit_bucket",
            "risk_off_paused",
            "risk_off_override",
            "setup_maturity_label",
            "setup_maturity_stage",
            "setup_maturity_reasons",
            "setup_maturity_observation_available",
            "v2_decision_layer",
            "v2_finrobot_bridge_enabled",
            "v2_finrobot_decision",
            "v2_finrobot_decision_reason",
            "v2_finrobot_valuation_tier",
            "v2_finrobot_unresolved_gap_count",
            "v2_finrobot_research_brief_path",
            "v3_tradingagents_status",
            "v3_decision_layer",
            "v3_tradingagents_decision",
            "v3_tradingagents_decision_source",
            "v3_tradingagents_judge_verdict",
            "v3_tradingagents_judge_reason",
        ],
    )
    result.daily_report["shadow_positions"] = result.ledger.open_positions
    result.daily_report["execution_permissions"] = execution_permissions
    result.daily_report["decision_context"] = decision_context
    result.daily_report["run_input_manifest"] = run_input_manifest
    result.daily_report["run_input_manifest_hash"] = run_input_manifest["manifest_hash"]
    result.daily_report["orders_since_yesterday"] = _orders_since_yesterday(
        out / "shadow_paper_trades.jsonl",
        as_of=run_ts,
    )
    result.daily_report["closed_tickers_in_cooldown"] = [
        {"exit_date": exit_date, "ticker": ticker}
        for exit_date, ticker in sorted(result.ledger.closed_dates)
        if _within_reentry_cooldown(exit_date, run_ts, cfg.reentry_cooldown_days)
    ]
    result.daily_report["exit_engine_open_position_reviews"] = exit_reviews
    result.daily_report["atr_proxy_challenger"] = atr_proxy_challenger
    result.daily_report["atr_proxy_observation_only"] = True
    result.daily_report["atr_proxy_challenger_summary"] = summarize_atr_proxy_challenger(
        exit_reviews,
        execution_mode=atr_proxy_challenger,
    )
    result.daily_report["pp_conditioned_challenger"] = pp_conditioned_challenger
    result.daily_report["pp_conditioned_observation_only"] = True
    if pp_conditioned_challenger == "observe":
        result.daily_report["pp_conditioned_challenger_summary"] = summarize_pp_conditioned_challenger(
            exit_reviews,
            execution_mode=pp_conditioned_challenger,
        )
    else:
        # Retired comparison arm stays visible in the report instead of vanishing.
        result.daily_report["pp_conditioned_challenger_summary"] = {
            "status": "retired_not_promotable",
            "verdict_date": "2026-06-30",
            "reason": "Pro-cyclical leverage: amplified drawdown-window losses in the exit-policy A/B; not promotable.",
        }
    result.daily_report["risk_off_regime"] = risk_off_regime
    result.daily_report["lester_engine_profile"] = lester_engine_profile_payload()
    result.daily_report["setup_maturity_artifact"] = setup_maturity_context.get("_artifact")
    result.daily_report["setup_maturity_trade_label_counts"] = _setup_maturity_trade_label_counts(result.paper_trades)
    result.daily_report["stage4_decline_entry_blocked_count"] = sum(
        1
        for row in candidates
        if str(row.get("initial_probe_block_reason") or "").strip() == "stage_4_decline_at_entry"
    )
    result.daily_report["insufficient_data_entry_blocked_count"] = sum(
        1
        for row in candidates
        if str(row.get("initial_probe_block_reason") or "").strip() == "insufficient_price_history_at_entry"
    )
    result.daily_report["setup_maturity_observation_only"] = True
    result.daily_report["setup_maturity_selector_gate_enabled"] = False
    if buyday_entry_stats is not None:
        result.daily_report["buyday_entry_engine"] = buyday_entry_engine
        result.daily_report["buyday_entry_engine_confirmed"] = buyday_entry_stats["confirmed"]
        result.daily_report["buyday_entry_engine_blocked"] = buyday_entry_stats["blocked"]
        result.daily_report["buyday_entry_engine_unavailable"] = buyday_entry_stats["unavailable"]
    result.daily_report["v2_finrobot_decision_bridge"] = (
        v2_finrobot_decision_report
        if v2_finrobot_decision_report is not None
        else {"mode": "off", "v2_decision_chain_enabled": False, "annotation_only": True}
    )
    write_json(out / "v2_finrobot_decision_bridge.json", result.daily_report["v2_finrobot_decision_bridge"])
    result.daily_report["execution_gate"] = gate_state.to_dict()
    result.daily_report["blocker_attribution"] = _build_blocker_attribution(
        signal_rows=result.signal_rows,
        gate_blocks=gate_blocks,
    )
    result.daily_report["blocker_summary"] = summarize_blockers(result.signal_rows)
    finished_ts = datetime.now(timezone.utc)
    result.daily_report["run_metadata"] = {
        "run_id": run_ts.isoformat(),
        "trigger_source": str(trigger_source or "direct"),
        "scheduled_for": _utc(scheduled_for).isoformat() if scheduled_for is not None else None,
        "started_at": run_ts.isoformat(),
        "finished_at": finished_ts.isoformat(),
        "duration_seconds": round(max(0.0, perf_counter() - started_monotonic), 6),
        "overlap_blocked": False,
        "quote_tickers": sorted(quotes),
        "candidate_count": len(candidates),
        "signal_row_count": len(result.signal_rows),
        "paper_trade_count": len(result.paper_trades),
    }
    notifier = trade_email_notifier if trade_email_notifier is not None else ShadowTradeEmailNotifier()
    result.daily_report["trade_email_notifications"] = notifier.send_trade_notifications(
        result.paper_trades,
        run_timestamp=run_ts,
        daily_report=result.daily_report,
    )
    audit_events = _build_shadow_run_events(
        run_id=run_ts.isoformat(),
        run_timestamp=run_ts,
        quotes=quotes,
        candidates=candidates,
        gate_blocks=gate_blocks,
        exit_reviews=exit_reviews,
        paper_trades=result.paper_trades,
        ledger=result.ledger,
        daily_report=result.daily_report,
    )
    event_log_path = out / "shadow_run_events.jsonl"
    append_jsonl(event_log_path, audit_events)
    result.daily_report["audit_event_log"] = {
        "path": str(event_log_path),
        "event_count": len(audit_events),
    }
    append_jsonl(out / "shadow_forward_outcomes.jsonl", outcomes)
    require_lester_v1_permission(
        execution_permissions,
        "allow_shadow_position_mutation",
        "shadow_position_ledger_save",
    )
    save_position_ledger(ledger_path, result.ledger)
    write_json(out / "shadow_daily_report.json", result.daily_report)
    return {
        "completion_verdict": COMPLETION_VERDICT,
        "output_dir": str(out),
        "quote_tickers": sorted(quotes),
        "event_count": len(audit_events),
        "daily_report": result.daily_report,
    }


def _acquire_run_lock(output_dir: Path, *, run_ts: datetime) -> Path | None:
    lock_path = output_dir / RUN_LOCK_NAME
    payload = {
        "run_id": run_ts.isoformat(),
        "pid": os.getpid(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age_seconds = datetime.now(timezone.utc).timestamp() - lock_path.stat().st_mtime
            if age_seconds <= STALE_RUN_LOCK_SECONDS:
                return None
            lock_path.unlink(missing_ok=True)
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
    return lock_path


def _release_run_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def _assert_shadow_signal_ledger_rows(
    rows: list[dict[str, Any]],
    signal_ledger_path: Path | None = None,
) -> None:
    missing_cells = []
    for idx, row in enumerate(rows):
        missing_fields = [
            field
            for field in SIGNAL_LEDGER_REQUIRED_FIELDS
            if row.get(field) in (None, "")
            and not _signal_ledger_allows_missing_quote_field(row, field)
        ]
        if missing_fields:
            missing_cells.append((idx, row.get("ticker"), row.get("run_id"), missing_fields))
    if not missing_cells:
        return
    target = signal_ledger_path or "<shadow_signal_ledger.jsonl>"
    raise RuntimeError(
        f"signal ledger completeness check failed before writing {target}: {len(missing_cells)} rows missing required fields: "
        f"{missing_cells[:3]}"
    )


def _signal_ledger_allows_missing_quote_field(row: dict[str, Any], field: str) -> bool:
    if field not in SIGNAL_LEDGER_QUOTE_FIELDS:
        return False
    reasons = {str(row.get("blocked_reason") or "")}
    reasons.update(
        str(blocker.get("reason") or "")
        for blocker in row.get("blocker_stack") or []
        if isinstance(blocker, dict)
    )
    return bool(reasons & SIGNAL_LEDGER_QUOTE_BLOCKERS)


def _overlap_blocked_result(
    *,
    output_dir: Path,
    run_timestamp: datetime,
    scheduled_for: datetime | None,
    trigger_source: str,
) -> dict[str, Any]:
    daily_report = {
        "daily_verdict": OVERLAP_BLOCKED_VERDICT,
        "paper_trades_opened": 0,
        "paper_trades_closed": 0,
        "orders_since_yesterday": [],
        "trade_email_notifications": [],
        "run_metadata": {
            "run_id": run_timestamp.isoformat(),
            "trigger_source": str(trigger_source or "direct"),
            "scheduled_for": _utc(scheduled_for).isoformat() if scheduled_for is not None else None,
            "started_at": run_timestamp.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duration_seconds": 0.0,
            "overlap_blocked": True,
            "quote_tickers": [],
            "candidate_count": 0,
            "signal_row_count": 0,
            "paper_trade_count": 0,
        },
    }
    return {
        "completion_verdict": OVERLAP_BLOCKED_VERDICT,
        "output_dir": str(output_dir),
        "quote_tickers": [],
        "event_count": 0,
        "daily_report": daily_report,
    }


def _build_lester_v1_run_input_manifest(
    *,
    output_dir: Path,
    run_timestamp: datetime,
    config: ShadowLiveConfig,
    quotes: dict[str, MarketDataQuote],
) -> dict[str, Any]:
    selector_path = output_dir / "latest_daily_selector_artifact.json"
    universe_path = _ROOT / "runtime" / "universe" / "current_universe.json"
    replay_override_enabled = os.getenv("LESTER_V1_REPLAY_OVERRIDE", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    replay_override_reason = os.getenv("LESTER_V1_REPLAY_OVERRIDE_REASON") or None
    selector_meta = _artifact_manifest_entry(selector_path)
    universe_meta = _artifact_manifest_entry(universe_path)
    enforce_universe_asof = output_dir.resolve() == Path(DEFAULT_OUTPUT_DIR).resolve()
    for name, meta in (("selector", selector_meta), ("current_universe", universe_meta)):
        if name == "current_universe" and not enforce_universe_asof:
            continue
        artifact_ts = _parse_manifest_asof(meta.get("asof"))
        if artifact_ts is None:
            continue
        try:
            assert_selector_artifact_asof_safe(
                decision_ts=run_timestamp,
                artifact_generated_at=artifact_ts,
                allow_replay_override=replay_override_enabled,
            )
        except ValueError as exc:
            raise ValueError(f"{name} artifact failed as-of guard: {exc}") from exc
    manifest = {
        "run_id": run_timestamp.isoformat(),
        "run_ts_utc": run_timestamp.isoformat(),
        "run_ts_et": run_timestamp.astimezone(ZoneInfo("America/New_York")).isoformat(),
        "git_sha": _git_sha(),
        "config_hash": stable_hash(_config_manifest(config)),
        "current_universe": universe_meta,
        "selector_artifact": selector_meta,
        "quote_snapshot": _quote_snapshot_manifest(quotes),
        "replay_override": {
            "enabled": replay_override_enabled,
            "reason": replay_override_reason,
        },
    }
    manifest["manifest_hash"] = stable_hash(manifest)
    return manifest


def _artifact_manifest_entry(path: Path) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            payload = raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            payload = {}
    asof = (
        payload.get("generated_at")
        or payload.get("as_of")
        or payload.get("date")
        or payload.get("decision_date")
    )
    return {
        "path": str(path),
        "hash": compute_file_sha256(path) if path.exists() else None,
        "asof": asof,
        "exists": path.exists(),
    }


def _parse_manifest_asof(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return _utc(value)
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.fromisoformat(f"{text}T23:59:59+00:00")
        except ValueError:
            return None
    return _utc(parsed)


def _git_sha() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception:
        return None
    value = result.stdout.strip()
    return value or None


def _config_manifest(config: ShadowLiveConfig) -> dict[str, Any]:
    return {
        key: getattr(config, key)
        for key in sorted(getattr(config, "__dataclass_fields__", {}).keys())
    }


def _quote_snapshot_manifest(quotes: dict[str, MarketDataQuote]) -> dict[str, Any]:
    quote_times = [
        quote.quote_time or quote.last_quote_update
        for quote in quotes.values()
        if quote.quote_time is not None or quote.last_quote_update is not None
    ]
    freshness = [
        float(quote.freshness_seconds)
        for quote in quotes.values()
        if quote.freshness_seconds is not None
    ]
    latest = max((_utc(ts) for ts in quote_times), default=None)
    return {
        "asof": latest.isoformat() if latest is not None else None,
        "ticker_count": len(quotes),
        "max_freshness_seconds": max(freshness) if freshness else None,
    }


def _prepare_lester_v1_audit_rows(
    candidates: list[dict[str, Any]],
    *,
    run_timestamp: datetime,
    execution_permissions: dict[str, Any],
    decision_context: dict[str, Any],
) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for candidate in candidates:
        row = dict(candidate)
        action_type = str(row.get("audit_action_type") or derive_action_type(row)).upper()
        row["paper_account_lane"] = row.get("paper_account_lane") or "lester_v1"
        row["selector_policy"] = row.get("selector_policy") or "phase13_shadow_live"
        row["audit_action_type"] = action_type
        row["audit_final_action"] = row.get("audit_final_action") or FinalAction.WATCH.value
        row["blocker_stack"] = list(row.get("blocker_stack") or [])
        apply_blocker_fields(row)
        row["primary_blocker"] = row.get("primary_blocker") or resolve_primary_blocker(row["blocker_stack"])
        row["paper_trade_created"] = bool(row.get("paper_trade_created", False))
        row["broker_order_routed"] = False
        row["execution_permissions"] = execution_permissions
        row["decision_context"] = decision_context
        row["lester_v1_start_at_et"] = row.get("lester_v1_start_at_et")
        row["start_gate_status"] = row.get("start_gate_status") or "started"
        has_setup_selection_fields = "daily_selected" in row or "daily_eligible" in row
        setup_selected = bool(row.get("daily_selected", row.get("daily_eligible", True)))
        row["setup_family_account_selected"] = setup_selected
        row["pre_start_selected_set_member"] = setup_selected
        row["entry_selection_bypassed"] = False
        row["entry_selection_bypass_reason"] = None
        if action_type in {
            ActionType.EXIT.value,
            ActionType.SELL.value,
            ActionType.TRIM.value,
            ActionType.RISK_REDUCING.value,
        }:
            row["daily_selected"] = True
            row["setup_family_account_selected"] = True
            row["entry_selection_bypassed"] = True
            row["entry_selection_bypass_reason"] = "exit_or_risk_reducing_action"
            row["audit_final_action"] = FinalAction.PAPER_SELL.value
            row["start_gate_status"] = "bypassed_for_replay"
        elif has_setup_selection_fields and not row["setup_family_account_selected"]:
            row["daily_selected"] = False
            row["initial_probe_eligible"] = False
            row["signal_state"] = "WATCH"
            row["execution_tier"] = "watch"
            row["blocked_reason"] = row.get("blocked_reason") or "not_setup_family_account_selected"
            row["mapping_block_reason"] = row.get("mapping_block_reason") or "not_setup_family_account_selected"
            row["initial_probe_block_reason"] = (
                row.get("initial_probe_block_reason") or "not_setup_family_account_selected"
            )
            add_blocker(
                row,
                stage="v1_setup_family_selection",
                reason="not_setup_family_account_selected",
                severity=BlockerSeverity.HARD_BLOCK,
            )
        if row.get("blocked_reason") and not any(
            isinstance(blocker, dict) and blocker.get("reason") == row.get("blocked_reason")
            for blocker in row.get("blocker_stack", [])
        ):
            add_blocker(
                row,
                stage="preexisting_candidate_block",
                reason=str(row["blocked_reason"]),
                severity=BlockerSeverity.HARD_BLOCK,
            )
            apply_blocker_fields(row)
        assert "signal_state" in row
        assert row.get("paper_account_lane") == "lester_v1"
        assert row.get("blocker_stack") is not None
        prepared.append(row)
    return prepared


def _finalize_lester_v1_signal_rows(
    rows: list[dict[str, Any]],
    *,
    execution_permissions: dict[str, Any],
    decision_context: dict[str, Any],
) -> list[dict[str, Any]]:
    finalized: list[dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        row["paper_account_lane"] = row.get("paper_account_lane") or "lester_v1"
        row["audit_action_type"] = row.get("audit_action_type") or derive_action_type(row)
        row["paper_trade_created"] = bool(row.get("paper_trade_created", False))
        row["broker_order_routed"] = False
        row["execution_permissions"] = row.get("execution_permissions") or execution_permissions
        row["decision_context"] = row.get("decision_context") or decision_context
        stack = row.get("blocker_stack")
        if not isinstance(stack, list):
            stack = []
            row["blocker_stack"] = stack
        if row.get("blocked_reason") and not any(
            isinstance(blocker, dict) and blocker.get("reason") == row.get("blocked_reason")
            for blocker in stack
        ):
            add_blocker(
                row,
                stage="legacy_blocked_reason",
                reason=str(row["blocked_reason"]),
                severity=BlockerSeverity.HARD_BLOCK,
            )
        apply_blocker_fields(row)
        if row.get("primary_blocker") is None and row.get("blocked_reason"):
            row["first_blocker"] = row["blocked_reason"]
            row["highest_severity_blocker"] = row["blocked_reason"]
            row["display_primary_blocker"] = row["blocked_reason"]
            row["primary_blocker"] = row["blocked_reason"]
        if row.get("signal_id") is None:
            row["signal_id"] = stable_hash(
                {
                    "run_id": row.get("run_id"),
                    "ticker": row.get("ticker"),
                    "rank": row.get("rank"),
                    "audit_action_type": row.get("audit_action_type"),
                    "decision_timestamp": row.get("decision_timestamp"),
                    "timestamp_bucket": row.get("timestamp_bucket"),
                }
            )
        if row["paper_trade_created"]:
            side = str(row.get("side") or "").upper()
            row["audit_final_action"] = FinalAction.PAPER_SELL.value if side == "SELL" else FinalAction.PAPER_BUY.value
        elif row.get("primary_blocker"):
            row["audit_final_action"] = FinalAction.BLOCK.value
        else:
            row["audit_final_action"] = row.get("audit_final_action") or FinalAction.WATCH.value
        finalized.append(row)
    return finalized


def _portfolio_gate_block_signal_rows(
    rows: list[dict[str, Any]],
    *,
    quotes: dict[str, MarketDataQuote],
    execution_permissions: dict[str, Any],
    decision_context: dict[str, Any],
    run_timestamp: datetime,
) -> list[dict[str, Any]]:
    run_ts_iso = run_timestamp.isoformat()
    audit_rows: list[dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        reason = str(row.get("execution_gate_block_reason") or "portfolio_execution_gate_blocked")
        row["blocked_reason"] = reason
        row["run_id"] = row.get("run_id") or str(run_timestamp)
        row["timestamp"] = row.get("timestamp") or run_ts_iso
        row["rank"] = row.get("rank", 999999)
        row["decision_timestamp"] = row.get("decision_timestamp") or run_ts_iso
        row["timestamp_bucket"] = row.get("timestamp_bucket") or run_ts_iso
        row["observation_bucket"] = row.get("observation_bucket") or row["timestamp_bucket"]
        row["trade_judgment_bucket"] = row.get("trade_judgment_bucket") or run_ts_iso
        quote = quotes.get(str(row.get("ticker") or "").upper())
        if quote is not None:
            _attach_signal_quote_cells(row, quote)
        row["paper_trade_created"] = False
        row["broker_order_routed"] = False
        row["audit_final_action"] = FinalAction.BLOCK.value
        row["signal_state"] = row.get("signal_state") or "WATCH"
        row["execution_permissions"] = row.get("execution_permissions") or execution_permissions
        row["decision_context"] = row.get("decision_context") or decision_context
        if not any(
            isinstance(blocker, dict)
            and blocker.get("stage") == "portfolio_execution_gate"
            and blocker.get("reason") == reason
            for blocker in row.get("blocker_stack", [])
        ):
            add_blocker(
                row,
                stage="portfolio_execution_gate",
                reason=reason,
                severity=BlockerSeverity.HARD_BLOCK,
            )
        audit_rows.append(row)
    return _finalize_lester_v1_signal_rows(
        audit_rows,
        execution_permissions=execution_permissions,
        decision_context=decision_context,
    )


def _attach_signal_quote_cells(
    row: dict[str, Any],
    quote: MarketDataQuote,
) -> None:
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


def _finalize_lester_v1_trade_rows(
    rows: list[dict[str, Any]],
    *,
    execution_permissions: dict[str, Any],
    decision_context: dict[str, Any],
) -> list[dict[str, Any]]:
    finalized: list[dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        row["paper_account_lane"] = row.get("paper_account_lane") or "lester_v1"
        row["broker_order_routed"] = False
        row["execution_permissions"] = row.get("execution_permissions") or execution_permissions
        row["decision_context"] = row.get("decision_context") or decision_context
        row["blocker_stack"] = list(row.get("blocker_stack") or [])
        apply_blocker_fields(row)
        side = str(row.get("side") or "").upper()
        row["audit_action_type"] = row.get("audit_action_type") or (ActionType.EXIT.value if side == "SELL" else ActionType.BUY.value)
        row["audit_final_action"] = FinalAction.PAPER_SELL.value if side == "SELL" else FinalAction.PAPER_BUY.value
        finalized.append(row)
    return finalized


def _risk_adjusted_execution_controls(
    *,
    cfg: ShadowLiveConfig,
    execution_gate: PortfolioExecutionGate | None,
    risk_off_regime: dict[str, Any],
) -> tuple[ShadowLiveConfig, PortfolioExecutionGate | None]:
    if str(risk_off_regime.get("short_term_risk_state") or "") != "RISK_OFF_SHORT":
        return cfg, execution_gate
    if bool(risk_off_regime.get("long_term_risk_off")):
        return cfg, execution_gate

    multiplier = max(0.0, min(1.0, float(getattr(cfg, "short_term_risk_size_multiplier", 0.50))))
    max_buys = max(0, int(getattr(cfg, "short_term_risk_max_new_buys_per_day", 1)))
    adjusted_cfg = replace(
        cfg,
        core_position_cap_pct=float(cfg.core_position_cap_pct) * multiplier,
        initial_position_pct=float(cfg.initial_position_pct) * multiplier,
        extended_position_cap_pct=float(cfg.extended_position_cap_pct) * multiplier,
        extended_alpha_initial_position_pct=float(cfg.extended_alpha_initial_position_pct) * multiplier,
    )
    adjusted_gate = execution_gate
    if execution_gate is not None:
        current_cap = execution_gate.max_new_buys_per_day
        adjusted_gate = PortfolioExecutionGate(
            max_new_buys_per_day=max_buys if current_cap is None else min(int(current_cap), max_buys),
            max_concurrent_positions=execution_gate.max_concurrent_positions,
            max_gross_exposure_pct=execution_gate.max_gross_exposure_pct,
            min_cash_buffer_pct=execution_gate.min_cash_buffer_pct,
        )
    risk_off_regime["action"] = "REDUCE_ENTRIES"
    risk_off_regime["short_term_entry_control"] = {
        "max_new_buys_per_day": max_buys,
        "size_multiplier": multiplier,
        "core_position_cap_pct": adjusted_cfg.core_position_cap_pct,
        "extended_position_cap_pct": adjusted_cfg.extended_position_cap_pct,
    }
    return adjusted_cfg, adjusted_gate


def _load_setup_maturity_trade_context(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {"_artifact": {"available": False, "reason": "disabled"}}
    artifact_path = Path(path)
    try:
        payload = json.loads(artifact_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"_artifact": {"available": False, "path": str(artifact_path), "reason": type(exc).__name__}}
    setups = payload.get("setups") if isinstance(payload, dict) else None
    if not isinstance(setups, list):
        return {"_artifact": {"available": False, "path": str(artifact_path), "reason": "missing_setups"}}
    context: dict[str, Any] = {
        "_artifact": {
            "available": True,
            "path": str(artifact_path),
            "artifact_name": payload.get("artifact_name"),
            "as_of": payload.get("as_of"),
            "generated_at": payload.get("generated_at"),
            "stage_artifact_source": payload.get("stage_artifact_source"),
            "observation_only": bool(payload.get("observation_only", True)),
            "selector_gate_enabled": bool(payload.get("selector_gate_enabled", False)),
            "participates_in_recommendation": bool(payload.get("participates_in_recommendation", False)),
        }
    }
    for row in setups:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        if not ticker:
            continue
        context[ticker] = {
            "ticker": ticker,
            "stage": row.get("stage"),
            "setup_label": row.get("setup_label"),
            "reasons": row.get("reasons") or [],
            "observation_only": bool(row.get("observation_only", True)),
            "selector_gate_enabled": bool(row.get("selector_gate_enabled", False)),
        }
    return context


def _annotate_candidates_with_setup_maturity(
    candidates: list[dict[str, Any]],
    context_by_ticker: dict[str, Any],
) -> list[dict[str, Any]]:
    artifact = context_by_ticker.get("_artifact") if isinstance(context_by_ticker, dict) else {}
    available = bool(isinstance(artifact, dict) and artifact.get("available"))
    annotated: list[dict[str, Any]] = []
    for candidate in candidates:
        ticker = str(candidate.get("ticker") or "").upper().strip()
        context = context_by_ticker.get(ticker) if available else None
        row = dict(candidate)
        if isinstance(context, dict):
            row["setup_maturity_label"] = context.get("setup_label")
            row["setup_maturity_stage"] = context.get("stage")
            row["setup_maturity_reasons"] = context.get("reasons") or []
            row["setup_maturity_context"] = context
            row["setup_maturity_observation_available"] = True
        else:
            row["setup_maturity_label"] = row.get("setup_maturity_label")
            row["setup_maturity_stage"] = row.get("setup_maturity_stage")
            row["setup_maturity_reasons"] = row.get("setup_maturity_reasons") or []
            row["setup_maturity_context"] = row.get("setup_maturity_context")
            row["setup_maturity_observation_available"] = bool(row.get("setup_maturity_observation_available", False))
        annotated.append(row)
    return annotated


def _setup_maturity_trade_label_counts(trades: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for trade in trades:
        if str(trade.get("side") or "").upper() != "BUY":
            continue
        label = str(trade.get("setup_maturity_label") or "UNAVAILABLE")
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


def _exit_candidates_from_open_positions(
    *,
    ledger: Any,
    quotes: dict[str, MarketDataQuote],
    run_timestamp: datetime,
    hard_stop_min_distance_pct: float | None = None,
    max_quote_age_seconds: float | None = None,
    time_stop_days: int | None = None,
    time_stop_enabled: bool = True,
    time_stop_exempt_min_return: float | None = None,
    trailing_giveback_pct: float | None = None,
    trailing_activation_return: float | None = None,
    benchmark_path: list[dict[str, Any]] | None = None,
    events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    atr_proxy_enabled: bool = False,
    profit_protection_conditioned_enabled: bool = False,
    profit_protection_conditioned_profile_name: str = "pp_runner_confirmed_defer_v1",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cfg_kwargs: dict[str, Any] = {"winner_floor_enabled": True}
    if atr_proxy_enabled:
        cfg_kwargs["atr_proxy_enabled"] = True
    if profit_protection_conditioned_enabled:
        cfg_kwargs["profit_protection_conditioned_enabled"] = True
        cfg_kwargs["profit_protection_conditioned_profile_name"] = (
            profit_protection_conditioned_profile_name
        )
    if not time_stop_enabled:
        cfg_kwargs["time_stop_enabled"] = False
    if time_stop_days is not None:
        cfg_kwargs["time_stop_days"] = time_stop_days
    if time_stop_exempt_min_return is not None:
        cfg_kwargs["time_stop_exempt_min_return"] = time_stop_exempt_min_return
    if trailing_giveback_pct is not None:
        cfg_kwargs["trailing_giveback_pct"] = trailing_giveback_pct
    if trailing_activation_return is not None:
        cfg_kwargs["trailing_activation_return"] = trailing_activation_return
    engine = ExitEngine(config=ExitEngineConfig(**cfg_kwargs) if cfg_kwargs else None)
    candidates: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    for ticker, raw_position in sorted(ledger.open_positions.items()):
        position = _exit_position_from_shadow_position(ticker, raw_position)
        quote = quotes.get(ticker)
        rank = int(raw_position.get("rank") or 1)
        if position is None:
            reviews.append(
                _blocked_exit_review(
                    ticker=ticker,
                    raw_position=raw_position,
                    rank=rank,
                    trigger="invalid_exit_position_metadata",
                    reason="Open-position metadata could not be converted for ExitEngine review.",
                    blocker_reason="invalid_exit_position_metadata",
                    quote=quote,
                    decision_ts=run_timestamp,
                    detail={"quote_available": quote is not None},
                )
            )
            continue
        if quote is None:
            reviews.append(
                _blocked_exit_review(
                    ticker=ticker,
                    raw_position=raw_position,
                    rank=rank,
                    trigger="missing_exit_quote",
                    reason="Missing fresh quote for ExitEngine review.",
                    blocker_reason="missing_exit_quote",
                    quote=None,
                    decision_ts=run_timestamp,
                    detail={"quote_available": False},
                )
            )
            continue
        if _exit_quote_is_stale(quote, max_quote_age_seconds):
            reviews.append(
                _blocked_exit_review(
                    ticker=ticker,
                    raw_position=raw_position,
                    rank=rank,
                    trigger="stale_exit_quote",
                    reason="Quote was stale for ExitEngine review.",
                    blocker_reason="stale_exit_quote",
                    quote=quote,
                    decision_ts=run_timestamp,
                    detail={
                        "freshness_seconds": quote.freshness_seconds,
                        "max_quote_age_seconds": max_quote_age_seconds,
                        "market_session": quote.market_session,
                    },
                )
            )
            continue
        current_price = _exit_mark_price(quote)
        if current_price is None:
            reviews.append(
                _blocked_exit_review(
                    ticker=ticker,
                    raw_position=raw_position,
                    rank=rank,
                    trigger="missing_exit_price",
                    reason="Quote did not include bid, mark, last, or ask for ExitEngine review.",
                    blocker_reason="missing_exit_price",
                    quote=quote,
                    decision_ts=run_timestamp,
                    detail={"quote_available": True},
                )
            )
            continue
        decision = engine.evaluate(
            position,
            price_path=_live_exit_price_path(raw_position, position, current_price, run_timestamp),
            benchmark_path=benchmark_path,
            events=(events_by_ticker or {}).get(str(ticker).upper()) or [],
            existing_stop=_resolved_existing_stop(
                raw_position,
                position,
                hard_stop_min_distance_pct=hard_stop_min_distance_pct,
            ),
            early_protection_taken=bool(raw_position.get("early_protection_taken")),
            profit_protection_taken=bool(raw_position.get("profit_protection_taken")),
        )
        review = {
            **decision.to_dict(),
            "entry_date": position.entry_date.isoformat(),
            "entry_price": position.entry_price,
            "current_price": current_price,
            "quantity": raw_position.get("quantity"),
            "price_path_points": len(_live_exit_price_path(raw_position, position, current_price, run_timestamp)),
        }
        _annotate_exit_review_audit(
            review,
            ticker=ticker,
            raw_position=raw_position,
            rank=int(raw_position.get("rank") or 1),
            quote=quote,
            blocker_reason=None,
            decision_ts=run_timestamp,
        )
        _promote_winner_floor_review_fields(review)
        review["decision_trace"] = _exit_decision_trace(review)
        reviews.append(review)
        exit_decision = decision.decision
        exit_trigger = decision.trigger
        exit_reason = decision.reason
        exit_size_pct = decision.size_pct
        winner_floor_replay_only = False
        atr_proxy_replay_only = False
        pp_conditioned_replay_only = False
        if exit_decision not in {"sell", "trim"}:
            continue
        review["exit_materialized_candidate"] = True
        candidates.append(
            _exit_candidate_from_review(
                ticker=ticker,
                raw_position=raw_position,
                position=position,
                review=review,
                exit_decision=exit_decision,
                exit_trigger=exit_trigger,
                exit_reason=exit_reason,
                exit_size_pct=exit_size_pct,
                winner_floor_replay_only=winner_floor_replay_only,
                atr_proxy_replay_only=atr_proxy_replay_only,
                pp_conditioned_replay_only=pp_conditioned_replay_only,
            )
        )
    return candidates, reviews


def _exit_candidate_from_review(
    *,
    ticker: str,
    raw_position: dict[str, Any],
    position: ExitPosition,
    review: dict[str, Any],
    exit_decision: str,
    exit_trigger: str,
    exit_reason: str,
    exit_size_pct: Any,
    winner_floor_replay_only: bool = False,
    atr_proxy_replay_only: bool = False,
    pp_conditioned_replay_only: bool = False,
) -> dict[str, Any]:
    rank = int(raw_position.get("rank") or review.get("rank") or 1)
    return {
        "ticker": ticker,
        "rank": rank,
        "rank_overall": rank,
        "signal_state": "EXIT",
        "shadow_signal_state": "EXIT",
        "paper_account_lane": "lester_v1",
        "selector_policy": "exit_engine",
        "audit_action_type": ActionType.EXIT.value,
        "audit_final_action": FinalAction.PAPER_SELL.value,
        "primary_blocker": None,
        "blocker_stack": [],
        "broker_order_routed": False,
        "entry_selection_bypassed": True,
        "entry_selection_bypass_reason": "exit_engine_risk_reducing_action",
        "setup_family_account_selected": True,
        "pre_start_selected_set_member": True,
        "start_gate_status": "bypassed_for_exit",
        "protocol_name": "exit_engine",
        "shadow_protocol_name": "exit_engine",
        "execution_tier": "exit",
        "grader_action": "sell",
        "action": "sell",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "universe_tier": str(raw_position.get("universe_tier") or "CORE").upper(),
        "core_layer": raw_position.get("core_layer"),
        "initial_position_pct": float(raw_position.get("position_cap_pct") or 0.0),
        "position_cap_pct": float(raw_position.get("position_cap_pct") or 0.0),
        "paper_account_notional": float(raw_position.get("paper_account_notional") or 0.0),
        "target_notional": float(raw_position.get("target_notional") or 0.0),
        "entry_price": position.entry_price,
        "stop_price": raw_position.get("stop_price"),
        "liquidity_score": raw_position.get("liquidity_score"),
        "entry_state": raw_position.get("entry_state"),
        "grade": raw_position.get("grade"),
        "score": raw_position.get("score"),
        "short_horizon_score": raw_position.get("short_horizon_score"),
        "raw_signal_source": raw_position.get("raw_signal_source"),
        "daily_selected": False,
        "initial_probe_eligible": False,
        "followthrough_add_eligible": False,
        "phase12e_compatibility_flag": False,
        "exit_decision": exit_decision,
        "exit_trigger": exit_trigger,
        "exit_reason": exit_reason,
        "exit_size_pct": exit_size_pct,
        "winner_floor_replay_only": winner_floor_replay_only,
        "atr_proxy_replay_only": atr_proxy_replay_only,
        "pp_conditioned_replay_only": pp_conditioned_replay_only,
        "winner_floor_profile": review.get("winner_floor_profile"),
        "setup_maturity_label": raw_position.get("setup_maturity_label"),
        "setup_maturity_stage": raw_position.get("setup_maturity_stage"),
        "setup_maturity_reasons": raw_position.get("setup_maturity_reasons") or [],
        "setup_maturity_observation_available": bool(raw_position.get("setup_maturity_observation_available", False)),
        "setup_maturity_context": raw_position.get("setup_maturity_context"),
    }


def _exit_quote_is_stale(quote: MarketDataQuote, max_quote_age_seconds: float | None) -> bool:
    if max_quote_age_seconds is None:
        return False
    return quote.freshness_seconds is None or float(quote.freshness_seconds) > float(max_quote_age_seconds)


def _blocked_exit_review(
    *,
    ticker: str,
    raw_position: dict[str, Any],
    rank: int,
    decision_ts: datetime,
    trigger: str,
    reason: str,
    blocker_reason: str,
    quote: MarketDataQuote | None,
    detail: dict[str, Any],
) -> dict[str, Any]:
    review = {
        "ticker": ticker,
        "decision": "hold",
        "trigger": trigger,
        "reason": reason,
        "quote_available": quote is not None,
        "entry_date": raw_position.get("entry_date"),
        "entry_price": raw_position.get("entry_price"),
        "current_price": _exit_mark_price(quote) if quote is not None else None,
        "quantity": raw_position.get("quantity"),
        "price_path_points": 0,
    }
    _annotate_exit_review_audit(
        review,
        ticker=ticker,
        raw_position=raw_position,
        rank=rank,
        quote=quote,
        blocker_reason=blocker_reason,
        blocker_detail=detail,
        decision_ts=decision_ts,
    )
    review["decision_trace"] = _exit_decision_trace(review)
    return review


def _annotate_exit_review_audit(
    review: dict[str, Any],
    *,
    ticker: str,
    raw_position: dict[str, Any],
    rank: int,
    quote: MarketDataQuote | None,
    decision_ts: datetime,
    blocker_reason: str | None,
    blocker_detail: dict[str, Any] | None = None,
) -> None:
    raw_entry_price = _float_or_none(raw_position.get("entry_price"))
    fallback_price = raw_entry_price if raw_entry_price is not None else 0.0
    quote_time = quote.quote_time_iso() if quote is not None else decision_ts.isoformat()
    quote_freshness = quote.freshness_seconds if quote is not None else 0
    quote_market = quote.market_session if quote is not None else "regular"
    quote_last_update = quote.last_quote_update_iso() if quote is not None else decision_ts.isoformat()
    quote_source = quote.source if quote is not None else "exit_review_fallback"
    review.update(
        {
            "rank": rank,
            "rank_overall": rank,
            "signal_state": "EXIT",
            "shadow_signal_state": "EXIT",
            "paper_account_lane": "lester_v1",
            "selector_policy": "exit_engine",
            "audit_action_type": ActionType.EXIT.value,
            "audit_final_action": FinalAction.BLOCK.value if blocker_reason else FinalAction.NO_ORDER.value,
            "paper_trade_created": False,
            "broker_order_routed": False,
            "entry_selection_bypassed": True,
            "entry_selection_bypass_reason": "exit_engine_review",
            "setup_family_account_selected": True,
            "pre_start_selected_set_member": True,
            "start_gate_status": "bypassed_for_exit",
            "protocol_name": "exit_engine",
            "shadow_protocol_name": "exit_engine",
            "execution_tier": "exit_review",
            "daily_selected": True,
            "initial_probe_eligible": False,
            "followthrough_add_eligible": False,
            "phase12e_compatibility_flag": False,
            "paper_trade_eligible": False,
            "watch_only": blocker_reason is None,
            "top3_eligible": True,
            "actionable_eligible": True,
            "deployment_class": "CORE_DEPLOYABLE",
            "universe_tier": str(raw_position.get("universe_tier") or "CORE").upper(),
            "core_layer": raw_position.get("core_layer"),
            "initial_position_pct": float(raw_position.get("position_cap_pct") or 0.0),
            "position_cap_pct": float(raw_position.get("position_cap_pct") or 0.0),
            "paper_account_notional": float(raw_position.get("paper_account_notional") or 0.0),
            "target_notional": float(raw_position.get("target_notional") or 0.0),
            "blocked_reason": blocker_reason,
            "exit_materialized_candidate": False,
            "bid": _float_or_none(quote.bid) if quote is not None else fallback_price,
            "ask": _float_or_none(quote.ask) if quote is not None else fallback_price,
            "last": _float_or_none(quote.last) if quote is not None else fallback_price,
            "mark": _float_or_none(quote.mark) if quote is not None else fallback_price,
            "quote_time": quote_time,
            "freshness_seconds": quote_freshness,
            "quote_age_seconds": quote_freshness,
            "last_quote_update": quote_last_update,
            "market_session": quote_market,
            "source": quote_source,
        }
    )
    if blocker_reason:
        add_blocker(
            review,
            stage="exit_engine",
            reason=blocker_reason,
            severity="execution_block",
            detail=blocker_detail or {},
        )
    apply_blocker_fields(review)


def _exit_review_audit_signal_rows(
    reviews: list[dict[str, Any]],
    *,
    run_timestamp: datetime,
    execution_permissions: dict[str, Any],
    decision_context: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    run_ts = _utc(run_timestamp)
    trading_date = run_ts.date().isoformat()
    for review in reviews:
        if bool(review.get("exit_materialized_candidate")):
            continue
        if str(review.get("audit_action_type") or "") != ActionType.EXIT.value:
            continue
        row = dict(review)
        row["timestamp"] = run_ts.isoformat()
        row["decision_timestamp"] = run_ts.isoformat()
        row["trading_date"] = trading_date
        row["side"] = "SELL"
        row["execution_permissions"] = execution_permissions
        row["decision_context"] = decision_context
        row["signal_id"] = row.get("signal_id") or stable_hash(
            [
                run_ts.isoformat(),
                row.get("ticker"),
                row.get("audit_action_type"),
                row.get("trigger"),
                row.get("blocked_reason"),
            ]
        )
        row["signal_ledger_id"] = row.get("signal_ledger_id") or row["signal_id"]
        row["broker_order_routed"] = False
        row["paper_trade_created"] = False
        apply_blocker_fields(row)
        rows.append(row)
    return _finalize_lester_v1_signal_rows(
        rows,
        execution_permissions=execution_permissions,
        decision_context=decision_context,
    )


def _promote_winner_floor_review_fields(review: dict[str, Any]) -> None:
    evidence = review.get("evidence")
    if not isinstance(evidence, dict) or "winner_floor_triggered" not in evidence:
        return
    for key in (
        "winner_floor_activated",
        "winner_floor_triggered",
        "winner_floor_profile",
        "winner_floor_activation_return",
        "winner_floor_return",
        "exit_if_original",
        "exit_if_winner_floor",
        "divergence",
    ):
        review[key] = evidence.get(key)


def _exit_benchmark_path(market_data_client: Any, cfg: ShadowLiveConfig) -> list[dict[str, Any]]:
    getter = getattr(market_data_client, "get_intraday_bars", None)
    if not callable(getter):
        return []
    symbol = str(getattr(cfg, "risk_off_index_symbol", "QQQ") or "QQQ").upper()
    try:
        bars = getter(symbol, frequency=30)
    except Exception:
        return []
    rows: list[dict[str, Any]] = []
    for row in bars or []:
        if not isinstance(row, dict):
            continue
        close = _float_or_none(row.get("close"))
        date_value = row.get("datetime") or row.get("date")
        if close is None or not date_value:
            continue
        rows.append({"date": str(date_value), "close": close, "source": f"{symbol}_intraday"})
    return rows


def _merge_exit_events(
    open_positions: dict[str, dict[str, Any]],
    *,
    risk_off_regime: dict[str, Any],
    provided: dict[str, list[dict[str, Any]]] | None,
) -> dict[str, list[dict[str, Any]]]:
    merged: dict[str, list[dict[str, Any]]] = {
        str(ticker).upper(): [dict(event) for event in events if isinstance(event, dict)]
        for ticker, events in (provided or {}).items()
        if isinstance(events, list)
    }
    risk_event = _risk_off_exit_event(risk_off_regime)
    if risk_event is not None:
        for ticker in open_positions:
            merged.setdefault(str(ticker).upper(), []).append(dict(risk_event))
    return merged


def _risk_off_exit_event(risk_off_regime: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(risk_off_regime, dict):
        return None
    if not (risk_off_regime.get("long_term_risk_off") or str(risk_off_regime.get("short_term_risk_state") or "").startswith("RISK_OFF")):
        return None
    return {
        "event_type": "risk_off_regime",
        "news_quality": "systematic",
        "thesis_invalidated": False,
        "severity": "monitor",
        "reason": risk_off_regime.get("reason") or risk_off_regime.get("risk_off_signal") or "Risk-off regime active.",
        "risk_off_regime": risk_off_regime,
    }


def _resolved_existing_stop(
    raw_position: dict[str, Any],
    position: ExitPosition,
    *,
    hard_stop_min_distance_pct: float | None,
) -> float | None:
    if str(raw_position.get("stop_price_source") or "") == "exit_engine_effective_stop":
        existing_stop = _float_or_none(raw_position.get("hard_stop_price"))
    else:
        existing_stop = _float_or_none(raw_position.get("stop_price"))
    if hard_stop_min_distance_pct is None or hard_stop_min_distance_pct <= 0:
        return existing_stop
    entry_price = float(position.entry_price)
    widened_stop = entry_price * (1.0 - float(hard_stop_min_distance_pct))
    if existing_stop is None or existing_stop <= 0:
        return widened_stop
    return min(existing_stop, widened_stop)


def _exit_position_from_shadow_position(ticker: str, raw: dict[str, Any]) -> ExitPosition | None:
    entry_price = _float_or_none(raw.get("entry_price"))
    if entry_price is None:
        return None
    try:
        entry_date = date.fromisoformat(str(raw.get("entry_date")))
    except (TypeError, ValueError):
        return None
    return ExitPosition(
        ticker=ticker,
        entry_date=entry_date,
        entry_price=entry_price,
        shares=float(raw.get("quantity") or 0.0),
        entry_reason=str(raw.get("raw_signal_source") or ""),
        entry_state=str(raw.get("entry_state") or "unknown"),
    )


def _entry_candidate(row: dict[str, Any]) -> bool:
    return str(row.get("signal_state") or "").upper() != "EXIT"


def _update_open_position_mark_paths(
    *,
    ledger: Any,
    quotes: dict[str, MarketDataQuote],
    run_timestamp: datetime,
    config: ShadowLiveConfig,
) -> None:
    for ticker, raw_position in sorted(ledger.open_positions.items()):
        quote = quotes.get(ticker)
        if quote is None or not _quote_usable_for_mark_path(quote, config):
            continue
        current_price = _exit_mark_price(quote)
        if current_price is None:
            continue
        position = _exit_position_from_shadow_position(ticker, raw_position)
        if position is None:
            continue
        path = _live_exit_price_path(raw_position, position, current_price, run_timestamp)
        raw_position["mark_path"] = _bounded_price_path(path)
        raw_position["current_mark"] = current_price
        raw_position["current_mark_timestamp"] = _quote_path_timestamp(quote, run_timestamp)
        raw_position["peak_price"] = max(float(row["close"]) for row in raw_position["mark_path"])
        raw_position["max_favorable_excursion"] = round(
            max(0.0, float(raw_position["peak_price"]) / position.entry_price - 1.0),
            6,
        )
        raw_position["max_drawdown"] = round(
            min(0.0, min(float(row.get("low") or row["close"]) for row in raw_position["mark_path"]) / position.entry_price - 1.0),
            6,
        )
        effective_stop = _effective_exit_stop_from_position(
            raw_position,
            position,
            price_path=raw_position["mark_path"],
        )
        if effective_stop is not None:
            if raw_position.get("hard_stop_price") is None:
                raw_position["hard_stop_price"] = raw_position.get("stop_price")
            raw_position["effective_stop_price"] = round(effective_stop, 6)
            raw_position["stop_price"] = round(effective_stop, 6)
            raw_position["stop_price_source"] = "exit_engine_effective_stop"


def _effective_exit_stop_from_position(
    raw_position: dict[str, Any],
    position: ExitPosition,
    *,
    price_path: list[dict[str, Any]],
    exit_config: ExitEngineConfig | None = None,
) -> float | None:
    cfg = exit_config or ExitEngineConfig(winner_floor_enabled=True)
    existing_stop = _float_or_none(raw_position.get("stop_price"))
    entry_price = float(position.entry_price)
    stop = existing_stop if existing_stop is not None and existing_stop > 0 else entry_price * (1.0 - cfg.active_profit_stop_pct)
    if bool(raw_position.get("early_protection_taken")):
        stop = max(stop, entry_price)
    if bool(raw_position.get("profit_protection_taken")):
        stop = max(stop, entry_price * (1.0 + cfg.profit_stop_return_floor))
    clean_path = [row for row in price_path if _float_or_none(row.get("close")) is not None]
    if not clean_path:
        return stop
    peak_price = max(float(row["close"]) for row in clean_path)
    peak_return = peak_price / entry_price - 1.0
    if peak_return >= cfg.trailing_activation_return:
        giveback = (
            cfg.post_trim_trailing_giveback_pct
            if bool(raw_position.get("early_protection_taken")) or bool(raw_position.get("profit_protection_taken"))
            else cfg.trailing_giveback_pct
        )
        stop = max(stop, peak_price * (1.0 - giveback))
    return stop


def _quote_usable_for_mark_path(quote: MarketDataQuote, config: ShadowLiveConfig) -> bool:
    if quote.market_session != "regular":
        return False
    if quote.freshness_seconds is None:
        return False
    return float(quote.freshness_seconds) <= float(config.max_quote_age_seconds)


def _live_exit_price_path(
    raw_position: dict[str, Any],
    position: ExitPosition,
    current_price: float,
    run_timestamp: datetime,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = [
        {
            "date": position.entry_date.isoformat(),
            "close": position.entry_price,
            "source": "entry",
        }
    ]
    existing = raw_position.get("mark_path")
    if isinstance(existing, list):
        rows.extend(row for row in existing if isinstance(row, dict))
    rows.append(
        {
            "date": run_timestamp.isoformat(),
            "close": current_price,
            "source": "live_mark",
        }
    )
    return _dedupe_price_path(rows)


def _dedupe_price_path(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for row in rows:
        close = _float_or_none(row.get("close"))
        key = str(row.get("date") or "")
        if close is None or not key:
            continue
        clean = dict(row)
        clean["close"] = close
        if row.get("low") is not None:
            clean["low"] = _float_or_none(row.get("low"))
        if row.get("high") is not None:
            clean["high"] = _float_or_none(row.get("high"))
        by_key[key] = clean
    return [by_key[key] for key in sorted(by_key)]


def _bounded_price_path(rows: list[dict[str, Any]], *, max_points: int = 500) -> list[dict[str, Any]]:
    if len(rows) <= max_points:
        return rows
    return [rows[0], *rows[-(max_points - 1):]]


def _quote_path_timestamp(quote: MarketDataQuote, run_timestamp: datetime) -> str:
    if quote.quote_time is not None:
        return quote.quote_time_iso() or run_timestamp.isoformat()
    return run_timestamp.isoformat()


def _exit_mark_price(quote: MarketDataQuote) -> float | None:
    return _float_or_none(quote.mark) or _float_or_none(quote.last) or _float_or_none(quote.bid) or _float_or_none(quote.ask)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def refresh_phase13_quote_cache(
    *,
    tickers: list[str],
    market_data_client: Any,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    run_timestamp: datetime | None = None,
    config: ShadowLiveConfig | None = None,
) -> dict[str, Any]:
    ensure_market_data_only(market_data_client)
    cfg = normalize_shadow_live_config(config or ShadowLiveConfig())
    run_ts = _utc(run_timestamp or datetime.now(timezone.utc))
    out = Path(output_dir)
    symbols = sorted({str(ticker or "").upper().strip() for ticker in tickers if str(ticker or "").strip()})
    raw_quotes = market_data_client.get_quotes(symbols)
    quotes = normalize_quotes(raw_quotes, now=run_ts)
    existing = load_phase13_quote_cache(out, now=run_ts)
    merged = _freshest_quotes(existing, quotes)
    write_phase13_quote_cache(out, merged, run_timestamp=run_ts, config=cfg)
    return {
        "status": "QUOTE_CACHE_REFRESHED",
        "output_dir": str(out),
        "quote_count": len(quotes),
        "cached_quote_count": len(merged),
        "quote_tickers": sorted(quotes),
        "last_quote_update": run_ts.isoformat(),
        "quote_refresh_interval": cfg.quote_refresh_interval,
        "decision_refresh_interval": cfg.decision_refresh_interval,
        "trading_enabled": False,
        "schwab_order_endpoints_enabled": False,
        "account_mutation_enabled": False,
    }


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def normalize_shadow_live_config(config: ShadowLiveConfig) -> ShadowLiveConfig:
    if config.cadence == "30m":
        return ShadowLiveConfig(
            **{
                **config.__dict__,
                "decision_refresh_interval": 1800,
                "timestamp_bucket_minutes": 30,
                "trade_judgment_bucket_minutes": 30,
            }
        )
    if config.cadence == "15m":
        return ShadowLiveConfig(
            **{
                **config.__dict__,
                "decision_refresh_interval": 1800,
                "timestamp_bucket_minutes": 15,
                "trade_judgment_bucket_minutes": 30,
            }
        )
    return config


def load_phase13_quote_cache(output_dir: str | Path, *, now: datetime) -> dict[str, MarketDataQuote]:
    path = Path(output_dir) / QUOTE_CACHE_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    raw_quotes = payload.get("quotes") if isinstance(payload, dict) else None
    if not isinstance(raw_quotes, dict):
        return {}
    return normalize_quotes(raw_quotes, now=now)


def write_phase13_quote_cache(
    output_dir: str | Path,
    quotes: dict[str, MarketDataQuote],
    *,
    run_timestamp: datetime,
    config: ShadowLiveConfig,
) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_quote_update": run_timestamp.isoformat(),
        "quote_refresh_interval": config.quote_refresh_interval,
        "decision_refresh_interval": config.decision_refresh_interval,
        "quotes": {ticker: _quote_to_payload(quote, now=run_timestamp) for ticker, quote in sorted(quotes.items())},
    }
    write_json(out / QUOTE_CACHE_NAME, payload)


def _orders_since_yesterday(path: Path, *, as_of: datetime) -> list[dict[str, Any]]:
    cutoff = _utc(as_of).date() - timedelta(days=1)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return rows
    for line in raw_lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        trade_id = str(row.get("paper_trade_id") or "")
        if trade_id and trade_id in seen:
            continue
        trade_date = _trade_date(row)
        if trade_date is None or trade_date < cutoff:
            continue
        if trade_id:
            seen.add(trade_id)
        rows.append(
            {
                "timestamp": row.get("timestamp"),
                "ticker": row.get("ticker"),
                "side": row.get("side"),
                "deployment_class": row.get("deployment_class"),
                "execution_tier": row.get("execution_tier"),
                "initial_position_pct": row.get("initial_position_pct"),
                "simulated_fill_price": row.get("simulated_fill_price"),
                "paper_trade_id": row.get("paper_trade_id"),
                "signal_id": row.get("signal_id"),
                "audit_action_type": row.get("audit_action_type"),
                "audit_final_action": row.get("audit_final_action"),
                "broker_order_routed": bool(row.get("broker_order_routed")),
                "blocked_reason": row.get("blocked_reason"),
            }
        )
    return sorted(rows, key=lambda row: str(row.get("timestamp") or ""), reverse=True)


def _daily_new_buy_counts_from_trade_ledger(path: Path, *, as_of: datetime) -> dict[str, int]:
    """Seed portfolio gate state from append-only paper trades already opened today."""
    day = _utc(as_of).date()
    counts: dict[str, int] = {}
    seen: set[str] = set()
    try:
        raw_lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return counts
    for line in raw_lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        trade_id = str(row.get("paper_trade_id") or "")
        if trade_id and trade_id in seen:
            continue
        if str(row.get("side") or "").upper() != "BUY":
            continue
        if row.get("blocked_reason"):
            continue
        final_action = str(row.get("audit_final_action") or "")
        if final_action and final_action != FinalAction.PAPER_BUY.value:
            continue
        trade_date = _trade_date(row)
        if trade_date != day:
            continue
        if trade_id:
            seen.add(trade_id)
        counts[day.isoformat()] = counts.get(day.isoformat(), 0) + 1
    return counts


def _trade_date(row: dict[str, Any]) -> Any:
    raw_date = row.get("entry_date") or row.get("exit_date")
    if raw_date:
        try:
            return datetime.fromisoformat(str(raw_date)).date()
        except ValueError:
            try:
                return datetime.strptime(str(raw_date), "%Y-%m-%d").date()
            except ValueError:
                return None
    timestamp = row.get("timestamp")
    if not timestamp:
        return None
    try:
        return datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _within_reentry_cooldown(exit_date: str, as_of: datetime, cooldown_days: int) -> bool:
    try:
        parsed_exit = datetime.strptime(exit_date, "%Y-%m-%d").date()
    except ValueError:
        return False
    return 0 <= (_utc(as_of).date() - parsed_exit).days <= int(cooldown_days or 0)


def _quote_to_payload(quote: MarketDataQuote, *, now: datetime) -> dict[str, Any]:
    quote_time = quote.quote_time_iso()
    if quote.quote_time is not None:
        quote_age = max(0.0, (_utc(now) - _utc(quote.quote_time)).total_seconds())
    else:
        quote_age = quote.freshness_seconds
    return {
        "ticker": quote.ticker,
        "bid": quote.bid,
        "ask": quote.ask,
        "last": quote.last,
        "mark": quote.mark,
        "open_price": quote.open_price,
        "quote_time": quote_time,
        "freshness_seconds": quote_age,
        "market_session": quote.market_session,
        "spread_bps": quote.spread_bps,
        "source": quote.source,
        "last_quote_update": quote.last_quote_update_iso() or now.isoformat(),
    }


EXIT_TRACE_RULES = (
    "hard_stop",
    "thesis_invalidation",
    "market_failure",
    "event_exhaustion",
    "early_protection",
    "profit_protection",
    "trailing_stop",
    "time_stop",
)


def _exit_decision_trace(review: dict[str, Any]) -> list[dict[str, Any]]:
    trigger = str(review.get("trigger") or "no_exit")
    trace: list[dict[str, Any]] = []
    triggered = False
    for rule in EXIT_TRACE_RULES:
        if triggered:
            status = "skipped_after_trigger"
        elif rule == trigger:
            status = "triggered"
            triggered = True
        else:
            status = "not_triggered"
        trace.append({"rule": rule, "status": status})
    return trace


def _build_blocker_attribution(
    *,
    signal_rows: list[dict[str, Any]],
    gate_blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for row in signal_rows:
        reason = row.get("blocked_reason")
        if not reason:
            continue
        rows.append(_blocker_row(row, str(reason), _blocker_stage(str(reason), row)))
    for row in gate_blocks:
        reason = row.get("execution_gate_block_reason")
        if not reason:
            continue
        rows.append(_blocker_row(row, str(reason), "execution_gate"))

    by_reason: dict[str, int] = {}
    by_stage: dict[str, int] = {}
    for row in rows:
        reason = str(row["blocked_reason"])
        stage = str(row["blocker_stage"])
        by_reason[reason] = by_reason.get(reason, 0) + 1
        by_stage[stage] = by_stage.get(stage, 0) + 1

    traded_total = sum(1 for row in signal_rows if bool(row.get("paper_trade_created")))
    return {
        "blocked_total": len(rows),
        "traded_total": traded_total,
        "by_reason": dict(sorted(by_reason.items())),
        "by_stage": dict(sorted(by_stage.items())),
        "rows": rows,
    }


def _blocker_row(row: dict[str, Any], reason: str, stage: str) -> dict[str, Any]:
    return {
        "ticker": row.get("ticker"),
        "side": row.get("side") or ("SELL" if row.get("signal_state") == "EXIT" else "BUY"),
        "rank": row.get("rank"),
        "blocked_reason": reason,
        "blocker_stage": stage,
        "execution_tier": row.get("execution_tier"),
        "signal_state": row.get("signal_state"),
    }


def _blocker_stage(reason: str, row: dict[str, Any]) -> str:
    if reason in {"stale_quote", "after_hours_stale_quote", "missing_quote", "missing_bid_ask", "missing_quote_time"}:
        return "quote"
    if reason in {"outside_regular_trading_hours", "outside_regular_session"}:
        return "market_session"
    if reason in {
        "insufficient_price_history_at_entry",
        "stage_4_decline_at_entry",
        "stale_setup_maturity_error_artifact",
        "structural_stage_price_sanity_failed",
        "setup_maturity_stage_error",
    }:
        return "setup_maturity"
    if reason == "orb_below_open_price":
        return "open_price_filter"
    if reason in {"buyday_entry_engine_waiting", "buyday_intraday_history_stale_or_missing"}:
        return "buyday_entry_engine"
    if reason == "risk_off_pause" or bool(row.get("risk_off_paused")):
        return "risk_off"
    if reason in {"duplicate_trade_judgment_bucket", "same_ticker_daily_open_limit", "duplicate_same_day_open", "recent_exit_cooldown"}:
        return "ledger_duplicate_or_cooldown"
    return "simulator_eligibility"


def _build_shadow_run_events(
    *,
    run_id: str,
    run_timestamp: datetime,
    quotes: dict[str, MarketDataQuote],
    candidates: list[dict[str, Any]],
    gate_blocks: list[dict[str, Any]],
    exit_reviews: list[dict[str, Any]],
    paper_trades: list[dict[str, Any]],
    ledger: Any,
    daily_report: dict[str, Any],
) -> list[dict[str, Any]]:
    events = [
        _shadow_run_event(
            run_id,
            run_timestamp,
            "QuoteSnapshot",
            {
                "quote_tickers": sorted(quotes),
                "quote_count": len(quotes),
                "quotes": {ticker: _quote_to_payload(quote, now=run_timestamp) for ticker, quote in sorted(quotes.items())},
            },
        ),
        _shadow_run_event(
            run_id,
            run_timestamp,
            "CandidateSnapshot",
            {
                "candidate_count": len(candidates),
                "tickers": [str(row.get("ticker") or "").upper() for row in candidates if row.get("ticker")],
            },
        ),
        _shadow_run_event(
            run_id,
            run_timestamp,
            "GateDecision",
            {
                "blocked_count": len(gate_blocks),
                "blocked_rows": [
                    {
                        "ticker": row.get("ticker"),
                        "rank": row.get("rank"),
                        "execution_gate_block_reason": row.get("execution_gate_block_reason"),
                    }
                    for row in gate_blocks
                ],
            },
        ),
    ]
    if exit_reviews:
        events.append(
            _shadow_run_event(
                run_id,
                run_timestamp,
                "ExitReview",
                {
                    "review_count": len(exit_reviews),
                    "reviews": [
                        {
                            "ticker": row.get("ticker"),
                            "decision": row.get("decision"),
                            "trigger": row.get("trigger"),
                            "decision_trace": row.get("decision_trace"),
                        }
                        for row in exit_reviews
                    ],
                },
            )
        )
    if paper_trades:
        events.append(
            _shadow_run_event(
                run_id,
                run_timestamp,
                "PaperFill",
                {
                    "paper_trade_count": len(paper_trades),
                    "trades": [
                        {
                            "paper_trade_id": row.get("paper_trade_id"),
                            "ticker": row.get("ticker"),
                            "side": row.get("side"),
                            "quantity": row.get("quantity"),
                            "simulated_fill_price": row.get("simulated_fill_price"),
                            "fill_price_source": row.get("fill_price_source"),
                        }
                        for row in paper_trades
                    ],
                },
            )
        )
    events.extend(
        [
            _shadow_run_event(
                run_id,
                run_timestamp,
                "LedgerMutation",
                {
                    "open_position_count": len(getattr(ledger, "open_positions", {}) or {}),
                    "open_tickers": sorted((getattr(ledger, "open_positions", {}) or {}).keys()),
                    "opened_dates_count": len(getattr(ledger, "opened_dates", set()) or set()),
                    "closed_dates_count": len(getattr(ledger, "closed_dates", set()) or set()),
                },
            ),
            _shadow_run_event(
                run_id,
                run_timestamp,
                "DailyReport",
                {
                    "daily_verdict": daily_report.get("daily_verdict"),
                    "paper_trades_opened": daily_report.get("paper_trades_opened"),
                    "paper_trades_closed": daily_report.get("paper_trades_closed"),
                    "blocker_attribution": daily_report.get("blocker_attribution"),
                },
            ),
        ]
    )
    return events


def _shadow_run_event(
    run_id: str,
    run_timestamp: datetime,
    event_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "timestamp": run_timestamp.isoformat(),
        "event_type": event_type,
        "payload": payload,
    }


def _best_mark(q: "MarketDataQuote") -> float:
    """Return the best available mark price for a quote.

    Priority: mark → last → (bid+ask)/2 → 0.0.
    Uses explicit None checks so that a valid 0.0 mark is not skipped.
    """
    if q.mark is not None:
        return float(q.mark)
    if q.last is not None:
        return float(q.last)
    if q.bid is not None and q.ask is not None:
        return (float(q.bid) + float(q.ask)) / 2.0
    return 0.0


def _is_shadow_entry_candidate(row: dict[str, Any]) -> bool:
    if is_risk_reducing_action(row):
        return False
    if str(row.get("execution_tier") or "").lower() == "exit":
        return False
    return bool(row.get("initial_probe_eligible")) or str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _mark_entry_blocked(
    row: dict[str, Any],
    *,
    stage: str,
    reason: str,
    severity: BlockerSeverity = BlockerSeverity.HARD_BLOCK,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    clone = dict(row)
    clone["initial_probe_eligible"] = False
    clone["signal_state"] = "WATCH"
    clone["execution_tier"] = "watch"
    clone["mapping_block_reason"] = reason
    clone["initial_probe_block_reason"] = clone.get("initial_probe_block_reason") or reason
    clone["blocked_reason"] = clone.get("blocked_reason") or reason
    add_blocker(
        clone,
        stage=stage,
        reason=reason,
        severity=severity,
        detail=detail,
    )
    return clone


def _load_structural_stage_errors(artifact_meta: dict[str, Any] | None) -> dict[str, str]:
    """Return {ticker: error_string} for structural-stage rows that errored.

    The setup-maturity ERROR stage originates upstream in the structural-stage
    artifact, which is the only place the underlying cause (e.g. price sanity
    failure) is recorded. We follow the setup-maturity artifact's recorded
    ``stage_artifact_source`` pointer, falling back to a sibling file. Any read
    failure yields an empty map so callers degrade to a generic reason.
    """
    if not isinstance(artifact_meta, dict):
        return {}
    candidates: list[Path] = []
    source = artifact_meta.get("stage_artifact_source")
    if source:
        candidates.append(Path(str(source)))
    setup_path = artifact_meta.get("path")
    if setup_path:
        candidates.append(Path(str(setup_path)).parent / "structural_stage_shadow.json")
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        stages = payload.get("stages") if isinstance(payload, dict) else None
        if not isinstance(stages, list):
            continue
        errors: dict[str, str] = {}
        for entry in stages:
            if not isinstance(entry, dict):
                continue
            ticker = str(entry.get("ticker") or "").upper().strip()
            error = entry.get("error")
            if ticker and error:
                errors[ticker] = str(error)
        return errors
    return {}


def _resolve_setup_maturity_error_reason(
    *,
    ticker: str,
    artifact_meta: dict[str, Any] | None,
    run_date: date,
    structural_errors: dict[str, str],
) -> tuple[str, dict[str, Any]]:
    """Map a setup-maturity ERROR stage to an accurate, non-misleading reason.

    ``setup_maturity_context_error`` reads like the setup itself is low quality;
    an ERROR stage actually means the upstream observation artifact failed. We
    distinguish a stale artifact (Lester is trusting an outdated observation)
    from a fresh artifact whose structural stage genuinely errored (e.g. a price
    sanity failure). Staleness takes precedence; the underlying structural error
    is always carried in the detail so nothing is hidden.
    """
    as_of_raw = artifact_meta.get("as_of") if isinstance(artifact_meta, dict) else None
    as_of_date: date | None = None
    if as_of_raw:
        try:
            as_of_date = date.fromisoformat(str(as_of_raw)[:10])
        except ValueError:
            as_of_date = None
    is_stale = as_of_date is not None and as_of_date < run_date
    structural_error = structural_errors.get(ticker.upper())
    detail = {
        "setup_maturity_as_of": as_of_raw,
        "setup_maturity_artifact_stale": bool(is_stale),
        "structural_stage_error": structural_error,
    }
    if is_stale:
        reason = "stale_setup_maturity_error_artifact"
    elif structural_error and "sanity" in structural_error.lower():
        reason = "structural_stage_price_sanity_failed"
    else:
        reason = "setup_maturity_stage_error"
    return reason, detail


def _apply_setup_maturity_soft_block(
    candidates: list[dict[str, Any]],
    *,
    artifact_meta: dict[str, Any] | None = None,
    run_date: date | None = None,
) -> list[dict[str, Any]]:
    """Block entry candidates when setup context says entry quality is invalid.

    This is a soft block used by Lester: keep rows in snapshot/shadow logs but mark
    them as non-actionable so execution is skipped and attribution remains available.
    """
    structural_errors = _load_structural_stage_errors(artifact_meta)
    resolve_date = run_date or datetime.now(timezone.utc).date()
    out: list[dict[str, Any]] = []
    for row in candidates:
        if not _is_shadow_entry_candidate(row):
            out.append(row)
            continue
        stage = str(row.get("setup_maturity_stage") or "").strip().upper()
        block_reason = None
        detail: dict[str, Any] = {
            "setup_maturity_stage": stage,
            "setup_maturity_label": row.get("setup_maturity_label"),
        }
        if stage == "INSUFFICIENT_DATA":
            block_reason = "insufficient_price_history_at_entry"
        elif stage == "STAGE_4_DECLINE":
            block_reason = "stage_4_decline_at_entry"
        elif stage == "ERROR":
            block_reason, error_detail = _resolve_setup_maturity_error_reason(
                ticker=str(row.get("ticker") or ""),
                artifact_meta=artifact_meta,
                run_date=resolve_date,
                structural_errors=structural_errors,
            )
            detail.update(error_detail)
        if block_reason is not None:
            clone = _mark_entry_blocked(
                row,
                stage="setup_maturity",
                reason=block_reason,
                severity=BlockerSeverity.SOFT_BLOCK,
                detail=detail,
            )
            clone["mapping_rule"] = clone.get("mapping_rule") or f"daily_selected_{block_reason}"
            clone["rank"] = max(int(clone.get("rank") or clone.get("final_rank") or 0), 999999)
            out.append(clone)
            continue
        out.append(row)
    return out


def _apply_open_price_entry_filter(
    candidates: list[dict[str, Any]],
    *,
    quotes: dict[str, MarketDataQuote],
) -> list[dict[str, Any]]:
    """Block new-entry candidates where current mark is at or below the day's open price.

    Exit rows pass through unchanged — only initial probe / deploy entries are filtered.
    If open_price is unavailable for a ticker, the candidate is allowed through (fail-open).
    """
    result: list[dict[str, Any]] = []
    for row in candidates:
        # Exits and non-entry rows always pass through
        if not _is_shadow_entry_candidate(row):
            result.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        quote = quotes.get(ticker)
        open_price = quote.open_price if quote is not None else None
        if open_price is None or open_price <= 0:
            # No open price available — fail-open, let the candidate through
            result.append(row)
            continue
        current_mark = _best_mark(quote)
        if current_mark > open_price:
            result.append(row)
        else:
            result.append(
                _mark_entry_blocked(
                    row,
                    stage="open_price_entry_filter",
                    reason="orb_below_open_price",
                    detail={
                        "open_price": float(open_price),
                        "current_mark": float(current_mark),
                    },
                )
            )
    return result


def _annotate_intraday_market_confirmation(
    candidates: list[dict[str, Any]],
    *,
    quotes: dict[str, MarketDataQuote],
    market_data_client: Any,
    run_timestamp: datetime,
) -> list[dict[str, Any]]:
    if not hasattr(market_data_client, "get_intraday_bars"):
        return candidates
    histories: dict[str, list[dict[str, Any]]] = {}
    tickers = {
        str(row.get("ticker") or "").upper()
        for row in candidates
        if _live_buyday_entry_candidate(row)
    }
    tickers.update({"QQQ", "SMH"})
    for ticker in sorted(ticker for ticker in tickers if ticker):
        try:
            rows = market_data_client.get_intraday_bars(ticker, frequency=5)
        except Exception:
            rows = []
        histories[ticker] = rows if isinstance(rows, list) else []

    qqq = _intraday_market_confirmation_state("QQQ", histories.get("QQQ") or [], quotes.get("QQQ"), run_timestamp)
    smh = _intraday_market_confirmation_state("SMH", histories.get("SMH") or [], quotes.get("SMH"), run_timestamp)
    out: list[dict[str, Any]] = []
    for row in candidates:
        if not _live_buyday_entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        own = _intraday_market_confirmation_state(ticker, histories.get(ticker) or [], quotes.get(ticker), run_timestamp)
        clone = dict(row)
        if own.get("vwap_at_run") is not None:
            clone["intraday_vwap"] = own.get("vwap_at_run")
        existing = clone.get("market_confirmation") if isinstance(clone.get("market_confirmation"), dict) else {}
        clone["market_confirmation"] = {
            **existing,
            "observation_only": True,
            "ticker_vwap_at_run": own.get("vwap_at_run"),
            "ticker_above_vwap": own.get("above_vwap"),
            "qqq_vwap_at_run": qqq.get("vwap_at_run"),
            "qqq_above_vwap": qqq.get("above_vwap"),
            "smh_vwap_at_run": smh.get("vwap_at_run"),
            "smh_above_vwap": smh.get("above_vwap"),
            "source": "intraday_bars_vwap",
        }
        out.append(clone)
    return out


def _intraday_market_confirmation_state(
    ticker: str,
    rows: list[dict[str, Any]],
    quote: MarketDataQuote | None,
    run_timestamp: datetime,
) -> dict[str, Any]:
    bars = _intraday_rows_at_or_before(rows, run_timestamp)
    vwap = _intraday_vwap(bars)
    mark = _best_mark(quote) if quote is not None else _float_or_none(bars[-1].get("close")) if bars else None
    return {
        "ticker": ticker,
        "effective_bars_at_run": len(bars),
        "vwap_at_run": vwap if vwap > 0 else None,
        "mark": mark,
        "above_vwap": None if mark is None or vwap <= 0 else mark >= vwap,
    }


def _load_live_buyday_entry_histories(
    candidates: list[dict[str, Any]],
    market_data_client: Any,
) -> dict[str, list[dict[str, Any]]]:
    if not hasattr(market_data_client, "get_intraday_bars"):
        return {}
    histories: dict[str, list[dict[str, Any]]] = {}
    tickers = sorted({
        str(row.get("ticker") or "").upper()
        for row in candidates
        if _live_buyday_entry_candidate(row)
    })
    for ticker in tickers:
        try:
            rows = market_data_client.get_intraday_bars(ticker, frequency=5)
        except Exception:
            rows = []
        histories[ticker] = rows if isinstance(rows, list) else []
    return histories


def _apply_live_buyday_entry_engine(
    candidates: list[dict[str, Any]],
    *,
    run_timestamp: datetime,
    histories: dict[str, list[dict[str, Any]]],
    mode: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if mode not in BUYDAY_ENTRY_ENGINE_MODES:
        raise ValueError(f"Unsupported buyday entry engine: {mode}")
    out: list[dict[str, Any]] = []
    stats = {"blocked": 0, "confirmed": 0, "unavailable": 0}
    for row in candidates:
        if not _live_buyday_entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        rows = histories.get(ticker) or []
        diag = _live_buyday_entry_diagnostic(rows, run_timestamp, mode)
        if diag["confirmed"]:
            clone = dict(row)
            clone["entry_engine"] = mode
            clone["entry_engine_signal"] = "confirmed"
            out.append(clone)
            stats["confirmed"] += 1
            continue
        # Distinguish "today's VWAP input is missing/stale" (can't evaluate the gate)
        # from "today's bars exist but price has not cleared VWAP yet" (genuine wait).
        stale_or_missing = diag["effective_bars_at_run"] < 2
        reason = (
            "buyday_intraday_history_stale_or_missing"
            if stale_or_missing
            else "buyday_entry_engine_waiting"
        )
        clone = _mark_entry_blocked(
            row,
            stage="buyday_entry_engine",
            reason=reason,
            detail={
                "mode": mode,
                "raw_bars_available": diag["raw_bars_available"],
                "effective_bars_at_run": diag["effective_bars_at_run"],
                "last_bar_date": diag["last_bar_date"],
                "run_date": diag["run_date"],
                "vwap_at_run": diag["vwap_at_run"],
                "current_close": diag["current_close"],
                "gap_to_vwap": diag["gap_to_vwap"],
            },
        )
        clone["entry_engine"] = mode
        clone["entry_engine_signal"] = f"waiting_for_{mode}_confirmation"
        out.append(clone)
        stats["blocked"] += 1
        if stale_or_missing:
            stats["unavailable"] += 1
    return out, stats


def _live_buyday_entry_candidate(row: dict[str, Any]) -> bool:
    if is_risk_reducing_action(row):
        return False
    if str(row.get("execution_tier") or "").lower() == "exit":
        return False
    return bool(row.get("initial_probe_eligible")) or str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _live_buyday_entry_confirmed(
    rows: list[dict[str, Any]],
    run_timestamp: datetime,
    mode: str,
) -> bool:
    return bool(_live_buyday_entry_diagnostic(rows, run_timestamp, mode)["confirmed"])


def _live_buyday_entry_diagnostic(
    rows: list[dict[str, Any]],
    run_timestamp: datetime,
    mode: str,
) -> dict[str, Any]:
    """Evaluate buyday entry confirmation and report why it did or did not fire.

    ``effective_bars_at_run`` is the count of *today's* bars at or before the run
    timestamp — the only bars used to compute today's VWAP. When Schwab returns
    only a prior session's intraday history, this is 0 even if raw rows are present,
    which is the honest signal that today's VWAP input is missing/stale.
    """
    run_ts = _utc(run_timestamp)
    bars = _intraday_rows_at_or_before(rows, run_timestamp)
    diag: dict[str, Any] = {
        "confirmed": False,
        "raw_bars_available": len(rows),
        "effective_bars_at_run": len(bars),
        "last_bar_date": _latest_intraday_date(rows),
        "run_date": run_ts.date().isoformat(),
        "vwap_at_run": None,
        "current_close": None,
        "gap_to_vwap": None,
    }
    if len(bars) < 2:
        return diag
    current_close = _float_or_none(bars[-1].get("close"))
    diag["current_close"] = current_close
    if current_close is None:
        return diag
    vwap = _intraday_vwap(bars)
    if vwap <= 0:
        return diag
    diag["vwap_at_run"] = vwap
    diag["gap_to_vwap"] = current_close - vwap
    if mode == "vwap_soft":
        diag["confirmed"] = current_close >= vwap * (1 - VWAP_SOFT_TOLERANCE_PCT)
        return diag
    if current_close <= vwap:
        return diag
    if mode == "vwap_only":
        diag["confirmed"] = True
        return diag
    opening_range_high = _float_or_none(bars[0].get("high"))
    diag["confirmed"] = opening_range_high is not None and current_close > opening_range_high
    return diag


def _latest_intraday_date(rows: list[dict[str, Any]]) -> str | None:
    latest: datetime | None = None
    for row in rows:
        ts = _parse_intraday_timestamp(row.get("datetime") or row.get("timestamp"))
        if ts is None:
            continue
        ts = _utc(ts)
        if latest is None or ts > latest:
            latest = ts
    return latest.date().isoformat() if latest is not None else None


def _intraday_rows_at_or_before(
    rows: list[dict[str, Any]],
    run_timestamp: datetime,
) -> list[dict[str, Any]]:
    run_ts = _utc(run_timestamp)
    clean: list[tuple[datetime, dict[str, Any]]] = []
    for row in rows:
        ts = _parse_intraday_timestamp(row.get("datetime") or row.get("timestamp"))
        if ts is None:
            continue
        ts = _utc(ts)
        if ts.date() == run_ts.date() and ts <= run_ts:
            clean.append((ts, row))
    clean.sort(key=lambda item: item[0])
    return [row for _ts, row in clean]


def _intraday_vwap(rows: list[dict[str, Any]]) -> float:
    total_volume = 0.0
    weighted = 0.0
    for row in rows:
        high = _float_or_none(row.get("high"))
        low = _float_or_none(row.get("low"))
        close = _float_or_none(row.get("close"))
        volume = _float_or_none(row.get("volume")) or 0.0
        if high is None or low is None or close is None or volume <= 0:
            continue
        typical = (high + low + close) / 3.0
        total_volume += volume
        weighted += typical * volume
    return weighted / total_volume if total_volume > 0 else 0.0


def _parse_intraday_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _apply_risk_off_entry_pause(
    candidates: list[dict[str, Any]],
    *,
    cfg: ShadowLiveConfig,
    run_timestamp: datetime,
    state: dict[str, Any] | None = None,
    override_active: bool = False,
    cache_dir: str | Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if state is None:
        state = compute_risk_off_state(cfg=cfg, as_of=run_timestamp, cache_dir=cache_dir)
    else:
        state = dict(state)
    risk_off = bool(state.get("risk_off"))
    enabled = bool(getattr(cfg, "risk_off_pause_enabled", True))
    long_term_risk_off = bool(state.get("long_term_risk_off"))
    short_term_risk_off = str(state.get("short_term_risk_state") or "") == "RISK_OFF_SHORT"
    legacy_hard_risk_off = risk_off and "long_term_risk_off" not in state and not short_term_risk_off
    hard_pause = bool(long_term_risk_off or legacy_hard_risk_off)
    pause_entries = bool(enabled and hard_pause and not override_active)
    pause_adds = bool(getattr(cfg, "risk_off_pause_adds", True))
    paused_count = 0
    gated: list[dict[str, Any]] = []

    for candidate in candidates:
        row = dict(candidate)
        row["risk_off_paused"] = False
        row["risk_off_override"] = False
        row["risk_off_state"] = state
        row["audit_action_type"] = row.get("audit_action_type") or derive_action_type(row)
        if is_risk_reducing_action(row):
            row["risk_off_entry_pause_skipped"] = True
            row["risk_off_entry_pause_skip_reason"] = "risk_reducing_action"
            gated.append(row)
            continue
        is_add = bool(row.get("followthrough_add_eligible") or row.get("add_allowed"))
        if pause_entries and (pause_adds or not is_add):
            legacy_reason = "risk_off_pause"
            stack_reason = "risk_off_pause_adds" if pause_adds else legacy_reason
            row["blocked_reason"] = row.get("blocked_reason") or legacy_reason
            row["initial_probe_block_reason"] = row.get("initial_probe_block_reason") or legacy_reason
            add_blocker(
                row,
                stage="risk_off_entry_pause",
                reason=stack_reason,
                severity=BlockerSeverity.HARD_BLOCK,
                detail={
                    "pause_adds": pause_adds,
                    "short_term_warning": bool(state.get("short_term_warning")),
                    "proxy": getattr(cfg, "risk_off_index_symbol", "QQQ"),
                },
            )
            row["audit_final_action"] = FinalAction.BLOCK.value
            row["risk_off_paused"] = True
            paused_count += 1
        elif enabled and hard_pause and override_active:
            row["risk_off_override"] = True
        gated.append(row)

    state.update(
        action="PAUSE_ENTRIES" if pause_entries else "REDUCE_ENTRIES" if enabled and short_term_risk_off and not long_term_risk_off else "NORMAL",
        paused_count=paused_count,
        override_active=bool(override_active),
        pause_adds=pause_adds,
        pause_enabled=enabled,
    )
    if cache_dir is not None:
        write_json(Path(cache_dir) / "risk_off_state.json", state)
    return gated, state


def _risk_off_override_active(output_dir: str | Path) -> bool:
    path = Path(output_dir) / "risk_off_override.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(payload, dict):
        return False
    return bool(payload.get("force_allow_entries"))


def _freshest_quotes(*quote_sets: dict[str, MarketDataQuote]) -> dict[str, MarketDataQuote]:
    merged: dict[str, MarketDataQuote] = {}
    for quote_set in quote_sets:
        for ticker, quote in quote_set.items():
            current = merged.get(ticker)
            if current is None or _quote_sort_time(quote) >= _quote_sort_time(current):
                merged[ticker] = quote
    return merged


def _quote_sort_time(quote: MarketDataQuote) -> datetime:
    value = quote.quote_time or quote.last_quote_update
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return _utc(value)


def _latest_bridge_report() -> dict[str, Any] | None:
    path = _ROOT / "runtime" / "bridge_equivalence" / "bridge_equivalence_report.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


if __name__ == "__main__":
    main()
