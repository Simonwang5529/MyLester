#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from typing import Any
from zoneinfo import ZoneInfo

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.config_env import load_dotenv_if_present  # noqa: E402

load_dotenv_if_present(_ROOT / ".env")

from mypeice.agents.investment.shadow_live.forward_outcome_tracker import (  # noqa: E402
    compute_forward_outcomes,
)
from mypeice.agents.investment.shadow_live.daily_shadow_report import (  # noqa: E402
    refresh_daily_health_metrics,
)
from mypeice.agents.investment.exit_engine import ExitEngine, ExitEngineConfig, ExitPosition  # noqa: E402
from mypeice.agents.investment.shadow_live.paper_execution_simulator import (  # noqa: E402
    ShadowLiveConfig,
    simulate_shadow_run,
)
from mypeice.agents.investment.shadow_live.execution_gate import (  # noqa: E402
    DEFAULT_PORTFOLIO_EXECUTION_GATE,
    ExecutionGateState,
    PortfolioExecutionGate,
    apply_portfolio_execution_gate,
    record_execution_gate_blocks,
)
from mypeice.agents.investment.shadow_live.lester_engine_profile import (  # noqa: E402
    LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
    LESTER_ENGINE_TIME_STOP_DAYS,
    lester_engine_profile_payload,
    lester_execution_gate,
    lester_shadow_live_config,
)
from mypeice.agents.investment.shadow_live.realtime_signal_logger import (  # noqa: E402
    append_csv,
    append_jsonl,
    write_json,
)
from mypeice.agents.investment.shadow_live.risk_off_regime_v2_shadow import (  # noqa: E402
    compute_risk_off_regime_v2_shadow,
)
from mypeice.agents.investment.shadow_live.risk_off_signal import compute_risk_off_state  # noqa: E402
from mypeice.agents.investment.shadow_live.atr_proxy_summary import (  # noqa: E402
    summarize_atr_proxy_challenger,
)
from mypeice.agents.investment.shadow_live.pp_conditioned_summary import (  # noqa: E402
    summarize_pp_conditioned_challenger,
)
from mypeice.agents.investment.shadow_live.schwab_market_data import (  # noqa: E402
    MarketDataQuote,
    SchwabMarketDataAdapter,
    ensure_market_data_only,
    normalize_quotes,
)
from mypeice.agents.investment.shadow_live.shadow_position_ledger import (  # noqa: E402
    load_position_ledger,
    save_position_ledger,
)
from mypeice.agents.investment.shadow_live.trade_email_notification import (  # noqa: E402
    ShadowTradeEmailNotifier,
)

DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13"
DEFAULT_SETUP_MATURITY_ARTIFACT = _ROOT / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json"
QUOTE_CACHE_NAME = "shadow_quote_cache.json"
COMPLETION_VERDICT = "SHADOW_LIVE_READY_FOR_30D_OBSERVATION"
OVERLAP_BLOCKED_VERDICT = "SHADOW_LIVE_OVERLAP_BLOCKED"
RUN_LOCK_NAME = ".phase13_snapshot.lock"
STALE_RUN_LOCK_SECONDS = 30 * 60
DEFAULT_ATR_PROXY_CHALLENGER = "observe"
DEFAULT_PP_CONDITIONED_CHALLENGER = "observe"
ET = ZoneInfo("America/New_York")
INTRADAY_BAR_MINUTES = 5
MAX_COMPLETED_INTRADAY_BAR_AGE = timedelta(minutes=6)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one Phase 13 shadow-live snapshot.")
    parser.add_argument("--candidates-json", required=True)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--cadence", default="30m")
    parser.add_argument(
        "--buyday-entry-engine",
        choices=("off", "vwap_only", "orb_vwap", "vwap_or_green_reclaim"),
        default=LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
    )
    parser.add_argument(
        "--green-reclaim-rank-limit",
        type=int,
        default=None,
        help="Replay/paper challenger only: allow green-reclaim fallback only when candidate rank <= this value.",
    )
    parser.add_argument(
        "--green-reclaim-min-score",
        type=float,
        default=None,
        help="Replay/paper challenger only: allow green-reclaim fallback only when candidate score >= this value.",
    )
    parser.add_argument(
        "--green-reclaim-reject-chasing",
        action="store_true",
        default=False,
        help=(
            "Paper challenger only: reject green-reclaim fallback when setup_quality_components marks "
            "a chasing penalty bucket. VWAP confirmation is unchanged."
        ),
    )
    parser.add_argument(
        "--open-price-entry-filter",
        choices=("gate", "green_bar_rank2_no_chase_bypass"),
        default="gate",
        help=(
            "Paper challenger only: strict open-price gate, or bypass it for "
            "rank<=2 no-chase green bars."
        ),
    )
    parser.add_argument(
        "--engine-role",
        choices=("rotation", "hold_primary_defensive"),
        default="rotation",
        help="rotation keeps normal Lester rotation. hold_primary_defensive blocks new BUY/add actions while keeping defensive SELL exits.",
    )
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
    parser.add_argument("--setup-maturity-artifact", default=str(DEFAULT_SETUP_MATURITY_ARTIFACT))
    parser.add_argument("--disable-execution-gate", action="store_true")
    parser.add_argument(
        "--parallel-selector-accounts",
        action="store_true",
        help="Run isolated old-selector and setup-family-first paper accounts from the same candidate snapshot.",
    )
    args = parser.parse_args()

    candidates = json.loads(Path(args.candidates_json).read_text(encoding="utf-8"))
    from mypeice.agents.investment.brokers.schwab import SchwabBrokerClient

    config = (
        lester_shadow_live_config()
        if args.cadence == "30m"
        else ShadowLiveConfig(
            cadence=args.cadence,
            initial_probe_rank_mode="first_cluster",
            allow_extended_raw_signal_shadow_probe=False,
        )
    )
    config = replace(config, engine_role=args.engine_role)
    schwab_client = SchwabBrokerClient(profile="market_data")
    runner = run_phase13_parallel_selector_accounts if args.parallel_selector_accounts else run_phase13_snapshot
    result = runner(
        candidates=candidates,
        market_data_client=SchwabMarketDataAdapter(schwab_client),
        output_dir=args.output_dir,
        config=config,
        execution_gate=None if args.disable_execution_gate else lester_execution_gate(),
        time_stop_days=LESTER_ENGINE_TIME_STOP_DAYS,
        buyday_entry_engine=None if args.buyday_entry_engine == "off" else args.buyday_entry_engine,
        green_reclaim_rank_limit=args.green_reclaim_rank_limit,
        green_reclaim_min_score=args.green_reclaim_min_score,
        green_reclaim_reject_chasing=args.green_reclaim_reject_chasing,
        open_price_entry_filter=args.open_price_entry_filter,
        atr_proxy_challenger=args.atr_proxy_challenger,
        pp_conditioned_challenger=args.pp_conditioned_challenger,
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
    risk_off_v2_pool_closes: dict[str, list[float]] | None = None,
    risk_off_v2_vix_warning: bool | None = None,
    buyday_entry_engine: str | None = None,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
    open_price_entry_filter: str = "gate",
    buyday_entry_histories: dict[str, list[dict[str, Any]]] | None = None,
    setup_maturity_artifact_path: str | Path | None = DEFAULT_SETUP_MATURITY_ARTIFACT,
    exit_benchmark_path: list[dict[str, Any]] | None = None,
    exit_events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    atr_proxy_challenger: str = DEFAULT_ATR_PROXY_CHALLENGER,
    pp_conditioned_challenger: str = DEFAULT_PP_CONDITIONED_CHALLENGER,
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
            risk_off_v2_pool_closes=risk_off_v2_pool_closes,
            risk_off_v2_vix_warning=risk_off_v2_vix_warning,
            buyday_entry_engine=buyday_entry_engine,
            green_reclaim_rank_limit=green_reclaim_rank_limit,
            green_reclaim_min_score=green_reclaim_min_score,
            green_reclaim_reject_chasing=green_reclaim_reject_chasing,
            open_price_entry_filter=open_price_entry_filter,
            buyday_entry_histories=buyday_entry_histories,
            setup_maturity_artifact_path=setup_maturity_artifact_path,
            exit_benchmark_path=exit_benchmark_path,
            exit_events_by_ticker=exit_events_by_ticker,
            atr_proxy_challenger=atr_proxy_challenger,
            pp_conditioned_challenger=pp_conditioned_challenger,
            scheduled_for=scheduled_for,
            trigger_source=trigger_source,
        )
    finally:
        _release_run_lock(lock_path)


SETUP_FAMILY_ACCOUNT_PRIORITY: tuple[str, ...] = (
    "stage2_pullback",
    "momentum_breakout",
    "theme_rotation",
    "episodic_pivot",
)
LESTER_V0_START_DATE = "2026-06-15"
LESTER_V1_START_AT_ET = datetime(2026, 6, 24, 9, 30, tzinfo=ET)
LESTER_ACCOUNT_METADATA: dict[str, dict[str, Any]] = {
    "lester_v0": {
        "label": "Lester v0",
        "selector": "old_lester_selector",
        "account_start_date": LESTER_V0_START_DATE,
        "baseline_source": "phase13_shadow_live_runtime_since_2026_06_15",
    },
    "lester_v1": {
        "label": "Lester v1",
        "selector": "setup_family_first",
        "account_start_at": LESTER_V1_START_AT_ET.isoformat(),
        "account_start_date": LESTER_V1_START_AT_ET.date().isoformat(),
        "baseline_source": "fresh_parallel_paper_account",
    },
}


def run_phase13_parallel_selector_accounts(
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
    risk_off_v2_pool_closes: dict[str, list[float]] | None = None,
    risk_off_v2_vix_warning: bool | None = None,
    buyday_entry_engine: str | None = None,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
    open_price_entry_filter: str = "gate",
    buyday_entry_histories: dict[str, list[dict[str, Any]]] | None = None,
    setup_maturity_artifact_path: str | Path | None = DEFAULT_SETUP_MATURITY_ARTIFACT,
    exit_benchmark_path: list[dict[str, Any]] | None = None,
    exit_events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    atr_proxy_challenger: str = DEFAULT_ATR_PROXY_CHALLENGER,
    pp_conditioned_challenger: str = DEFAULT_PP_CONDITIONED_CHALLENGER,
    scheduled_for: datetime | None = None,
    trigger_source: str = "direct",
    setup_top_n: int = 3,
) -> dict[str, Any]:
    """Run two isolated paper accounts from one candidate snapshot.

    The lanes share quotes, risk controls, execution gate semantics and email
    notification behavior, but write independent ledgers/reports so the race is
    attributable to selector policy instead of mixed accounting.
    """
    parent = Path(output_dir) / "selector_accounts"
    run_ts = _utc(run_timestamp or datetime.now(timezone.utc))
    _sync_lester_v0_baseline_ledger(Path(output_dir), parent / "lester_v0")
    account_candidates = {
        "lester_v0": _annotate_paper_account_lane(candidates, "lester_v0"),
        "lester_v1": _setup_family_first_account_candidates(
            candidates,
            lane="lester_v1",
            top_n=setup_top_n,
            run_timestamp=run_ts,
        ),
    }
    account_results: dict[str, Any] = {}
    for lane, lane_candidates in account_candidates.items():
        lane_result = run_phase13_snapshot(
            candidates=copy.deepcopy(lane_candidates),
            market_data_client=market_data_client,
            output_dir=parent / lane,
            run_timestamp=run_ts,
            config=copy.deepcopy(config),
            execution_gate=copy.deepcopy(execution_gate),
            trade_email_notifier=trade_email_notifier,
            time_stop_days=time_stop_days,
            risk_off_state=copy.deepcopy(risk_off_state),
            risk_off_v2_pool_closes=copy.deepcopy(risk_off_v2_pool_closes),
            risk_off_v2_vix_warning=risk_off_v2_vix_warning,
            buyday_entry_engine=buyday_entry_engine,
            green_reclaim_rank_limit=green_reclaim_rank_limit,
            green_reclaim_min_score=green_reclaim_min_score,
            green_reclaim_reject_chasing=green_reclaim_reject_chasing,
            open_price_entry_filter=open_price_entry_filter,
            buyday_entry_histories=copy.deepcopy(buyday_entry_histories),
            setup_maturity_artifact_path=setup_maturity_artifact_path,
            exit_benchmark_path=copy.deepcopy(exit_benchmark_path),
            exit_events_by_ticker=copy.deepcopy(exit_events_by_ticker),
            atr_proxy_challenger=atr_proxy_challenger,
            pp_conditioned_challenger=pp_conditioned_challenger,
            scheduled_for=scheduled_for,
            trigger_source=f"{trigger_source}:{lane}",
        )
        lane_result["daily_report"]["paper_account_lane"] = lane
        lane_result["daily_report"]["paper_account"] = dict(LESTER_ACCOUNT_METADATA[lane])
        account_results[lane] = lane_result
    report = {
        "completion_verdict": "PARALLEL_SELECTOR_ACCOUNTS_READY_FOR_OBSERVATION",
        "contract": "phase13_parallel_selector_accounts_lester_v0_vs_v1",
        "output_dir": str(parent),
        "run_id": run_ts.isoformat(),
        "accounts": [
            {"lane": lane, **LESTER_ACCOUNT_METADATA[lane]}
            for lane in ("lester_v0", "lester_v1")
        ],
        "lester_v1": {
            "top_n": setup_top_n,
            "eligible_families": list(SETUP_FAMILY_ACCOUNT_PRIORITY),
            "starts_at": LESTER_V1_START_AT_ET.isoformat(),
            "execution_layer": "phase13_shadow_live_paper_execution",
            "broker_order_mutation": False,
        },
        "selector_accounts": account_results,
    }
    write_json(parent / "parallel_selector_accounts_report.json", report)
    return report


def _annotate_paper_account_lane(candidates: list[dict[str, Any]], lane: str) -> list[dict[str, Any]]:
    meta = LESTER_ACCOUNT_METADATA[lane]
    return [{**row, "paper_account_lane": lane, **_paper_account_trade_fields(meta)} for row in candidates]


def _setup_family_first_account_candidates(
    candidates: list[dict[str, Any]],
    *,
    lane: str,
    top_n: int,
    run_timestamp: datetime,
) -> list[dict[str, Any]]:
    priority = {family: index for index, family in enumerate(SETUP_FAMILY_ACCOUNT_PRIORITY)}
    scored: list[tuple[int, float, int, str]] = []
    for row in candidates:
        ticker = str(row.get("ticker") or "").upper().strip()
        family = str(row.get("setup_family") or "").strip()
        if not ticker:
            continue
        if family not in priority:
            continue
        if row.get("paper_trade_eligible") is False or row.get("watch_only") is True:
            continue
        rank = _safe_int(row.get("rank") or row.get("rank_overall"), 999999)
        quality = _setup_family_quality(row)
        scored.append((priority[family], -quality, rank, ticker))
    scored.sort()
    selected = [ticker for _, _, _, ticker in scored[:top_n]]
    selected_rank = {ticker: index for index, ticker in enumerate(selected, start=1)}

    rewritten: list[dict[str, Any]] = []
    meta = LESTER_ACCOUNT_METADATA[lane]
    started = _utc(run_timestamp) >= _utc(LESTER_V1_START_AT_ET)
    for row in candidates:
        ticker = str(row.get("ticker") or "").upper().strip()
        out = dict(row)
        out["paper_account_lane"] = lane
        out.update(_paper_account_trade_fields(meta))
        out["selector_model"] = "lester_v1_setup_family_first_live_paper"
        out["selector_mode"] = "lester_v1_setup_family_first_parallel_account"
        if str(out.get("signal_state") or "") == "EXIT":
            rewritten.append(out)
            continue
        if not started:
            out["daily_selected"] = False
            out["first_cluster_flag"] = False
            out["initial_probe_eligible"] = False
            out["initial_probe_block_reason"] = "lester_v1_starts_2026_06_24_open"
            out["setup_family_account_selected"] = False
        elif ticker in selected_rank:
            rank = selected_rank[ticker]
            out["rank"] = rank
            out["rank_overall"] = rank
            out["selector_rank"] = rank
            out["daily_selected"] = True
            out["first_cluster_flag"] = True
            out["initial_probe_eligible"] = True
            out["initial_probe_block_reason"] = None
            out["signal_state"] = "ACTIONABLE_SMALL_TRADE"
            out["setup_family_account_selected"] = True
        else:
            out["rank"] = _safe_int(out.get("rank") or out.get("rank_overall"), 999999) + 1000
            out["rank_overall"] = out["rank"]
            out["daily_selected"] = False
            out["first_cluster_flag"] = False
            out["initial_probe_eligible"] = False
            out["initial_probe_block_reason"] = "not_setup_family_account_selected"
            out["setup_family_account_selected"] = False
        rewritten.append(out)
    return rewritten


def _paper_account_trade_fields(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "paper_account_label": meta.get("label"),
        "paper_account_selector": meta.get("selector"),
        "paper_account_start_date": meta.get("account_start_date"),
        "paper_account_start_at": meta.get("account_start_at"),
        "paper_account_baseline_source": meta.get("baseline_source"),
    }


def _sync_lester_v0_baseline_ledger(source_runtime_dir: Path, lane_dir: Path) -> None:
    lane_dir.mkdir(parents=True, exist_ok=True)
    for name in (
        "shadow_positions.json",
        "shadow_paper_trades.jsonl",
        "shadow_paper_trades.csv",
        "shadow_signal_ledger.jsonl",
        "shadow_forward_outcomes.jsonl",
    ):
        source = source_runtime_dir / name
        if source.exists():
            shutil.copy2(source, lane_dir / name)


def _setup_family_quality(row: dict[str, Any]) -> float:
    quality = _float_or_none(row.get("setup_quality_score") or row.get("setup_score"))
    if quality is not None:
        return quality
    selector_score = _float_or_none(
        row.get("selection_score_v2") or row.get("selector_score") or row.get("short_horizon_score")
    )
    if selector_score is None:
        return 0.0
    return selector_score / 100.0 if selector_score > 1.0 else selector_score


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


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
    risk_off_v2_pool_closes: dict[str, list[float]] | None = None,
    risk_off_v2_vix_warning: bool | None = None,
    buyday_entry_engine: str | None = None,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
    open_price_entry_filter: str = "gate",
    buyday_entry_histories: dict[str, list[dict[str, Any]]] | None = None,
    setup_maturity_artifact_path: str | Path | None = DEFAULT_SETUP_MATURITY_ARTIFACT,
    exit_benchmark_path: list[dict[str, Any]] | None = None,
    exit_events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    atr_proxy_challenger: str = DEFAULT_ATR_PROXY_CHALLENGER,
    pp_conditioned_challenger: str = DEFAULT_PP_CONDITIONED_CHALLENGER,
    scheduled_for: datetime | None = None,
    trigger_source: str = "direct",
) -> dict[str, Any]:
    ensure_market_data_only(market_data_client)
    started_monotonic = perf_counter()
    cfg = normalize_shadow_live_config(config or ShadowLiveConfig())
    run_ts = _utc(run_timestamp or datetime.now(timezone.utc))
    out = Path(output_dir)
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
    _update_open_position_mark_paths(
        ledger=ledger,
        quotes=quotes,
        run_timestamp=run_ts,
        config=cfg,
    )
    setup_maturity_context = _load_setup_maturity_trade_context(setup_maturity_artifact_path)
    candidates = _annotate_candidates_with_setup_maturity(candidates, setup_maturity_context)
    candidates = _apply_setup_maturity_soft_block(candidates)
    buyday_entry_stats = None
    histories = buyday_entry_histories
    if (buyday_entry_engine or open_price_entry_filter != "gate") and histories is None:
        histories = _load_live_buyday_entry_histories(candidates, market_data_client)
    candidates = _apply_open_price_entry_filter(
        candidates,
        quotes=quotes,
        mode=open_price_entry_filter,
        run_timestamp=run_ts,
        histories=histories or {},
    )
    if buyday_entry_engine:
        candidates, buyday_entry_stats = _apply_live_buyday_entry_engine(
            candidates,
            run_timestamp=run_ts,
            histories=histories or {},
            mode=buyday_entry_engine,
            green_reclaim_rank_limit=green_reclaim_rank_limit,
            green_reclaim_min_score=green_reclaim_min_score,
            green_reclaim_reject_chasing=green_reclaim_reject_chasing,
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
    risk_off_regime_v2_shadow = compute_risk_off_regime_v2_shadow(
        cfg=cfg,
        as_of=run_ts,
        qqq_state=risk_off_regime,
        pool_closes=risk_off_v2_pool_closes,
        vix_warning=risk_off_v2_vix_warning,
        cache_dir=out,
    )
    exit_candidates, exit_reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes=quotes,
        run_timestamp=run_ts,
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
    gate_state = ExecutionGateState()
    gated_candidates, gate_blocks = apply_portfolio_execution_gate(
        candidates,
        quotes=quotes,
        ledger=ledger,
        config=cfg,
        gate=execution_gate,
        gate_state=gate_state,
        run_timestamp=run_ts,
    )
    result = simulate_shadow_run(
        [*exit_candidates, *gated_candidates],
        quotes,
        run_timestamp=run_ts,
        ledger=ledger,
        config=cfg,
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

    append_jsonl(out / "shadow_signal_ledger.jsonl", result.signal_rows)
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
            "paper_account_lane",
            "paper_account_label",
            "paper_account_selector",
            "paper_account_start_date",
            "paper_account_start_at",
            "paper_account_baseline_source",
        ],
    )
    result.daily_report["shadow_positions"] = result.ledger.open_positions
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
    result.daily_report["pp_conditioned_challenger_summary"] = summarize_pp_conditioned_challenger(
        exit_reviews,
        execution_mode=pp_conditioned_challenger,
    )
    result.daily_report["risk_off_regime"] = risk_off_regime
    result.daily_report["risk_off_regime_v2_shadow"] = risk_off_regime_v2_shadow
    result.daily_report["engine_role"] = cfg.engine_role
    result.daily_report["engine_role_label"] = lester_engine_profile_payload(cfg)["engine_role_label"]
    result.daily_report["lester_engine_profile"] = lester_engine_profile_payload(cfg)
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
    result.daily_report["open_price_entry_filter"] = open_price_entry_filter
    if buyday_entry_stats is not None:
        result.daily_report["buyday_entry_engine"] = buyday_entry_engine
        result.daily_report["green_reclaim_rank_limit"] = green_reclaim_rank_limit
        result.daily_report["green_reclaim_min_score"] = green_reclaim_min_score
        result.daily_report["green_reclaim_reject_chasing"] = bool(green_reclaim_reject_chasing)
        result.daily_report["buyday_entry_engine_confirmed"] = buyday_entry_stats["confirmed"]
        result.daily_report["buyday_entry_engine_blocked"] = buyday_entry_stats["blocked"]
        result.daily_report["buyday_entry_engine_unavailable"] = buyday_entry_stats["unavailable"]
    result.daily_report["execution_gate"] = gate_state.to_dict()
    result.daily_report["blocker_attribution"] = _build_blocker_attribution(
        signal_rows=result.signal_rows,
        gate_blocks=gate_blocks,
    )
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
    time_stop_days: int | None = None,
    trailing_giveback_pct: float | None = None,
    trailing_activation_return: float | None = None,
    benchmark_path: list[dict[str, Any]] | None = None,
    events_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
    materialize_winner_floor: bool = False,
    atr_proxy_enabled: bool = False,
    profit_protection_conditioned_enabled: bool = False,
    materialize_atr_proxy: bool = False,
    materialize_profit_protection_conditioned: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cfg_kwargs: dict[str, Any] = {"winner_floor_enabled": True}
    if atr_proxy_enabled:
        cfg_kwargs["atr_proxy_enabled"] = True
    if profit_protection_conditioned_enabled:
        cfg_kwargs["profit_protection_conditioned_enabled"] = True
    if time_stop_days is not None:
        cfg_kwargs["time_stop_days"] = time_stop_days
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
        if position is None or quote is None:
            reviews.append(
                {
                    "ticker": ticker,
                    "decision": "hold",
                    "trigger": "missing_exit_inputs",
                    "reason": "Missing open-position metadata or fresh quote for ExitEngine review.",
                    "quote_available": quote is not None,
                }
            )
            continue
        current_price = _exit_mark_price(quote)
        if current_price is None:
            reviews.append(
                {
                    "ticker": ticker,
                    "decision": "hold",
                    "trigger": "missing_exit_price",
                    "reason": "Quote did not include bid, mark, last, or ask for ExitEngine review.",
                    "quote_available": True,
                }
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
        winner_floor_challenger = review.get("exit_if_winner_floor")
        if (
            decision.decision not in {"sell", "trim"}
            and materialize_winner_floor
            and review.get("winner_floor_triggered") is True
            and isinstance(winner_floor_challenger, dict)
            and not bool(raw_position.get("winner_floor_taken"))
        ):
            exit_decision = str(winner_floor_challenger.get("decision") or "trim")
            exit_trigger = str(winner_floor_challenger.get("trigger") or "winner_floor_guard")
            exit_size_pct = winner_floor_challenger.get("size_pct")
            exit_reason = (
                "Replay-only winner floor guard: peak return reached the activation "
                "threshold and current snapshot return fell to the floor; execute "
                "protective trim at current snapshot bid/mark semantics."
            )
            winner_floor_replay_only = True
        evidence = review.get("evidence") if isinstance(review.get("evidence"), dict) else {}
        if (
            materialize_profit_protection_conditioned
            and decision.decision == "trim"
            and decision.trigger == "profit_protection"
            and evidence.get("exit_if_pp_conditioned") == "defer_trim"
        ):
            exit_decision = "hold"
            exit_trigger = "pp_conditioned_defer_trim"
            exit_reason = (
                "Replay-only profit-protection conditioned policy: defer the main "
                "profit-protection trim until return-space giveback reaches the "
                "conditioned threshold."
            )
            exit_size_pct = 0.0
            pp_conditioned_replay_only = True
        if (
            materialize_atr_proxy
            and evidence.get("atr_proxy_active") is True
            and evidence.get("exit_if_atr_proxy") == "hold"
            and exit_decision in {"sell", "trim"}
            and exit_trigger in {"profit_protection", "trailing_stop", "time_stop"}
        ):
            exit_decision = "hold"
            exit_trigger = "atr_proxy_hold"
            exit_reason = (
                "Replay-only ATR proxy trailing policy: suppress the baseline price/path "
                "exit because the volatility-scaled proxy stop has not fired."
            )
            exit_size_pct = 0.0
            atr_proxy_replay_only = True
        if (
            materialize_atr_proxy
            and evidence.get("atr_proxy_active") is True
            and evidence.get("exit_if_atr_proxy") == "sell"
            and exit_decision not in {"sell", "trim"}
        ):
            exit_decision = "sell"
            exit_trigger = "atr_proxy_trailing"
            exit_reason = (
                "Replay-only ATR proxy trailing policy: volatility-scaled proxy "
                "stop fired while the baseline exit engine held."
            )
            exit_size_pct = 1.0
            atr_proxy_replay_only = True
        if exit_decision not in {"sell", "trim"}:
            continue
        candidates.append(
            {
                "ticker": ticker,
                "rank": int(raw_position.get("rank") or 1),
                "rank_overall": int(raw_position.get("rank") or 1),
                "signal_state": "EXIT",
                "shadow_signal_state": "EXIT",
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
        )
    return candidates, reviews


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
                "blocked_reason": row.get("blocked_reason"),
            }
        )
    return sorted(rows, key=lambda row: str(row.get("timestamp") or ""), reverse=True)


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
        reason = _effective_blocker_reason(row)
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


def _effective_blocker_reason(row: dict[str, Any]) -> Any:
    reason = row.get("blocked_reason")
    if reason == "not_actionable_small_trade":
        return row.get("initial_probe_block_reason") or row.get("mapping_block_reason") or reason
    return reason


def _blocker_row(row: dict[str, Any], reason: str, stage: str) -> dict[str, Any]:
    out = {
        "ticker": row.get("ticker"),
        "side": row.get("side") or ("SELL" if row.get("signal_state") == "EXIT" else "BUY"),
        "rank": row.get("rank"),
        "blocked_reason": reason,
        "blocker_stage": stage,
        "execution_tier": row.get("execution_tier"),
        "signal_state": row.get("signal_state"),
    }
    if row.get("blocked_reason") and row.get("blocked_reason") != reason:
        out["raw_blocked_reason"] = row.get("blocked_reason")
    if row.get("initial_probe_block_reason"):
        out["initial_probe_block_reason"] = row.get("initial_probe_block_reason")
    if row.get("mapping_block_reason"):
        out["mapping_block_reason"] = row.get("mapping_block_reason")
    return out


def _blocker_stage(reason: str, row: dict[str, Any]) -> str:
    if reason in {"stale_quote", "after_hours_stale_quote", "missing_quote", "missing_bid_ask", "missing_quote_time"}:
        return "quote"
    if reason in {"outside_regular_trading_hours", "outside_regular_session"}:
        return "market_session"
    if reason in {"insufficient_price_history_at_entry", "stage_4_decline_at_entry"}:
        return "setup_maturity"
    if reason == "orb_below_open_price":
        return "open_price_filter"
    if reason == "buyday_entry_engine_waiting":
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
    if str(row.get("execution_tier") or "").lower() == "exit":
        return False
    return bool(row.get("initial_probe_eligible")) or str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _apply_setup_maturity_soft_block(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Block entry candidates when setup context says entry quality is invalid.

    This is a soft block used by Lester: keep rows in snapshot/shadow logs but mark
    them as non-actionable so execution is skipped and attribution remains available.
    """
    out: list[dict[str, Any]] = []
    for row in candidates:
        if not _is_shadow_entry_candidate(row):
            out.append(row)
            continue
        stage = str(row.get("setup_maturity_stage") or "").strip().upper()
        block_reason = None
        if stage == "INSUFFICIENT_DATA":
            block_reason = "insufficient_price_history_at_entry"
        elif stage == "STAGE_4_DECLINE":
            block_reason = "stage_4_decline_at_entry"
        if block_reason is not None:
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


def _apply_open_price_entry_filter(
    candidates: list[dict[str, Any]],
    *,
    quotes: dict[str, MarketDataQuote],
    mode: str = "gate",
    run_timestamp: datetime | None = None,
    histories: dict[str, list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Block new-entry candidates where current mark is at or below the day's open price.

    Exit rows pass through unchanged — only initial probe / deploy entries are filtered.
    If open_price is unavailable for a ticker, the candidate is allowed through (fail-open).
    """
    if mode not in {"gate", "green_bar_rank2_no_chase_bypass"}:
        raise ValueError(f"Unsupported open price entry filter: {mode}")
    result: list[dict[str, Any]] = []
    histories = histories or {}
    run_ts = _utc(run_timestamp or datetime.now(timezone.utc))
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
        elif _open_price_filter_bypass_allowed(
            row,
            histories.get(ticker) or [],
            run_ts,
            mode=mode,
        ):
            clone = dict(row)
            clone["open_price_entry_filter"] = mode
            clone["open_price_entry_filter_signal"] = "green_bar_rank2_no_chase_bypass"
            result.append(clone)
        else:
            clone = dict(row)
            clone["initial_probe_eligible"] = False
            clone["signal_state"] = "WATCH"
            clone["execution_tier"] = "watch"
            clone["mapping_block_reason"] = "orb_below_open_price"
            clone["initial_probe_block_reason"] = clone.get("initial_probe_block_reason") or "orb_below_open_price"
            result.append(clone)
    return result


def _open_price_filter_bypass_allowed(
    row: dict[str, Any],
    rows: list[dict[str, Any]],
    run_timestamp: datetime,
    *,
    mode: str,
) -> bool:
    if mode != "green_bar_rank2_no_chase_bypass":
        return False
    bars = _intraday_rows_at_or_before(rows, run_timestamp)
    if not bars:
        return False
    current_close = _float_or_none(bars[-1].get("close"))
    current_open = _float_or_none(bars[-1].get("open"))
    if current_close is None or current_open is None or current_close <= current_open:
        return False
    if _safe_int(row.get("rank") or row.get("rank_overall"), 999999) > 2:
        return False
    return not _live_green_reclaim_has_chasing_penalty(row)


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
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if mode not in {"vwap_only", "orb_vwap", "vwap_or_green_reclaim"}:
        raise ValueError(f"Unsupported buyday entry engine: {mode}")
    out: list[dict[str, Any]] = []
    stats = {"blocked": 0, "confirmed": 0, "unavailable": 0}
    for row in candidates:
        if not _live_buyday_entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        rows = histories.get(ticker) or []
        if _live_buyday_entry_confirmed(
            rows,
            run_timestamp,
            mode,
            row=row,
            green_reclaim_rank_limit=green_reclaim_rank_limit,
            green_reclaim_min_score=green_reclaim_min_score,
            green_reclaim_reject_chasing=green_reclaim_reject_chasing,
        ):
            clone = dict(row)
            clone["entry_engine"] = mode
            clone["entry_engine_signal"] = "confirmed"
            out.append(clone)
            stats["confirmed"] += 1
            continue
        clone = dict(row)
        clone["initial_probe_eligible"] = False
        clone["signal_state"] = "WATCH"
        clone["execution_tier"] = "watch"
        clone["entry_engine"] = mode
        clone["entry_engine_signal"] = f"waiting_for_{mode}_confirmation"
        clone["mapping_block_reason"] = "buyday_entry_engine_waiting"
        clone["initial_probe_block_reason"] = "buyday_entry_engine_waiting"
        out.append(clone)
        stats["blocked"] += 1
        if not rows:
            stats["unavailable"] += 1
    return out, stats


def _live_buyday_entry_candidate(row: dict[str, Any]) -> bool:
    if str(row.get("execution_tier") or "").lower() == "exit":
        return False
    return bool(row.get("initial_probe_eligible")) or str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _live_buyday_entry_confirmed(
    rows: list[dict[str, Any]],
    run_timestamp: datetime,
    mode: str,
    *,
    row: dict[str, Any] | None = None,
    green_reclaim_rank_limit: int | None = None,
    green_reclaim_min_score: float | None = None,
    green_reclaim_reject_chasing: bool = False,
) -> bool:
    bars = _intraday_rows_at_or_before(rows, run_timestamp)
    if len(bars) < 2:
        return False
    current_close = _float_or_none(bars[-1].get("close"))
    current_open = _float_or_none(bars[-1].get("open"))
    session_open = _float_or_none(bars[0].get("open"))
    if current_close is None:
        return False
    vwap = _intraday_vwap(bars)
    above_vwap = vwap > 0 and current_close > vwap
    if mode == "vwap_only":
        return above_vwap
    opening_range_high = _float_or_none(bars[0].get("high"))
    if mode == "orb_vwap":
        return above_vwap and opening_range_high is not None and current_close > opening_range_high
    if mode == "vwap_or_green_reclaim":
        green_reclaim = (
            current_open is not None
            and session_open is not None
            and current_close > current_open
            and current_close > session_open
        )
        return above_vwap or _live_green_reclaim_allowed(
            green_reclaim,
            row=row,
            rank_limit=green_reclaim_rank_limit,
            min_score=green_reclaim_min_score,
            reject_chasing=green_reclaim_reject_chasing,
        )
    raise ValueError(f"Unsupported buyday entry engine: {mode}")


def _live_green_reclaim_allowed(
    green_reclaim: bool,
    *,
    row: dict[str, Any] | None,
    rank_limit: int | None,
    min_score: float | None,
    reject_chasing: bool = False,
) -> bool:
    if not green_reclaim:
        return False
    if rank_limit is not None and _safe_int((row or {}).get("rank") or (row or {}).get("rank_overall"), 999999) > rank_limit:
        return False
    if min_score is not None:
        score = _float_or_none((row or {}).get("score") or (row or {}).get("short_horizon_score"))
        if score is None or score < min_score:
            return False
    if reject_chasing and _live_green_reclaim_has_chasing_penalty(row):
        return False
    return True


def _live_green_reclaim_has_chasing_penalty(row: dict[str, Any] | None) -> bool:
    components = (row or {}).get("setup_quality_components")
    if not isinstance(components, dict):
        return False
    bucket = str(components.get("chasing_penalty_bucket") or "").strip().lower()
    return bool(bucket and bucket not in {"none", "no", "false", "0"})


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
        bar_complete_at = ts + timedelta(minutes=INTRADAY_BAR_MINUTES)
        if ts.date() == run_ts.date() and bar_complete_at <= run_ts:
            clean.append((ts, row))
    clean.sort(key=lambda item: item[0])
    if clean:
        latest_complete_at = clean[-1][0] + timedelta(minutes=INTRADAY_BAR_MINUTES)
        if run_ts - latest_complete_at > MAX_COMPLETED_INTRADAY_BAR_AGE:
            return []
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
        is_add = bool(row.get("followthrough_add_eligible") or row.get("add_allowed"))
        if pause_entries and (pause_adds or not is_add):
            row["blocked_reason"] = row.get("blocked_reason") or "risk_off_pause"
            row["initial_probe_block_reason"] = row.get("initial_probe_block_reason") or "risk_off_pause"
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
