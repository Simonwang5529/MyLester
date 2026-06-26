#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

from last_week_shadowlive_30m_backtest import _execution_metrics, _fetch_30m_history, _quote_from_row
from phase13_schwab_shadow_live import (
    _exit_candidates_from_open_positions,
    _update_open_position_mark_paths,
)
from mypeice.agents.investment.shadow_live.paper_execution_simulator import (
    ShadowLiveConfig,
    ShadowPositionLedger,
    simulate_shadow_run,
)
from mypeice.agents.investment.shadow_live.atr_proxy_summary import (
    summarize_atr_proxy_challenger,
)
from mypeice.agents.investment.shadow_live.pp_conditioned_summary import (
    summarize_pp_conditioned_challenger,
)
from mypeice.agents.investment.shadow_live.entry_risk_sizing import (
    annotate_entry_risk_rows,
)
from mypeice.agents.investment.shadow_live.execution_gate import (
    DEFAULT_PORTFOLIO_EXECUTION_GATE,
    ExecutionGateState,
    PortfolioExecutionGate,
    apply_portfolio_execution_gate,
    record_execution_gate_blocks,
)
from mypeice.agents.investment.shadow_live.lester_engine_profile import (
    LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
    LESTER_ENGINE_TIME_STOP_DAYS,
    lester_execution_gate,
    lester_shadow_live_config,
)
from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

DEFAULT_RUNTIME_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_historical_capture_60d"
DEFAULT_OUTPUT_DIR = DEFAULT_RUNTIME_DIR / "artifact_shadow_replay"
DEFAULT_ENTRY_REBALANCE_ANCHOR_DATE = "2020-01-01"
MOMENTUM_52W_DAILY_PANEL_PATH = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase13 replay from persisted daily selector artifacts and 30m quote bars.")
    parser.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--core-position-pct", type=float, default=None)
    parser.add_argument("--extended-position-pct", type=float, default=None)
    parser.add_argument("--max-new-buys-per-day", type=int, default=None)
    parser.add_argument("--max-concurrent-positions", type=int, default=None)
    parser.add_argument("--max-gross-exposure-pct", type=float, default=None)
    parser.add_argument("--min-cash-buffer-pct", type=float, default=0.0)
    parser.add_argument("--use-default-execution-gate", action="store_true")
    parser.add_argument(
        "--use-lester-live-profile",
        action="store_true",
        help=(
            "Use the same Lester Engine profile as shadow live: 30m, first_cluster, "
            "20%% core/15%% extended, vwap_only buyday entry, TS21, and Lester portfolio gate."
        ),
    )
    parser.add_argument(
        "--entry-rebalance-days",
        type=int,
        default=None,
        help="Allow new entries only every N trading days while still evaluating exits every snapshot. (DEPRECATED: start-date artifact; prefer --entry-window-mode per_ticker_3d)",
    )
    parser.add_argument(
        "--entry-window-mode",
        choices=["per_ticker_3d", "per_ticker_3d_soft_stale", "setup_confirmed_3d"],
        default=None,
        help="Per-ticker N-trading-day entry window gate. per_ticker_3d drops expired candidates; per_ticker_3d_soft_stale keeps stale candidates eligible but labels them before ORB/VWAP; setup_confirmed_3d starts the 3D clock only after ORB/VWAP confirms.",
    )
    parser.add_argument(
        "--entry-priority-mode",
        choices=["score", "score_momentum_52w"],
        default=None,
        help=(
            "Audit/experiment: rank confirmed entry candidates by entry_priority_score before portfolio gate instead of raw rank. "
            "score_momentum_52w adds a replay-only 52w momentum soft overlay."
        ),
    )
    parser.add_argument(
        "--trade-start",
        default=None,
        help="YYYY-MM-DD: truncate trade execution/PnL to this date onward while candidate/window/episode state still uses the full canonical history. Use with a single canonical full-history artifact for clean start-date sensitivity (no warmup drift).",
    )
    parser.add_argument(
        "--execution-warmup-trading-days",
        type=int,
        default=0,
        help="How many trading days before --trade-start are loaded for state recovery and candidate window state. Set 0 for hard cutoff.",
    )
    parser.add_argument(
        "--enable-slot-replacement",
        action="store_true",
        help="Audit-only: when concurrent cap is hit, replace the lowest-priority open slot when new candidate quality is strong enough.",
    )
    parser.add_argument(
        "--enable-winner-add-overlay",
        action="store_true",
        help="Experiment-only: use spare gross exposure only for adding to existing winning positions, not for new tickers.",
    )
    parser.add_argument(
        "--winner-add-gross-ceiling-pct",
        type=float,
        default=0.55,
        help="Experiment-only gross ceiling for winner add overlay.",
    )
    parser.add_argument(
        "--winner-add-position-cap-pct",
        type=float,
        default=0.25,
        help="Experiment-only per-ticker current-notional cap for winner add overlay.",
    )
    parser.add_argument(
        "--winner-add-min-return-pct",
        type=float,
        default=0.05,
        help="Experiment-only minimum current return before an existing position can receive an add.",
    )
    parser.add_argument(
        "--slot-replacement-threshold",
        type=float,
        default=0.5,
        help="Require candidate score to beat the replaced position score by at least this margin.",
    )
    parser.add_argument(
        "--entry-rebalance-anchor-date",
        default=None,
        help=(
            "Optional YYYY-MM-DD calendar anchor for entry rebalance cadence; "
            "defaults to a fixed calendar anchor (2020-01-01 nearest trading day) for start-date invariance."
        ),
    )
    parser.add_argument(
        "--buyday-entry-engine",
        choices=(
            "orb_vwap",
            "vwap_only",
            "vwap_or_green_reclaim",
            "vwap_or_green_reclaim_top3",
            "vwap_or_green_reclaim_score58",
        ),
        default=None,
        help=(
            "On allowed entry days, wait for an intraday entry trigger before opening new positions. "
            "vwap_or_green_reclaim is replay-only research: accept VWAP confirmation or a green current "
            "30m bar that has reclaimed the session open. The top3/score58 variants constrain that "
            "green-reclaim fallback to higher-quality candidates."
        ),
    )
    parser.add_argument(
        "--green-reclaim-rank-limit",
        type=int,
        default=None,
        help=(
            "Replay-only filter for vwap_or_green_reclaim: accept the green-reclaim fallback only "
            "when rank <= this value. VWAP confirmation is still accepted for all ranks."
        ),
    )
    parser.add_argument(
        "--green-reclaim-min-score",
        type=float,
        default=None,
        help=(
            "Replay-only filter for vwap_or_green_reclaim: accept the green-reclaim fallback only "
            "when score >= this value. VWAP confirmation is still accepted for all scores."
        ),
    )
    parser.add_argument(
        "--green-reclaim-reject-chasing",
        action="store_true",
        default=False,
        help=(
            "Replay-only filter for vwap_or_green_reclaim: reject the green-reclaim fallback when "
            "setup_quality_components.chasing_penalty_bucket is present and not 'none'. "
            "VWAP confirmation is still accepted."
        ),
    )
    parser.add_argument(
        "--open-price-entry-filter",
        choices=("off", "gate", "green_bar_rank2_no_chase_bypass"),
        default="off",
        help=(
            "Replay-only research gate for the live open-price entry filter. gate blocks new entries "
            "when the current completed bar is not above the session open. green_bar_rank2_no_chase_bypass "
            "keeps that gate but allows rank<=2, no-chase candidates when the current completed bar is green."
        ),
    )
    parser.add_argument(
        "--stocks-in-play-orb-vwap-challenger",
        choices=("off", "observe", "gate"),
        default="off",
        help=(
            "Research challenger from ORB literature. observe annotates candidates only; "
            "gate blocks entries unless opening relative volume and ORB/VWAP confirm. "
            "Replay-only; does not affect live execution."
        ),
    )
    parser.add_argument(
        "--stocks-in-play-min-opening-relative-volume",
        type=float,
        default=1.5,
        help="Minimum first-bar relative volume versus prior sessions for stocks-in-play challenger.",
    )
    parser.add_argument(
        "--momentum-52w-challenger",
        choices=("off", "observe", "gate"),
        default="off",
        help=(
            "Research challenger: 52-week high proximity + medium-term momentum filter (George/Hwang, Jegadeesh/Titman). "
            "observe annotates candidates only; gate blocks junk entries "
            "(>35%% off 52w high AND negative 6m RS). Replay-only."
        ),
    )
    parser.add_argument(
        "--momentum-52w-daily-panel",
        default=None,
        help="Path to daily price panel CSV (ticker,date,open,high,low,close,volume). Defaults to pool74 panel.",
    )
    parser.add_argument(
        "--momentum-52w-min-price-to-high",
        type=float,
        default=0.65,
        help="Gate: block candidates with price_to_52w_high below this threshold (default 0.65, i.e. >35%% off high).",
    )
    parser.add_argument(
        "--momentum-52w-min-6m-rs",
        type=float,
        default=-0.05,
        help="Gate: block candidates with 6m RS skip-1m below this threshold (default -0.05).",
    )
    parser.add_argument(
        "--retention-signal",
        choices=("baseline", "trend_persistence", "rotation"),
        default="baseline",
        help=(
            "Signal used in lifecycle review. "
            "'baseline' = short_horizon_state downgrade check for dropped tickers. "
            "'trend_persistence' = since-entry price trend score (>=50 = keep) for dropped tickers. "
            "'rotation' = exit weakening positions (C score < threshold) when a better candidate is available."
        ),
    )
    parser.add_argument(
        "--rotation-score-threshold",
        type=float,
        default=45.0,
        help="rotation mode: exit position if C score < threshold and a better candidate exists (default 45.0).",
    )
    parser.add_argument(
        "--rotation-min-age-days",
        type=int,
        default=5,
        help="rotation mode: minimum trading days held before rotation is considered (default 5).",
    )
    parser.add_argument(
        "--hard-stop-min-distance-pct",
        type=float,
        default=None,
        help="Audit-only: widen persisted hard stops to at least this distance from entry before ExitEngine review.",
    )
    parser.add_argument(
        "--time-stop-days",
        type=int,
        default=None,
        help="Audit-only: override ExitEngine time_stop_days (holding-day cap).",
    )
    parser.add_argument(
        "--trailing-giveback-pct",
        type=float,
        default=None,
        help="ExitEngine trailing_giveback_pct (default 0.10). Lower = tighter trailing stop.",
    )
    parser.add_argument(
        "--trailing-activation-return",
        type=float,
        default=None,
        help="ExitEngine trailing_activation_return (default 0.10). Peak return that activates trailing stop.",
    )
    parser.add_argument(
        "--probe-rank-limit",
        type=int,
        default=None,
        help="ShadowLiveConfig probe_rank_limit (default 5). Tickers with rank > limit need cluster permission.",
    )
    parser.add_argument(
        "--winner-floor-execution",
        choices=("off", "v2_floor2pct"),
        default="off",
        help=(
            "Replay-only challenger: materialize winner-floor observation as a paper SELL/trim. "
            "Does not affect live/shadow observation semantics."
        ),
    )
    parser.add_argument(
        "--atr-proxy-challenger",
        choices=("off", "observe"),
        default="off",
        help=(
            "Observation-only challenger: enable atr_proxy_enabled so each exit review records "
            "atr_proxy_* evidence (range/giveback/stop/exit_if_atr_proxy/divergence). "
            "Never materializes a SELL; does not change ExitDecision."
        ),
    )
    parser.add_argument(
        "--pp-conditioned-challenger",
        choices=("off", "observe"),
        default="off",
        help=(
            "Observation-only challenger: enable profit_protection_conditioned so each exit "
            "review records pp_conditioned_* evidence (return_giveback_pct/exit_if_pp_conditioned/"
            "divergence). Never materializes a SELL; does not change ExitDecision."
        ),
    )
    parser.add_argument(
        "--exit-policy",
        choices=("baseline", "atr_proxy_policy", "pp_conditioned_policy", "combo_policy"),
        default="baseline",
        help=(
            "Replay-only counterfactual exit policy. baseline preserves current ExitEngine behavior; "
            "policy modes materialize challenger evidence inside artifact replay only."
        ),
    )
    parser.add_argument(
        "--entry-risk-challenger",
        choices=("off", "observe"),
        default="off",
        help=(
            "Replay-only entry-cohort risk layer. observe annotates each entry candidate "
            "with hard-stop distance, 30m-bar ATR proxy, and high-volatility labels before "
            "the portfolio gate. Never touches live shadow execution."
        ),
    )
    parser.add_argument(
        "--entry-risk-policy",
        choices=("baseline", "risk_sizing", "cold_start", "risk_sizing_cold_start"),
        default="baseline",
        help=(
            "Materialization policy for the entry-risk challenger (replay-only). "
            "baseline annotates only; risk_sizing sizes positions by per-trade risk budget; "
            "cold_start caps gross exposure during the first N trading days; "
            "risk_sizing_cold_start applies both."
        ),
    )
    parser.add_argument(
        "--entry-risk-per-trade-budget-pct",
        type=float,
        default=0.006,
        help="Per-trade NAV risk budget used to size positions from hard-stop distance (default 0.006).",
    )
    parser.add_argument(
        "--cold-start-trading-days",
        type=int,
        default=5,
        help="Number of initial trading days the cold-start gross cap applies to (default 5).",
    )
    parser.add_argument(
        "--cold-start-max-gross-exposure-pct",
        type=float,
        default=0.30,
        help="Maximum projected gross exposure during the cold-start window (default 0.30).",
    )
    parser.add_argument(
        "--emit-selection-trace",
        action="store_true",
        default=False,
        help=(
            "Instrumentation-only: write a selection_trace.json sidecar recording the furthest pipeline "
            "stage each candidate reached and its terminal disposition. DEFAULT OFF. "
            "Does not change any trading behavior."
        ),
    )
    args = parser.parse_args()
    config = lester_shadow_live_config() if args.use_lester_live_profile else None
    if args.core_position_pct is not None or args.extended_position_pct is not None or args.probe_rank_limit is not None:
        defaults = config or ShadowLiveConfig()
        core_pct = float(args.core_position_pct if args.core_position_pct is not None else defaults.initial_position_pct)
        extended_pct = float(args.extended_position_pct if args.extended_position_pct is not None else defaults.extended_alpha_initial_position_pct)
        probe_rank_limit = int(args.probe_rank_limit) if args.probe_rank_limit is not None else defaults.probe_rank_limit
        config = ShadowLiveConfig(
            cadence="30m",
            timestamp_bucket_minutes=30,
            trade_judgment_bucket_minutes=30,
            core_position_cap_pct=core_pct,
            initial_position_pct=core_pct,
            extended_position_cap_pct=extended_pct,
            extended_alpha_initial_position_pct=extended_pct,
            probe_rank_limit=probe_rank_limit,
            initial_probe_rank_mode="first_cluster",
            allow_extended_raw_signal_shadow_probe=False,
        )
    execution_gate = (
        lester_execution_gate()
        if args.use_lester_live_profile
        else DEFAULT_PORTFOLIO_EXECUTION_GATE if args.use_default_execution_gate else None
    )
    if (
        args.max_new_buys_per_day is not None
        or args.max_concurrent_positions is not None
        or args.max_gross_exposure_pct is not None
        or args.min_cash_buffer_pct
    ):
        gate_defaults = execution_gate
        execution_gate = PortfolioExecutionGate(
            max_new_buys_per_day=(
                args.max_new_buys_per_day
                if args.max_new_buys_per_day is not None
                else gate_defaults.max_new_buys_per_day if gate_defaults is not None else None
            ),
            max_concurrent_positions=(
                args.max_concurrent_positions
                if args.max_concurrent_positions is not None
                else gate_defaults.max_concurrent_positions if gate_defaults is not None else None
            ),
            max_gross_exposure_pct=(
                args.max_gross_exposure_pct
                if args.max_gross_exposure_pct is not None
                else gate_defaults.max_gross_exposure_pct if gate_defaults is not None else None
            ),
            min_cash_buffer_pct=float(args.min_cash_buffer_pct or 0.0),
        )
    buyday_entry_engine = (
        args.buyday_entry_engine
        if args.buyday_entry_engine is not None
        else LESTER_ENGINE_BUYDAY_ENTRY_ENGINE if args.use_lester_live_profile else None
    )
    time_stop_days = (
        args.time_stop_days
        if args.time_stop_days is not None
        else LESTER_ENGINE_TIME_STOP_DAYS if args.use_lester_live_profile else None
    )
    report = run_artifact_shadow_replay(
        runtime_dir=Path(args.runtime_dir),
        output_dir=Path(args.output_dir),
        config=config,
        execution_gate=execution_gate,
        entry_rebalance_days=args.entry_rebalance_days,
        entry_rebalance_anchor_date=args.entry_rebalance_anchor_date,
        buyday_entry_engine=buyday_entry_engine,
        green_reclaim_rank_limit=args.green_reclaim_rank_limit,
        green_reclaim_min_score=args.green_reclaim_min_score,
        green_reclaim_reject_chasing=args.green_reclaim_reject_chasing,
        open_price_entry_filter=args.open_price_entry_filter,
        stocks_in_play_orb_vwap_challenger=args.stocks_in_play_orb_vwap_challenger,
        stocks_in_play_min_opening_relative_volume=args.stocks_in_play_min_opening_relative_volume,
        momentum_52w_challenger=args.momentum_52w_challenger,
        momentum_52w_daily_panel_path=args.momentum_52w_daily_panel,
        momentum_52w_min_price_to_high=args.momentum_52w_min_price_to_high,
        momentum_52w_min_6m_rs=args.momentum_52w_min_6m_rs,
        entry_window_mode=args.entry_window_mode,
        entry_priority_mode=args.entry_priority_mode,
        trade_start=args.trade_start,
        execution_warmup_trading_days=args.execution_warmup_trading_days,
        enable_slot_replacement=args.enable_slot_replacement,
        slot_replacement_threshold=args.slot_replacement_threshold,
        enable_winner_add_overlay=args.enable_winner_add_overlay,
        winner_add_gross_ceiling_pct=args.winner_add_gross_ceiling_pct,
        winner_add_position_cap_pct=args.winner_add_position_cap_pct,
        winner_add_min_return_pct=args.winner_add_min_return_pct,
        hard_stop_min_distance_pct=args.hard_stop_min_distance_pct,
        time_stop_days=time_stop_days,
        trailing_giveback_pct=args.trailing_giveback_pct,
        trailing_activation_return=args.trailing_activation_return,
        retention_signal=args.retention_signal,
        rotation_score_threshold=args.rotation_score_threshold,
        rotation_min_age_days=args.rotation_min_age_days,
        winner_floor_execution=args.winner_floor_execution,
        atr_proxy_challenger=args.atr_proxy_challenger,
        pp_conditioned_challenger=args.pp_conditioned_challenger,
        exit_policy=args.exit_policy,
        entry_risk_challenger=args.entry_risk_challenger,
        entry_risk_policy=args.entry_risk_policy,
        entry_risk_per_trade_budget_pct=args.entry_risk_per_trade_budget_pct,
        cold_start_trading_days=args.cold_start_trading_days,
        cold_start_max_gross_exposure_pct=args.cold_start_max_gross_exposure_pct,
        emit_selection_trace=args.emit_selection_trace,
    )
    print(json.dumps(_compact_report(report), indent=2, sort_keys=True))


def run_artifact_shadow_replay(
    *,
    runtime_dir: Path,
    output_dir: Path,
    histories: dict[str, pd.DataFrame] | None = None,
    config: ShadowLiveConfig | None = None,
    execution_gate: PortfolioExecutionGate | None = None,
    entry_rebalance_days: int | None = None,
    entry_rebalance_anchor_date: str | None = None,
    buyday_entry_engine: str | None = None,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
    open_price_entry_filter: str = "off",
    stocks_in_play_orb_vwap_challenger: str = "off",
    stocks_in_play_min_opening_relative_volume: float = 1.5,
    momentum_52w_challenger: str = "off",
    momentum_52w_daily_panel_path: str | Path | None = None,
    momentum_52w_min_price_to_high: float = 0.65,
    momentum_52w_min_6m_rs: float = -0.05,
    entry_window_mode: str | None = None,
    entry_priority_mode: str | None = None,
    trade_start: str | None = None,
    execution_warmup_trading_days: int | None = 0,
    enable_slot_replacement: bool = False,
    slot_replacement_threshold: float = 0.0,
    enable_winner_add_overlay: bool = False,
    winner_add_gross_ceiling_pct: float = 0.55,
    winner_add_position_cap_pct: float = 0.25,
    winner_add_min_return_pct: float = 0.05,
    hard_stop_min_distance_pct: float | None = None,
    time_stop_days: int | None = None,
    trailing_giveback_pct: float | None = None,
    trailing_activation_return: float | None = None,
    retention_signal: str = "baseline",
    rotation_score_threshold: float = 45.0,
    rotation_min_age_days: int = 5,
    winner_floor_execution: str = "off",
    atr_proxy_challenger: str = "off",
    pp_conditioned_challenger: str = "off",
    exit_policy: str = "baseline",
    entry_risk_challenger: str = "off",
    entry_risk_policy: str = "baseline",
    entry_risk_per_trade_budget_pct: float = 0.006,
    cold_start_trading_days: int = 5,
    cold_start_max_gross_exposure_pct: float = 0.30,
    emit_selection_trace: bool = False,
) -> dict[str, Any]:
    valid_exit_policies = {"baseline", "atr_proxy_policy", "pp_conditioned_policy", "combo_policy"}
    if exit_policy not in valid_exit_policies:
        raise ValueError(f"unknown exit_policy: {exit_policy}")
    if entry_risk_challenger not in {"off", "observe"}:
        raise ValueError(f"unknown entry_risk_challenger: {entry_risk_challenger}")
    if open_price_entry_filter not in {"off", "gate", "green_bar_rank2_no_chase_bypass"}:
        raise ValueError(f"unknown open_price_entry_filter: {open_price_entry_filter}")
    valid_entry_risk_policies = {"baseline", "risk_sizing", "cold_start", "risk_sizing_cold_start"}
    if entry_risk_policy not in valid_entry_risk_policies:
        raise ValueError(f"unknown entry_risk_policy: {entry_risk_policy}")
    # A non-baseline policy implies observation (mirrors the exit_policy contract).
    if entry_risk_policy != "baseline" and entry_risk_challenger == "off":
        entry_risk_challenger = "observe"
    entry_risk_active = entry_risk_challenger == "observe"
    entry_risk_materialize_sizing = entry_risk_active and entry_risk_policy in {"risk_sizing", "risk_sizing_cold_start"}
    entry_risk_cold_start_active = entry_risk_active and entry_risk_policy in {"cold_start", "risk_sizing_cold_start"}
    if entry_priority_mode == "score_momentum_52w" and momentum_52w_challenger == "off":
        momentum_52w_challenger = "observe"
    materialize_atr_proxy = exit_policy in {"atr_proxy_policy", "combo_policy"}
    materialize_pp_conditioned = exit_policy in {"pp_conditioned_policy", "combo_policy"}
    if materialize_atr_proxy and atr_proxy_challenger == "off":
        atr_proxy_challenger = "observe"
    if materialize_pp_conditioned and pp_conditioned_challenger == "off":
        pp_conditioned_challenger = "observe"
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshots = _load_selector_snapshots(runtime_dir)
    tickers = sorted({row["ticker"] for snapshot in snapshots for row in snapshot["rows"] if row.get("ticker")})
    if histories is None:
        start, end = _history_window(snapshots)
        histories = _fetch_30m_history(tickers, start, end) if tickers and start and end else {}

    ledger = ShadowPositionLedger.empty()
    signal_rows: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    exit_reviews: list[dict[str, Any]] = []
    lifecycle_review_exits: list[dict[str, Any]] = []
    gate_state = ExecutionGateState()
    missing_quote_rows = 0
    cfg = config or ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30)
    all_trading_days = sorted({str(snapshot.get("as_of") or "") for snapshot in snapshots if snapshot.get("as_of")})
    resolved_entry_rebalance_anchor_date = entry_rebalance_anchor_date
    if entry_rebalance_days and not resolved_entry_rebalance_anchor_date:
        resolved_entry_rebalance_anchor_date = _default_entry_rebalance_anchor(
            all_trading_days,
            anchor_seed=DEFAULT_ENTRY_REBALANCE_ANCHOR_DATE,
        )
    snapshots_for_replay = snapshots
    all_trading_days_sorted = sorted({
        str(snapshot.get("as_of") or "") for snapshot in snapshots_for_replay if snapshot.get("as_of")
    })
    execution_days = _execution_trading_days(
        all_trading_days_sorted,
        trade_start=trade_start,
        warmup_trading_days=execution_warmup_trading_days,
    )
    process_days = set(execution_days)
    snapshots_for_execution = [
        snapshot
        for snapshot in snapshots_for_replay
        if str(snapshot.get("as_of") or "") in process_days
    ]
    entry_days = _entry_rebalance_days(
        all_trading_days_sorted,
        entry_rebalance_days,
        anchor_date=resolved_entry_rebalance_anchor_date,
    )
    window_episodes = (
        _candidate_window_episodes(
            snapshots_for_replay,
            all_trading_days_sorted,
            review_days=3,
            include_stale=entry_window_mode == "per_ticker_3d_soft_stale",
        )
        if entry_window_mode in {"per_ticker_3d", "per_ticker_3d_soft_stale"}
        else {}
    )
    setup_confirmed_selected_at: dict[str, str] = {}
    entry_priority_trace: list[dict[str, Any]] = []
    candidate_window_expired_blocked = 0
    candidate_window_stale_allowed = 0
    entry_blocked_by_rebalance_cadence = 0
    buyday_entry_engine_blocked = 0
    buyday_entry_engine_confirmed = 0
    buyday_entry_engine_stale_blocked = 0
    buyday_entry_engine_stale_confirmed = 0
    open_price_entry_filter_blocked = 0
    open_price_entry_filter_bypassed = 0
    stocks_in_play_stats: Counter = Counter()
    stocks_in_play_rows: list[dict[str, Any]] = []
    momentum_52w_stats: Counter = Counter()
    momentum_52w_rows: list[dict[str, Any]] = []
    momentum_52w_panel: dict[str, pd.DataFrame] = {}
    if momentum_52w_challenger != "off":
        _panel_path = Path(momentum_52w_daily_panel_path) if momentum_52w_daily_panel_path else MOMENTUM_52W_DAILY_PANEL_PATH
        momentum_52w_panel = _load_momentum_52w_panel(_panel_path)
    execution_slot_replacement_count = 0
    execution_slot_replacement_margin_sum = 0.0
    replacement_exit_count = 0
    winner_add_overlay_count = 0
    winner_add_overlay_blocked_counts: Counter = Counter()
    entry_priority_candidate_count = 0
    stage4_decline_entry_blocked_count = 0
    insufficient_data_entry_blocked_count = 0
    entry_risk_base_core_pct = max(0.0, min(float(cfg.core_position_cap_pct), float(cfg.initial_position_pct)))
    entry_risk_base_extended_pct = max(
        0.0, min(float(cfg.extended_position_cap_pct), float(cfg.extended_alpha_initial_position_pct))
    )
    entry_risk_rows: list[dict[str, Any]] = []
    entry_risk_observed_count = 0
    entry_risk_high_volatility_count = 0
    entry_risk_materialized_count = 0
    entry_risk_missing_stop_count = 0
    entry_risk_observed_pct_sum = 0.0
    entry_risk_materialized_pct_sum = 0.0
    entry_risk_reason_counts: Counter = Counter()
    cold_start_gate_active_day_set: set[str] = set()
    selection_trace_rows: list[dict[str, Any]] = []

    for snapshot in snapshots_for_execution:
        ts = pd.to_datetime(snapshot["generated_at"], utc=True, errors="coerce")
        if pd.isna(ts):
            continue
        as_of = str(snapshot.get("as_of") or "")
        quotes = _quotes_for_snapshot(
            snapshot["rows"],
            ts,
            histories,
            extra_tickers=ledger.open_positions.keys(),
        )
        missing_quote_rows += sum(1 for row in snapshot["rows"] if str(row.get("ticker") or "").upper() not in quotes)
        _update_open_position_mark_paths(
            ledger=ledger,
            quotes=quotes,
            run_timestamp=ts.to_pydatetime(),
            config=cfg,
        )
        exit_candidates, snapshot_exit_reviews = _exit_candidates_from_open_positions(
            ledger=ledger,
            quotes=quotes,
            run_timestamp=ts.to_pydatetime(),
            hard_stop_min_distance_pct=hard_stop_min_distance_pct,
            time_stop_days=time_stop_days,
            trailing_giveback_pct=trailing_giveback_pct,
            trailing_activation_return=trailing_activation_return,
            materialize_winner_floor=winner_floor_execution == "v2_floor2pct",
            atr_proxy_enabled=atr_proxy_challenger == "observe",
            profit_protection_conditioned_enabled=pp_conditioned_challenger == "observe",
            materialize_atr_proxy=materialize_atr_proxy,
            materialize_profit_protection_conditioned=materialize_pp_conditioned,
        )
        exit_reviews.extend(snapshot_exit_reviews)
        review_exit_candidates = _lifecycle_review_exit_candidates(
            snapshot,
            ledger=ledger,
            trading_days=all_trading_days_sorted,
            histories=histories,
            as_of_ts=ts,
            retention_signal=retention_signal,
            rotation_score_threshold=rotation_score_threshold,
            rotation_min_age_days=rotation_min_age_days,
        )
        lifecycle_review_exits.extend(review_exit_candidates)
        rows_for_entry = snapshot["rows"]
        if emit_selection_trace:
            _snapshot_trace = _trace_base_rows(rows_for_entry, as_of=as_of, timestamp=ts.isoformat())
        rows_for_entry = _apply_setup_maturity_soft_block(rows_for_entry)
        if emit_selection_trace:
            _trace_update_from_rows(_snapshot_trace, rows_for_entry, stage="setup_maturity")
        stage4_decline_entry_blocked_count += sum(
            1
            for row in rows_for_entry
            if str(row.get("initial_probe_block_reason") or "").strip() == "stage_4_decline_at_entry"
        )
        insufficient_data_entry_blocked_count += sum(
            1
            for row in rows_for_entry
            if str(row.get("initial_probe_block_reason") or "").strip() == "insufficient_price_history_at_entry"
        )
        if entry_window_mode in {"per_ticker_3d", "per_ticker_3d_soft_stale"}:
            rows_for_entry, win_blocked = _apply_entry_window_gate(
                rows_for_entry,
                as_of=as_of,
                trading_days=all_trading_days_sorted,
                episodes=window_episodes,
                review_days=3,
                open_tickers=set(ledger.open_positions.keys()),
                allow_stale=entry_window_mode == "per_ticker_3d_soft_stale",
            )
            candidate_window_expired_blocked += win_blocked
            candidate_window_stale_allowed += sum(
                1
                for row in rows_for_entry
                if _entry_candidate(row) and row.get("candidate_window_tier") == "stale"
            )
            if emit_selection_trace:
                _trace_update_from_rows(_snapshot_trace, rows_for_entry, stage="entry_window")
        if entry_rebalance_days and as_of not in entry_days:
            rows_for_entry, blocked_count = _suppress_new_entries_for_rebalance_cadence(rows_for_entry)
            entry_blocked_by_rebalance_cadence += blocked_count
            if emit_selection_trace:
                _trace_update_from_rows(_snapshot_trace, rows_for_entry, stage="rebalance_cadence")
        elif open_price_entry_filter != "off":
            rows_for_entry, open_price_stats = _apply_open_price_entry_filter_replay(
                rows_for_entry,
                ts=ts,
                histories=histories,
                mode=open_price_entry_filter,
            )
            open_price_entry_filter_blocked += open_price_stats["blocked"]
            open_price_entry_filter_bypassed += open_price_stats["bypassed"]
            if emit_selection_trace:
                _trace_update_from_rows(_snapshot_trace, rows_for_entry, stage="open_price_filter")
        if buyday_entry_engine and not (entry_rebalance_days and as_of not in entry_days):
            rows_for_entry, entry_stats = _apply_buyday_entry_engine(
                rows_for_entry,
                ts=ts,
                histories=histories,
                mode=buyday_entry_engine,
                green_reclaim_rank_limit=green_reclaim_rank_limit,
                green_reclaim_min_score=green_reclaim_min_score,
                green_reclaim_reject_chasing=green_reclaim_reject_chasing,
            )
            buyday_entry_engine_blocked += entry_stats["blocked"]
            buyday_entry_engine_confirmed += entry_stats["confirmed"]
            buyday_entry_engine_stale_blocked += entry_stats.get("stale_blocked", 0)
            buyday_entry_engine_stale_confirmed += entry_stats.get("stale_confirmed", 0)
            if emit_selection_trace:
                _trace_update_from_rows(_snapshot_trace, rows_for_entry, stage="buyday_entry_engine")
        if stocks_in_play_orb_vwap_challenger != "off":
            rows_for_entry, sip_stats, sip_rows = _apply_stocks_in_play_orb_vwap_challenger(
                rows_for_entry,
                ts=ts,
                histories=histories,
                mode=stocks_in_play_orb_vwap_challenger,
                min_opening_relative_volume=stocks_in_play_min_opening_relative_volume,
            )
            stocks_in_play_stats.update(sip_stats)
            stocks_in_play_rows.extend(sip_rows)
        if momentum_52w_challenger != "off":
            rows_for_entry, m52w_stats, m52w_rows = _apply_momentum_52w_challenger(
                rows_for_entry,
                snapshot_date=as_of,
                panel=momentum_52w_panel,
                mode=momentum_52w_challenger,
                min_price_to_high=momentum_52w_min_price_to_high,
                min_6m_rs=momentum_52w_min_6m_rs,
            )
            momentum_52w_stats.update(m52w_stats)
            momentum_52w_rows.extend(m52w_rows)
        if entry_window_mode == "setup_confirmed_3d":
            rows_for_entry, win_blocked = _apply_setup_confirmed_entry_window_gate(
                rows_for_entry,
                as_of=as_of,
                trading_days=all_trading_days_sorted,
                selected_at_by_ticker=setup_confirmed_selected_at,
                review_days=3,
                open_tickers=set(ledger.open_positions.keys()),
            )
            candidate_window_expired_blocked += win_blocked
            if emit_selection_trace:
                _trace_update_from_rows(_snapshot_trace, rows_for_entry, stage="entry_window")
        if entry_priority_mode in {"score", "score_momentum_52w"}:
            rows_for_entry = _annotate_entry_priority(rows_for_entry, mode=entry_priority_mode)
        entry_priority_candidate_count += sum(1 for row in rows_for_entry if _entry_candidate(row))
        snapshot_execution_gate = execution_gate
        if entry_risk_active:
            rows_for_entry, entry_risk_summary = annotate_entry_risk_rows(
                rows_for_entry,
                histories=histories,
                as_of=as_of,
                base_core_pct=entry_risk_base_core_pct,
                base_extended_pct=entry_risk_base_extended_pct,
                risk_budget_pct=entry_risk_per_trade_budget_pct,
                high_vol_stop_distance_pct=0.10,
                high_vol_atr_pct=0.06,
                materialize_sizing=entry_risk_materialize_sizing,
            )
            entry_risk_observed_count += entry_risk_summary["observed_count"]
            entry_risk_high_volatility_count += entry_risk_summary["high_volatility_count"]
            entry_risk_materialized_count += entry_risk_summary["materialized_count"]
            entry_risk_missing_stop_count += entry_risk_summary["missing_stop_count"]
            entry_risk_observed_pct_sum += (
                entry_risk_summary["avg_observed_position_pct"] * entry_risk_summary["observed_count"]
            )
            entry_risk_materialized_pct_sum += (
                entry_risk_summary["avg_materialized_position_pct"] * entry_risk_summary["materialized_count"]
            )
            entry_risk_reason_counts.update(entry_risk_summary["reason_counts"])
            entry_risk_rows.extend(row for row in rows_for_entry if row.get("entry_risk_observed"))
            if entry_risk_cold_start_active:
                day_index = execution_days.index(as_of) if as_of in execution_days else None
                snapshot_execution_gate, cold_start_applied = _cold_start_execution_gate(
                    execution_gate,
                    day_index=day_index,
                    cold_start_trading_days=cold_start_trading_days,
                    cold_start_max_gross_exposure_pct=cold_start_max_gross_exposure_pct,
                )
                if cold_start_applied:
                    cold_start_gate_active_day_set.add(as_of)
        gated_rows, gate_blocks = apply_portfolio_execution_gate(
            rows_for_entry,
            quotes=quotes,
            ledger=ledger,
            config=cfg,
            gate=snapshot_execution_gate,
            gate_state=gate_state,
            run_timestamp=ts.to_pydatetime(),
            priority_field="entry_priority_score" if entry_priority_mode in {"score", "score_momentum_52w"} else "rank",
            priority_higher_is_better=entry_priority_mode in {"score", "score_momentum_52w"},
            enable_slot_replacement=entry_priority_mode in {"score", "score_momentum_52w"} and enable_slot_replacement,
            slot_replacement_threshold=slot_replacement_threshold,
        )
        if emit_selection_trace:
            _trace_update_gate_blocks(_snapshot_trace, gate_blocks)
        replacement_exit_rows = []
        if entry_priority_mode in {"score", "score_momentum_52w"}:
            replacement_exit_rows = _build_replacement_exit_rows(
                gated_rows=gated_rows,
                existing_open_positions=ledger.open_positions,
            )
            replacement_exit_count += len(replacement_exit_rows)
            execution_slot_replacement_count += sum(
                1
                for row in gated_rows
                if _entry_candidate(row)
                and row.get("execution_gate_replaced_ticker") is not None
            )
            execution_slot_replacement_margin_sum += sum(
                _float_or_default(row.get("execution_gate_slot_replacement_margin"), 0.0)
                for row in gated_rows
                if _entry_candidate(row)
                and row.get("execution_gate_replaced_ticker") is not None
            )
        if entry_priority_mode in {"score", "score_momentum_52w"}:
            trace = _entry_priority_trace(
                as_of=as_of,
                run_timestamp=ts.isoformat(),
                rows_for_entry=rows_for_entry,
                gated_rows=gated_rows,
                gate_blocks=gate_blocks,
            )
            if trace is not None:
                entry_priority_trace.append(trace)
        winner_add_rows: list[dict[str, Any]] = []
        if enable_winner_add_overlay:
            winner_add_rows = _winner_add_overlay_rows(
                rows_for_entry,
                quotes=quotes,
                ledger=ledger,
                config=cfg,
                trading_date=as_of,
                gross_ceiling_pct=winner_add_gross_ceiling_pct,
                position_cap_pct=winner_add_position_cap_pct,
                min_return_pct=winner_add_min_return_pct,
                blocked_counts=winner_add_overlay_blocked_counts,
            )
            winner_add_overlay_count += len(winner_add_rows)
        result = simulate_shadow_run(
            [*exit_candidates, *review_exit_candidates, *replacement_exit_rows, *gated_rows, *winner_add_rows],
            quotes,
            run_timestamp=ts.to_pydatetime(),
            ledger=ledger,
            config=cfg,
        )
        if emit_selection_trace:
            _trace_finalize_after_simulation(
                _snapshot_trace,
                signal_rows=result.signal_rows,
                paper_trades=result.paper_trades,
            )
            selection_trace_rows.extend(
                _trace_project_to_schema(entry) for entry in _snapshot_trace.values()
            )
        record_execution_gate_blocks(gate_blocks, gate_state)
        signal_rows.extend(result.signal_rows)
        trades.extend(result.paper_trades)

    metrics = _execution_metrics(trades, histories)
    report = {
        "source_contract": {
            "candidate_supply": "persisted_daily_selector_artifact_snapshots",
            "quote_source": "historical_30m_bars_synthesized_to_MarketDataQuote",
            "execution": "simulate_shadow_run",
            "winner_floor_execution": winner_floor_execution,
            "exit_policy": exit_policy,
            "exit_policy_replay_only": exit_policy != "baseline",
            "stocks_in_play_orb_vwap_challenger": stocks_in_play_orb_vwap_challenger,
            "momentum_52w_challenger": momentum_52w_challenger,
            "phase12e_trade_ledger_supply": "forbidden",
            "diagnostic_rows": "allowed_for_per_ticker_3d_review_only",
        },
        "runtime_dir": str(runtime_dir),
        "snapshot_count": len(snapshots),
        "processed_snapshot_count": len(snapshots_for_execution),
        "candidate_rows": sum(len(snapshot["rows"]) for snapshot in snapshots),
        "processed_candidate_rows": sum(len(snapshot["rows"]) for snapshot in snapshots_for_execution),
        "unique_tickers": tickers,
        "missing_quote_rows": missing_quote_rows,
        "signal_rows": len(signal_rows),
        "paper_trades_opened": sum(1 for trade in trades if str(trade.get("side") or "BUY").upper() == "BUY"),
        "paper_trades_closed": sum(1 for trade in trades if str(trade.get("side") or "").upper() == "SELL"),
        "paper_trades_total": len(trades),
        "entry_rebalance_days": entry_rebalance_days,
        "entry_rebalance_anchor_date": resolved_entry_rebalance_anchor_date,
        "entry_rebalance_anchor_seed": DEFAULT_ENTRY_REBALANCE_ANCHOR_DATE,
        "entry_priority_candidate_count": entry_priority_candidate_count,
        "entry_rebalance_entry_days": sorted(entry_days),
        "entry_rebalance_entry_day_count": len(entry_days),
        "entry_blocked_by_rebalance_cadence": entry_blocked_by_rebalance_cadence,
        "stage4_decline_entry_blocked_count": stage4_decline_entry_blocked_count,
        "insufficient_data_entry_blocked_count": insufficient_data_entry_blocked_count,
        "buyday_entry_engine": buyday_entry_engine,
        "green_reclaim_rank_limit": green_reclaim_rank_limit,
        "green_reclaim_min_score": green_reclaim_min_score,
        "green_reclaim_reject_chasing": bool(green_reclaim_reject_chasing),
        "open_price_entry_filter": open_price_entry_filter,
        "open_price_entry_filter_blocked": open_price_entry_filter_blocked,
        "open_price_entry_filter_bypassed": open_price_entry_filter_bypassed,
        "buyday_entry_engine_blocked": buyday_entry_engine_blocked,
        "buyday_entry_engine_confirmed": buyday_entry_engine_confirmed,
        "buyday_entry_engine_stale_blocked": buyday_entry_engine_stale_blocked,
        "buyday_entry_engine_stale_confirmed": buyday_entry_engine_stale_confirmed,
        "stocks_in_play_challenger": {
            "profile": "stocks_in_play_orb_vwap_v1",
            "execution_mode": stocks_in_play_orb_vwap_challenger,
            "observation_only": stocks_in_play_orb_vwap_challenger != "gate",
            "bar_grain": "30m_replay_proxy_for_5m_ORB",
            "opening_relative_volume_min": float(stocks_in_play_min_opening_relative_volume),
            "stats": _stocks_in_play_report_stats(stocks_in_play_stats),
            "rows": stocks_in_play_rows[:200],
            "source_research": [
                "Zarattini-Barbon-Aziz 2024 ORB stocks-in-play paper",
                "Intraday ORB/VWAP implementation uses existing replay 30m bars as a conservative proxy.",
            ],
        },
        "momentum_52w_challenger": {
            "profile": "momentum_52w_industry_boost_v1",
            "execution_mode": momentum_52w_challenger,
            "observation_only": momentum_52w_challenger != "gate",
            "min_price_to_52w_high": float(momentum_52w_min_price_to_high),
            "min_6m_rs_skip_1m": float(momentum_52w_min_6m_rs),
            "stats": _momentum_52w_report_stats(momentum_52w_stats),
            "rows": momentum_52w_rows[:200],
            "source_research": [
                "George & Hwang 2004: 52-week high as anchor for momentum",
                "Jegadeesh & Titman 1993: 3-12 month relative strength momentum",
                "Moskowitz & Grinblatt 1999: industry momentum explains individual stock momentum",
            ],
        },
        "entry_window_mode": entry_window_mode,
        "entry_priority_mode": entry_priority_mode,
        "entry_priority_trace": entry_priority_trace,
        "trade_start": trade_start,
        "execution_warmup_trading_days": execution_warmup_trading_days,
        "enable_slot_replacement": enable_slot_replacement,
        "slot_replacement_threshold": slot_replacement_threshold,
        "execution_slot_replacement_count": execution_slot_replacement_count,
        "execution_slot_replacement_avg_margin": (
            execution_slot_replacement_margin_sum / execution_slot_replacement_count
            if execution_slot_replacement_count
            else 0.0
        ),
        "replacement_exit_count": replacement_exit_count,
        "enable_winner_add_overlay": enable_winner_add_overlay,
        "winner_add_gross_ceiling_pct": winner_add_gross_ceiling_pct,
        "winner_add_position_cap_pct": winner_add_position_cap_pct,
        "winner_add_min_return_pct": winner_add_min_return_pct,
        "winner_add_overlay_count": winner_add_overlay_count,
        "winner_add_overlay_blocked_counts": dict(winner_add_overlay_blocked_counts),
        "candidate_window_expired_blocked": candidate_window_expired_blocked,
        "candidate_window_stale_allowed": candidate_window_stale_allowed,
        "entry_window_trading_days": all_trading_days_sorted,
        "calendar_reference_trading_days": all_trading_days_sorted,
        "hard_stop_min_distance_pct": hard_stop_min_distance_pct,
        "time_stop_days": time_stop_days,
        "winner_floor_execution": winner_floor_execution,
        "winner_floor_replay_only": winner_floor_execution != "off",
        "exit_policy": exit_policy,
        "exit_policy_replay_only": exit_policy != "baseline",
        "exit_policy_summary": _exit_policy_summary(
            trades=trades,
            exit_reviews=exit_reviews,
            exit_policy=exit_policy,
            materialize_atr_proxy=materialize_atr_proxy,
            materialize_pp_conditioned=materialize_pp_conditioned,
        ),
        "atr_proxy_challenger": atr_proxy_challenger,
        "atr_proxy_observation_only": True,
        "atr_proxy_materialized_replay_only": materialize_atr_proxy,
        "atr_proxy_challenger_summary": summarize_atr_proxy_challenger(
            exit_reviews,
            execution_mode=atr_proxy_challenger,
        ),
        "pp_conditioned_challenger": pp_conditioned_challenger,
        "pp_conditioned_observation_only": True,
        "pp_conditioned_materialized_replay_only": materialize_pp_conditioned,
        "pp_conditioned_challenger_summary": summarize_pp_conditioned_challenger(
            exit_reviews,
            execution_mode=pp_conditioned_challenger,
        ),
        "entry_risk_challenger": entry_risk_challenger,
        "entry_risk_policy": entry_risk_policy,
        "entry_risk_replay_only": entry_risk_active,
        "entry_risk_per_trade_budget_pct": entry_risk_per_trade_budget_pct,
        "cold_start_trading_days": cold_start_trading_days,
        "cold_start_max_gross_exposure_pct": cold_start_max_gross_exposure_pct,
        "entry_risk_challenger_summary": {
            "challenger": entry_risk_challenger,
            "policy": entry_risk_policy,
            "replay_only": entry_risk_active,
            "per_trade_budget_pct": entry_risk_per_trade_budget_pct,
            "observed_count": entry_risk_observed_count,
            "high_volatility_count": entry_risk_high_volatility_count,
            "materialized_count": entry_risk_materialized_count,
            "missing_stop_count": entry_risk_missing_stop_count,
            "avg_observed_position_pct": (
                round(entry_risk_observed_pct_sum / entry_risk_observed_count, 6)
                if entry_risk_observed_count
                else 0.0
            ),
            "avg_materialized_position_pct": (
                round(entry_risk_materialized_pct_sum / entry_risk_materialized_count, 6)
                if entry_risk_materialized_count
                else 0.0
            ),
            "cold_start_gate_active_days": len(cold_start_gate_active_day_set),
            "cold_start_max_gross_exposure_pct": cold_start_max_gross_exposure_pct,
            "top_reason_counts": dict(entry_risk_reason_counts.most_common(10)),
        },
        "entry_risk_rows": entry_risk_rows[:200],
        "blocked_reason_counts": dict(Counter(str(row.get("blocked_reason")) for row in signal_rows if row.get("blocked_reason"))),
        "trades_by_ticker": dict(Counter(str(trade.get("ticker") or "").upper() for trade in trades)),
        "setup_maturity_trade_label_counts": _setup_maturity_trade_label_counts(trades),
        "setup_maturity_observation_only": True,
        "setup_maturity_selector_gate_enabled": False,
        "metrics": metrics,
        "trades": trades,
        "exit_engine_open_position_reviews": exit_reviews,
        "lifecycle_review_exit_candidates": lifecycle_review_exits,
        "execution_gate": gate_state.to_dict(),
        "open_positions": ledger.open_positions,
    }
    # Selection trace sidecar (instrumentation-only, default OFF)
    if emit_selection_trace:
        sidecar_path = output_dir / "selection_trace.json"
        sidecar_path.write_text(
            json.dumps(selection_trace_rows, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        report["selection_trace_count"] = len(selection_trace_rows)
        report["selection_trace_path"] = str(sidecar_path)
    else:
        report["selection_trace_count"] = 0
        report["selection_trace_path"] = None
    (output_dir / "phase13_artifact_shadow_replay_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "phase13_artifact_shadow_replay_report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _setup_maturity_trade_label_counts(trades: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for trade in trades:
        if str(trade.get("side") or "").upper() != "BUY":
            continue
        label = str(trade.get("setup_maturity_label") or "UNAVAILABLE")
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


def _exit_policy_summary(
    *,
    trades: list[dict[str, Any]],
    exit_reviews: list[dict[str, Any]],
    exit_policy: str,
    materialize_atr_proxy: bool,
    materialize_pp_conditioned: bool,
) -> dict[str, Any]:
    sell_triggers = Counter(
        str(trade.get("exit_trigger") or "")
        for trade in trades
        if str(trade.get("side") or "").upper() == "SELL"
    )
    atr_deferred = 0
    pp_deferred = 0
    for review in exit_reviews:
        evidence = review.get("evidence")
        if not isinstance(evidence, dict):
            continue
        decision = str(review.get("decision") or "")
        trigger = str(review.get("trigger") or "")
        if (
            materialize_atr_proxy
            and evidence.get("atr_proxy_active") is True
            and evidence.get("exit_if_atr_proxy") == "hold"
            and decision in {"sell", "trim"}
            and trigger in {"profit_protection", "trailing_stop", "time_stop"}
        ):
            atr_deferred += 1
        if (
            materialize_pp_conditioned
            and decision == "trim"
            and trigger == "profit_protection"
            and evidence.get("exit_if_pp_conditioned") == "defer_trim"
        ):
            pp_deferred += 1
    return {
        "policy": exit_policy,
        "replay_only": exit_policy != "baseline",
        "atr_proxy_materialized_sells": int(sell_triggers.get("atr_proxy_trailing", 0)),
        "atr_proxy_deferred_baseline_exits": atr_deferred,
        "pp_conditioned_deferred_profit_trims": pp_deferred,
    }


def _cold_start_execution_gate(
    gate: PortfolioExecutionGate | None,
    *,
    day_index: int | None,
    cold_start_trading_days: int,
    cold_start_max_gross_exposure_pct: float,
) -> tuple[PortfolioExecutionGate | None, bool]:
    """Return a cold-start-capped gate copy for early trading days.

    Replay-only. During the first ``cold_start_trading_days`` execution days the
    gross-exposure cap is tightened to ``cold_start_max_gross_exposure_pct``
    (never loosened). All other gate limits are preserved. Outside the cold-start
    window the original gate is returned unchanged.
    """
    if day_index is None or day_index >= int(cold_start_trading_days):
        return gate, False
    base = gate if gate is not None else PortfolioExecutionGate()
    existing_gross = base.max_gross_exposure_pct
    new_gross = (
        float(cold_start_max_gross_exposure_pct)
        if existing_gross is None
        else min(float(existing_gross), float(cold_start_max_gross_exposure_pct))
    )
    capped = PortfolioExecutionGate(
        max_new_buys_per_day=base.max_new_buys_per_day,
        max_concurrent_positions=base.max_concurrent_positions,
        max_gross_exposure_pct=new_gross,
        min_cash_buffer_pct=base.min_cash_buffer_pct,
    )
    return capped, True


def _winner_add_overlay_rows(
    rows: list[dict[str, Any]],
    *,
    quotes: dict[str, MarketDataQuote],
    ledger: ShadowPositionLedger,
    config: ShadowLiveConfig,
    trading_date: str,
    gross_ceiling_pct: float,
    position_cap_pct: float,
    min_return_pct: float,
    blocked_counts: Counter | None = None,
) -> list[dict[str, Any]]:
    """Build experiment-only add rows from current winners.

    This is intentionally separate from the normal portfolio gate: it may use
    spare gross exposure above the normal new-position cap, but only for an
    existing winner that is still present as an actionable candidate.
    """
    if gross_ceiling_pct <= 0 or position_cap_pct <= 0:
        if blocked_counts is not None:
            blocked_counts["disabled_or_invalid_caps"] += 1
        return []
    actionable_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in rows
        if _entry_candidate(row)
    }
    current_exposure = _ledger_current_exposure(ledger)
    account = float(config.paper_account_notional)
    gross_capacity = max(0.0, account * float(gross_ceiling_pct) - current_exposure)
    if gross_capacity <= 0:
        if blocked_counts is not None and ledger.open_positions:
            blocked_counts["no_gross_capacity"] += len(ledger.open_positions)
        return []

    add_rows: list[dict[str, Any]] = []
    for ticker, position in sorted(ledger.open_positions.items()):
        if gross_capacity <= 0:
            break
        ticker = str(ticker).upper()
        if (trading_date, ticker) in ledger.opened_dates:
            if blocked_counts is not None:
                blocked_counts["same_day_open"] += 1
            continue
        source = actionable_by_ticker.get(ticker)
        quote = quotes.get(ticker)
        if source is None:
            if blocked_counts is not None:
                blocked_counts["not_current_actionable_candidate"] += 1
            continue
        if quote is None or quote.ask is None:
            if blocked_counts is not None:
                blocked_counts["missing_quote"] += 1
            continue
        if str(source.get("setup_maturity_label") or "").upper() == "EARLY":
            if blocked_counts is not None:
                blocked_counts["setup_early"] += 1
            continue
        entry_price = _float_or_default(position.get("entry_price"), 0.0)
        mark = _float_or_default(position.get("current_mark") or quote.mark or quote.last or quote.ask, 0.0)
        quantity = _float_or_default(position.get("quantity"), 0.0)
        if entry_price <= 0 or mark <= 0 or quantity <= 0:
            if blocked_counts is not None:
                blocked_counts["invalid_position_mark"] += 1
            continue
        current_return = mark / entry_price - 1.0
        if current_return < float(min_return_pct):
            if blocked_counts is not None:
                blocked_counts["below_min_return"] += 1
            continue
        current_notional = quantity * mark
        position_capacity = max(0.0, account * float(position_cap_pct) - current_notional)
        target_notional = min(position_capacity, gross_capacity)
        if target_notional <= 0:
            if blocked_counts is not None:
                blocked_counts["position_cap_full"] += 1
            continue
        slippage_bps = float(getattr(config, "slippage_bps", 10.0) or 10.0)
        projected_fill = float(quote.ask) * (1 + slippage_bps / 10000.0)
        if int(target_notional // projected_fill) <= 0:
            if blocked_counts is not None:
                blocked_counts["target_below_one_share"] += 1
            continue
        clean = dict(source)
        clean.update(
            {
                "initial_probe_eligible": False,
                "initial_probe_block_reason": None,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "execution_tier": "winner_add",
                "winner_add_overlay": True,
                "winner_add_current_return": round(current_return, 6),
                "winner_add_current_notional": round(current_notional, 6),
                "winner_add_gross_ceiling_pct": float(gross_ceiling_pct),
                "winner_add_position_cap_pct": float(position_cap_pct),
                "target_notional": round(target_notional, 6),
                "initial_position_pct": round(target_notional / account, 6) if account else 0.0,
                "position_cap_pct": float(position_cap_pct),
                "add_allowed": True,
                "add_source": "winner_add_overlay",
            }
        )
        add_rows.append(clean)
        gross_capacity -= target_notional
    return add_rows


def _ledger_current_exposure(ledger: ShadowPositionLedger) -> float:
    exposure = 0.0
    for position in ledger.open_positions.values():
        quantity = _float_or_default(position.get("quantity"), 0.0)
        mark = _float_or_default(position.get("current_mark") or position.get("entry_price"), 0.0)
        exposure += quantity * mark
    return exposure


def _load_selector_snapshots(runtime_dir: Path) -> list[dict[str, Any]]:
    artifact_dir = runtime_dir / "daily_selector_artifacts"
    paths = sorted((artifact_dir / "snapshots").glob("daily_selector_*.json"))
    if not paths:
        paths = sorted(artifact_dir.glob("daily_selector_*.json"))
    snapshots: list[dict[str, Any]] = []
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        rows = [
            {**row, "ticker": str(row.get("ticker") or "").upper()}
            for row in payload.get("rows", [])
            if isinstance(row, dict) and row.get("ticker")
        ]
        diagnostic_rows = [
            {**row, "ticker": str(row.get("ticker") or "").upper()}
            for row in payload.get("diagnostic_rows", [])
            if isinstance(row, dict) and row.get("ticker")
        ]
        snapshots.append(
            {
                "path": str(path),
                "as_of": payload.get("as_of"),
                "generated_at": payload.get("generated_at"),
                "rows": rows,
                "diagnostic_rows": diagnostic_rows,
            }
        )
    return sorted(snapshots, key=lambda row: str(row.get("generated_at") or ""))


def _entry_rebalance_days(
    trading_days: list[str],
    entry_rebalance_days: int | None,
    *,
    anchor_date: str | None = None,
) -> set[str]:
    if not entry_rebalance_days or entry_rebalance_days <= 1:
        return set(trading_days)
    if not trading_days:
        return set()
    if not anchor_date:
        anchor_idx = 0
    else:
        anchor_day = _nearest_trading_day(trading_days, anchor_date)
        try:
            anchor_idx = trading_days.index(anchor_day) if anchor_day else 0
        except ValueError:
            anchor_idx = 0
    return {
        day
        for idx, day in enumerate(trading_days)
        if (idx - anchor_idx) % int(entry_rebalance_days) == 0
    }


def _default_entry_rebalance_anchor(trading_days: list[str], anchor_seed: str) -> str | None:
    if not trading_days:
        return None
    return _nearest_trading_day(trading_days, anchor_seed)


def _nearest_trading_day(trading_days: list[str], anchor_seed: str) -> str | None:
    if not trading_days:
        return None
    anchor = pd.Timestamp(anchor_seed)
    before: str | None = None
    after: str | None = None
    for day in sorted(trading_days):
        ts = pd.Timestamp(day)
        if ts <= anchor:
            before = day
        else:
            after = day
            break
    if before is not None:
        return before
    return after


def _execution_trading_days(
    all_trading_days: list[str],
    *,
    trade_start: str | None,
    warmup_trading_days: int | None,
) -> list[str]:
    trading_days = sorted({str(day) for day in all_trading_days if day})
    if not trading_days:
        return []
    if not trade_start:
        return trading_days
    try:
        start_date = pd.Timestamp(trade_start)
    except (TypeError, ValueError):
        start_date = None
    warmup = int(warmup_trading_days or 0)
    start_idx = 0
    for idx, day in enumerate(trading_days):
        ts = pd.Timestamp(day)
        if start_date is None or ts >= start_date:
            start_idx = idx
            break
    else:
        return []
    if warmup > 0:
        start_idx = max(0, start_idx - warmup)
    return trading_days[start_idx:]


def _suppress_new_entries_for_rebalance_cadence(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    suppressed: list[dict[str, Any]] = []
    blocked = 0
    for row in rows:
        if _entry_candidate(row):
            blocked += 1
            clone = dict(row)
            clone["initial_probe_eligible"] = False
            clone["signal_state"] = "WATCH"
            clone["execution_tier"] = "watch"
            clone["mapping_block_reason"] = "entry_rebalance_cadence_block"
            clone["initial_probe_block_reason"] = "entry_rebalance_cadence_block"
            suppressed.append(clone)
        else:
            suppressed.append(row)
    return suppressed, blocked


def _apply_entry_window_gate(
    rows: list[dict[str, Any]],
    *,
    as_of: str,
    trading_days: list[str],
    episodes: dict[tuple[str, str], str],
    review_days: int,
    open_tickers: set[str],
    allow_stale: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    blocked = 0
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker in open_tickers:
            out.append(_block_window(row, "candidate_window_duplicate_open"))
            continue
        selected_at = episodes.get((ticker, as_of))
        age_days = _trading_days_elapsed(selected_at, as_of, trading_days) if selected_at else None
        if selected_at is None or age_days is None or age_days >= review_days:
            if allow_stale and selected_at is not None and age_days is not None:
                clone = dict(row)
                clone["candidate_window_selected_at"] = selected_at
                clone["candidate_window_age_days"] = age_days
                clone["candidate_window_review_days"] = review_days
                clone["candidate_window_is_new"] = False
                clone["candidate_window_expires_at"] = _add_trading_days(selected_at, review_days, trading_days)
                clone["candidate_window_tier"] = "stale"
                clone["stale_candidate"] = True
                out.append(clone)
                continue
            blocked += 1
            clone = _block_window(row, "candidate_window_expired")
            clone["stale_candidate"] = True
            clone["candidate_window_tier"] = "expired_blocked"
            out.append(clone)
            continue
        clone = dict(row)
        clone["candidate_window_selected_at"] = selected_at
        clone["candidate_window_age_days"] = age_days
        clone["candidate_window_review_days"] = review_days
        clone["candidate_window_is_new"] = age_days == 0
        clone["candidate_window_expires_at"] = _add_trading_days(selected_at, review_days, trading_days)
        clone["candidate_window_tier"] = "fresh"
        clone["stale_candidate"] = False
        out.append(clone)
    return out, blocked


def _apply_setup_confirmed_entry_window_gate(
    rows: list[dict[str, Any]],
    *,
    as_of: str,
    trading_days: list[str],
    selected_at_by_ticker: dict[str, str],
    review_days: int,
    open_tickers: set[str],
) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    blocked = 0
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker in open_tickers:
            out.append(_block_window(row, "candidate_window_duplicate_open"))
            continue
        selected_at = selected_at_by_ticker.get(ticker)
        age_days = _trading_days_elapsed(selected_at, as_of, trading_days) if selected_at else None
        if selected_at is None or age_days is None or age_days >= review_days:
            selected_at = as_of
            selected_at_by_ticker[ticker] = selected_at
            age_days = 0
        if age_days >= review_days:
            blocked += 1
            clone = _block_window(row, "candidate_window_expired")
            clone["candidate_window_selected_at"] = selected_at
            clone["candidate_window_age_days"] = age_days
            clone["candidate_window_review_days"] = review_days
            clone["candidate_window_expires_at"] = _add_trading_days(selected_at, review_days, trading_days)
            clone["candidate_window_tier"] = "expired_blocked"
            clone["stale_candidate"] = True
            out.append(clone)
            continue
        clone = dict(row)
        clone["candidate_window_selected_at"] = selected_at
        clone["candidate_window_age_days"] = age_days
        clone["candidate_window_review_days"] = review_days
        clone["candidate_window_is_new"] = age_days == 0
        clone["candidate_window_expires_at"] = _add_trading_days(selected_at, review_days, trading_days)
        clone["candidate_window_tier"] = "fresh"
        clone["stale_candidate"] = False
        out.append(clone)
    return out, blocked


def _block_window(row: dict[str, Any], reason: str) -> dict[str, Any]:
    clone = dict(row)
    clone["initial_probe_eligible"] = False
    clone["signal_state"] = "WATCH"
    clone["execution_tier"] = "watch"
    clone["mapping_block_reason"] = reason
    clone["initial_probe_block_reason"] = reason
    return clone


def _annotate_entry_priority(rows: list[dict[str, Any]], *, mode: str = "score") -> list[dict[str, Any]]:
    scored: list[tuple[float, int, str, dict[str, Any]]] = []
    out = [dict(row) for row in rows]
    for idx, row in enumerate(out):
        if not _entry_candidate(row):
            continue
        base_score = _entry_priority_score(row)
        adjustment = _entry_priority_momentum_52w_adjustment(row) if mode == "score_momentum_52w" else 0.0
        score = round(base_score + adjustment, 6)
        row["entry_priority_base_score"] = base_score
        row["entry_priority_momentum_52w_adjustment"] = adjustment
        row["entry_priority_score"] = score
        scored.append((score, -int(row.get("rank") or 999999), str(row.get("ticker") or ""), row))
    for priority_rank, (_score, _rank_key, _ticker, row) in enumerate(
        sorted(scored, key=lambda item: (-item[0], item[1], item[2])),
        start=1,
    ):
        row["entry_priority_rank"] = priority_rank
        row["entry_priority_mode"] = mode
    return out


def _entry_priority_score(row: dict[str, Any]) -> float:
    # selection_score_v2: 0.65 * short_horizon_score + 0.35 * carry_score
    # carry_score = 0.45*momentum + 0.30*rs + 0.15*sector_flow + 0.10*capital_flow
    # capital_flow_score = RS + volume + A/D composite (data-driven, not news)
    shs = max(0.0, min(100.0, _float_or_default(row.get("short_horizon_score"), 0.0)))
    afv = row.get("active_factor_values") or {}
    momentum = _float_or_default(afv.get("momentum"), 50.0)
    rs = _float_or_default(afv.get("rs_score"), 50.0)
    flow = _float_or_default(afv.get("flow_score"), 50.0)
    capital_flow = _float_or_default(afv.get("capital_flow_score"), 50.0)
    carry = 0.45 * momentum + 0.30 * rs + 0.15 * flow + 0.10 * capital_flow
    score = max(0.0, min(100.0, 0.65 * shs + 0.35 * carry))

    tier = str(row.get("candidate_window_tier") or "").lower()
    if tier in {"expired", "expired_blocked"}:
        score -= 1000.0
    elif tier == "stale":
        score -= 50.0
    if row.get("paper_trade_eligible") is False or row.get("watch_only") is True:
        score -= 1000.0

    return round(score, 6)


def _entry_priority_momentum_52w_adjustment(row: dict[str, Any]) -> float:
    signal = str(row.get("momentum_52w_signal") or "").lower()
    if signal == "strong_momentum":
        adjustment = 6.0
    elif signal == "junk":
        adjustment = -10.0
    else:
        adjustment = 0.0
    if row.get("momentum_52w_industry_boost") is True:
        adjustment += 3.0
    elif row.get("momentum_52w_boost") is True:
        adjustment += 2.0
    return round(adjustment, 6)


def _entry_priority_trace(
    *,
    as_of: str,
    run_timestamp: str,
    rows_for_entry: list[dict[str, Any]],
    gated_rows: list[dict[str, Any]],
    gate_blocks: list[dict[str, Any]],
) -> dict[str, Any] | None:
    candidates = [
        row for row in rows_for_entry
        if _entry_candidate(row) and row.get("entry_priority_rank") is not None
    ]
    if not candidates:
        return None
    chosen = {
        str(row.get("ticker") or "").upper()
        for row in gated_rows
        if _entry_candidate(row)
    }
    block_by_ticker = {
        str(row.get("ticker") or "").upper(): row.get("execution_gate_block_reason")
        for row in gate_blocks
    }
    ordered = sorted(candidates, key=lambda row: float(row.get("entry_priority_rank") or 999999))
    return {
        "as_of": as_of,
        "run_timestamp": run_timestamp,
        "chosen_tickers": [str(row.get("ticker") or "").upper() for row in ordered if str(row.get("ticker") or "").upper() in chosen],
        "chosen_count": len(chosen),
        "blocked_count": len(ordered) - len(chosen),
        "entry_priority_mode": ordered[0].get("entry_priority_mode") if ordered else None,
        "candidates": [
            {
                "ticker": str(row.get("ticker") or "").upper(),
                "rank": row.get("rank"),
                "entry_priority_rank": row.get("entry_priority_rank"),
                "entry_priority_score": row.get("entry_priority_score"),
                "entry_priority_base_score": row.get("entry_priority_base_score"),
                "entry_priority_momentum_52w_adjustment": row.get("entry_priority_momentum_52w_adjustment"),
                "entry_priority_candidate_score": row.get("entry_priority_score"),
                "entry_priority_mode": row.get("entry_priority_mode"),
                "momentum_52w_signal": row.get("momentum_52w_signal"),
                "momentum_52w_price_to_52w_high": row.get("momentum_52w_price_to_52w_high"),
                "momentum_52w_rs_6m_skip_1m": row.get("momentum_52w_rs_6m_skip_1m"),
                "momentum_52w_industry_boost": row.get("momentum_52w_industry_boost"),
                "short_horizon_score": row.get("short_horizon_score"),
                "candidate_window_tier": row.get("candidate_window_tier"),
                "age": row.get("candidate_window_age_days"),
                "tier": row.get("candidate_window_tier"),
                "entry_engine_signal": row.get("entry_engine_signal"),
                "setup_strength": row.get("setup_strength") or row.get("short_horizon_score"),
                "chosen": str(row.get("ticker") or "").upper() in chosen,
                "blocked": str(row.get("ticker") or "").upper() not in chosen,
                "gate_outcome": "chosen" if str(row.get("ticker") or "").upper() in chosen else "blocked",
                "block_reason": (
                    None
                    if str(row.get("ticker") or "").upper() in chosen
                    else _map_entry_block_reason(
                        block_by_ticker.get(str(row.get("ticker") or "").upper(), "not_chosen")
                    )
                ),
                "execution_gate_replaced_ticker": row.get("execution_gate_replaced_ticker"),
                "execution_gate_slot_replacement_margin": row.get("execution_gate_slot_replacement_margin"),
                "replaced_ticker": row.get("execution_gate_replaced_ticker"),
                "replaced_position_score": row.get("execution_gate_replacement_score"),
                "score_margin": row.get("execution_gate_slot_replacement_margin"),
            }
            for row in ordered
        ],
    }


def _map_entry_block_reason(raw_reason: Any) -> str:
    reason = str(raw_reason or "").strip()
    if not reason:
        return "not_chosen"
    if reason == "max_concurrent_positions_replacement_guard":
        return "slot_replacement_guard"
    return reason


# ---------------------------------------------------------------------------
# Selection trace emitter (instrumentation-only, default OFF)
# ---------------------------------------------------------------------------

TRACE_FIELDS = (
    "as_of", "timestamp", "ticker", "rank", "score", "daily_selected",
    "initial_probe_eligible", "watch_only", "signal_state",
    "entry_window_status", "buyday_entry_status", "portfolio_gate_status",
    "execution_gate_block_reason", "terminal_stage", "terminal_disposition",
    "executed_buy", "already_open", "same_day_duplicate",
)

TRACE_DISPOSITIONS = {
    "executed_buy", "blocked_entry_window", "blocked_buyday_vwap",
    "blocked_execution_gate", "blocked_simulator_eligibility",
    "not_selected_by_priority", "watch_only_or_ineligible",
    "already_open", "missing_quote", "unknown",
}

_NOT_SELECTED_GATE_REASONS: frozenset[str] = frozenset({
    "daily_new_buy_cap", "max_concurrent_positions",
    "max_concurrent_positions_replacement_guard", "max_gross_exposure", "cash_buffer",
})


def _trace_base_rows(
    rows: list[dict[str, Any]],
    *,
    as_of: str,
    timestamp: str,
) -> dict[str, dict[str, Any]]:
    """Initialize per-ticker trace entries from the raw snapshot rows."""
    trace: dict[str, dict[str, Any]] = {}
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        is_entry_cand = _entry_candidate(row)
        trace[ticker] = {
            "as_of": as_of,
            "timestamp": timestamp,
            "ticker": ticker,
            "rank": row.get("rank"),
            "score": row.get("score"),
            "daily_selected": bool(row.get("daily_selected")),
            "initial_probe_eligible": bool(row.get("initial_probe_eligible")),
            "watch_only": bool(row.get("watch_only")),
            "signal_state": row.get("signal_state"),
            "entry_window_status": None,
            "buyday_entry_status": None,
            "portfolio_gate_status": None,
            "execution_gate_block_reason": None,
            "terminal_stage": "raw",
            "terminal_disposition": "unknown" if is_entry_cand else "watch_only_or_ineligible",
            "executed_buy": False,
            "already_open": False,
            "same_day_duplicate": False,
        }
    return trace


_SIMULATOR_ELIGIBILITY_BLOCK_REASONS: frozenset[str] = frozenset({
    "stage_4_decline_at_entry",
    "insufficient_price_history_at_entry",
    "entry_rebalance_cadence_block",
})


def _trace_update_from_rows(
    trace: dict[str, dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    stage: str,
) -> None:
    """Update trace entries after a pipeline stage has mutated rows (read-only from rows)."""
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if ticker not in trace:
            continue
        entry = trace[ticker]
        entry["signal_state"] = row.get("signal_state")
        entry["initial_probe_eligible"] = bool(row.get("initial_probe_eligible"))
        if stage in {"setup_maturity", "rebalance_cadence"}:
            block_reason = str(
                row.get("initial_probe_block_reason") or row.get("mapping_block_reason") or ""
            )
            # Only set terminal if this row was actually blocked by a known pre-entry reason
            # and the disposition is not already terminal (already_open / entry_window block etc).
            if block_reason in _SIMULATOR_ELIGIBILITY_BLOCK_REASONS:
                if entry["terminal_disposition"] in {"unknown", "watch_only_or_ineligible"}:
                    entry["terminal_stage"] = stage
                    entry["terminal_disposition"] = "blocked_simulator_eligibility"
        elif stage == "entry_window":
            tier = str(row.get("candidate_window_tier") or "")
            block_reason = str(row.get("mapping_block_reason") or row.get("blocked_reason") or "")
            entry["entry_window_status"] = tier or block_reason or "passed"
            if tier == "expired_blocked" or block_reason.startswith("candidate_window_"):
                entry["terminal_stage"] = "entry_window"
                entry["terminal_disposition"] = "blocked_entry_window"
        elif stage == "open_price_filter":
            block_reason = str(row.get("mapping_block_reason") or row.get("initial_probe_block_reason") or "")
            entry["open_price_filter_status"] = row.get("open_price_filter_signal") or block_reason or "passed"
            if block_reason == "orb_below_open_price":
                entry["terminal_stage"] = "open_price_filter"
                entry["terminal_disposition"] = "blocked_open_price_filter"
        elif stage == "buyday_entry_engine":
            esig = str(row.get("entry_engine_signal") or "")
            block_r = str(row.get("mapping_block_reason") or row.get("initial_probe_block_reason") or "")
            if block_r == "buyday_entry_engine_waiting" or esig.startswith("waiting_for_"):
                entry["buyday_entry_status"] = "waiting"
                entry["terminal_stage"] = "buyday_entry_engine"
                entry["terminal_disposition"] = "blocked_buyday_vwap"
            else:
                entry["buyday_entry_status"] = esig or "confirmed"
                if entry["terminal_stage"] == "raw":
                    entry["terminal_stage"] = "buyday_entry_engine"


def _trace_update_gate_blocks(
    trace: dict[str, dict[str, Any]],
    gate_blocks: list[dict[str, Any]],
) -> None:
    """Update trace entries for rows blocked by the portfolio execution gate (read-only from gate_blocks)."""
    for row in gate_blocks:
        ticker = str(row.get("ticker") or "").upper()
        if ticker not in trace:
            continue
        reason = str(row.get("execution_gate_block_reason") or "")
        entry = trace[ticker]
        entry["execution_gate_block_reason"] = reason
        entry["portfolio_gate_status"] = "blocked"
        entry["terminal_stage"] = "execution_gate"
        if reason in _NOT_SELECTED_GATE_REASONS:
            entry["terminal_disposition"] = "not_selected_by_priority"
        else:
            entry["terminal_disposition"] = "blocked_execution_gate"


def _trace_finalize_after_simulation(
    trace: dict[str, dict[str, Any]],
    *,
    signal_rows: list[dict[str, Any]],
    paper_trades: list[dict[str, Any]],
) -> None:
    """Finalize terminal disposition for rows that reached the simulator (read-only from results)."""
    buy_tickers = {
        str(t.get("ticker") or "").upper()
        for t in paper_trades
        if str(t.get("side") or "").upper() == "BUY"
    }
    sim_block: dict[str, str] = {}
    for sr in signal_rows:
        if str(sr.get("side") or "").upper() != "BUY":
            continue
        t = str(sr.get("ticker") or "").upper()
        br = str(sr.get("blocked_reason") or "")
        if br:
            sim_block[t] = br
    for ticker, entry in trace.items():
        if entry["terminal_disposition"] not in {"unknown", "watch_only_or_ineligible"}:
            continue
        if ticker in buy_tickers:
            entry["executed_buy"] = True
            entry["terminal_stage"] = "simulation"
            entry["terminal_disposition"] = "executed_buy"
        elif ticker in sim_block:
            br = sim_block[ticker]
            entry["terminal_stage"] = "simulation"
            if br == "missing_quote":
                entry["terminal_disposition"] = "missing_quote"
            elif br in {"duplicate_same_day_open", "same_ticker_daily_open_limit"}:
                entry["already_open"] = True
                entry["terminal_disposition"] = "already_open"
            elif br == "duplicate_exit_decision_bucket":
                entry["same_day_duplicate"] = True
                entry["terminal_disposition"] = "already_open"
            else:
                entry["terminal_disposition"] = "blocked_simulator_eligibility"
        elif entry["terminal_disposition"] == "unknown":
            entry["terminal_stage"] = "simulation"
            entry["terminal_disposition"] = "watch_only_or_ineligible"


def _trace_project_to_schema(entry: dict[str, Any]) -> dict[str, Any]:
    """Project a trace entry to exactly TRACE_FIELDS keys and validate terminal_disposition.

    - Every key in TRACE_FIELDS is present (None if absent).
    - No extra keys are included.
    - terminal_disposition is coerced to "unknown" if it is not in TRACE_DISPOSITIONS.
    """
    disposition = entry.get("terminal_disposition")
    if disposition not in TRACE_DISPOSITIONS:
        disposition = "unknown"
    projected = {field: entry.get(field) for field in TRACE_FIELDS}
    projected["terminal_disposition"] = disposition
    return projected


def _build_replacement_exit_rows(
    *,
    gated_rows: list[dict[str, Any]],
    existing_open_positions: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    exits: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in gated_rows:
        if not _entry_candidate(row):
            continue
        replacement_ticker = str(row.get("execution_gate_replaced_ticker") or "").upper()
        candidate_ticker = str(row.get("ticker") or "").upper()
        if not replacement_ticker or replacement_ticker in seen:
            continue
        position = existing_open_positions.get(replacement_ticker)
        if not isinstance(position, dict):
            continue
        seen.add(replacement_ticker)
        exits.append(
            {
                "ticker": replacement_ticker,
                "rank": position.get("rank", 999),
                "signal_state": "EXIT",
                "protocol_name": "slot_replacement_protocol",
                "shadow_signal_state": "EXIT",
                "shadow_protocol_name": "slot_replacement_protocol",
                "mapping_rule": "slot_replacement",
                "mapping_block_reason": None,
                "execution_tier": "exit",
                "exit_trigger": "slot_replacement",
                "exit_reason": "capacity_pressure_slot_replacement",
                "replacing_ticker": candidate_ticker,
                "replacement_candidate_score": row.get("execution_gate_candidate_score"),
                "replacement_slot_score": row.get("execution_gate_replacement_score"),
                "replacement_margin": row.get("execution_gate_slot_replacement_margin"),
            }
        )
    return exits


def _float_or_default(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _add_trading_days(start: str, n: int, trading_days: list[str]) -> str | None:
    if start not in trading_days:
        return None
    idx = trading_days.index(start) + n
    return trading_days[idx] if idx < len(trading_days) else None


def _apply_buyday_entry_engine(
    rows: list[dict[str, Any]],
    *,
    ts: pd.Timestamp,
    histories: dict[str, pd.DataFrame],
    mode: str,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if mode not in {
        "orb_vwap",
        "vwap_only",
        "vwap_or_green_reclaim",
        "vwap_or_green_reclaim_top3",
        "vwap_or_green_reclaim_score58",
    }:
        raise ValueError(f"Unsupported buyday entry engine: {mode}")
    out: list[dict[str, Any]] = []
    stats = {"blocked": 0, "confirmed": 0, "stale_blocked": 0, "stale_confirmed": 0}
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        is_stale = row.get("candidate_window_tier") == "stale"
        confirmed = _buyday_entry_confirmed(
            histories.get(ticker),
            ts,
            mode,
            row=row,
            green_reclaim_rank_limit=green_reclaim_rank_limit,
            green_reclaim_min_score=green_reclaim_min_score,
            green_reclaim_reject_chasing=green_reclaim_reject_chasing,
        )
        if confirmed:
            stats["confirmed"] += 1
            if is_stale:
                stats["stale_confirmed"] += 1
            clone = dict(row)
            clone["entry_engine"] = mode
            clone["entry_engine_signal"] = "confirmed"
            out.append(clone)
            continue
        stats["blocked"] += 1
        if is_stale:
            stats["stale_blocked"] += 1
        clone = dict(row)
        clone["initial_probe_eligible"] = False
        clone["signal_state"] = "WATCH"
        clone["execution_tier"] = "watch"
        clone["entry_engine"] = mode
        clone["entry_engine_signal"] = f"waiting_for_{mode}_confirmation"
        clone["mapping_block_reason"] = "buyday_entry_engine_waiting"
        clone["initial_probe_block_reason"] = "buyday_entry_engine_waiting"
        out.append(clone)
    return out, stats


def _apply_open_price_entry_filter_replay(
    rows: list[dict[str, Any]],
    *,
    ts: pd.Timestamp,
    histories: dict[str, pd.DataFrame],
    mode: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if mode not in {"gate", "green_bar_rank2_no_chase_bypass"}:
        raise ValueError(f"Unsupported open price entry filter mode: {mode}")
    out: list[dict[str, Any]] = []
    stats = {"blocked": 0, "bypassed": 0, "passed": 0, "unavailable": 0}
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        review = _open_price_entry_filter_review(
            histories.get(ticker),
            ts,
            row=row,
            mode=mode,
        )
        clone = dict(row)
        clone["open_price_filter"] = mode
        clone["open_price_filter_signal"] = review["status"]
        clone["open_price_filter_current_close"] = review.get("current_close")
        clone["open_price_filter_current_open"] = review.get("current_open")
        clone["open_price_filter_session_open"] = review.get("session_open")
        if review["status"] in {"passed", "bypassed_green_bar_rank2_no_chase"}:
            stats["bypassed" if review["status"].startswith("bypassed") else "passed"] += 1
            out.append(clone)
            continue
        stats["blocked"] += 1
        if review["status"] == "unavailable":
            stats["unavailable"] += 1
        clone["initial_probe_eligible"] = False
        clone["signal_state"] = "WATCH"
        clone["execution_tier"] = "watch"
        clone["mapping_block_reason"] = "orb_below_open_price"
        clone["initial_probe_block_reason"] = "orb_below_open_price"
        out.append(clone)
    return out, stats


def _open_price_entry_filter_review(
    df: pd.DataFrame | None,
    ts: pd.Timestamp,
    *,
    row: dict[str, Any] | None,
    mode: str,
) -> dict[str, Any]:
    bars = _intraday_bars_at_or_before(df, ts)
    if len(bars) < 1:
        return {"status": "unavailable"}
    session_open = float(bars.iloc[0]["open"])
    current_open = float(bars.iloc[-1]["open"])
    current_close = float(bars.iloc[-1]["close"])
    base = {
        "session_open": session_open,
        "current_open": current_open,
        "current_close": current_close,
    }
    if current_close > session_open:
        return {**base, "status": "passed"}
    if (
        mode == "green_bar_rank2_no_chase_bypass"
        and current_close > current_open
        and _row_int(row, "rank") <= 2
        and not _green_reclaim_has_chasing_penalty(row)
    ):
        return {**base, "status": "bypassed_green_bar_rank2_no_chase"}
    return {**base, "status": "blocked_below_open"}


def _buyday_entry_confirmed(
    df: pd.DataFrame | None,
    ts: pd.Timestamp,
    mode: str,
    *,
    row: dict[str, Any] | None = None,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
) -> bool:
    bars = _intraday_bars_at_or_before(df, ts)
    if len(bars) < 2:
        return False
    opening_range_high = float(bars.iloc[0]["high"])
    session_open = float(bars.iloc[0]["open"])
    current_open = float(bars.iloc[-1]["open"])
    current_close = float(bars.iloc[-1]["close"])
    above_vwap = current_close > _vwap(bars)
    if mode == "vwap_only":
        return above_vwap
    if mode == "orb_vwap":
        return current_close > opening_range_high and above_vwap
    if mode == "vwap_or_green_reclaim":
        green_reclaim = current_close > current_open and current_close > session_open
        return above_vwap or _green_reclaim_allowed(
            green_reclaim,
            row=row,
            rank_limit=green_reclaim_rank_limit,
            min_score=green_reclaim_min_score,
            reject_chasing=green_reclaim_reject_chasing,
        )
    if mode == "vwap_or_green_reclaim_top3":
        green_reclaim = current_close > current_open and current_close > session_open
        return above_vwap or (green_reclaim and _row_int(row, "rank") <= 3)
    if mode == "vwap_or_green_reclaim_score58":
        green_reclaim = current_close > current_open and current_close > session_open
        return above_vwap or (green_reclaim and _row_float(row, "score") >= 58.0)
    raise ValueError(f"Unsupported buyday entry engine: {mode}")


def _green_reclaim_allowed(
    green_reclaim: bool,
    *,
    row: dict[str, Any] | None,
    rank_limit: int | None,
    min_score: float | None,
    reject_chasing: bool = False,
) -> bool:
    if not green_reclaim:
        return False
    if rank_limit is not None and _row_int(row, "rank") > rank_limit:
        return False
    if min_score is not None and _row_float(row, "score") < min_score:
        return False
    if reject_chasing and _green_reclaim_has_chasing_penalty(row):
        return False
    return True


def _green_reclaim_has_chasing_penalty(row: dict[str, Any] | None) -> bool:
    components = (row or {}).get("setup_quality_components")
    if not isinstance(components, dict):
        return False
    bucket = str(components.get("chasing_penalty_bucket") or "").strip().lower()
    return bool(bucket and bucket not in {"none", "no", "false", "0"})


def _row_int(row: dict[str, Any] | None, key: str, default: int = 10**9) -> int:
    try:
        return int((row or {}).get(key))
    except (TypeError, ValueError):
        return default


def _row_float(row: dict[str, Any] | None, key: str, default: float = float("-inf")) -> float:
    try:
        return float((row or {}).get(key))
    except (TypeError, ValueError):
        return default


def _apply_stocks_in_play_orb_vwap_challenger(
    rows: list[dict[str, Any]],
    *,
    ts: pd.Timestamp,
    histories: dict[str, pd.DataFrame],
    mode: str,
    min_opening_relative_volume: float,
) -> tuple[list[dict[str, Any]], Counter, list[dict[str, Any]]]:
    if mode not in {"observe", "gate"}:
        raise ValueError(f"Unsupported stocks-in-play challenger mode: {mode}")
    out: list[dict[str, Any]] = []
    stats: Counter = Counter()
    audit_rows: list[dict[str, Any]] = []
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        review = _stocks_in_play_orb_vwap_review(
            histories.get(ticker),
            ts,
            min_opening_relative_volume=min_opening_relative_volume,
        )
        stats["candidate_count"] += 1
        stats[str(review["status"])] += 1
        if review.get("stocks_in_play"):
            stats["stocks_in_play_count"] += 1
        if review.get("orb_vwap_confirmed"):
            stats["orb_vwap_confirmed_count"] += 1
        audit = {
            "ticker": ticker,
            "timestamp": ts.isoformat(),
            "rank": row.get("rank") or row.get("rank_overall"),
            "status": review["status"],
            "reason": review.get("reason"),
            "opening_relative_volume": review.get("opening_relative_volume"),
            "opening_range_high": review.get("opening_range_high"),
            "current_close": review.get("current_close"),
            "vwap": review.get("vwap"),
            "stocks_in_play": review.get("stocks_in_play"),
            "orb_vwap_confirmed": review.get("orb_vwap_confirmed"),
        }
        audit_rows.append(audit)
        clone = dict(row)
        clone["stocks_in_play_challenger_profile"] = "stocks_in_play_orb_vwap_v1"
        clone["stocks_in_play_challenger_mode"] = mode
        clone["stocks_in_play_challenger_signal"] = review["status"]
        clone["stocks_in_play_opening_relative_volume"] = review.get("opening_relative_volume")
        clone["stocks_in_play_orb_vwap_confirmed"] = review.get("orb_vwap_confirmed")
        clone["stocks_in_play_reason"] = review.get("reason")
        if mode == "gate" and review["status"] != "confirmed":
            clone["initial_probe_eligible"] = False
            clone["signal_state"] = "WATCH"
            clone["execution_tier"] = "watch"
            clone["mapping_block_reason"] = "stocks_in_play_orb_vwap_waiting"
            clone["initial_probe_block_reason"] = "stocks_in_play_orb_vwap_waiting"
        out.append(clone)
    return out, stats, audit_rows


def _stocks_in_play_orb_vwap_review(
    df: pd.DataFrame | None,
    ts: pd.Timestamp,
    *,
    min_opening_relative_volume: float,
) -> dict[str, Any]:
    bars = _intraday_bars_at_or_before(df, ts)
    if len(bars) < 2:
        return {
            "status": "unavailable",
            "reason": "insufficient_intraday_bars",
            "stocks_in_play": False,
            "orb_vwap_confirmed": False,
        }
    first_bar = bars.iloc[0]
    current_close = float(bars.iloc[-1]["close"])
    opening_range_high = float(first_bar["high"])
    vwap = _vwap(bars)
    opening_relative_volume = _opening_relative_volume(df, ts)
    if opening_relative_volume is None:
        return {
            "status": "unavailable",
            "reason": "missing_prior_opening_volume_baseline",
            "stocks_in_play": False,
            "orb_vwap_confirmed": current_close > opening_range_high and current_close > vwap,
            "opening_range_high": round(opening_range_high, 6),
            "current_close": round(current_close, 6),
            "vwap": round(vwap, 6),
        }
    stocks_in_play = opening_relative_volume >= float(min_opening_relative_volume)
    orb_vwap_confirmed = current_close > opening_range_high and current_close > vwap
    if stocks_in_play and orb_vwap_confirmed:
        status = "confirmed"
        reason = None
    elif not stocks_in_play:
        status = "blocked"
        reason = "opening_relative_volume_below_threshold"
    else:
        status = "blocked"
        reason = "orb_vwap_not_confirmed"
    return {
        "status": status,
        "reason": reason,
        "stocks_in_play": stocks_in_play,
        "orb_vwap_confirmed": orb_vwap_confirmed,
        "opening_relative_volume": round(opening_relative_volume, 6),
        "opening_range_high": round(opening_range_high, 6),
        "current_close": round(current_close, 6),
        "vwap": round(vwap, 6),
    }


def _stocks_in_play_report_stats(counter: Counter) -> dict[str, int]:
    keys = (
        "candidate_count",
        "confirmed",
        "blocked",
        "unavailable",
        "stocks_in_play_count",
        "orb_vwap_confirmed_count",
    )
    return {key: int(counter.get(key, 0)) for key in keys}


def _opening_relative_volume(df: pd.DataFrame | None, ts: pd.Timestamp, *, lookback_days: int = 20) -> float | None:
    if df is None or df.empty:
        return None
    frame = df.copy()
    frame.columns = [str(column).lower() for column in frame.columns]
    if "volume" not in frame.columns:
        return None
    frame.index = pd.to_datetime(frame.index, utc=True, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    current_day = ts.date()
    current = frame.loc[frame.index.date == current_day]
    if current.empty:
        return None
    current_first_volume = float(current.iloc[0]["volume"])
    prior_first_volumes: list[float] = []
    for day in sorted({idx.date() for idx in frame.index if idx.date() < current_day}, reverse=True):
        day_frame = frame.loc[frame.index.date == day]
        if day_frame.empty:
            continue
        prior_first_volumes.append(float(day_frame.iloc[0]["volume"]))
        if len(prior_first_volumes) >= lookback_days:
            break
    baseline = sum(prior_first_volumes) / len(prior_first_volumes) if prior_first_volumes else None
    if baseline is None or baseline <= 0:
        return None
    return current_first_volume / baseline


def _orb_vwap_entry_confirmed(df: pd.DataFrame | None, ts: pd.Timestamp) -> bool:
    return _buyday_entry_confirmed(df, ts, "orb_vwap")


def _intraday_bars_at_or_before(df: pd.DataFrame | None, ts: pd.Timestamp) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    frame = df.copy()
    frame.columns = [str(column).lower() for column in frame.columns]
    frame.index = pd.to_datetime(frame.index, utc=True, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    same_day = frame.loc[(frame.index.date == ts.date()) & (frame.index <= ts)]
    return same_day


def _vwap(bars: pd.DataFrame) -> float:
    volume = bars["volume"].astype(float)
    total_volume = float(volume.sum())
    if total_volume <= 0:
        return 0.0
    typical = (bars["high"].astype(float) + bars["low"].astype(float) + bars["close"].astype(float)) / 3.0
    return float((typical * volume).sum() / total_volume)


def _entry_candidate(row: dict[str, Any]) -> bool:
    if str(row.get("execution_tier") or "").lower() == "exit":
        return False
    return bool(row.get("initial_probe_eligible")) or str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _apply_setup_maturity_soft_block(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        stage = str(row.get("setup_maturity_stage") or "").strip().upper()
        block_reason = None
        if stage == "INSUFFICIENT_DATA":
            block_reason = "insufficient_price_history_at_entry"
        elif stage == "STAGE_4_DECLINE":
            block_reason = "stage_4_decline_at_entry"
        if block_reason is not None and _entry_candidate(row):
            clone = dict(row)
            clone["initial_probe_eligible"] = False
            clone["signal_state"] = "WATCH"
            clone["execution_tier"] = "watch"
            clone["mapping_rule"] = clone.get("mapping_rule") or f"daily_selected_{block_reason}"
            clone["mapping_block_reason"] = block_reason
            clone["initial_probe_block_reason"] = block_reason
            clone["rank"] = max(int(clone.get("rank") or clone.get("final_rank") or 0), 999999)
            out.append(clone)
            continue
        out.append(row)
    return out


def _lifecycle_review_exit_candidates(
    snapshot: dict[str, Any],
    *,
    ledger: ShadowPositionLedger,
    trading_days: list[str],
    review_days: int = 3,
    histories: dict[str, pd.DataFrame] | None = None,
    as_of_ts: pd.Timestamp | None = None,
    retention_signal: str = "baseline",
    rotation_score_threshold: float = 45.0,
    rotation_min_age_days: int = 5,
) -> list[dict[str, Any]]:
    from mypeice.agents.investment.shadow_live.retention_signal import compute_trend_persistence_score

    as_of = str(snapshot.get("as_of") or "")
    if not as_of or as_of not in trading_days:
        return []
    selected = {str(row.get("ticker") or "").upper() for row in snapshot.get("rows") or [] if row.get("daily_selected")}
    diagnostics = {
        str(row.get("ticker") or "").upper(): row
        for row in snapshot.get("diagnostic_rows") or []
        if row.get("ticker")
    }

    # rotation mode: find daily_selected+probe-eligible candidates not currently held
    rotation_candidates_available: bool = False
    if retention_signal == "rotation":
        open_tickers = set(ledger.open_positions or {})
        rotation_candidates_available = any(
            str(row.get("ticker") or "").upper() not in open_tickers
            and bool(row.get("daily_selected"))
            and bool(row.get("initial_probe_eligible"))
            for row in snapshot.get("rows") or []
        )

    exits: list[dict[str, Any]] = []
    for ticker, position in sorted((ledger.open_positions or {}).items()):
        ticker = str(ticker or "").upper()
        entry_date = str(position.get("entry_date") or "")
        still_selected = ticker in selected
        diagnostic = diagnostics.get(ticker)

        if retention_signal == "rotation" and histories is not None and as_of_ts is not None:
            elapsed = _trading_days_elapsed(entry_date, as_of, trading_days)
            if elapsed < rotation_min_age_days:
                continue
            if not rotation_candidates_available:
                continue
            entry_price = float(position.get("entry_price") or 0.0)
            score = compute_trend_persistence_score(ticker, entry_date, as_of_ts, entry_price, histories)
            keep = score is None or score >= rotation_score_threshold
            retention_score = score
            retention_mode = "rotation"
        elif retention_signal == "trend_persistence" and histories is not None and as_of_ts is not None:
            if _trading_days_elapsed(entry_date, as_of, trading_days) < review_days:
                continue
            if still_selected:
                continue
            entry_price = float(position.get("entry_price") or 0.0)
            score = compute_trend_persistence_score(ticker, entry_date, as_of_ts, entry_price, histories)
            keep = score is not None and score >= 50.0
            retention_score = score
            retention_mode = "trend_persistence"
        else:
            # baseline: only review tickers dropped from daily_selected
            if _trading_days_elapsed(entry_date, as_of, trading_days) < review_days:
                continue
            if still_selected:
                continue
            if not diagnostic:
                continue
            keep = _short_horizon_state(diagnostic) == "ACTIONABLE_SMALL_TRADE"
            retention_score = None
            retention_mode = "baseline"

        if keep:
            continue

        exits.append(
            {
                "ticker": ticker,
                "rank": 999,
                "signal_state": "EXIT",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "shadow_signal_state": "EXIT",
                "shadow_protocol_name": "risky_bucket_followthrough_protocol",
                "mapping_rule": "per_ticker_3d_review_exit",
                "mapping_block_reason": None,
                "execution_tier": "exit",
                "exit_trigger": "per_ticker_3d_review",
                "exit_reason": f"retention_review_{retention_mode}_exit",
                "daily_selected": False,
                "first_cluster_flag": False,
                "short_horizon_state": _short_horizon_state(diagnostic or {}),
                "short_horizon_score": (diagnostic or {}).get("short_horizon_score"),
                "retention_signal_mode": retention_mode,
                "retention_signal_score": retention_score,
                "selector_review_entry_date": entry_date,
                "selector_review_as_of": as_of,
            }
        )
    return exits


def _trading_days_elapsed(entry_date: str, as_of: str, trading_days: list[str]) -> int:
    try:
        entry_idx = trading_days.index(entry_date)
        as_of_idx = trading_days.index(as_of)
    except ValueError:
        return 0
    return max(0, as_of_idx - entry_idx)


def _candidate_window_episodes(
    snapshots: list[dict[str, Any]],
    trading_days: list[str],
    *,
    review_days: int = 3,
    include_stale: bool = False,
) -> dict[tuple[str, str], str]:
    rows_by_day: dict[str, dict[str, dict[str, Any]]] = {}
    for snapshot in snapshots:
        as_of = str(snapshot.get("as_of") or "")
        if not as_of:
            continue
        for row in snapshot.get("rows") or []:
            ticker = str(row.get("ticker") or "").upper()
            if ticker:
                rows_by_day.setdefault(as_of, {})[ticker] = row
    tickers = {t for day in rows_by_day.values() for t in day}
    episodes: dict[tuple[str, str], str] = {}
    for ticker in tickers:
        selected_at: str | None = None
        for as_of in trading_days:
            row = rows_by_day.get(as_of, {}).get(ticker)
            expired = selected_at is not None and _trading_days_elapsed(selected_at, as_of, trading_days) >= review_days
            if expired and row is not None and _is_scan_selected(row, as_of, rows_by_day, trading_days, ticker):
                selected_at = as_of
                expired = False
            if expired and not include_stale:
                selected_at = None
            if (
                row is not None
                and selected_at is None
                and _is_scan_selected(row, as_of, rows_by_day, trading_days, ticker)
            ):
                selected_at = as_of
            if selected_at is not None:
                episodes[(ticker, as_of)] = selected_at
    return episodes


def _is_scan_selected(
    row: dict[str, Any],
    as_of: str,
    rows_by_day: dict[str, dict[str, dict[str, Any]]],
    trading_days: list[str],
    ticker: str,
) -> bool:
    if "scan_selected_today" in row:
        return bool(row.get("scan_selected_today"))
    if not _legacy_raw_scan_hit(row):
        return False
    idx = trading_days.index(as_of) if as_of in trading_days else 0
    if idx == 0:
        return True
    prev = trading_days[idx - 1]
    prev_row = rows_by_day.get(prev, {}).get(ticker)
    return not (prev_row is not None and _legacy_raw_scan_hit(prev_row))


def _legacy_raw_scan_hit(row: dict[str, Any]) -> bool:
    try:
        return int(row.get("rank") or 999999) <= 15
    except (TypeError, ValueError):
        return False


def _short_horizon_state(row: dict[str, Any]) -> str:
    tier = row.get("tier_payload") if isinstance(row.get("tier_payload"), dict) else {}
    return str(row.get("short_horizon_state") or tier.get("short_horizon_state") or "")


def _quotes_for_snapshot(
    rows: list[dict[str, Any]],
    ts: pd.Timestamp,
    histories: dict[str, pd.DataFrame],
    *,
    extra_tickers: Any = (),
) -> dict[str, MarketDataQuote]:
    quotes: dict[str, MarketDataQuote] = {}
    tickers = {str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")}
    tickers.update(str(ticker or "").upper() for ticker in extra_tickers if str(ticker or "").strip())
    for ticker in sorted(tickers):
        df = histories.get(ticker)
        bar = _bar_at_or_before(df, ts)
        if bar is None:
            continue
        quotes[ticker] = _quote_from_row(ticker, ts, bar)
    return quotes


def _bar_at_or_before(df: pd.DataFrame | None, ts: pd.Timestamp) -> pd.Series | None:
    if df is None or df.empty:
        return None
    index = pd.to_datetime(df.index, utc=True, errors="coerce")
    frame = df.copy()
    frame.index = index
    frame = frame.loc[~frame.index.isna()].sort_index()
    past = frame.loc[frame.index <= ts]
    if past.empty:
        return None
    row = past.iloc[-1]
    if isinstance(row, pd.DataFrame):
        row = row.iloc[-1]
    return row


def _history_window(snapshots: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    timestamps = [pd.to_datetime(row.get("generated_at"), utc=True, errors="coerce") for row in snapshots]
    timestamps = [ts for ts in timestamps if not pd.isna(ts)]
    if not timestamps:
        return None, None
    start = min(timestamps).date().isoformat()
    end = (max(timestamps) + pd.Timedelta(days=2)).date().isoformat()
    return start, end


def _compact_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_contract": report["source_contract"],
        "snapshot_count": report["snapshot_count"],
        "processed_snapshot_count": report["processed_snapshot_count"],
        "candidate_rows": report["candidate_rows"],
        "processed_candidate_rows": report["processed_candidate_rows"],
        "unique_ticker_count": len(report["unique_tickers"]),
        "missing_quote_rows": report["missing_quote_rows"],
        "signal_rows": report["signal_rows"],
        "paper_trades_opened": report["paper_trades_opened"],
        "paper_trades_closed": report["paper_trades_closed"],
        "paper_trades_total": report["paper_trades_total"],
        "entry_rebalance_days": report.get("entry_rebalance_days"),
        "entry_rebalance_anchor_date": report.get("entry_rebalance_anchor_date"),
        "entry_rebalance_anchor_seed": report.get("entry_rebalance_anchor_seed"),
        "entry_rebalance_entry_day_count": report.get("entry_rebalance_entry_day_count"),
        "entry_priority_candidate_count": report.get("entry_priority_candidate_count"),
        "entry_blocked_by_rebalance_cadence": report.get("entry_blocked_by_rebalance_cadence"),
        "buyday_entry_engine": report.get("buyday_entry_engine"),
        "buyday_entry_engine_blocked": report.get("buyday_entry_engine_blocked"),
        "buyday_entry_engine_confirmed": report.get("buyday_entry_engine_confirmed"),
        "buyday_entry_engine_stale_blocked": report.get("buyday_entry_engine_stale_blocked"),
        "buyday_entry_engine_stale_confirmed": report.get("buyday_entry_engine_stale_confirmed"),
        "stocks_in_play_challenger": report.get("stocks_in_play_challenger"),
        "momentum_52w_challenger": report.get("momentum_52w_challenger"),
        "entry_window_mode": report.get("entry_window_mode"),
        "entry_priority_mode": report.get("entry_priority_mode"),
        "execution_warmup_trading_days": report.get("execution_warmup_trading_days"),
        "enable_slot_replacement": report.get("enable_slot_replacement"),
        "slot_replacement_threshold": report.get("slot_replacement_threshold"),
        "execution_slot_replacement_count": report.get("execution_slot_replacement_count"),
        "execution_slot_replacement_avg_margin": report.get("execution_slot_replacement_avg_margin"),
        "replacement_exit_count": report.get("replacement_exit_count"),
        "enable_winner_add_overlay": report.get("enable_winner_add_overlay"),
        "winner_add_gross_ceiling_pct": report.get("winner_add_gross_ceiling_pct"),
        "winner_add_position_cap_pct": report.get("winner_add_position_cap_pct"),
        "winner_add_min_return_pct": report.get("winner_add_min_return_pct"),
        "winner_add_overlay_count": report.get("winner_add_overlay_count"),
        "winner_add_overlay_blocked_counts": report.get("winner_add_overlay_blocked_counts"),
        "entry_priority_trace_count": len(report.get("entry_priority_trace") or []),
        "trade_start": report.get("trade_start"),
        "candidate_window_expired_blocked": report.get("candidate_window_expired_blocked"),
        "candidate_window_stale_allowed": report.get("candidate_window_stale_allowed"),
        "hard_stop_min_distance_pct": report.get("hard_stop_min_distance_pct"),
        "trades_by_ticker": report["trades_by_ticker"],
        "execution_gate": {
            "blocked_counts": report.get("execution_gate", {}).get("blocked_counts", {}),
        },
        "metrics": {
            key: value
            for key, value in report["metrics"].items()
            if key not in {"portfolio_equity_curve", "portfolio_daily_equity_curve"}
        },
        "daily_perf_table": _build_daily_perf_table(report),
    }


def _markdown(report: dict[str, Any]) -> str:
    compact = _compact_report(report)
    lines = [
        "# Phase13 Artifact Shadow Replay",
        "",
        f"- snapshots: `{compact['snapshot_count']}`",
        f"- candidate_rows: `{compact['candidate_rows']}`",
        f"- processed_snapshot_count: `{compact.get('processed_snapshot_count')}`",
        f"- processed_candidate_rows: `{compact.get('processed_candidate_rows')}`",
        f"- unique_tickers: `{compact['unique_ticker_count']}`",
        f"- missing_quote_rows: `{compact['missing_quote_rows']}`",
        f"- signal_rows: `{compact['signal_rows']}`",
        f"- paper_trades_opened: `{compact['paper_trades_opened']}`",
        f"- paper_trades_closed: `{compact['paper_trades_closed']}`",
        f"- execution_warmup_trading_days: `{compact.get('execution_warmup_trading_days')}`",
        f"- enable_slot_replacement: `{compact.get('enable_slot_replacement')}`",
        f"- slot_replacement_threshold: `{compact.get('slot_replacement_threshold')}`",
        f"- execution_slot_replacement_count: `{compact.get('execution_slot_replacement_count')}`",
        f"- execution_slot_replacement_avg_margin: `{compact.get('execution_slot_replacement_avg_margin')}`",
        f"- replacement_exit_count: `{compact.get('replacement_exit_count')}`",
        f"- enable_winner_add_overlay: `{compact.get('enable_winner_add_overlay')}`",
        f"- winner_add_gross_ceiling_pct: `{compact.get('winner_add_gross_ceiling_pct')}`",
        f"- winner_add_position_cap_pct: `{compact.get('winner_add_position_cap_pct')}`",
        f"- winner_add_min_return_pct: `{compact.get('winner_add_min_return_pct')}`",
        f"- winner_add_overlay_count: `{compact.get('winner_add_overlay_count')}`",
        f"- winner_add_overlay_blocked_counts: `{compact.get('winner_add_overlay_blocked_counts')}`",
        f"- entry_rebalance_days: `{compact.get('entry_rebalance_days')}`",
        f"- entry_rebalance_anchor_date: `{compact.get('entry_rebalance_anchor_date')}`",
        f"- entry_rebalance_anchor_seed: `{compact.get('entry_rebalance_anchor_seed')}`",
        f"- entry_blocked_by_rebalance_cadence: `{compact.get('entry_blocked_by_rebalance_cadence')}`",
        f"- entry_rebalance_entry_day_count: `{compact.get('entry_rebalance_entry_day_count')}`",
        f"- entry_priority_candidate_count: `{compact.get('entry_priority_candidate_count')}`",
        f"- buyday_entry_engine: `{compact.get('buyday_entry_engine')}`",
        f"- buyday_entry_engine_blocked: `{compact.get('buyday_entry_engine_blocked')}`",
        f"- buyday_entry_engine_confirmed: `{compact.get('buyday_entry_engine_confirmed')}`",
        f"- buyday_entry_engine_stale_blocked: `{compact.get('buyday_entry_engine_stale_blocked')}`",
        f"- buyday_entry_engine_stale_confirmed: `{compact.get('buyday_entry_engine_stale_confirmed')}`",
        f"- stocks_in_play_challenger: `{(compact.get('stocks_in_play_challenger') or {}).get('execution_mode')}`",
        f"- stocks_in_play_challenger_stats: `{(compact.get('stocks_in_play_challenger') or {}).get('stats')}`",
        f"- momentum_52w_challenger: `{(compact.get('momentum_52w_challenger') or {}).get('execution_mode')}`",
        f"- momentum_52w_challenger_stats: `{(compact.get('momentum_52w_challenger') or {}).get('stats')}`",
        f"- entry_priority_mode: `{compact.get('entry_priority_mode')}`",
        f"- entry_priority_trace_count: `{compact.get('entry_priority_trace_count')}`",
        f"- candidate_window_stale_allowed: `{compact.get('candidate_window_stale_allowed')}`",
        f"- hard_stop_min_distance_pct: `{compact.get('hard_stop_min_distance_pct')}`",
        f"- portfolio_final_equity: `{compact['metrics'].get('portfolio_final_equity')}`",
        f"- portfolio_total_return: `{compact['metrics'].get('portfolio_total_return')}`",
        f"- portfolio_max_drawdown: `{compact['metrics'].get('portfolio_max_drawdown')}`",
        f"- portfolio_max_gross_exposure_pct: `{compact['metrics'].get('portfolio_max_gross_exposure_pct')}`",
        f"- portfolio_min_cash: `{compact['metrics'].get('portfolio_min_cash')}`",
        f"- portfolio_negative_cash_observed: `{compact['metrics'].get('portfolio_negative_cash_observed')}`",
        f"- execution_gate_blocked_counts: `{compact['execution_gate']['blocked_counts']}`",
        "",
        "## Trades By Ticker",
        "",
    ]
    for ticker, count in sorted(compact["trades_by_ticker"].items()):
        lines.append(f"- `{ticker}`: {count}")

    daily = compact.get("daily_perf_table") or []
    if daily:
        lines += [
            "",
            "## Daily Performance",
            "",
            "| date | daily_ret% | 5d_mean% | max_dd% | win_rate% | open_pos |",
            "|------|-----------|---------|--------|----------|----------|",
        ]
        for row in daily:
            lines.append(
                f"| {row['date']} "
                f"| {row['daily_ret_pct']:>+8.2f} "
                f"| {row['rolling_5d_mean_pct'] if row['rolling_5d_mean_pct'] is not None else 'n/a':>8} "
                f"| {row['max_dd_pct']:>7.2f} "
                f"| {row['win_rate_pct'] if row['win_rate_pct'] is not None else 'n/a':>9} "
                f"| {row['open_positions']:>8} |"
            )

    return "\n".join(lines) + "\n"


def _build_daily_perf_table(
    report: dict[str, Any],
) -> list[dict[str, Any]]:
    """Build per-day performance rows: daily return, 5-day rolling mean, running max DD, win rate."""
    curve = report.get("metrics", {}).get("portfolio_daily_equity_curve") or []
    trades = report.get("trades") or []

    # build cumulative closed wins/losses by date
    wins_by_date: dict[str, int] = {}
    losses_by_date: dict[str, int] = {}
    for t in trades:
        if t.get("side") != "SELL" or t.get("realized_return") is None:
            continue
        d = str(t.get("exit_date") or "")[:10]
        if not d:
            continue
        if t["realized_return"] >= 0:
            wins_by_date[d] = wins_by_date.get(d, 0) + 1
        else:
            losses_by_date[d] = losses_by_date.get(d, 0) + 1

    rows: list[dict[str, Any]] = []
    prev_equity = None
    daily_rets: list[float] = []
    running_max_equity = None
    running_max_dd = 0.0
    cum_wins = 0
    cum_losses = 0

    for entry in curve:
        date = entry.get("date", "")
        equity = float(entry.get("equity") or 0)
        open_pos = int(entry.get("open_positions") or 0)

        if running_max_equity is None or equity > running_max_equity:
            running_max_equity = equity
        dd_pct = round((equity - running_max_equity) / running_max_equity * 100, 2) if running_max_equity else 0.0
        if dd_pct < running_max_dd:
            running_max_dd = dd_pct

        daily_ret = round((equity / prev_equity - 1) * 100, 2) if prev_equity and prev_equity > 0 else 0.0
        daily_rets.append(daily_ret)
        prev_equity = equity

        cum_wins += wins_by_date.get(date, 0)
        cum_losses += losses_by_date.get(date, 0)
        total_closed = cum_wins + cum_losses
        win_rate = round(cum_wins / total_closed * 100, 1) if total_closed > 0 else None

        window = daily_rets[-5:]
        rolling_mean = round(sum(window) / len(window), 2) if len(window) >= 2 else None

        rows.append({
            "date": date,
            "equity": round(equity, 2),
            "daily_ret_pct": daily_ret,
            "rolling_5d_mean_pct": rolling_mean,
            "max_dd_pct": round(running_max_dd, 2),
            "win_rate_pct": win_rate,
            "open_positions": open_pos,
        })

    return rows


def _load_momentum_52w_panel(path: Path) -> dict[str, pd.DataFrame]:
    raw = pd.read_csv(path, parse_dates=["date"])
    raw.columns = [str(c).lower() for c in raw.columns]
    result: dict[str, pd.DataFrame] = {}
    for ticker, grp in raw.groupby("ticker"):
        g = grp.set_index("date").sort_index()
        close = g["close"].astype(float)
        rolling_high_252 = close.shift(1).rolling(252, min_periods=126).max()
        result[str(ticker).upper()] = pd.DataFrame({
            "close": close,
            "price_to_52w_high": close / rolling_high_252,
            "rs_6m_skip_1m": close.shift(21) / close.shift(126) - 1,
            "rs_12m_skip_1m": close.shift(21) / close.shift(252) - 1,
        })
    return result


def _momentum_52w_lookup(
    ticker: str,
    snapshot_date: str,
    panel: dict[str, pd.DataFrame],
) -> dict[str, Any]:
    df = panel.get(ticker.upper())
    if df is None:
        return {"status": "unavailable", "reason": "ticker_not_in_panel"}
    try:
        target = pd.Timestamp(snapshot_date)
        available = df.index[df.index < target]
        if available.empty:
            return {"status": "unavailable", "reason": "no_prior_data_for_date"}
        row = df.loc[available[-1]]
    except Exception:
        return {"status": "unavailable", "reason": "date_lookup_error"}

    p52 = None if pd.isna(row["price_to_52w_high"]) else float(row["price_to_52w_high"])
    rs6m = None if pd.isna(row["rs_6m_skip_1m"]) else float(row["rs_6m_skip_1m"])
    rs12m = None if pd.isna(row["rs_12m_skip_1m"]) else float(row["rs_12m_skip_1m"])

    if p52 is None or rs6m is None:
        return {
            "status": "unavailable",
            "reason": "insufficient_history",
            "price_to_52w_high": p52,
            "rs_6m_skip_1m": rs6m,
            "rs_12m_skip_1m": rs12m,
        }
    return {
        "status": "ok",
        "reason": None,
        "price_to_52w_high": round(p52, 4),
        "rs_6m_skip_1m": round(rs6m, 4),
        "rs_12m_skip_1m": round(rs12m, 4) if rs12m is not None else None,
    }


def _momentum_52w_classify(
    lookup: dict[str, Any],
    *,
    min_price_to_high: float,
    min_6m_rs: float,
    flow_score: float | None,
) -> dict[str, Any]:
    if lookup["status"] != "ok":
        return {
            "signal": "unavailable",
            "junk": False,
            "boost": False,
            "industry_boost": False,
        }
    p52 = lookup["price_to_52w_high"]
    rs6m = lookup["rs_6m_skip_1m"]
    rs12m = lookup.get("rs_12m_skip_1m")
    junk = p52 < min_price_to_high and rs6m < min_6m_rs
    boost = p52 >= 0.88 and rs6m >= 0.20
    industry_boost = boost and (flow_score is not None and flow_score >= 70.0)
    strong_momentum = (
        p52 >= 0.80
        and rs6m >= 0.0
        and (rs12m is None or rs12m >= 0.0)
    )
    if junk:
        signal = "junk"
    elif strong_momentum:
        signal = "strong_momentum"
    else:
        signal = "neutral"
    return {
        "signal": signal,
        "junk": junk,
        "boost": boost,
        "industry_boost": industry_boost,
    }


def _apply_momentum_52w_challenger(
    rows: list[dict[str, Any]],
    *,
    snapshot_date: str,
    panel: dict[str, pd.DataFrame],
    mode: str,
    min_price_to_high: float,
    min_6m_rs: float,
) -> tuple[list[dict[str, Any]], Counter, list[dict[str, Any]]]:
    if mode not in {"observe", "gate"}:
        raise ValueError(f"Unsupported momentum_52w mode: {mode}")
    out: list[dict[str, Any]] = []
    stats: Counter = Counter()
    audit_rows: list[dict[str, Any]] = []
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        lookup = _momentum_52w_lookup(ticker, snapshot_date, panel)
        afv = row.get("active_factor_values") or {}
        flow_score = _float_or_default(afv.get("flow_score"), None)
        classify = _momentum_52w_classify(
            lookup,
            min_price_to_high=min_price_to_high,
            min_6m_rs=min_6m_rs,
            flow_score=flow_score,
        )
        stats["candidate_count"] += 1
        stats[f"signal_{classify['signal']}"] += 1
        if classify["boost"]:
            stats["boost_count"] += 1
        if classify["industry_boost"]:
            stats["industry_boost_count"] += 1
        if lookup["status"] == "unavailable":
            stats["unavailable"] += 1
        audit_rows.append({
            "ticker": ticker,
            "snapshot_date": snapshot_date,
            "rank": row.get("rank") or row.get("rank_overall"),
            "status": lookup["status"],
            "reason": lookup.get("reason"),
            "price_to_52w_high": lookup.get("price_to_52w_high"),
            "rs_6m_skip_1m": lookup.get("rs_6m_skip_1m"),
            "rs_12m_skip_1m": lookup.get("rs_12m_skip_1m"),
            "signal": classify["signal"],
            "junk": classify["junk"],
            "boost": classify["boost"],
            "industry_boost": classify["industry_boost"],
        })
        clone = dict(row)
        clone["momentum_52w_profile"] = "momentum_52w_industry_boost_v1"
        clone["momentum_52w_mode"] = mode
        clone["momentum_52w_signal"] = classify["signal"]
        clone["momentum_52w_price_to_52w_high"] = lookup.get("price_to_52w_high")
        clone["momentum_52w_rs_6m_skip_1m"] = lookup.get("rs_6m_skip_1m")
        clone["momentum_52w_rs_12m_skip_1m"] = lookup.get("rs_12m_skip_1m")
        clone["momentum_52w_boost"] = classify["boost"]
        clone["momentum_52w_industry_boost"] = classify["industry_boost"]
        if mode == "gate" and classify["junk"]:
            clone["initial_probe_eligible"] = False
            clone["signal_state"] = "WATCH"
            clone["execution_tier"] = "watch"
            clone["mapping_block_reason"] = "momentum_52w_junk_filter"
            clone["initial_probe_block_reason"] = "momentum_52w_junk_filter"
        out.append(clone)
    return out, stats, audit_rows


def _momentum_52w_report_stats(counter: Counter) -> dict[str, int]:
    keys = (
        "candidate_count",
        "signal_strong_momentum",
        "signal_neutral",
        "signal_junk",
        "signal_unavailable",
        "boost_count",
        "industry_boost_count",
        "unavailable",
    )
    return {key: int(counter.get(key, 0)) for key in keys}


if __name__ == "__main__":
    main()
