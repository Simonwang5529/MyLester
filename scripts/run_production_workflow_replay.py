#!/usr/bin/env python3
"""Replay the production investment workflow layer by layer.

This is not a news -> trade backtest.  It replays historical dates through the
same deterministic world/opportunity/deployment engines where possible, then
attributes outcomes by layer:

Historical date -> world snapshot -> regime -> rotation -> scorecard ->
deployment -> portfolio -> outcomes.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import random
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from run_real_month_news_backtest import (
    PricePoint,
    _AgentReplayEngine,
    _events_by_ticker,
    _fetch_prices,
    _news_quality,
    _price_point_row,
    _return,
    _trade_metrics,
    _visible_news,
    fetch_real_events,
)

from mypeice.agents.investment.exit_engine import ExitEngine, ExitEngineConfig, ExitPosition
from mypeice.agents.investment.market_regime import (
    NEUTRAL,
    RISK_OFF,
    RISK_ON,
    derive_market_regime,
)
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.portfolio_construction import (
    build_active_portfolio_construction,
    construction_candidate_pool_size,
)
from mypeice.agents.investment.config import get_risk_profile
from mypeice.agents.investment.factor_registry import replay_active_factor_values
from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE
from mypeice.agents.investment.regime_router import (
    PIPELINE_BALANCED,
    PIPELINE_DEFENSE,
    PIPELINE_GROWTH,
    normalize_router_regime,
    pipeline_for_regime,
)
from mypeice.agents.investment.style_rotation import (
    SECTOR_OVERRIDES,
    STYLE_GROUPS,
    StyleRotationEngine,
)
from mypeice.agents.investment.weekly_plan import (
    RANKING_MODE_HYBRID,
    RANKING_MODE_LEGACY,
    RANKING_MODE_NEXTGEN,
    _active_profit_sort_key,
    _ranking_payload_for_mode,
    normalize_ranking_mode,
)
from mypeice.agents.investment.world_model_store import WorldModelStore


FORBIDDEN_DECISION_FIELDS = (
    "future_5d_alpha",
    "future_10d_alpha",
    "future_20d_alpha",
    "future_return",
    "pnl",
)


@dataclass
class ReplayPosition:
    ticker: str
    shares: float
    entry_price: float
    entry_date: date
    thesis: str
    event_type: str
    news_quality: str
    entry_state: str
    entry_rank: int
    entry_reason: list[str]
    entry_grade: str
    entry_score: float
    flow_gate: str
    event_gate: str
    existing_stop: float | None = None
    profit_protection_taken: bool = False
    shakeout_watch_used: bool = False
    failure_memory_analysis_id: str | None = None


@dataclass(frozen=True)
class ReplayPolicy:
    enable_regime_calibration: bool = False
    enable_failure_memory: bool = False
    failure_memory_shadow: bool = False
    include_ablation: bool = False
    constructive_small_probe: bool = False
    constructive_probe_multiplier: float = 0.25
    allow_probe_allowed_invalid: bool = False
    # When True: INVALID + flow_gate=probe_allowed candidates (flow engine tagged
    # as probe-able) enter the deployment pool at 50% of the baseline slot amount.
    allow_validate_first_gate: bool = False
    # When True: CONSTRUCTIVE/CONFIRMED candidates blocked by event_gate=validate_first
    # (decision=avoid) enter the deployment pool at graded size:
    # CONSTRUCTIVE=25%, CONFIRMED=75% of the baseline slot amount.
    deployment_rank_cap: int = 10
    strict_failure_memory_block: bool = False
    exit_mode: str = "engine"
    catastrophic_stop_pct: float = 0.20
    risk_off_entry_filter: bool = False
    risk_off_downsize_multiplier: float = 0.55
    risk_off_weak_threshold: float = 0.45
    risk_off_allow_weak_multiplier: float = 0.35
    hard_stop_shakeout_guard: bool = False
    enable_world_model_memory: bool = False
    use_ranking_quality_score: bool = False
    failure_memory_strategy: str = "legacy"
    failure_memory_window_days: int = 21
    enable_experience_read: bool = True
    enable_experience_write: bool = True
    regime_budget_map: dict[str, float] | None = None
    max_total_exposure_pct: float | None = None
    allowed_event_labels: tuple[str, ...] | None = None


AGENT_V1_CANDIDATE_PROFILE = "agent_v1_candidate"
WALK_FORWARD_MATRIX_CONFIGS = (
    {"train_months": 3, "test_months": 1, "step_months": 1},
    {"train_months": 6, "test_months": 3, "step_months": 3},
    {"train_months": 9, "test_months": 3, "step_months": 3},
    {"train_months": 12, "test_months": 3, "step_months": 3},
)


def _agent_v1_candidate_policy() -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        # Maintenance mode: keep memory effects in trace/analysis only.
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        risk_off_downsize_multiplier=0.55,
        risk_off_weak_threshold=0.45,
        risk_off_allow_weak_multiplier=0.35,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        enable_experience_read=True,
        enable_experience_write=True,
    )


def _policy_from_args(args: argparse.Namespace) -> ReplayPolicy:
    if args.profile == AGENT_V1_CANDIDATE_PROFILE:
        policy = _agent_v1_candidate_policy()
        return ReplayPolicy(
            enable_regime_calibration=policy.enable_regime_calibration,
            enable_failure_memory=policy.enable_failure_memory,
            # Profile keeps failure-memory in audit-only mode by default.
            failure_memory_shadow=policy.failure_memory_shadow or args.failure_memory_shadow,
            include_ablation=args.ablation,
            constructive_small_probe=args.constructive_small_probe,
            constructive_probe_multiplier=max(
                0.0, min(1.0, args.constructive_probe_multiplier)
            ),
            deployment_rank_cap=policy.deployment_rank_cap,
            strict_failure_memory_block=policy.strict_failure_memory_block,
            exit_mode=policy.exit_mode,
            catastrophic_stop_pct=max(0.01, args.catastrophic_stop_pct),
            risk_off_entry_filter=policy.risk_off_entry_filter,
            risk_off_downsize_multiplier=max(0.0, min(2.0, args.risk_off_downsize_multiplier)),
            risk_off_weak_threshold=max(0.0, min(1.0, args.risk_off_weak_threshold)),
            risk_off_allow_weak_multiplier=max(0.0, min(2.0, args.risk_off_allow_weak_multiplier)),
            hard_stop_shakeout_guard=policy.hard_stop_shakeout_guard,
            enable_world_model_memory=args.world_model_memory,
            use_ranking_quality_score=args.ranking_quality_score,
            failure_memory_strategy=args.failure_memory_strategy,
            failure_memory_window_days=max(1, args.failure_memory_window_days),
            enable_experience_read=args.experience_read,
            enable_experience_write=args.experience_write,
            allowed_event_labels=_parse_allowed_event_labels(args.allowed_event_labels),
        )
    return ReplayPolicy(
        enable_regime_calibration=args.regime_calibration,
        enable_failure_memory=args.failure_memory,
        failure_memory_shadow=args.failure_memory_shadow,
        include_ablation=args.ablation,
        constructive_small_probe=args.constructive_small_probe,
        constructive_probe_multiplier=max(0.0, min(1.0, args.constructive_probe_multiplier)),
        deployment_rank_cap=max(1, args.deployment_rank_cap),
        strict_failure_memory_block=args.strict_failure_memory_block,
        exit_mode=args.exit_mode,
        catastrophic_stop_pct=max(0.01, args.catastrophic_stop_pct),
        risk_off_entry_filter=args.risk_off_entry_filter,
        risk_off_downsize_multiplier=max(0.0, min(2.0, args.risk_off_downsize_multiplier)),
        risk_off_weak_threshold=max(0.0, min(1.0, args.risk_off_weak_threshold)),
        risk_off_allow_weak_multiplier=max(0.0, min(2.0, args.risk_off_allow_weak_multiplier)),
        hard_stop_shakeout_guard=args.hard_stop_shakeout_guard,
        enable_world_model_memory=args.world_model_memory,
        use_ranking_quality_score=args.ranking_quality_score,
        failure_memory_strategy=args.failure_memory_strategy,
        failure_memory_window_days=max(1, args.failure_memory_window_days),
        enable_experience_read=args.experience_read,
        enable_experience_write=args.experience_write,
        allowed_event_labels=_parse_allowed_event_labels(args.allowed_event_labels),
    )


def _parse_allowed_event_labels(raw: str) -> tuple[str, ...] | None:
    labels = [
        label.strip()
        for label in raw.split(",")
        if label.strip()
    ]
    return tuple(dict.fromkeys(labels)) or None


def _add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def _walk_forward_windows(
    *,
    start_date: date,
    end_date: date,
    train_months: int,
    test_months: int,
    step_months: int,
) -> list[dict[str, str]]:
    windows: list[dict[str, str]] = []
    train_start = start_date
    while True:
        train_end = _add_months(train_start, train_months) - timedelta(days=1)
        test_start = train_end + timedelta(days=1)
        test_end = min(_add_months(test_start, test_months) - timedelta(days=1), end_date)
        if test_start > end_date or test_end < test_start:
            break
        windows.append({
            "train_start": train_start.isoformat(),
            "train_end": train_end.isoformat(),
            "test_start": test_start.isoformat(),
            "test_end": test_end.isoformat(),
        })
        if test_end >= end_date:
            break
        train_start = _add_months(train_start, step_months)
    return windows


def _split_holdout_end(
    start_date: date,
    end_date: date,
    holdout_ratio: float,
) -> tuple[date, dict[str, Any] | None]:
    if holdout_ratio <= 0:
        return end_date, None
    total_days = max(1, (end_date - start_date).days + 1)
    holdout_days = max(1, int(math.ceil(total_days * holdout_ratio)))
    holdout_start = end_date - timedelta(days=holdout_days - 1)
    validation_end = holdout_start - timedelta(days=1)
    if validation_end <= start_date:
        return end_date, None
    return validation_end, {
        "holdout_start": holdout_start.isoformat(),
        "holdout_end": end_date.isoformat(),
        "holdout_days": holdout_days,
        "locked": True,
        "note": "Holdout is reserved and not replayed by walk-forward validation.",
    }


def main() -> None:
    today = datetime.now(timezone.utc).date()
    parser = argparse.ArgumentParser(
        description="Replay the production world-model workflow, not only trades."
    )
    parser.add_argument("--start-date", default=(today - timedelta(days=183)).isoformat())
    parser.add_argument("--end-date", default=today.isoformat())
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--max-tickers", type=int, default=24)
    parser.add_argument("--rebalance-days", type=int, default=1)
    parser.add_argument("--initial-cash", type=float, default=100_000.0)
    parser.add_argument("--max-position-pct", type=float, default=0.02)
    parser.add_argument("--news-window-days", type=int, default=3)
    parser.add_argument("--min-dollar-volume", type=float, default=5_000_000.0)
    parser.add_argument("--universe", default=",".join(DEFAULT_ALPHA_UNIVERSE))
    parser.add_argument("--no-news-fetch", action="store_true")
    parser.add_argument(
        "--regime-calibration",
        action="store_true",
        help="Use the composite regime calibration gate in portfolio deployment.",
    )
    parser.add_argument(
        "--failure-memory",
        action="store_true",
        help="Use ticker failure memory to block repeated failed deployments.",
    )
    parser.add_argument(
        "--world-model-memory",
        action="store_true",
        help="Use active interpreted-events from world model store inside failure-memory.",
    )
    parser.add_argument(
        "--strict-failure-memory-block",
        action="store_true",
        help="Turn repeated hard-stop memory into a hard block instead of reduced sizing.",
    )
    parser.add_argument(
        "--failure-memory-shadow",
        action="store_true",
        help=(
            "Audit-only failure-memory. Keep memory adjustments and ranking changes, "
            "but do not block or downsize due to block actions."
        ),
    )
    parser.add_argument(
        "--failure-memory-strategy",
        choices=("legacy", "outcome", "context_v3", "experience"),
        default="legacy",
        help=(
            "Failure-memory rule. legacy=existing local+world-event gates; "
            "outcome=legacy outcome-gating fallback; "
            "context_v3=context-aware regime/setup/context scoring. "
            "experience=Pattern-level confidence adjustment only (no blocking)."
        ),
    )
    parser.add_argument(
        "--experience-read",
        action="store_true",
        default=True,
        help="Enable experience read path in ranking/deployment experience-shadow logic.",
    )
    parser.add_argument(
        "--no-experience-read",
        dest="experience_read",
        action="store_false",
        help="Disable experience read path in ranking/deployment experience-shadow logic.",
    )
    parser.add_argument(
        "--experience-write",
        action="store_true",
        default=True,
        help="Enable experience pattern write/update path.",
    )
    parser.add_argument(
        "--no-experience-write",
        dest="experience_write",
        action="store_false",
        help="Disable experience pattern write/update path.",
    )
    parser.add_argument(
        "--lag-features",
        action="store_true",
        help="Lag all candidate feature rows by one replay day for robustness ablation.",
    )
    parser.add_argument(
        "--allowed-event-labels",
        default="",
        help=(
            "Comma-separated audit event labels to allow into the deployment pool. "
            "This is an audit-only filter and does not change ranking logic."
        ),
    )
    parser.add_argument(
        "--failure-memory-window-days",
        type=int,
        default=21,
        help="Lookback window used for outcome aggregation into world-model memory.",
    )
    parser.add_argument(
        "--constructive-small-probe",
        action="store_true",
        help="Allow constructive validate_first candidates to deploy as small probes.",
    )
    parser.add_argument(
        "--constructive-probe-multiplier",
        type=float,
        default=0.25,
        help="Multiplier applied to constructive validate_first probe sizing.",
    )
    parser.add_argument(
        "--exit-mode",
        choices=("engine", "relaxed_engine", "catastrophic_hold"),
        default="engine",
        help="engine uses ExitEngine; catastrophic_hold disables exit rules except a wide disaster stop.",
    )
    parser.add_argument(
        "--risk-off-entry-filter",
        action="store_true",
        help=(
            "In Risk Off, strongly favor high-grade setups but apply a sizing "
            "haircut to weaker ones instead of a hard block."
        ),
    )
    parser.add_argument(
        "--risk-off-downsize-multiplier",
        type=float,
        default=0.55,
        help="Sizing multiplier for softened Risk Off non-strong candidates.",
    )
    parser.add_argument(
        "--risk-off-weak-threshold",
        type=float,
        default=0.45,
        help="Minimum weak-risk-off quality score [0-1] before candidate moves to weaker lane.",
    )
    parser.add_argument(
        "--risk-off-allow-weak-multiplier",
        type=float,
        default=0.35,
        help=(
            "Sizing multiplier for minimum-alloc weak-risk-off lane. "
            "Use with weak-threshold and downsize multiplier."
        ),
    )
    parser.add_argument(
        "--hard-stop-shakeout-guard",
        action="store_true",
        help="Let high-scoring hard-stop shakeouts skip the first stop once.",
    )
    parser.add_argument(
        "--ranking-quality-score",
        action="store_true",
        help="Experimental: sort/deploy by quality-adjusted ranking score instead of raw score.",
    )
    parser.add_argument(
        "--catastrophic-stop-pct",
        type=float,
        default=0.20,
        help="Stop percentage used only with --exit-mode catastrophic_hold.",
    )
    parser.add_argument(
        "--ablation",
        action="store_true",
        help="Run baseline/regime/failure-memory/both layer ablation after the main replay.",
    )
    parser.add_argument(
        "--deployment-rank-cap",
        type=int,
        default=10,
        help="Only allow the top N daily opportunity candidates into deployment.",
    )
    parser.add_argument("--json-out", default="")
    parser.add_argument(
        "--ranking-mode",
        choices=(RANKING_MODE_LEGACY, RANKING_MODE_HYBRID, RANKING_MODE_NEXTGEN),
        default=RANKING_MODE_LEGACY,
        help="Final ranking ownership mode for scorecard/deployment ordering.",
    )
    parser.add_argument(
        "--profile",
        choices=(AGENT_V1_CANDIDATE_PROFILE,),
        default="",
        help="Use a frozen replay profile. agent_v1_candidate fixes the current validation candidate policy.",
    )
    parser.add_argument(
        "--walk-forward",
        action="store_true",
        help="Run rolling calibration/test windows instead of one single replay window.",
    )
    parser.add_argument(
        "--walk-forward-matrix",
        action="store_true",
        help="Run the frozen train/test matrix without replaying the holdout.",
    )
    parser.add_argument("--train-months", type=int, default=6)
    parser.add_argument("--test-months", type=int, default=3)
    parser.add_argument("--step-months", type=int, default=3)
    parser.add_argument(
        "--holdout-ratio",
        type=float,
        default=0.0,
        help="Reserve the latest ratio of the requested date range as untouched holdout.",
    )
    args = parser.parse_args()

    universe = tuple(
        dict.fromkeys(
            ticker.strip().upper()
            for ticker in args.universe.split(",")
            if ticker.strip()
        )
    )[: args.max_tickers]
    policy = _policy_from_args(args)
    if args.walk_forward_matrix:
        report = run_walk_forward_matrix(
            start_date=date.fromisoformat(args.start_date),
            end_date=date.fromisoformat(args.end_date),
            universe=universe,
            benchmark=args.benchmark.upper(),
            rebalance_days=args.rebalance_days,
            initial_cash=args.initial_cash,
            max_position_pct=args.max_position_pct,
            news_window_days=args.news_window_days,
            min_dollar_volume=args.min_dollar_volume,
            fetch_news=not args.no_news_fetch,
            policy=policy,
            profile=args.profile,
            ranking_mode=args.ranking_mode,
            holdout_ratio=max(0.0, min(0.9, args.holdout_ratio)),
            lag_features=args.lag_features,
        )
        print_walk_forward_matrix_report(report)
        if args.json_out:
            out = Path(args.json_out).expanduser().resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            print(f"\nFull report written: {out}")
        return

    if args.walk_forward:
        report = run_walk_forward_replay(
            start_date=date.fromisoformat(args.start_date),
            end_date=date.fromisoformat(args.end_date),
            universe=universe,
            benchmark=args.benchmark.upper(),
            rebalance_days=args.rebalance_days,
            initial_cash=args.initial_cash,
            max_position_pct=args.max_position_pct,
            news_window_days=args.news_window_days,
            min_dollar_volume=args.min_dollar_volume,
            fetch_news=not args.no_news_fetch,
            policy=policy,
            profile=args.profile,
            ranking_mode=args.ranking_mode,
            train_months=max(1, args.train_months),
            test_months=max(1, args.test_months),
            step_months=max(1, args.step_months),
            holdout_ratio=max(0.0, min(0.9, args.holdout_ratio)),
            lag_features=args.lag_features,
        )
        print_walk_forward_report(report)
        if args.json_out:
            out = Path(args.json_out).expanduser().resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            print(f"\nFull report written: {out}")
        return

    report = run_replay(
        start_date=date.fromisoformat(args.start_date),
        end_date=date.fromisoformat(args.end_date),
        universe=universe,
        benchmark=args.benchmark.upper(),
        rebalance_days=args.rebalance_days,
        initial_cash=args.initial_cash,
        max_position_pct=args.max_position_pct,
        news_window_days=args.news_window_days,
        min_dollar_volume=args.min_dollar_volume,
        fetch_news=not args.no_news_fetch,
        policy=policy,
        ranking_mode=args.ranking_mode,
        lag_features=args.lag_features,
    )
    print_report(report)
    if args.json_out:
        out = Path(args.json_out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"\nFull report written: {out}")


def run_walk_forward_replay(
    *,
    start_date: date,
    end_date: date,
    universe: tuple[str, ...],
    benchmark: str,
    rebalance_days: int,
    initial_cash: float,
    max_position_pct: float,
    news_window_days: int,
    min_dollar_volume: float,
    fetch_news: bool,
    policy: ReplayPolicy | None = None,
    profile: str,
    ranking_mode: str,
    train_months: int,
    test_months: int,
    step_months: int,
    holdout_ratio: float,
    lag_features: bool = False,
) -> dict[str, Any]:
    validation_end, holdout = _split_holdout_end(start_date, end_date, holdout_ratio)
    windows = _walk_forward_windows(
        start_date=start_date,
        end_date=validation_end,
        train_months=train_months,
        test_months=test_months,
        step_months=step_months,
    )
    results = []
    for idx, window in enumerate(windows, start=1):
        replay = run_replay(
            start_date=date.fromisoformat(window["test_start"]),
            end_date=date.fromisoformat(window["test_end"]),
            universe=universe,
            benchmark=benchmark,
            rebalance_days=rebalance_days,
            initial_cash=initial_cash,
            max_position_pct=max_position_pct,
            news_window_days=news_window_days,
            min_dollar_volume=min_dollar_volume,
            fetch_news=fetch_news,
            policy=policy,
            ranking_mode=ranking_mode,
            lag_features=lag_features,
        )
        results.append({
            "window_id": idx,
            **window,
            "summary": _window_summary(replay),
            "report": replay,
        })
    return {
        "config": {
            "mode": "walk_forward",
            "profile": profile or "custom_flags",
            "ranking_mode": normalize_ranking_mode(ranking_mode),
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "validation_end": validation_end.isoformat(),
            "train_months": train_months,
            "test_months": test_months,
            "step_months": step_months,
            "holdout_ratio": holdout_ratio,
            "policy": _policy_dict(policy),
            "universe": list(universe),
            "benchmark": benchmark,
        },
        "holdout": holdout,
        "windows": results,
        "summary": _walk_forward_summary(results),
    }


def run_walk_forward_matrix(
    *,
    start_date: date,
    end_date: date,
    universe: tuple[str, ...],
    benchmark: str,
    rebalance_days: int,
    initial_cash: float,
    max_position_pct: float,
    news_window_days: int,
    min_dollar_volume: float,
    fetch_news: bool,
    policy: ReplayPolicy | None = None,
    profile: str,
    ranking_mode: str,
    holdout_ratio: float,
    lag_features: bool = False,
) -> dict[str, Any]:
    results = []
    holdout = None
    validation_end = None
    for cfg in WALK_FORWARD_MATRIX_CONFIGS:
        report = run_walk_forward_replay(
            start_date=start_date,
            end_date=end_date,
            universe=universe,
            benchmark=benchmark,
            rebalance_days=rebalance_days,
            initial_cash=initial_cash,
            max_position_pct=max_position_pct,
            news_window_days=news_window_days,
            min_dollar_volume=min_dollar_volume,
            fetch_news=fetch_news,
            policy=policy,
            profile=profile,
            ranking_mode=ranking_mode,
            train_months=cfg["train_months"],
            test_months=cfg["test_months"],
            step_months=cfg["step_months"],
            holdout_ratio=holdout_ratio,
            lag_features=lag_features,
        )
        holdout = holdout or report.get("holdout")
        validation_end = validation_end or report["config"]["validation_end"]
        summary = dict(report["summary"])
        summary["config_label"] = (
            f"{cfg['train_months']}M/{cfg['test_months']}M/"
            f"step{cfg['step_months']}M"
        )
        results.append({
            **cfg,
            "summary": summary,
            "windows": report["windows"],
        })
    return {
        "config": {
            "mode": "walk_forward_matrix",
            "profile": profile or "custom_flags",
            "ranking_mode": normalize_ranking_mode(ranking_mode),
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "validation_end": validation_end,
            "holdout_ratio": holdout_ratio,
            "policy": _policy_dict(policy),
            "universe": list(universe),
            "benchmark": benchmark,
        },
        "holdout": holdout,
        "matrix": results,
    }


def _policy_dict(policy: ReplayPolicy) -> dict[str, Any]:
    return {
        "regime_calibration": policy.enable_regime_calibration,
        "failure_memory": policy.enable_failure_memory,
        "failure_memory_shadow": policy.failure_memory_shadow,
        "deployment_rank_cap": policy.deployment_rank_cap,
        "strict_failure_memory_block": policy.strict_failure_memory_block,
        "enable_world_model_memory": policy.enable_world_model_memory,
        "exit_mode": policy.exit_mode,
        "catastrophic_stop_pct": policy.catastrophic_stop_pct,
        "risk_off_entry_filter": policy.risk_off_entry_filter,
        "risk_off_downsize_multiplier": policy.risk_off_downsize_multiplier,
        "risk_off_weak_threshold": policy.risk_off_weak_threshold,
        "risk_off_allow_weak_multiplier": policy.risk_off_allow_weak_multiplier,
        "hard_stop_shakeout_guard": policy.hard_stop_shakeout_guard,
        "ranking_quality_score": policy.use_ranking_quality_score,
        "failure_memory_strategy": policy.failure_memory_strategy,
        "failure_memory_window_days": policy.failure_memory_window_days,
        "experience_read": policy.enable_experience_read,
        "experience_write": policy.enable_experience_write,
    }


def _window_summary(report: dict[str, Any]) -> dict[str, Any]:
    metrics = report["layer_metrics"]
    deployment = metrics["deployment"]
    trade_metrics = deployment["trade_metrics"]
    failure_audit = deployment["failure_memory_audit"]
    shakeout = metrics["shakeout_guard"]
    portfolio = metrics.get("portfolio") or {}
    top1_summary = _top1_failure_window_summary(report)
    shadow_summary = _ranking_shadow_window_summary(report)
    return {
        "return": portfolio.get("total_return"),
        "max_drawdown": portfolio.get("max_drawdown"),
        "deployments": deployment["deployment_count"],
        "blocked": deployment["blocked_count"],
        "trades": trade_metrics.get("trade_count", 0),
        "mean_trade_alpha": trade_metrics.get("mean_alpha"),
        "top1_20d_alpha": ((metrics["opportunity"].get("top1") or {}).get("20d") or {}).get("mean_alpha"),
        "rotation_20d_alpha": (metrics["rotation"].get("20d") or {}).get("mean_alpha"),
        "blocked_alpha_20d": failure_audit.get("avg_blocked_alpha_20d"),
        "alpha_saved_20d": failure_audit.get("avg_alpha_saved_20d"),
        "shakeout_events": shakeout.get("event_count", 0),
        "shakeout_20d_alpha": (shakeout.get("future_20d_alpha") or {}).get("mean_alpha"),
        "top1_failure": top1_summary,
        "ranking_shadow": shadow_summary,
    }


def _walk_forward_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [
        float(row["summary"]["return"])
        for row in results
        if row["summary"].get("return") is not None
    ]
    drawdowns = [
        float(row["summary"]["max_drawdown"])
        for row in results
        if row["summary"].get("max_drawdown") is not None
    ]
    failure_agg = _aggregate_failure_summaries(
        [row["summary"].get("top1_failure") or {} for row in results]
    )
    ranking_shadow_agg = _aggregate_ranking_shadow_summaries(
        [row["summary"].get("ranking_shadow") or {} for row in results]
    )
    positive = [value for value in returns if value > 0]
    return_windows = [row for row in results if row["summary"].get("return") is not None]
    drawdown_windows = [row for row in results if row["summary"].get("max_drawdown") is not None]
    worst_window = min(
        return_windows,
        key=lambda row: row["summary"]["return"],
        default=None,
    )
    worst_dd_window = min(
        drawdown_windows,
        key=lambda row: row["summary"]["max_drawdown"],
        default=None,
    )
    return {
        "window_count": len(results),
        "positive_window_count": len(positive),
        "positive_window_rate": round(len(positive) / len(results), 4) if results else None,
        "mean_return": round(statistics.mean(returns), 6) if returns else None,
        "median_return": round(statistics.median(returns), 6) if returns else None,
        "worst_return": round(min(returns), 6) if returns else None,
        "best_return": round(max(returns), 6) if returns else None,
        "worst_max_drawdown": round(min(drawdowns), 6) if drawdowns else None,
        "worst_window": _summary_window_ref(worst_window),
        "worst_drawdown_window": _summary_window_ref(worst_dd_window),
        "total_test_trades": sum(row["summary"]["trades"] or 0 for row in results),
        "total_blocked": sum(row["summary"]["blocked"] or 0 for row in results),
        "top1_failure_summary": failure_agg,
        "ranking_shadow_summary": ranking_shadow_agg,
    }


def _top1_failure_window_summary(report: dict[str, Any]) -> dict[str, Any]:
    top1 = (report.get("layer_metrics") or {}).get("top1_failure_attribution") or {}
    failure_reason_rows = top1.get("top1_failure_reasons") or []
    winner_loser = top1.get("winner_loser_diagnostics") or {}
    winners = winner_loser.get("winners") or {}
    losers = winner_loser.get("losers") or {}
    winner_count = int(winners.get("sample_size") or 0)
    loser_count = int(losers.get("sample_size") or 0)
    total = winner_count + loser_count
    top1_win_rate = round(winner_count / total, 4) if total else None
    failure_reason_counts = {
        str(row.get("reason")): int(row.get("count") or 0)
        for row in failure_reason_rows
        if row.get("reason")
    }
    failure_layer_counts = {
        str(row.get("layer")): int(row.get("count") or 0)
        for row in failure_reason_rows
        if row.get("layer")
    }
    return {
        "candidate_count": int(top1.get("candidate_count") or 0),
        "winner_count": winner_count,
        "loser_count": loser_count,
        "top1_win_rate": top1_win_rate,
        "winner_avg_20d_alpha": winners.get("avg_20d_alpha"),
        "loser_avg_20d_alpha": losers.get("avg_20d_alpha"),
        "rotation_aligned_rate_winners": winners.get("rotation_aligned_rate"),
        "rotation_aligned_rate_losers": losers.get("rotation_aligned_rate"),
        "failure_reason_counts": failure_reason_counts,
        "failure_reason_layers": failure_layer_counts,
        "extended_move_rate_losers": losers.get("extended_move_rate"),
        "high_grade_rate_losers": losers.get("high_grade_rate"),
        "sample_size_losers": loser_count,
    }


def _ranking_shadow_window_summary(report: dict[str, Any]) -> dict[str, Any]:
    shadow = (report.get("layer_metrics") or {}).get("ranking_quality_shadow_audit") or {}
    return {
        "sample_day_count": int(shadow.get("day_count") or 0),
        "switch_count": int(shadow.get("switch_count") or 0),
        "switch_rate": shadow.get("switch_rate"),
        "avg_shadow_delta_20d": shadow.get("avg_shadow_delta_20d"),
        "positive_switch_rate": shadow.get("positive_switch_rate"),
        "avoided_loss_count": int(shadow.get("avoided_loss_count") or 0),
        "missed_winner_count": int(shadow.get("missed_winner_count") or 0),
        "raw_top1_profile": shadow.get("raw_top1_profile") or {},
        "quality_top1_profile": shadow.get("quality_top1_profile") or {},
    }


def _aggregate_failure_summaries(
    summaries: list[dict[str, Any]],
) -> dict[str, Any]:
    from collections import Counter

    winner_total = 0
    loser_total = 0
    reason_counter: Counter[str] = Counter()
    layer_counter: Counter[str] = Counter()
    for s in summaries:
        winner_total += int(s.get("winner_count") or 0)
        loser_total += int(s.get("loser_count") or 0)
        for reason, count in (s.get("failure_reason_counts") or {}).items():
            reason_counter[str(reason)] += int(count)
        for layer, count in (s.get("failure_reason_layers") or {}).items():
            layer_counter[str(layer)] += int(count)
    total = winner_total + loser_total
    return {
        "winner_count": winner_total,
        "loser_count": loser_total,
        "top1_win_rate": round(winner_total / total, 4) if total else None,
        "top1_failure_reasons": [
            {"reason": reason, "count": count}
            for reason, count in reason_counter.most_common()
        ],
        "top1_failure_reason_layers": [
            {"layer": layer, "count": count}
            for layer, count in layer_counter.most_common()
        ],
    }


def _aggregate_ranking_shadow_summaries(
    summaries: list[dict[str, Any]],
) -> dict[str, Any]:
    total_switch_count = 0
    total_avoided = 0
    total_missed = 0
    total_days = 0
    positive_switch_rates: list[float] = []
    delta_values: list[float] = []
    switch_rates: list[float] = []
    for s in summaries:
        total_switch_count += int(s.get("switch_count") or 0)
        total_avoided += int(s.get("avoided_loss_count") or 0)
        total_missed += int(s.get("missed_winner_count") or 0)
        total_days += int(s.get("sample_day_count") or 0)
        if s.get("positive_switch_rate") is not None:
            positive_switch_rates.append(float(s.get("positive_switch_rate")))
        if s.get("avg_shadow_delta_20d") is not None:
            delta_values.append(float(s.get("avg_shadow_delta_20d")))
        if s.get("switch_rate") is not None:
            switch_rates.append(float(s.get("switch_rate")))
    return {
        "switch_count": total_switch_count,
        "avoided_loss_count": total_avoided,
        "missed_winner_count": total_missed,
        "sample_day_count": total_days,
        "windows": len(summaries),
        "positive_switch_rate": statistics.mean(positive_switch_rates) if positive_switch_rates else None,
        "avg_shadow_delta_20d": statistics.mean(delta_values) if delta_values else None,
        "switch_rate": statistics.mean(switch_rates) if switch_rates else None,
    }


def _summary_window_ref(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "window_id": row.get("window_id"),
        "test_start": row.get("test_start"),
        "test_end": row.get("test_end"),
        "return": row.get("summary", {}).get("return"),
        "max_drawdown": row.get("summary", {}).get("max_drawdown"),
        "top1_20d_alpha": row.get("summary", {}).get("top1_20d_alpha"),
    }


def _resolve_position_pct(
    default: float,
    regime_budget_map: dict[str, float] | None,
    market_regime: str | None,
) -> float:
    if regime_budget_map and market_regime:
        return regime_budget_map.get(market_regime, default)
    return default


def _regime_budget_summary(log: list[tuple[str | None, float]]) -> dict[str, Any]:
    days_per_regime: dict[str, int] = {}
    budget_sum_per_regime: dict[str, float] = {}
    for regime, pct in log:
        key = regime or "unknown"
        days_per_regime[key] = days_per_regime.get(key, 0) + 1
        budget_sum_per_regime[key] = budget_sum_per_regime.get(key, 0.0) + pct
    avg_budget = {
        k: round(budget_sum_per_regime[k] / days_per_regime[k], 4)
        for k in days_per_regime
    }
    return {"days_per_regime": days_per_regime, "avg_budget_per_regime": avg_budget}


def run_replay(
    *,
    start_date: date,
    end_date: date,
    universe: tuple[str, ...],
    benchmark: str,
    rebalance_days: int,
    initial_cash: float,
    max_position_pct: float,
    news_window_days: int,
    min_dollar_volume: float,
    fetch_news: bool = True,
    policy: ReplayPolicy | None = None,
    ranking_mode: str = RANKING_MODE_LEGACY,
    add_sentinel_features: bool = False,
    add_sentinel_seed: int = 1729,
    shuffle_future_alpha_labels: bool = False,
    label_shuffle_seed: int = 1729,
    lag_features: bool = False,
    enforce_forbidden_decision_fields: bool = True,
    price_service_override: Any | None = None,
    enable_experience_read: bool | None = None,
    enable_experience_write: bool | None = None,
) -> dict[str, Any]:
    policy = policy or ReplayPolicy()
    if enable_experience_read is not None or enable_experience_write is not None:
        policy = replace(
            policy,
            enable_experience_read=policy.enable_experience_read if enable_experience_read is None else enable_experience_read,
            enable_experience_write=policy.enable_experience_write if enable_experience_write is None else enable_experience_write,
        )
    normalized_ranking_mode = normalize_ranking_mode(ranking_mode)
    price_service = price_service_override or PriceService(cache_ttl_seconds=300, history_timeout_seconds=12)
    warmup_start = start_date - timedelta(days=90)
    style_tickers = tuple(
        dict.fromkeys(
            ticker
            for group in STYLE_GROUPS
            for ticker in group.tickers
        )
    )
    calibration_tickers = ("QQQ", "SPY", "XLK", "SMH", "IWM", "XLV", "ITA")
    symbols = tuple(
        dict.fromkeys((*universe, benchmark, "SPY", *style_tickers, *calibration_tickers))
    )
    price_series: dict[str, list[PricePoint]] = {}
    fetch_errors: dict[str, str] = {}
    for ticker in symbols:
        try:
            price_series[ticker] = _fetch_prices(
                price_service,
                ticker,
                warmup_start,
                end_date,
            )
        except Exception as exc:
            fetch_errors[ticker] = f"{type(exc).__name__}: {exc}"

    trade_universe = tuple(t for t in universe if t in price_series)
    if fetch_news:
        news_events, news_coverage = fetch_real_events(
            trade_universe,
            start_date=start_date,
            end_date=end_date,
            timeout_seconds=10.0,
        )
    else:
        news_events, news_coverage = [], {"disabled": True}
    news_by_ticker = _events_by_ticker(news_events)

    benchmark_days = [
        point.day
        for point in price_series.get(benchmark, [])
        if start_date <= point.day <= end_date
    ]
    checkpoint_days = benchmark_days[:: max(1, int(rebalance_days))]
    replay_engine = _AgentReplayEngine(price_series, benchmark=benchmark)
    rotation_engine = StyleRotationEngine(replay_engine.price_service, benchmark="SPY")
    exit_engine = _exit_engine_for_policy(policy)
    world_model_store = WorldModelStore() if policy.enable_world_model_memory else None
    world_model_window_days = max(1, policy.failure_memory_window_days)

    world_snapshots: list[dict[str, Any]] = []
    scorecard_rows: list[dict[str, Any]] = []
    deployments: list[dict[str, Any]] = []
    blocked_deployments: list[dict[str, Any]] = []
    risk_off_sizing_adjustments: list[dict[str, Any]] = []
    memory_interventions: list[dict[str, Any]] = []
    shakeout_events: list[dict[str, Any]] = []
    portfolio_curve: list[dict[str, Any]] = []
    event_filter_audit: list[dict[str, Any]] = []
    experience_patterns: dict[str, dict[str, Any]] = {}
    experience_pattern_state: dict[str, int] = {"next_sync_idx": 0}
    ticker_memory: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "entry_count": 0,
            "stop_count": 0,
            "alpha_values": [],
            "return_values": [],
            "last_exit_date": None,
            "last_stop_date": None,
            "thesis_failures": defaultdict(int),
            "setup_failures": defaultdict(int),
        }
    )
    cash = float(initial_cash)
    positions: dict[str, ReplayPosition] = {}
    trades: list[dict[str, Any]] = []
    regime_budget_log: list[tuple[str | None, float]] = []
    lagged_feature_rows: dict[str, dict[str, Any]] = {}

    for day in checkpoint_days:
        replay_engine.price_service.set_as_of(day)
        world = _world_snapshot(
            day=day,
            benchmark=benchmark,
            price_series=price_series,
            rotation_engine=rotation_engine,
            enable_regime_calibration=policy.enable_regime_calibration,
        )
        world_snapshots.append(world)
        if policy.enable_experience_write:
            _sync_experience_patterns_for_day(
                day=day,
                price_series=price_series,
                interventions=memory_interventions,
                experience_patterns=experience_patterns,
                sync_state=experience_pattern_state,
            )

        scored = _score_opportunities_for_day(
            day=day,
            trade_universe=trade_universe,
            price_series=price_series,
            news_by_ticker=news_by_ticker,
            replay_engine=replay_engine,
            news_window_days=news_window_days,
            min_dollar_volume=min_dollar_volume,
            world_snapshot=world,
            use_ranking_quality_score=policy.use_ranking_quality_score,
        )
        if add_sentinel_features:
            _append_sentinel_features(
                rows=scored,
                day=day,
                seed=add_sentinel_seed,
            )
        if shuffle_future_alpha_labels:
            _append_future_label_fields(
                rows=scored,
                day=day,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
                seed=label_shuffle_seed,
            )
        if lag_features:
            scored = _apply_feature_lag(
                scored=scored,
                previous_rows=lagged_feature_rows,
                day=day,
            )
        scored_snapshot = [dict(row) for row in scored]
        _apply_replay_ranking_mode(
            scored,
            day=day,
            world_snapshot=world,
            price_series=price_series,
            benchmark=benchmark,
            experience_patterns=experience_patterns,
            experience_read=policy.enable_experience_read,
            enforce_forbidden_decision_fields=enforce_forbidden_decision_fields,
            ranking_mode=normalized_ranking_mode,
        )
        effective_scored = scored
        if policy.allowed_event_labels:
            effective_scored, filter_audit = _filter_candidates_by_allowed_event_labels(
                scored,
                allowed_labels=set(policy.allowed_event_labels),
                day=day,
            )
            event_filter_audit.append(filter_audit)
        scorecard_rows.extend(effective_scored)
        if lag_features:
            lagged_feature_rows = {
                str(row.get("ticker") or ""): row
                for row in scored_snapshot
                if str(row.get("ticker") or "")
            }
        daily_world_memory = (
            _world_memory_features_for_day(
                world_model_store=world_model_store,
                as_of=day,
                tickers=tuple(dict.fromkeys(row["ticker"] for row in scored)),
                days_back=world_model_window_days,
            )
            if world_model_store is not None
            else {}
        )
        top_candidates = sorted(
            effective_scored,
            key=lambda row: _active_profit_sort_key(row, ranking_mode=normalized_ranking_mode),
            reverse=True,
        )
        cash_box = {"cash": cash}
        eff_pos_pct = _resolve_position_pct(
            max_position_pct, policy.regime_budget_map, world.get("market_regime")
        )
        regime_budget_log.append((world.get("market_regime"), eff_pos_pct))
        _apply_portfolio_replay_day(
            day=day,
            top_candidates=top_candidates,
            ranking_mode=normalized_ranking_mode,
            policy=policy,
            price_series=price_series,
            benchmark=benchmark,
            benchmark_series=price_series.get(benchmark, []),
            news_by_ticker=news_by_ticker,
            exit_engine=exit_engine,
            cash_ref=cash_box,
            positions=positions,
            trades=trades,
            deployments=deployments,
            blocked_deployments=blocked_deployments,
            risk_off_sizing_adjustments=risk_off_sizing_adjustments,
            shakeout_events=shakeout_events,
            ticker_memory=ticker_memory,
            initial_cash=initial_cash,
            max_position_pct=eff_pos_pct,
            world_snapshot=world,
            deployment_rank_cap=policy.deployment_rank_cap,
            strict_failure_memory_block=policy.strict_failure_memory_block,
            exit_mode=policy.exit_mode,
            catastrophic_stop_pct=policy.catastrophic_stop_pct,
            risk_off_entry_filter=policy.risk_off_entry_filter,
            risk_off_downsize_multiplier=policy.risk_off_downsize_multiplier,
            risk_off_weak_threshold=policy.risk_off_weak_threshold,
            risk_off_allow_weak_multiplier=policy.risk_off_allow_weak_multiplier,
            hard_stop_shakeout_guard=policy.hard_stop_shakeout_guard,
            enable_failure_memory=policy.enable_failure_memory,
            failure_memory_shadow=policy.failure_memory_shadow,
            enable_regime_calibration=policy.enable_regime_calibration,
            world_model_store=world_model_store,
            world_memory_by_ticker=daily_world_memory,
            enable_world_model_memory=policy.enable_world_model_memory,
            failure_memory_strategy=policy.failure_memory_strategy,
            memory_interventions=memory_interventions,
            experience_patterns=experience_patterns,
            enforce_forbidden_decision_fields=enforce_forbidden_decision_fields,
            enable_experience_write=policy.enable_experience_write,
            experience_read=policy.enable_experience_read,
        )
        cash = cash_box["cash"]
        portfolio_curve.append(
            _portfolio_mark(
                day=day,
                cash=cash,
                positions=positions,
                price_series=price_series,
            )
        )

    layer_metrics = {
        "world_model": {
            "snapshot_count": len(world_snapshots),
            "macro_inputs": "not_wired_v0",
            "news_events": len(news_events),
            "failure_memory_world_model_enabled": policy.enable_world_model_memory,
            "failure_memory_world_model_days": (
                world_model_window_days if policy.enable_world_model_memory else 0
            ),
        },
        "regime": _regime_accuracy(world_snapshots, price_series.get(benchmark, [])),
        "rotation": _rotation_accuracy(world_snapshots, price_series),
        "opportunity": _scorecard_alpha(
            scorecard_rows,
            price_series=price_series,
            benchmark_series=price_series.get(benchmark, []),
        ),
        "deployment": {
            "deployment_count": sum(1 for row in deployments if row.get("action") == "probe"),
            "trade_metrics": _trade_metrics(trades),
            "blocked_count": len(blocked_deployments),
            "risk_off_sizing_adjustments": risk_off_sizing_adjustments,
            "constructive_shadow_probe_audit": _constructive_shadow_probe_audit(
                scorecard_rows,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "blocked_metrics": _blocked_deployment_metrics(
                blocked_deployments,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "failure_memory_audit": _failure_memory_audit(
                blocked_deployments,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "memory_intervention_audit": _memory_intervention_audit(memory_interventions),
            "memory_intervention_examples": memory_interventions,
            "experience_patterns": _experience_patterns_audit(
                experience_patterns,
                memory_interventions,
            ),
            "failure_memory_context_audit": _failure_memory_context_audit(
                blocked_deployments,
                interventions=memory_interventions,
                deployments=deployments,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "memory_action_audit": _memory_action_audit(
                deployments,
                blocked_deployments=blocked_deployments,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
        },
            "portfolio": _portfolio_metrics(portfolio_curve, initial_cash),
            "contribution": _contribution_analysis(trades, initial_cash),
            "trade_attribution": _trade_attribution_analysis(trades),
            "exit_attribution": _exit_attribution_analysis(
                trades,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "shakeout_guard": _shakeout_guard_audit(
                shakeout_events,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "top1_failure_attribution": _top1_failure_attribution(
                scorecard_rows,
                world_snapshots=world_snapshots,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "ranking_quality_shadow_audit": _ranking_quality_shadow_audit(
                scorecard_rows,
                price_series=price_series,
                benchmark_series=price_series.get(benchmark, []),
            ),
            "thesis": _thesis_metrics(scorecard_rows, price_series),
            "ticker_memory": _ticker_memory_summary(ticker_memory),
            "event_filter_audit": {
                "enabled": bool(policy.allowed_event_labels),
                "allowed_labels": list(policy.allowed_event_labels or ()),
                "days_filtered": len(event_filter_audit),
                "kept_count": sum(int(row.get("kept_count") or 0) for row in event_filter_audit),
                "filtered_out_count": sum(int(row.get("filtered_out_count") or 0) for row in event_filter_audit),
                "daily": event_filter_audit,
            },
    }
    report = {
        "config": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "benchmark": benchmark,
            "rebalance_days": rebalance_days,
            "initial_cash": initial_cash,
            "max_position_pct": max_position_pct,
            "news_window_days": news_window_days,
            "universe": list(universe),
            "ranking_mode": normalized_ranking_mode,
            "regime_budget": (
                {
                    "map": policy.regime_budget_map,
                    **_regime_budget_summary(regime_budget_log),
                }
                if policy.regime_budget_map
                else None
            ),
            "policy": {
            "regime_calibration": policy.enable_regime_calibration,
            "failure_memory": policy.enable_failure_memory,
            "failure_memory_shadow": policy.failure_memory_shadow,
            "enable_world_model_memory": policy.enable_world_model_memory,
                "failure_memory_strategy": policy.failure_memory_strategy,
                "failure_memory_window_days": policy.failure_memory_window_days,
                "experience_read": policy.enable_experience_read,
                "experience_write": policy.enable_experience_write,
                "lag_features": lag_features,
                "allowed_event_labels": list(policy.allowed_event_labels or ()),
                "constructive_small_probe": policy.constructive_small_probe,
                "constructive_probe_multiplier": policy.constructive_probe_multiplier,
                "max_total_exposure_pct": policy.max_total_exposure_pct,
                "deployment_rank_cap": policy.deployment_rank_cap,
                "strict_failure_memory_block": policy.strict_failure_memory_block,
                "exit_mode": policy.exit_mode,
                "catastrophic_stop_pct": policy.catastrophic_stop_pct,
                "risk_off_entry_filter": policy.risk_off_entry_filter,
                "risk_off_downsize_multiplier": policy.risk_off_downsize_multiplier,
                "risk_off_weak_threshold": policy.risk_off_weak_threshold,
                "risk_off_allow_weak_multiplier": policy.risk_off_allow_weak_multiplier,
                "hard_stop_shakeout_guard": policy.hard_stop_shakeout_guard,
                "ranking_quality_score": policy.use_ranking_quality_score,
                "add_sentinel_features": add_sentinel_features,
                "add_sentinel_seed": add_sentinel_seed,
                "shuffle_future_alpha_labels": shuffle_future_alpha_labels,
                "label_shuffle_seed": label_shuffle_seed,
                "enforce_forbidden_decision_fields": enforce_forbidden_decision_fields,
            },
        },
        "coverage": {
            "price_tickers_ok": sorted(price_series),
            "price_fetch_errors": fetch_errors,
            "news": news_coverage,
        },
        "layer_metrics": layer_metrics,
        "world_snapshots": world_snapshots,
        "scorecard_rows": scorecard_rows,
        "deployments": deployments,
        "blocked_deployments": blocked_deployments,
        "shakeout_events": shakeout_events,
        "portfolio_curve": portfolio_curve,
        "trades": trades,
        "leakage_checks": [
            "Every world snapshot uses prices/news at or before historical date.",
            "Regime/rotation/opportunity outcomes are measured only after snapshot date.",
            "Deployment uses scorecard action and simulated cash/position state.",
            "Macro is explicitly marked not_wired_v0 rather than silently fabricated.",
        ],
    }
    if policy.include_ablation:
        report["layer_ablation"] = _run_layer_ablation(
            start_date=start_date,
            end_date=end_date,
            universe=universe,
            benchmark=benchmark,
            rebalance_days=rebalance_days,
            initial_cash=initial_cash,
            max_position_pct=max_position_pct,
            news_window_days=news_window_days,
            min_dollar_volume=min_dollar_volume,
            fetch_news=fetch_news,
        )
    return report


def _exit_engine_for_policy(policy: ReplayPolicy) -> ExitEngine:
    if policy.exit_mode == "relaxed_engine":
        return ExitEngine(
            ExitEngineConfig(
                active_profit_stop_pct=0.15,
                high_vol_stop_pct=0.18,
                profit_trim_return=0.50,
                trailing_activation_return=0.25,
                trailing_giveback_pct=0.15,
                time_stop_days=30,
                time_stop_min_return=0.0,
                official_event_time_stop_days=30,
                earnings_time_stop_days=30,
                market_failure_sell_return=-0.08,
                market_failure_trim_return=-0.06,
                market_failure_trim_alpha=-0.05,
            )
        )
    return ExitEngine(ExitEngineConfig())


def _world_snapshot(
    *,
    day: date,
    benchmark: str,
    price_series: dict[str, list[PricePoint]],
    rotation_engine: StyleRotationEngine,
    enable_regime_calibration: bool,
) -> dict[str, Any]:
    bench = _point_on_or_before(price_series.get(benchmark, []), day)
    bench_prev = _previous_point(price_series.get(benchmark, []), day)
    bench_window = [
        point.close
        for point in price_series.get(benchmark, [])
        if point.day <= day
    ][-20:]
    sma20 = statistics.mean(bench_window) if bench_window else None
    qqq_change_pct = (
        _return(bench_prev.close, bench.close) * 100.0
        if bench and bench_prev
        else 0.0
    )
    qqq_vs_sma20_pct = (
        _return(sma20, bench.close) * 100.0
        if bench and sma20
        else 0.0
    )
    base_regime = derive_market_regime(qqq_change_pct, qqq_vs_sma20_pct)
    rotation = rotation_engine.analyze(today=day.isoformat())
    groups = rotation.get("groups") if isinstance(rotation.get("groups"), dict) else {}
    calibrated = _calibrated_regime(
        day=day,
        benchmark=benchmark,
        price_series=price_series,
        rotation_groups=groups,
    )
    regime = calibrated["regime"] if enable_regime_calibration else base_regime
    strongest = _ranked_styles(groups, reverse=True)
    weakest = _ranked_styles(groups, reverse=False)
    return {
        "date": day.isoformat(),
        "market_regime": regime,
        "base_market_regime": base_regime,
        "regime_calibration": calibrated,
        "qqq_change_pct": round(qqq_change_pct, 4),
        "qqq_vs_sma20_pct": round(qqq_vs_sma20_pct, 4),
        "rotation_regime": rotation.get("market_regime"),
        "strongest_sector": strongest[0]["style"] if strongest else None,
        "weakest_sector": weakest[0]["style"] if weakest else None,
        "rotation_groups": groups,
    }


def _score_opportunities_for_day(
    *,
    day: date,
    trade_universe: tuple[str, ...],
    price_series: dict[str, list[PricePoint]],
    news_by_ticker: dict[str, list[dict[str, Any]]],
    replay_engine: _AgentReplayEngine,
    news_window_days: int,
    min_dollar_volume: float,
    world_snapshot: dict[str, Any],
    use_ranking_quality_score: bool,
) -> list[dict[str, Any]]:
    rows = []
    for ticker in trade_universe:
        series = price_series[ticker]
        idx = _index_on_or_before(series, day)
        if idx is None or idx < 21:
            continue
        avg_dollar_volume = statistics.mean(
            p.close * p.volume for p in series[max(0, idx - 20):idx + 1]
        )
        if avg_dollar_volume < min_dollar_volume:
            continue
        visible_news = _visible_news(
            news_by_ticker.get(ticker, []),
            checkpoint=series[idx].day,
            window_days=news_window_days,
        )
        signal = replay_engine.score(
            ticker=ticker,
            series=series,
            idx=idx,
            visible_news=visible_news,
            avg_dollar_volume=avg_dollar_volume,
        )
        agent = signal.get("agent_replay") or {}
        grade = (agent.get("opportunity_grade") or {}).get("grade") or "unknown"
        event_gate = agent.get("event_gate") or {}
        entry_state = (agent.get("entry_state_machine") or {}).get("state") or "unknown"
        quality = _ranking_quality_adjustment(
            ticker=ticker,
            signal=signal,
            series=series,
            idx=idx,
            flow=agent.get("capital_flow") or {},
            entry_result=agent.get("entry_state_machine") or {},
            graded=agent.get("opportunity_grade") or {},
            event_gate=event_gate,
            world_snapshot=world_snapshot,
        )
        active_score = quality["ranking_score"] if use_ranking_quality_score else signal["score"]
        rows.append({
            "date": series[idx].day.isoformat(),
            "ticker": ticker,
            "score": active_score,
            "ranking_score": active_score,
            "quality_adjusted_score": quality["ranking_score"],
            "raw_score": signal["score"],
            "confidence_decomposition": quality["confidence_decomposition"],
            "extension_score": quality["extension_score"],
            "extension_features": quality["extension_features"],
            "rotation_alignment_score": quality["rotation_alignment_score"],
            "rotation_alignment": quality["rotation_alignment"],
            "ranking_quality_rules": quality["rules"],
            "decision": signal["decision"],
            "grade": grade,
            "entry_state": entry_state,
            "event_gate": event_gate.get("gate"),
            "flow_gate": (event_gate.get("flow_gate") or {}).get("gate"),
            "chasing_penalty_bucket": event_gate.get("chasing_penalty_bucket"),
            "thesis": _thesis_from_signal(ticker, signal),
            "thesis_score": ((agent.get("opportunity_grade") or {}).get("thesis_score")),
            "thesis_confidence": ((agent.get("opportunity_grade") or {}).get("thesis_confidence")),
            "thesis_recommendation": ((agent.get("opportunity_grade") or {}).get("thesis_recommendation")),
            "news_count": (signal.get("news_counts") or {}).get("visible", 0),
            "price_features": signal.get("price_features"),
            "agent_replay": agent,
        })
    return rows


def _append_sentinel_features(
    *,
    rows: list[dict[str, Any]],
    day: date,
    seed: int,
) -> None:
    day_seed = f"{seed}:{day.isoformat()}"
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        basis = _to_float(row.get("ranking_score") or row.get("score")) or 0.0
        digest = hashlib.md5(f"{day_seed}:{ticker}:0.20alpha".encode("utf-8")).hexdigest()
        digest2 = hashlib.md5(f"{day_seed}:{ticker}:return".encode("utf-8")).hexdigest()
        digest3 = hashlib.md5(f"{day_seed}:{ticker}:oracle".encode("utf-8")).hexdigest()
        row["future_20d_alpha_sentinel"] = round(
            ((int(digest[:12], 16) % 200000) - 100000) / 100000.0,
            6,
        )
        row["future_return_sentinel"] = round(
            ((int(digest2[:12], 16) % 300000) - 150000) / 10000.0,
            6,
        )
        row["future_20d_alpha"] = row.get("future_20d_alpha") or round(
            ((int(digest3[:12], 16) % 100000) - 50000) / 50000.0,
            6,
        )
        row["perfect_oracle_rank"] = round(
            (basis / 100.0) + (((int(digest3[12:20], 16) % 1000) / 1000.0) - 0.5),
            6,
        )


def _future_labels_for_row(
    *,
    ticker: str,
    entry_day: date,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, float | None]:
    return {
        "future_20d_alpha": _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        ),
        "future_10d_alpha": _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=10,
        ),
        "future_5d_alpha": _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=5,
        ),
        "future_return": _future_return(price_series.get(ticker, []), entry_day, 20),
    }


def _append_future_label_fields(
    *,
    rows: list[dict[str, Any]],
    day: date,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
    seed: int,
) -> None:
    if not rows:
        return
    fields = ["future_5d_alpha", "future_10d_alpha", "future_20d_alpha", "future_return"]
    values_by_field: dict[str, list[Any]] = {field: [] for field in fields}
    for row in rows:
        labels = _future_labels_for_row(
            ticker=str(row.get("ticker") or ""),
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
        )
        for field in fields:
            val = labels.get(field)
            row[field] = val if val is not None else _to_float(row.get(field))
            values_by_field[field].append(row[field])

    rng = random.Random(int(seed) ^ day.toordinal())
    for field in fields:
        values = values_by_field[field]
        if len(values) < 2:
            continue
        shuffled = values[:]
        rng.shuffle(shuffled)
        for idx, row in enumerate(rows):
            row[field] = shuffled[idx]


def _apply_feature_lag(
    scored: list[dict[str, Any]],
    previous_rows: dict[str, dict[str, Any]],
    *,
    day: date,
) -> list[dict[str, Any]]:
    if not scored:
        return scored
    if not previous_rows:
        for row in scored:
            row["lag_source_date"] = None
            row["lag_feature_applied"] = True
        return scored
    lagged_rows: list[dict[str, Any]] = []
    for row in scored:
        ticker = str(row.get("ticker") or "").upper()
        current_snapshot = dict(row)
        prior_snapshot = previous_rows.get(ticker)
        if prior_snapshot:
            for key, value in prior_snapshot.items():
                if key in {"ticker", "date", "lag_source_date", "lag_feature_applied"}:
                    continue
                current_snapshot[key] = value
            current_snapshot["lag_source_date"] = str(prior_snapshot.get("date") or "")
        else:
            current_snapshot["lag_source_date"] = None
        current_snapshot["lag_feature_applied"] = True
        current_snapshot["date"] = day.isoformat()
        lagged_rows.append(current_snapshot)
    return lagged_rows


def _assert_forbidden_decision_fields(context: str, row: dict[str, Any]) -> None:
    forbidden = [field for field in FORBIDDEN_DECISION_FIELDS if row.get(field) is not None]
    if forbidden:
        raise RuntimeError(
            f"{context} module attempted to read forbidden decision fields: {', '.join(forbidden)}"
        )


def _apply_replay_ranking_mode(
    rows: list[dict[str, Any]],
    *,
    day: date,
    world_snapshot: dict[str, Any],
    price_series: dict[str, list[PricePoint]],
    benchmark: str,
    experience_patterns: dict[str, dict[str, Any]],
    experience_read: bool = False,
    enforce_forbidden_decision_fields: bool = True,
    ranking_mode: str,
) -> None:
    normalized_mode = normalize_ranking_mode(ranking_mode)
    if not rows:
        return
    benchmark_series = price_series.get(benchmark, [])
    for row in rows:
        if enforce_forbidden_decision_fields:
            _assert_forbidden_decision_fields("ranking", row)
        _enrich_replay_ranking_row(
            row,
            day=day,
            world_snapshot=world_snapshot,
            benchmark_series=benchmark_series,
            experience_patterns=experience_patterns,
            experience_read=experience_read,
        )
        ranking = _ranking_payload_for_mode(row, ranking_mode=normalized_mode)
        row["ranking_mode"] = normalized_mode
        row["final_ranking_score"] = ranking["final_score"]
        row["ranking_owner"] = ranking["owner"]
        row["ranking_components"] = ranking["components"]
        row["ranking_notes"] = ranking["notes"]
        row["score"] = ranking["final_score"]
        row["ranking_score"] = ranking["final_score"]


def _enrich_replay_ranking_row(
    row: dict[str, Any],
    *,
    day: date,
    world_snapshot: dict[str, Any],
    benchmark_series: list[PricePoint],
    experience_patterns: dict[str, dict[str, Any]],
    experience_read: bool,
) -> None:
    base_score = _to_float(row.get("ranking_score"))
    if base_score is None:
        base_score = _to_float(row.get("score")) or 0.0
    row["active_ranking_score"] = round(base_score, 3)
    row["active_ranking_score_pre_replay"] = round(base_score, 3)

    agent = row.get("agent_replay") if isinstance(row.get("agent_replay"), dict) else {}
    capital_flow = agent.get("capital_flow") if isinstance(agent.get("capital_flow"), dict) else {}
    event_gate = agent.get("event_gate") if isinstance(agent.get("event_gate"), dict) else {}
    flow_gate = event_gate.get("flow_gate") if isinstance(event_gate.get("flow_gate"), dict) else {}
    row["capital_flow"] = capital_flow
    row["capital_flow_gate"] = flow_gate
    row["style_rotation"] = _style_rotation_shadow(row)
    row["rs_status"] = _replay_rs_status(capital_flow)
    row["short_term_trend"] = _replay_short_term_trend(row)
    row["world_model_context"] = {
        "recent_events": [{}] if int(row.get("news_count") or 0) > 0 else [],
    }
    row["source"] = (
        "event_replay"
        if str(event_gate.get("event_type") or "price_only").lower() != "price_only"
        else "price_replay"
    )

    if not experience_read:
        context = {"context_key": "disabled"}
        context_profile = {"sample_count": 0, "avg_alpha": None, "win_rate": None, "future_20d_alpha": None}
        experience_gate = _memory_gate_result(
            ticker=str(row.get("ticker") or "UNKNOWN"),
            state="experience_disabled",
            action="allow",
            multiplier=1.0,
            reason="Experience read disabled for this replay variant.",
            features={"experience_read": False},
            memory_adjustment=0.0,
            final_score=base_score,
            failure_score=50.0,
            survivor_score=50.0,
        )
        replay_adjustment = 0.0
        replay_projected = round(base_score, 3)
    else:
        context = _build_failure_memory_context(
            ticker=str(row.get("ticker") or "").upper(),
            day=day,
            candidate=row,
            world_snapshot=world_snapshot,
            price_series={str(row.get("ticker") or "").upper(): []},
            benchmark_series=benchmark_series,
            memory={},
        )
        local_profile = experience_patterns.get(context["context_key"], {})
        context_profile = _merge_experience_profiles(
            local_profile=local_profile,
            world_profile={},
            day=day,
        )
        experience_gate = _ticker_experience_memory_gate(
            ticker=str(row.get("ticker") or "").upper(),
            day=day,
            candidate=row,
            context=context,
            context_profile=context_profile,
            features={"memory_context": context},
            base_score=base_score,
        )
        replay_adjustment = _to_float(experience_gate.get("memory_adjustment")) or 0.0
        replay_projected = round(max(0.0, min(100.0, base_score + replay_adjustment)), 3)
    local_profile = context_profile
    row["active_ranking_score_replay_delta"] = round(replay_adjustment, 3)
    row["active_ranking_score_replay_shadow"] = replay_projected
    row["failure_memory_gate"] = experience_gate
    row["memory_gate"] = experience_gate
    failure_score = _to_float(experience_gate.get("failure_score"))
    survivor_score = _to_float(experience_gate.get("survivor_score"))
    row["failure_score"] = float(failure_score if failure_score is not None else 50.0)
    row["survivor_score"] = float(survivor_score if survivor_score is not None else 50.0)
    row["failure_memory_score"] = float(
        (
            _to_float(experience_gate.get("failure_memory_score"))
            if _to_float(experience_gate.get("failure_memory_score")) is not None
            else 50.0 + ((survivor_score if survivor_score is not None else 50.0) - (failure_score if failure_score is not None else 50.0)) * 0.5
        )
    )
    row["experience_replay_probe"] = {
        "agent": "experience_replay",
        "shadow": True,
        "decision": {
            "status": "ok" if int(context_profile.get("sample_count") or 0) > 0 else "insufficient",
            "context_key": context["context_key"],
            "pattern_key": context["context_key"],
            "sample_count": int(context_profile.get("sample_count") or 0),
            "avg_alpha": context_profile.get("avg_alpha"),
            "win_rate": context_profile.get("win_rate"),
            "confidence": round(min(1.0, int(context_profile.get("sample_count") or 0) / 15.0), 3),
            "score_delta": round(replay_adjustment, 3),
            "future_20d_alpha": context_profile.get("future_20d_alpha"),
            "eligible_for_ranking": int(context_profile.get("sample_count") or 0) >= 5,
            "recommendation": "allow_adjusted" if replay_adjustment >= 0 else "allow_reduced",
        },
    }
    row["pattern_expectation"] = {
        "pattern_key": context["context_key"],
        "context_key": context["context_key"],
        "sample_count": int(context_profile.get("sample_count") or 0),
        "avg_alpha": context_profile.get("avg_alpha"),
        "median_alpha": local_profile.get("median_alpha"),
        "win_rate": context_profile.get("win_rate"),
        "confidence": round(min(1.0, int(context_profile.get("sample_count") or 0) / 15.0), 3),
        "future_20d_alpha": context_profile.get("future_20d_alpha"),
        "score_delta": round(replay_adjustment, 3),
        "shadow_projected_score": replay_projected,
    }

    router_shadow = _replay_regime_router_shadow(
        row,
        market_regime=world_snapshot.get("market_regime"),
        base_score=base_score,
        projected_replay_score=replay_projected,
    )
    row["regime_router_shadow"] = router_shadow
    row["active_factor_values"] = replay_active_factor_values(
        row,
        world_snapshot=world_snapshot,
        context_profile=context_profile,
        router_shadow=router_shadow,
    )


def _style_rotation_shadow(row: dict[str, Any]) -> dict[str, Any]:
    score = float(_to_float(row.get("rotation_alignment_score")) or 0.0)
    if score >= 95:
        status = "strong"
    elif score >= 70:
        status = "valid"
    elif score >= 50:
        status = "neutral"
    else:
        status = "weak"
    return {
        "status": status,
        "score": score,
        "state": ((row.get("rotation_alignment") or {}).get("state") if isinstance(row.get("rotation_alignment"), dict) else "unknown"),
    }


def _replay_rs_status(capital_flow: dict[str, Any]) -> str:
    score = float(_to_float(capital_flow.get("relative_strength_score")) or 50.0)
    if score >= 80:
        return "protected"
    if score >= 65:
        return "strong"
    if score >= 45:
        return "neutral"
    if score >= 30:
        return "weak"
    return "rejected"


def _replay_short_term_trend(row: dict[str, Any]) -> dict[str, Any]:
    ret_5d = _to_float((row.get("price_features") or {}).get("return_5d")) or 0.0
    ret_21d = _to_float((row.get("price_features") or {}).get("return_21d")) or 0.0
    if ret_5d > 0 and ret_21d > 0:
        state = "tailwind"
    elif ret_5d < 0 and ret_21d < 0:
        state = "headwind"
    else:
        state = "mixed"
    return {"state": state}


def _replay_event_quality_score(row: dict[str, Any]) -> float:
    event_gate = str(row.get("event_gate") or "").lower()
    news_count = int(row.get("news_count") or 0)
    if news_count > 0 and event_gate not in {"blocked", "validate_first"}:
        return 78.0
    if news_count > 0:
        return 62.0
    if event_gate == "validate_first":
        return 35.0
    return 50.0


def _replay_catalyst_quality_score(row: dict[str, Any]) -> float:
    grade = str(row.get("grade") or "").upper()
    if grade == "A":
        return 90.0
    if grade == "B":
        return 75.0
    if grade == "C":
        return 55.0
    return 40.0


def _replay_regime_router_shadow(
    row: dict[str, Any],
    *,
    market_regime: Any,
    base_score: float,
    projected_replay_score: float,
) -> dict[str, Any]:
    normalized_regime = normalize_router_regime(market_regime)
    active_pipeline = pipeline_for_regime(normalized_regime)
    factor_values = (
        row.get("active_factor_values")
        if isinstance(row.get("active_factor_values"), dict)
        else {}
    )
    capital_flow = row.get("capital_flow") if isinstance(row.get("capital_flow"), dict) else {}
    predictive = _to_float(factor_values.get("predictive_signal_score")) or 50.0
    confirmation = _to_float((capital_flow.get("components") or {}).get("volume_confirmation")) or 50.0
    flow_score = _to_float(capital_flow.get("score")) or 50.0
    upside = 100.0 - float(_to_float(row.get("extension_score")) or 50.0)
    catalyst = _replay_catalyst_quality_score(row)
    extension = float(_to_float(row.get("extension_score")) or 50.0)
    replay_decision = (
        ((row.get("experience_replay_probe") or {}).get("decision") or {})
        if isinstance(row.get("experience_replay_probe"), dict)
        else {}
    )
    pattern_score = projected_replay_score
    pattern_confidence = _to_float(replay_decision.get("confidence")) or 0.0
    pattern_bonus = ((pattern_score - 50.0) * pattern_confidence) / 10.0
    cash_preservation = 80.0 if str(row.get("decision") or "") in {"wait", "watch", "observe_only"} else 45.0
    growth_score = _clamp(
        base_score * 0.45
        + predictive * 0.20
        + upside * 0.12
        + catalyst * 0.11
        + flow_score * 0.10
        + pattern_bonus,
        0.0,
        100.0,
    )
    balanced_score = _clamp(
        base_score * 0.52
        + flow_score * 0.18
        + confirmation * 0.12
        + catalyst * 0.08
        + pattern_score * 0.10,
        0.0,
        100.0,
    )
    defense_score = _clamp(
        base_score * 0.26
        + flow_score * 0.22
        + confirmation * 0.18
        + (100.0 - extension) * 0.16
        + pattern_score * 0.10
        + cash_preservation * 0.08,
        0.0,
        100.0,
    )
    pipeline_scores = {
        PIPELINE_GROWTH: round(growth_score, 2),
        PIPELINE_BALANCED: round(balanced_score, 2),
        PIPELINE_DEFENSE: round(defense_score, 2),
    }
    router_score = float(pipeline_scores[active_pipeline])
    return {
        "market_regime": normalized_regime,
        "active_pipeline": active_pipeline,
        "pipeline_scores": pipeline_scores,
        "router_score": round(router_score, 2),
        "ranking_delta_vs_base": round(router_score - base_score, 2),
        "pattern_score": round(pattern_score, 2),
        "pattern_confidence": round(pattern_confidence, 3),
        "shadow_only": True,
    }


def _ranking_quality_adjustment(
    *,
    ticker: str,
    signal: dict[str, Any],
    series: list[PricePoint],
    idx: int,
    flow: dict[str, Any],
    entry_result: dict[str, Any],
    graded: dict[str, Any],
    event_gate: dict[str, Any],
    world_snapshot: dict[str, Any],
) -> dict[str, Any]:
    base_score = float(signal.get("score") or 0.0)
    extension = _extension_profile(series, idx)
    rotation = _rotation_alignment_profile(ticker, world_snapshot)
    extension_penalty = -round(extension["score"] / 25.0, 3)
    late_stage_penalty = _late_stage_entry_penalty(
        extension_score=extension["score"],
        graded=graded,
        event_gate=event_gate,
    )
    rotation_adjustment = _rotation_alignment_adjustment(rotation)
    event_gate_penalty = -1.0 if event_gate.get("allowed") is False else 0.0
    ranking_score = round(
        base_score + extension_penalty + late_stage_penalty + rotation_adjustment,
        3,
    )
    confidence = _confidence_decomposition(
        signal=signal,
        flow=flow,
        entry_result=entry_result,
        graded=graded,
        event_gate_penalty=event_gate_penalty,
        extension_penalty=extension_penalty,
        late_stage_penalty=late_stage_penalty,
        rotation_adjustment=rotation_adjustment,
    )
    rules = []
    if extension["score"] >= 60:
        rules.append("extended_move_penalty")
    if late_stage_penalty < 0:
        rules.append("late_stage_entry_penalty")
    if rotation["score"] < 40:
        rules.append("rotation_alignment_penalty")
    if event_gate.get("allowed") is False:
        rules.append("event_gate_warning")
    return {
        "ranking_score": ranking_score,
        "confidence_decomposition": confidence,
        "extension_score": extension["score"],
        "extension_features": extension["features"],
        "rotation_alignment_score": rotation["score"],
        "rotation_alignment": rotation,
        "rules": rules,
    }


def _extension_profile(series: list[PricePoint], idx: int) -> dict[str, Any]:
    closes = [p.close for p in series[: idx + 1]]
    volumes = [p.volume for p in series[: idx + 1]]
    current = closes[-1]
    sma20 = _sma(closes, 20)
    sma50 = _sma(closes, 50)
    vwap20 = _volume_weighted_close(closes[-20:], volumes[-20:]) if len(closes) >= 20 else None
    return_5d = _past_return(series, idx, 5)
    return_20d = _past_return(series, idx, 20)
    dist20 = _return(sma20, current) if sma20 else None
    dist50 = _return(sma50, current) if sma50 else None
    dist_vwap20 = _return(vwap20, current) if vwap20 else None
    points = 0
    reasons = []
    for name, value, warn, hot, max_points in (
        ("return_5d", return_5d, 0.08, 0.15, 18),
        ("return_20d", return_20d, 0.25, 0.55, 28),
        ("distance_from_20dma", dist20, 0.08, 0.18, 20),
        ("distance_from_50dma", dist50, 0.16, 0.35, 18),
        ("distance_from_vwap20", dist_vwap20, 0.08, 0.18, 16),
    ):
        component = _extension_component(value, warn=warn, hot=hot, max_points=max_points)
        points += component
        if component:
            reasons.append(f"{name}:{_round_optional(value)}")
    score = max(0, min(100, points))
    return {
        "score": score,
        "features": {
            "distance_from_vwap20": _round_optional(dist_vwap20),
            "distance_from_20dma": _round_optional(dist20),
            "distance_from_50dma": _round_optional(dist50),
            "recent_return_5d": _round_optional(return_5d),
            "recent_return_20d": _round_optional(return_20d),
            "reasons": reasons,
        },
    }


def _extension_component(
    value: float | None,
    *,
    warn: float,
    hot: float,
    max_points: int,
) -> int:
    if value is None or value <= warn:
        return 0
    if value >= hot:
        return max_points
    return int(round(max_points * (value - warn) / (hot - warn)))


def _volume_weighted_close(closes: list[float], volumes: list[int]) -> float | None:
    if not closes or not volumes or len(closes) != len(volumes):
        return None
    total_volume = sum(max(0, int(v)) for v in volumes)
    if total_volume <= 0:
        return statistics.mean(closes)
    return sum(float(close) * max(0, int(volume)) for close, volume in zip(closes, volumes)) / total_volume


def _rotation_alignment_profile(ticker: str, world_snapshot: dict[str, Any]) -> dict[str, Any]:
    groups = world_snapshot.get("rotation_groups") or {}
    memberships = _ticker_style_memberships(ticker)
    strongest = str(world_snapshot.get("strongest_sector") or "")
    scores = [
        float((groups.get(style) or {}).get("rotation_score"))
        for style in memberships
        if isinstance(groups.get(style), dict)
        and (groups.get(style) or {}).get("rotation_score") is not None
    ]
    own_score = max(scores) if scores else None
    if strongest in memberships:
        score = 100
        state = "leader_aligned"
    elif own_score is not None and own_score >= 70:
        score = 80
        state = "constructive_bucket"
    elif own_score is not None and own_score >= 50:
        score = 55
        state = "neutral_bucket"
    elif own_score is not None:
        score = 25
        state = "lagging_bucket"
    else:
        score = 35
        state = "unknown_bucket"
    return {
        "score": score,
        "state": state,
        "ticker_styles": memberships,
        "strongest_sector": strongest or None,
        "ticker_rotation_score": _round_optional(own_score),
    }


def _rotation_alignment_adjustment(rotation: dict[str, Any]) -> float:
    score = int(rotation.get("score") or 0)
    if score >= 70:
        return 0.0
    if score >= 50:
        return -0.8
    return -1.8


def _late_stage_entry_penalty(
    *,
    extension_score: int,
    graded: dict[str, Any],
    event_gate: dict[str, Any],
) -> float:
    chase = str(event_gate.get("chasing_penalty_bucket") or "").lower()
    grade = str(graded.get("grade") or "").upper()
    penalty = 0.0
    if chase == "extended_21d":
        penalty -= 2.0
    elif chase == "extended_5d":
        penalty -= 1.0
    if grade in {"A", "S"} and extension_score >= 45:
        penalty -= 0.8
    if grade in {"A", "S"} and event_gate.get("allowed") is False:
        penalty -= 0.7
    return round(penalty, 3)


def _ticker_style_memberships(ticker: str) -> list[str]:
    symbol = ticker.upper()
    styles = [
        group.name
        for group in STYLE_GROUPS
        if group.name != "Cash" and symbol in {m.upper() for m in group.members}
    ]
    override = SECTOR_OVERRIDES.get(symbol)
    if override and override not in styles:
        styles.append(override)
    return styles


def _first_style_membership(ticker: str) -> str:
    styles = _ticker_style_memberships(ticker)
    if not styles:
        return "UNKNOWN"
    return styles[0]


def _confidence_decomposition(
    *,
    signal: dict[str, Any],
    flow: dict[str, Any],
    entry_result: dict[str, Any],
    graded: dict[str, Any],
    event_gate_penalty: float,
    extension_penalty: float,
    late_stage_penalty: float,
    rotation_adjustment: float,
) -> dict[str, Any]:
    grade_component = {"S": 4.0, "A": 3.0, "B": 2.0, "C": 0.5}.get(
        str(graded.get("grade")),
        0.0,
    )
    return {
        "alpha": _round_optional(float(signal.get("raw_score") or 0.0)),
        "grade": _round_optional(grade_component),
        "flow": _round_optional((float(flow.get("score") or 50.0) - 50.0) / 12.5),
        "entry_quality": _round_optional(
            (float(entry_result.get("entry_score") or 50.0) - 50.0) / 12.5
        ),
        "event_gate": _round_optional(event_gate_penalty),
        "rotation": _round_optional(rotation_adjustment),
        "extension": _round_optional(extension_penalty),
        "late_stage_entry": _round_optional(late_stage_penalty),
    }


def _calibrated_regime(
    *,
    day: date,
    benchmark: str,
    price_series: dict[str, list[PricePoint]],
    rotation_groups: dict[str, Any],
) -> dict[str, Any]:
    bench = price_series.get(benchmark, [])
    idx = _index_on_or_before(bench, day)
    if idx is None:
        return {
            "regime": NEUTRAL,
            "confidence": 0.0,
            "risk_budget_multiplier": 0.7,
            "deployment_policy": "normal_probe_only",
            "reasons": ["Benchmark price history unavailable."],
            "features": {},
        }
    closes = [p.close for p in bench[: idx + 1]]
    current = closes[-1]
    sma20 = _sma(closes, 20)
    sma50 = _sma(closes, 50)
    sma100 = _sma(closes, 100)
    ret5 = _past_return(bench, idx, 5)
    ret10 = _past_return(bench, idx, 10)
    ret20 = _past_return(bench, idx, 20)
    high20 = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    drawdown20 = _return(high20, current) if high20 else 0.0
    qqq_below20 = sma20 is not None and current < sma20
    qqq_below50 = sma50 is not None and current < sma50
    qqq_above20 = sma20 is not None and current >= sma20
    qqq_above50 = sma50 is not None and current >= sma50
    rel_xlk = _relative_return(price_series, "XLK", "SPY", day, 10)
    rel_smh = _relative_return(price_series, "SMH", "SPY", day, 10)
    rel_iwm = _relative_return(price_series, "IWM", benchmark, day, 10)
    rel_defense = _relative_return(price_series, "ITA", "XLK", day, 10)
    rel_healthcare = _relative_return(price_series, "XLV", "XLK", day, 10)
    breadth = _style_breadth(price_series, day)
    ai_score = _rotation_score_for(rotation_groups, "AI Growth")
    semis_score = _rotation_score_for(rotation_groups, "Semis")
    weak_growth_count = sum(
        [
            ai_score is not None and ai_score < 35,
            semis_score is not None and semis_score < 35,
            rel_xlk is not None and rel_xlk < -0.01,
            rel_smh is not None and rel_smh < -0.01,
            rel_iwm is not None and rel_iwm < -0.01,
        ]
    )
    reasons: list[str] = []
    if qqq_below50 and ret10 is not None and ret10 < -0.03:
        reasons.append("Benchmark below 50DMA with 10d return below -3%.")
    if drawdown20 < -0.06:
        reasons.append("Benchmark drawdown from 20d high is worse than -6%.")
    if weak_growth_count >= 3:
        reasons.append("Growth, semis, and small-cap relative probes are weak.")
    if qqq_below20:
        reasons.append("Benchmark is below 20DMA.")
    if rel_defense is not None and rel_defense > 0.02:
        reasons.append("Defense is outperforming growth over 10d.")
    if rel_healthcare is not None and rel_healthcare > 0.02:
        reasons.append("Healthcare is outperforming growth over 10d.")
    confirmed = (
        (qqq_below50 and ret10 is not None and ret10 < -0.03)
        or drawdown20 < -0.06
        or weak_growth_count >= 3
    )
    watch = (
        qqq_below20
        or (rel_defense is not None and rel_defense > 0.02)
        or (rel_healthcare is not None and rel_healthcare > 0.02)
    )
    risk_on = (
        qqq_above20
        and qqq_above50
        and (rel_xlk is None or rel_xlk >= 0.0)
        and (rel_smh is None or rel_smh >= 0.0)
        and breadth >= 45.0
    )
    if confirmed:
        regime = RISK_OFF
        confidence = min(0.95, 0.55 + 0.1 * len(reasons) + max(0.0, -drawdown20))
        multiplier = 0.4
        policy = "no_new_probe_except_survivor"
    elif watch:
        regime = NEUTRAL
        confidence = min(0.75, 0.35 + 0.08 * len(reasons))
        multiplier = 0.7
        policy = "normal_probe_only"
    elif risk_on:
        regime = RISK_ON
        confidence = 0.7
        multiplier = 0.9
        policy = "scale_allowed"
        reasons.append("Benchmark above 20/50DMA with non-negative growth leadership.")
    else:
        regime = NEUTRAL
        confidence = 0.45
        multiplier = 0.7
        policy = "normal_probe_only"
        reasons.append("Mixed probes; keep neutral deployment budget.")
    return {
        "regime": regime,
        "confidence": round(confidence, 4),
        "risk_budget_multiplier": multiplier,
        "deployment_policy": policy,
        "reasons": reasons[:6],
        "features": {
            "ret5": _round_optional(ret5),
            "ret10": _round_optional(ret10),
            "ret20": _round_optional(ret20),
            "drawdown20": round(drawdown20, 6),
            "qqq_vs_20dma": _round_optional(_return(sma20, current) if sma20 else None),
            "qqq_vs_50dma": _round_optional(_return(sma50, current) if sma50 else None),
            "qqq_vs_100dma": _round_optional(_return(sma100, current) if sma100 else None),
            "xlk_vs_spy_10d": _round_optional(rel_xlk),
            "smh_vs_spy_10d": _round_optional(rel_smh),
            "iwm_vs_benchmark_10d": _round_optional(rel_iwm),
            "defense_vs_growth_10d": _round_optional(rel_defense),
            "healthcare_vs_growth_10d": _round_optional(rel_healthcare),
            "style_breadth": round(breadth, 2),
            "ai_growth_flow": ai_score,
            "semis_flow": semis_score,
        },
    }


def _apply_portfolio_replay_day(
    *,
    day: date,
    top_candidates: list[dict[str, Any]],
    ranking_mode: str,
    policy: ReplayPolicy | None = None,
    price_series: dict[str, list[PricePoint]],
    benchmark: str,
    benchmark_series: list[PricePoint],
    news_by_ticker: dict[str, list[dict[str, Any]]],
    exit_engine: ExitEngine,
    cash_ref: dict[str, float],
    positions: dict[str, ReplayPosition],
    trades: list[dict[str, Any]],
    deployments: list[dict[str, Any]],
    blocked_deployments: list[dict[str, Any]],
    risk_off_sizing_adjustments: list[dict[str, Any]],
    shakeout_events: list[dict[str, Any]],
    ticker_memory: dict[str, dict[str, Any]],
    initial_cash: float,
    max_position_pct: float,
    world_snapshot: dict[str, Any],
    deployment_rank_cap: int,
    strict_failure_memory_block: bool,
    exit_mode: str,
    catastrophic_stop_pct: float,
    risk_off_entry_filter: bool,
    risk_off_downsize_multiplier: float,
    risk_off_weak_threshold: float,
    risk_off_allow_weak_multiplier: float,
    hard_stop_shakeout_guard: bool,
    enable_failure_memory: bool,
    enable_regime_calibration: bool,
    world_model_store: WorldModelStore | None = None,
    world_memory_by_ticker: dict[str, dict[str, Any]] | None = None,
    enable_world_model_memory: bool = False,
    failure_memory_strategy: str = "legacy",
    failure_memory_shadow: bool = False,
    memory_interventions: list[dict[str, Any]] | None = None,
    experience_patterns: dict[str, dict[str, Any]] | None = None,
    enforce_forbidden_decision_fields: bool = True,
    enable_experience_write: bool = True,
    experience_read: bool = True,
) -> None:
    policy = policy or ReplayPolicy()
    cash = float(cash_ref["cash"])
    memory_interventions = memory_interventions if memory_interventions is not None else []
    deployment_candidates: list[dict[str, Any]] = []
    candidate_pool_size = max(
        1,
        int(deployment_rank_cap),
        construction_candidate_pool_size(ranking_mode),
    )
    if policy.constructive_small_probe or policy.allow_probe_allowed_invalid or policy.allow_validate_first_gate:
        candidate_pool_size = max(candidate_pool_size, len(top_candidates))
    for entry_rank, candidate in enumerate(
        top_candidates[:candidate_pool_size],
        start=1,
    ):
        if enforce_forbidden_decision_fields:
            _assert_forbidden_decision_fields("sizing", candidate)
        candidate_decision = str(candidate.get("decision") or "").lower()
        candidate_entry_state = str(candidate.get("entry_state") or "").upper()
        candidate_event_gate = str(candidate.get("event_gate") or "").lower()
        candidate_flow_gate = str(candidate.get("flow_gate") or "").lower()
        allow_constructive_probe = (
            policy.constructive_small_probe
            and candidate_decision in {"watch", "validate_first"}
            and candidate_entry_state == "CONSTRUCTIVE"
            and candidate_event_gate == "validate_first"
        )
        allow_probe_allowed_invalid = (
            policy.allow_probe_allowed_invalid
            and candidate_entry_state == "INVALID"
            and candidate_flow_gate == "probe_allowed"
        )
        allow_validate_first_gate = (
            policy.allow_validate_first_gate
            and candidate_decision == "avoid"
            and candidate_event_gate == "validate_first"
            and candidate_entry_state in {"CONSTRUCTIVE", "CONFIRMED"}
        )
        if (
            candidate["ticker"] in positions
            or (
                candidate_decision not in {"buy_probe", "watch", "validate_first"}
                and not allow_constructive_probe
                and not allow_probe_allowed_invalid
                and not allow_validate_first_gate
            )
        ):
            continue
        if enforce_forbidden_decision_fields:
            _assert_forbidden_decision_fields("deployment", candidate)
        candidate_with_rank = {**candidate, "entry_rank": entry_rank}
        point = _next_point(price_series.get(candidate["ticker"], []), day)
        if point is None:
            continue
        world_memory_snapshot = (world_memory_by_ticker or {}).get(candidate["ticker"], {})
        raw_memory_gate = _ticker_failure_memory_gate(
            ticker=candidate["ticker"],
            day=day,
            memory=ticker_memory[candidate["ticker"]],
            candidate=candidate_with_rank,
            price_series=price_series,
            benchmark_series=benchmark_series,
            strict_block=strict_failure_memory_block,
            world_memory=world_memory_snapshot,
            failure_memory_strategy=failure_memory_strategy,
            experience_patterns=experience_patterns or {},
            experience_read=experience_read,
            enable_world_model_memory=enable_world_model_memory,
            enforce_forbidden_decision_fields=enforce_forbidden_decision_fields,
            world_snapshot=world_snapshot,
        )
        memory_gate = _effective_memory_gate(
            ticker=candidate["ticker"],
            raw_gate=raw_memory_gate,
            enabled=enable_failure_memory,
            shadow_only=failure_memory_shadow,
        )
        adjusted_score = memory_gate.get("final_score")
        if adjusted_score is None:
            adjusted_score = round(
                float(candidate_with_rank.get("ranking_score") or candidate_with_rank.get("score") or 0.0)
                + float(memory_gate.get("memory_adjustment", 0.0)),
                3,
            )
        # Determine sizing multiplier for gate-unlock paths.
        if allow_probe_allowed_invalid:
            _slot_multiplier = 0.50
            _gate_unlock_path = "probe_allowed_invalid"
        elif allow_validate_first_gate:
            _slot_multiplier = 0.75 if candidate_entry_state == "CONFIRMED" else 0.25
            _gate_unlock_path = (
                "validate_first_confirmed"
                if candidate_entry_state == "CONFIRMED"
                else "validate_first_constructive"
            )
        else:
            _slot_multiplier = 1.0
            _gate_unlock_path = None
        deployment_candidates.append({
            "entry_rank": entry_rank,
            "candidate": candidate_with_rank,
            "raw_memory_gate": raw_memory_gate,
            "memory_gate": memory_gate,
            "final_score": adjusted_score,
            "memory_context": raw_memory_gate.get("memory_context"),
            "world_memory_snapshot": world_memory_snapshot,
            "point": point,
            "slot_multiplier": _slot_multiplier,
            "gate_unlock_path": _gate_unlock_path,
        })
    deployment_candidates.sort(
        key=lambda row: (
            float(row["final_score"]),
            float(row["candidate"].get("ranking_score") or row["candidate"].get("score") or 0.0),
        ),
        reverse=True,
    )
    for memory_rank, ranked_candidate in enumerate(deployment_candidates, start=1):
        candidate = ranked_candidate["candidate"]
        entry_rank = ranked_candidate["entry_rank"]
        raw_memory_gate = ranked_candidate["raw_memory_gate"]
        memory_gate = ranked_candidate["memory_gate"]
        final_score = ranked_candidate["final_score"]
        memory_context = ranked_candidate["memory_context"]
        world_memory_snapshot = ranked_candidate["world_memory_snapshot"]
        ticker = candidate["ticker"]
        point = ranked_candidate["point"]
        if ticker in positions:
            continue
        if enable_failure_memory:
            memory_interventions.append({
                "ticker": ticker,
                "raw_rank": entry_rank,
                "memory_rank": memory_rank,
                "raw_score": _round_optional(candidate.get("ranking_score")),
                "memory_adjustment": memory_gate.get("memory_adjustment"),
                "memory_action": memory_gate.get("memory_action"),
                "would_block": memory_gate.get("memory_would_block", False),
                "memory_state": memory_gate.get("memory_state"),
                "memory_reason": memory_gate.get("reason"),
                "context_key": (memory_context or {}).get("context_key"),
                "memory_adjusted_score": final_score,
                "future_5d_alpha": None,
                "future_10d_alpha": None,
                "future_20d_alpha": None,
                "entry_date": point.day.isoformat(),
                "would_have_entry_date": point.day.isoformat(),
                "would_have_entry_price": round(point.open, 4),
                "entry_rank_bucket": (memory_context or {}).get("entry_rank_bucket"),
                "entry_quality_bucket": (memory_context or {}).get("entry_quality_bucket"),
                "extension_bucket": (memory_context or {}).get("extension_bucket"),
                "thesis": candidate.get("thesis"),
                "grade": candidate.get("grade"),
                "regime": world_snapshot.get("market_regime"),
            })

    for ticker, pos in list(positions.items()):
        current = _point_on_or_before(price_series.get(ticker, []), day)
        if current is None:
            continue
        exit_decision = _portfolio_exit_decision(
            ticker=ticker,
            position=pos,
            current_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            news_by_ticker=news_by_ticker,
            exit_engine=exit_engine,
            exit_mode=exit_mode,
            catastrophic_stop_pct=catastrophic_stop_pct,
            world_snapshot=world_snapshot,
            hard_stop_shakeout_guard=hard_stop_shakeout_guard,
        )
        if (
            exit_decision
            and exit_decision.get("trigger") == "shakeout_watch"
            and exit_decision.get("shakeout_event")
        ):
            shakeout_events.append(exit_decision["shakeout_event"])
        if exit_decision and exit_decision["decision"] in {"sell", "time_exit"}:
            ret = _return(pos.entry_price, current.close)
            proceeds = pos.shares * current.close
            cash += proceeds
            bench_entry = _point_on_or_before(benchmark_series, pos.entry_date)
            bench_exit = _point_on_or_before(benchmark_series, day)
            bench_ret = (
                _return(bench_entry.close, bench_exit.close)
                if bench_entry and bench_exit
                else 0.0
            )
            alpha = ret - bench_ret
            trigger = str(exit_decision.get("trigger") or "unknown")
            entry_value = pos.shares * pos.entry_price
            pnl = proceeds - entry_value
            if pos.failure_memory_analysis_id is not None and world_model_store is not None:
                _log_failure_memory_realized_outcome(
                    world_model_store=world_model_store,
                    analysis_id=pos.failure_memory_analysis_id,
                    day=day,
                    ticker=ticker,
                    entry_date=pos.entry_date,
                    entry_price=pos.entry_price,
                    exit_price=current.close,
                    bench_entry=bench_entry.close if bench_entry else None,
                    bench_exit=bench_exit.close if bench_exit else None,
                    exit_trigger=trigger,
                )
            trades.append({
                "ticker": ticker,
                "checkpoint_date": pos.entry_date.isoformat(),
                "entry_date": pos.entry_date.isoformat(),
                "exit_date": day.isoformat(),
                "entry_price": round(pos.entry_price, 4),
                "exit_price": round(current.close, 4),
                "entry_value": round(entry_value, 2),
                "exit_value": round(proceeds, 2),
                "pnl": round(pnl, 2),
                "pnl_contribution_pct": round(pnl / initial_cash, 6),
                "return": round(ret, 6),
                "benchmark_return": round(bench_ret, 6),
                "alpha": round(alpha, 6),
                "alpha_pct": round(alpha * 100.0, 4),
                "exit_trigger": trigger,
                "exit_reason": exit_decision.get("reason"),
                "holding_days": (exit_decision.get("evidence") or {}).get("holding_days"),
                "thesis": pos.thesis,
                "entry_rank": pos.entry_rank,
                "entry_reason": pos.entry_reason,
                "return_pct": round(ret * 100.0, 4),
                "portfolio_contribution_pct": round(pnl / initial_cash, 6),
            })
            ticker_memory[ticker]["stop_count"] += int(trigger == "hard_stop")
            ticker_memory[ticker]["alpha_values"].append(alpha)
            ticker_memory[ticker]["return_values"].append(ret)
            ticker_memory[ticker]["last_exit_date"] = day.isoformat()
            if trigger == "hard_stop":
                ticker_memory[ticker]["last_stop_date"] = day.isoformat()
                ticker_memory[ticker]["thesis_failures"][pos.thesis] += 1
                ticker_memory[ticker]["setup_failures"][
                    _memory_setup_key(pos.event_type, pos.entry_state)
                ] += 1
            del positions[ticker]

    portfolio_value = cash + _positions_value(positions, price_series, day)
    max_exposure = _resolve_total_exposure_pct(
        world_snapshot,
        enable_regime_calibration,
        policy.max_total_exposure_pct,
    )
    current_exposure = _positions_value(positions, price_series, day)
    remaining_budget_total = max(0.0, portfolio_value * max_exposure - current_exposure)
    baseline_slot_amount = min(cash, portfolio_value * max_position_pct, remaining_budget_total)
    replay_construction = build_active_portfolio_construction(
        opportunities=[
            {
                "ticker": row["candidate"]["ticker"],
                "decision": (
                    "validate_entry"
                    if (
                        policy.constructive_small_probe
                        and str(row["candidate"].get("decision") or "").lower() in {"watch", "validate_first"}
                        and str(row["candidate"].get("entry_state") or "").upper() == "CONSTRUCTIVE"
                        and str(row["candidate"].get("event_gate") or "").lower() == "validate_first"
                    )
                    else "probe_entry"
                ),
                "active_capital_status": (
                    "validate_first"
                    if (
                        policy.constructive_small_probe
                        and str(row["candidate"].get("decision") or "").lower() in {"watch", "validate_first"}
                        and str(row["candidate"].get("entry_state") or "").upper() == "CONSTRUCTIVE"
                        and str(row["candidate"].get("event_gate") or "").lower() == "validate_first"
                    )
                    else "probe"
                ),
                "entry_state": row["candidate"].get("entry_state"),
                "event_gate": row["candidate"].get("event_gate"),
                "final_ranking_score": row["final_score"],
                "gate_unlock_path": row.get("gate_unlock_path"),
                "probe_amount": round(baseline_slot_amount * row.get("slot_multiplier", 1.0), 2),
                "amount": round(baseline_slot_amount * row.get("slot_multiplier", 1.0), 2),
            }
            for row in deployment_candidates
        ],
        cash_available=min(cash, remaining_budget_total),
        ranking_mode=ranking_mode,
        risk_profile=_deployment_risk_profile(max_position_pct),
        constructive_small_probe=policy.constructive_small_probe,
        constructive_probe_multiplier=policy.constructive_probe_multiplier,
        constructive_probe_cap=3,
    )
    construction_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in replay_construction.get("opportunities", [])
    }
    for ranked_candidate in deployment_candidates:
        candidate = ranked_candidate["candidate"]
        if enforce_forbidden_decision_fields:
            _assert_forbidden_decision_fields("execution", candidate)
        entry_rank = ranked_candidate["entry_rank"]
        raw_memory_gate = ranked_candidate["raw_memory_gate"]
        memory_gate = ranked_candidate["memory_gate"]
        final_score = ranked_candidate["final_score"]
        memory_context = ranked_candidate["memory_context"]
        world_memory_snapshot = ranked_candidate["world_memory_snapshot"]
        ticker = candidate["ticker"]
        if ticker in positions:
            continue
        construction_row = construction_by_ticker.get(ticker, {})
        construction_meta = (
            construction_row.get("portfolio_construction")
            if isinstance(construction_row.get("portfolio_construction"), dict)
            else {}
        )
        if enforce_forbidden_decision_fields:
            _assert_forbidden_decision_fields("portfolio_construction", construction_row)
        construction_target = float(construction_row.get("construction_target_amount") or 0.0)
        if not bool(construction_meta.get("selected")) or construction_target <= 0.0:
            continue
        point = _next_point(price_series.get(ticker, []), day)
        if point is None:
            continue
        if cash <= 0:
            break
        current_exposure = _positions_value(positions, price_series, day)
        remaining_budget = max(0.0, portfolio_value * max_exposure - current_exposure)
        baseline_amount = min(cash, construction_target, remaining_budget)
        if baseline_amount <= 0:
            break
        risk_gate = _risk_off_entry_gate(
            candidate=candidate,
            world_snapshot=world_snapshot,
            enabled=risk_off_entry_filter,
            downsize_multiplier=risk_off_downsize_multiplier,
            weak_threshold=risk_off_weak_threshold,
            allow_weak_multiplier=risk_off_allow_weak_multiplier,
        )
        if not risk_gate["deployment_allowed"]:
            blocked_deployments.append({
                "date": day.isoformat(),
                "ticker": ticker,
                "would_have_entry_date": point.day.isoformat(),
                "would_have_entry_price": round(point.open, 4),
                "would_have_amount": round(baseline_amount, 2),
                "reason": risk_gate["reason"],
                "risk_off_state": risk_gate["state"],
                "risk_off_action": risk_gate.get("risk_off_action", "block"),
                "risk_off_features": risk_gate["features"],
                "risk_off_max_size_multiplier": risk_gate["max_size_multiplier"],
                "score": candidate["score"],
                "grade": candidate["grade"],
                "thesis": candidate["thesis"],
                "memory_context": memory_context,
                "construction_lane": construction_meta.get("lane"),
            })
            continue
        if enable_failure_memory and memory_gate.get("memory_would_block") and not memory_gate["deployment_allowed"]:
            memory_record = _log_failure_memory_case(
                world_model_store=world_model_store,
                as_of=day,
                ticker=ticker,
                candidate=candidate,
                memory_gate=memory_gate,
                memory_context=memory_context,
                world_memory=world_memory_snapshot,
                price_series=price_series,
                benchmark_series=benchmark_series,
                entry_day=point.day,
                stage="blocked_by_failure_memory",
                signal=raw_memory_gate["memory_action"],
            )
            blocked_deployments.append({
                "date": day.isoformat(),
                "ticker": ticker,
                "would_have_entry_date": point.day.isoformat(),
                "would_have_entry_price": round(point.open, 4),
                "would_have_amount": round(baseline_amount, 2),
                "reason": memory_gate["reason"],
                "memory_state": memory_gate["memory_state"],
                "memory_action": memory_gate["memory_action"],
                "memory_would_block": memory_gate.get("memory_would_block", False),
                "memory_features": memory_gate.get("features"),
                "memory_analysis_id": memory_record.get("analysis_id"),
                "memory_outcome_alpha_20d": memory_record.get("future_alpha_20d"),
                "memory_adjusted_score": final_score,
                "memory_adjustment": memory_gate.get("memory_adjustment"),
                "failure_score": memory_gate.get("failure_score"),
                "survivor_score": memory_gate.get("survivor_score"),
                "memory_context": memory_context,
                "risk_off_state": risk_gate["state"],
                "risk_off_action": risk_gate.get("risk_off_action", "allow"),
                "risk_off_features": risk_gate["features"],
                "risk_off_max_size_multiplier": risk_gate["max_size_multiplier"],
                "score": candidate["score"],
                "grade": candidate["grade"],
                "thesis": candidate["thesis"],
                "final_score": final_score,
                "construction_lane": construction_meta.get("lane"),
            })
            continue
        risk_off_adjustment_row: dict[str, Any] | None = None
        if risk_gate["max_size_multiplier"] < 1.0:
            risk_off_adjustment_row = {
                "date": day.isoformat(),
                "ticker": ticker,
                "would_have_entry_date": point.day.isoformat(),
                "would_have_entry_price": round(point.open, 4),
                "would_have_amount": round(baseline_amount, 2),
                "risk_off_state": risk_gate["state"],
                "risk_off_action": risk_gate.get("risk_off_action", "downsize"),
                "risk_off_reason": risk_gate["reason"],
                "risk_off_multiplier": risk_gate["max_size_multiplier"],
                "score": candidate["score"],
                "grade": candidate["grade"],
                "thesis": candidate["thesis"],
                "construction_lane": construction_meta.get("lane"),
            }
            risk_off_sizing_adjustments.append(risk_off_adjustment_row)
        amount = min(
            cash,
            baseline_amount
            * memory_gate["max_size_multiplier"]
            * risk_gate["max_size_multiplier"],
            remaining_budget,
        )
        if amount <= 0:
            continue
        if risk_off_adjustment_row is not None:
            risk_off_adjustment_row["deployed_amount"] = round(amount, 2)
            risk_off_adjustment_row["memory_multiplier"] = memory_gate["max_size_multiplier"]
            risk_off_adjustment_row["combined_multiplier"] = (
                risk_gate["max_size_multiplier"] * memory_gate["max_size_multiplier"]
            )
        shares = amount / point.open
        cash -= amount
        agent_replay = candidate.get("agent_replay") or {}
        event_gate = agent_replay.get("event_gate") or {}
        memory_record = _log_failure_memory_case(
            world_model_store=world_model_store,
            as_of=day,
            ticker=ticker,
            candidate=candidate,
            memory_gate=memory_gate,
            memory_context=memory_context,
            world_memory=world_memory_snapshot,
            price_series=price_series,
            benchmark_series=benchmark_series,
            entry_day=point.day,
            stage="deployed",
            signal=raw_memory_gate["memory_action"],
        )
        positions[ticker] = ReplayPosition(
            ticker=ticker,
            shares=shares,
            entry_price=point.open,
            entry_date=point.day,
            thesis=candidate["thesis"],
            event_type=str(event_gate.get("event_type") or "market_chatter"),
            news_quality=str(event_gate.get("news_quality") or "unknown"),
            entry_state=str(candidate.get("entry_state") or "PROBE"),
            entry_rank=entry_rank,
            entry_reason=_entry_reasons(
                candidate,
                memory_gate,
                world_snapshot,
                risk_off_gate=risk_gate,
            ),
            entry_grade=str(candidate.get("grade") or "unknown"),
            entry_score=float(candidate.get("score") or 0.0),
            flow_gate=str(candidate.get("flow_gate") or "unknown"),
            event_gate=str(candidate.get("event_gate") or "unknown"),
            failure_memory_analysis_id=memory_record.get("analysis_id"),
        )
        ticker_memory[ticker]["entry_count"] += 1
        deployments.append({
            "date": day.isoformat(),
            "ticker": ticker,
            "action": "probe",
            "entry_date": point.day.isoformat(),
            "entry_price": round(point.open, 4),
            "amount": round(amount, 2),
            "size_pct": round(amount / initial_cash, 4),
            "cash_after": round(cash, 2),
            "grade": candidate["grade"],
            "score": candidate["score"],
            "entry_rank": entry_rank,
            "construction_lane": construction_meta.get("lane"),
            "construction_target_amount": round(construction_target, 2),
            "entry_reason": _entry_reasons(
                candidate,
                memory_gate,
                world_snapshot,
                risk_off_gate=risk_gate,
            ),
            "memory_state": memory_gate["memory_state"],
            "memory_action": memory_gate["memory_action"],
            "memory_would_block": memory_gate.get("memory_would_block", False),
            "max_size_multiplier": memory_gate["max_size_multiplier"],
            "risk_off_state": risk_gate["state"],
            "risk_off_action": risk_gate.get("risk_off_action", "allow"),
            "risk_off_max_size_multiplier": risk_gate["max_size_multiplier"],
            "memory_reason": memory_gate["reason"],
            "memory_features": memory_gate.get("features"),
            "memory_adjusted_score": final_score,
            "memory_adjustment": memory_gate.get("memory_adjustment"),
            "failure_score": memory_gate.get("failure_score"),
            "survivor_score": memory_gate.get("survivor_score"),
            "memory_final_score": final_score,
            "memory_context": memory_context,
            "memory_analysis_id": memory_record.get("analysis_id"),
            "memory_outcome_alpha_20d": memory_record.get("future_alpha_20d"),
            "gate_unlock_path": ranked_candidate.get("gate_unlock_path"),
            "market_regime": world_snapshot.get("market_regime"),
            "thesis": candidate["thesis"],
        })
    cash_ref["cash"] = cash
    if not deployments:
        deployments.append({"date": day.isoformat(), "action": "none", "cash_after": cash})


def _deployment_risk_profile(max_position_pct: float) -> dict[str, Any]:
    pct = max(0.0, min(1.0, float(max_position_pct)))
    monthly_deploy_pct = float(get_risk_profile().monthly_deploy_pct)
    return {
        "level": f"deployment_{int(round(pct * 100))}",
        "monthly_deploy_pct": monthly_deploy_pct,
        "max_position_pct": pct,
    }


def _log_failure_memory_case(
    *,
    world_model_store: WorldModelStore | None,
    as_of: date,
    ticker: str,
    candidate: dict[str, Any],
    memory_gate: dict[str, Any],
    world_memory: dict[str, Any],
    memory_context: dict[str, Any] | None = None,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
    entry_day: date,
    stage: str,
    signal: str,
    outcome_horizon: int = 20,
) -> dict[str, Any]:
    if world_model_store is None:
        return {}
    try:
        alpha = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=outcome_horizon,
        )
        outcome = "invalidated" if (alpha is not None and alpha < 0) else "confirmed"
        analysis_id = world_model_store.save_analysis(
            ticker=ticker,
            as_of=as_of.isoformat(),
            stage="failure_memory_gate",
            confidence=round(min(1.0, max(0.0, 1.0 - memory_gate["max_size_multiplier"])), 6),
            decision=str(signal),
            dominant_drivers=[
                f"stage:{stage}",
                f"memory_state:{memory_gate.get('memory_state', '')}",
                f"memory_action:{memory_gate.get('memory_action', '')}",
                f"risk:outcome_strategy",
            ],
            probes={
                "failure_memory": {
                    "memory_adjustment": memory_gate.get("memory_adjustment"),
                    "failure_score": memory_gate.get("failure_score"),
                    "survivor_score": memory_gate.get("survivor_score"),
                    "final_score": memory_gate.get("final_score"),
                    "memory_state": memory_gate.get("memory_state"),
                    "memory_action": memory_gate.get("memory_action"),
                    "stage": stage,
                    "context_key": (memory_context or {}).get("context_key"),
                },
                "candidate": {
                    "ticker": ticker,
                    "score": candidate.get("score"),
                    "grade": candidate.get("grade"),
                    "thesis": candidate.get("thesis"),
                    "entry_state": candidate.get("entry_state"),
                    "flow_gate": candidate.get("flow_gate"),
                    "event_gate": candidate.get("event_gate"),
                },
                "failure_memory_context": memory_context or {},
                "world_memory": {
                    "conflict_level": world_memory.get("conflict_level"),
                    "outcome_sample_20d": world_memory.get("outcome_sample_20d", 0),
                    "outcome_fail_rate_20d": world_memory.get("outcome_fail_rate_20d"),
                },
                "memory_gate_features": memory_gate.get("features"),
            },
            holding_horizon=f"{outcome_horizon}d",
            portfolio_role="active_profit",
            interpreted_event_ids=world_memory.get("top_event_ids") or [],
            evidence_strength="high" if alpha is not None and alpha > 0 else "low",
            allowed_action=memory_gate.get("memory_action", "unknown"),
        )
        if alpha is not None:
            world_model_store.save_outcome(
                analysis_id=analysis_id,
                evaluated_at=as_of.isoformat(),
                stage_then="failure_memory_gate",
                stage_now=stage,
                outcome=outcome,
                delta_price_pct=float(alpha),
                notes=f"failure-memory case logged for {stage}",
                event_judgment_correct=alpha > 0,
                pnl_if_acted=float(alpha),
                invalidator_triggered=(
                    str(memory_gate.get("memory_action", "")).lower() == "block"
                ),
            )
        return {
            "analysis_id": analysis_id,
            "future_alpha_20d": alpha,
            "outcome": outcome,
        }
    except Exception:
        return {}


def _log_failure_memory_realized_outcome(
    *,
    world_model_store: WorldModelStore,
    analysis_id: str,
    day: date,
    ticker: str,
    entry_date: date,
    entry_price: float,
    exit_price: float,
    bench_entry: float | None,
    bench_exit: float | None,
    exit_trigger: str,
) -> None:
    try:
        ret = _return(entry_price, exit_price)
        bench_ret = (
            _return(bench_entry, bench_exit)
            if bench_entry is not None and bench_exit is not None
            else 0.0
        )
        alpha = ret - bench_ret
        world_model_store.save_outcome(
            analysis_id=analysis_id,
            evaluated_at=day.isoformat(),
            stage_then="deployed",
            stage_now="realized_exit",
            outcome="confirmed" if alpha > 0 else "invalidated",
            delta_price_pct=float(alpha),
            notes=f"failure-memory realized exit by trigger={exit_trigger}",
            event_judgment_correct=alpha > 0,
            pnl_if_acted=float(_return(entry_price, exit_price)),
            invalidator_triggered=exit_trigger.lower() == "hard_stop",
        )
    except Exception:
        return


def _entry_reasons(
    candidate: dict[str, Any],
    memory_gate: dict[str, Any],
    world_snapshot: dict[str, Any],
    risk_off_gate: dict[str, Any] | None = None,
) -> list[str]:
    reasons = [
        f"ranked_score={round(float(candidate.get('score') or 0.0), 4)}",
        f"grade={candidate.get('grade')}",
        f"entry_state={candidate.get('entry_state')}",
        f"market_regime={world_snapshot.get('market_regime')}",
    ]
    flow_gate = candidate.get("flow_gate")
    if flow_gate:
        reasons.append(f"flow_gate={flow_gate}")
    event_gate = candidate.get("event_gate")
    if event_gate:
        reasons.append(f"event_gate={event_gate}")
    memory_action = memory_gate.get("memory_action")
    if memory_action:
        reasons.append(f"memory_action={memory_action}")
    risk_off_action = risk_off_gate.get("risk_off_action") if risk_off_gate else None
    if risk_off_action:
        reasons.append(f"risk_off_action={risk_off_action}")
    risk_off_multiplier = (
        risk_off_gate.get("max_size_multiplier") if risk_off_gate else None
    )
    if risk_off_multiplier is not None:
        reasons.append(f"risk_off_max_size_multiplier={risk_off_multiplier}")
    return [reason for reason in reasons if not reason.endswith("=None")]


def _world_memory_features_for_day(
    *,
    world_model_store: WorldModelStore | None,
    as_of: date,
    tickers: tuple[str, ...],
    days_back: int = 7,
) -> dict[str, dict[str, Any]]:
    if world_model_store is None or not tickers:
        return {}
    try:
        raw_events = world_model_store.get_active_events_for_tickers(
            list(tickers),
            as_of=as_of.isoformat(),
            days_back=days_back,
        )
        raw_outcomes = world_model_store.get_recent_outcomes_at_as_of(
            days=max(7, days_back * 3),
            as_of=as_of.isoformat(),
        )
    except Exception:
        return {}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in raw_events:
        affected = event.get("affected_tickers") or []
        for symbol in affected:
            ticker = str(symbol or "").upper().strip()
            if ticker:
                grouped[ticker].append(event)
    outcome_grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for outcome in raw_outcomes:
        symbol = str(outcome.get("ticker") or "").upper().strip()
        if symbol:
            outcome_grouped[symbol].append(outcome)
    out: dict[str, dict[str, Any]] = {}
    for ticker in tickers:
        out[ticker] = {
            **_summarize_world_memory_events(
                ticker=ticker,
                events=grouped.get(ticker, []),
                as_of=as_of,
            ),
            **_summarize_world_memory_outcomes(
                ticker=ticker,
                outcomes=outcome_grouped.get(ticker, []),
                as_of=as_of,
                days_back=days_back * 3,
            ),
            **_summarize_world_memory_context_profiles(
                outcomes=outcome_grouped.get(ticker, []),
            ),
        }
    return out


def _summarize_world_memory_outcomes(
    *,
    ticker: str,
    outcomes: list[dict[str, Any]],
    as_of: date,
    days_back: int,
) -> dict[str, Any]:
    symbol = ticker.upper().strip()
    start = as_of - timedelta(days=max(1, days_back))
    rows = []
    for outcome in outcomes:
        outcome_ticker = str(outcome.get("ticker") or "").upper().strip()
        if outcome_ticker != symbol:
            continue
        evaluated_at = _parse_date(str(outcome.get("evaluated_at") or ""))
        if evaluated_at is None or evaluated_at < start or evaluated_at > as_of:
            continue
        rows.append(outcome)
    if not rows:
        return {
            "outcome_sample_20d": 0,
            "outcome_fail_count_20d": 0,
            "outcome_success_count_20d": 0,
            "outcome_fail_rate_20d": None,
            "outcome_invalidator_count_20d": 0,
            "outcome_avg_alpha_20d": None,
            "outcome_best_alpha_20d": None,
            "outcome_worst_alpha_20d": None,
            "outcome_alpha_20d_recent_days": None,
        }
    alpha_values = [
        float(row.get("delta_price_pct"))
        for row in rows
        if row.get("delta_price_pct") is not None
    ]
    fail_count = sum(
        1
        for row in rows
        if str(row.get("outcome") or "").lower() in {"invalidated", "rejected"}
    )
    success_count = sum(
        1
        for row in rows
        if str(row.get("outcome") or "").lower() in {"confirmed", "accepted"}
    )
    invalidator_count = sum(
        1
        for row in rows
        if row.get("invalidator_triggered") in {"1", 1, True}
    )
    rows_sorted = sorted(
        rows,
        key=lambda r: str(r.get("evaluated_at") or ""),
        reverse=True,
    )
    return {
        "outcome_sample_20d": len(rows),
        "outcome_fail_count_20d": fail_count,
        "outcome_success_count_20d": success_count,
        "outcome_fail_rate_20d": round(fail_count / len(rows), 6),
        "outcome_invalidator_count_20d": invalidator_count,
        "outcome_avg_alpha_20d": round(statistics.mean(alpha_values), 6)
        if alpha_values
        else None,
        "outcome_best_alpha_20d": round(max(alpha_values), 6) if alpha_values else None,
        "outcome_worst_alpha_20d": round(min(alpha_values), 6) if alpha_values else None,
        "outcome_alpha_20d_recent_days": (
            (as_of - _parse_date(rows_sorted[0].get("evaluated_at"))).days
            if rows_sorted and _parse_date(rows_sorted[0].get("evaluated_at")) is not None
            else None
        ),
    }


def _summarize_world_memory_context_profiles(
    *,
    outcomes: list[dict[str, Any]],
) -> dict[str, Any]:
    profile_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for outcome in outcomes:
        context = _extract_failure_context_from_outcome(outcome)
        context_key = str(context.get("context_key") or "").strip()
        if not context_key:
            continue
        profile_rows[context_key].append(outcome)
    context_profiles: dict[str, dict[str, Any]] = {}
    for context_key, rows in profile_rows.items():
        fail_count = sum(
            1
            for row in rows
            if str(row.get("outcome") or "").lower() in {"invalidated", "rejected"}
        )
        alpha_values = [
            float(row.get("delta_price_pct"))
            for row in rows
            if row.get("delta_price_pct") is not None
        ]
        context_profiles[context_key] = {
            "sample": len(rows),
            "fail_rate": round(fail_count / len(rows), 6) if rows else None,
            "avg_alpha": round(statistics.mean(alpha_values), 6) if alpha_values else None,
            "max_alpha": round(max(alpha_values), 6) if alpha_values else None,
            "min_alpha": round(min(alpha_values), 6) if alpha_values else None,
            "latest_outcome_days_ago": None,
        }
        recent_row = sorted(rows, key=lambda r: str(r.get("evaluated_at") or ""))[-1]
        recent_at = _parse_date(recent_row.get("evaluated_at"))
        if recent_at is not None:
            context_profiles[context_key]["latest_outcome_days_ago"] = (
                (date.today() - recent_at).days
            )
    best = sorted(
        context_profiles.items(),
        key=lambda pair: (pair[1].get("avg_alpha") is None, -(pair[1].get("avg_alpha") or 0.0)),
    )[:10]
    worst = sorted(
        context_profiles.items(),
        key=lambda pair: (pair[1].get("avg_alpha") is None, pair[1].get("avg_alpha") or 0.0),
    )[:10]
    return {
        "context_profiles": context_profiles,
        "context_profile_best": [
            {"context_key": key, **value} for key, value in best
        ],
        "context_profile_worst": [
            {"context_key": key, **value} for key, value in worst
        ],
    }


def _extract_failure_context_from_outcome(row: dict[str, Any]) -> dict[str, Any]:
    raw_probes = row.get("probes")
    if raw_probes is None:
        raw_probes = row.get("probes_json")
    if isinstance(raw_probes, str):
        try:
            raw_probes = json.loads(raw_probes)
        except Exception:
            raw_probes = {}
    if not isinstance(raw_probes, dict):
        return {}
    context = raw_probes.get("failure_memory_context") or raw_probes.get("failure_context")
    if isinstance(context, dict):
        return context
    return {}


def _summarize_world_memory_events(
    *,
    ticker: str,
    events: list[dict[str, Any]],
    as_of: date,
) -> dict[str, Any]:
    if not events:
        return {
            "ticker": ticker,
            "event_count": 0,
            "active_negative_count": 0,
            "active_positive_count": 0,
            "conflict_level": "none",
            "has_high_materiality_negative": False,
            "newest_negative_days_ago": None,
            "top_event_ids": [],
            "max_negative_confidence": None,
            "conflict_score": 0.0,
        }
    negative_count = 0
    positive_count = 0
    newest_negative_days: int | None = None
    max_neg_confidence = 0.0
    max_conflict_score = 0.0
    has_high_materiality_negative = False
    top_event_ids: list[str] = []
    for event in events:
        event_id = str(event.get("id") or "").strip()
        if event_id:
            top_event_ids.append(event_id)
        direction = str(event.get("direction") or "")
        confidence = _world_event_confidence_score(event.get("confidence"))
        materiality = str(event.get("materiality_tier") or "").lower()
        if _is_negative_world_direction(direction):
            negative_count += 1
            if materiality in {"tier1", "critical", "high"}:
                has_high_materiality_negative = True
            max_conflict_score = max(
                max_conflict_score,
                confidence * _world_materiality_multiplier(materiality),
            )
            max_neg_confidence = max(max_neg_confidence, confidence)
            event_date = _parse_date(event.get("as_of"))
            if event_date is not None:
                age = (as_of - event_date).days
                newest_negative_days = age if newest_negative_days is None else min(
                    newest_negative_days,
                    age,
                )
        else:
            positive_count += 1
    if max_conflict_score >= 0.90:
        conflict_level = "high"
    elif max_conflict_score >= 0.65:
        conflict_level = "medium"
    elif max_conflict_score > 0.0:
        conflict_level = "low"
    else:
        conflict_level = "none"
    return {
        "ticker": ticker,
        "event_count": len(events),
        "active_negative_count": negative_count,
        "active_positive_count": positive_count,
        "conflict_level": conflict_level,
        "has_high_materiality_negative": has_high_materiality_negative,
        "newest_negative_days_ago": newest_negative_days,
        "top_event_ids": sorted(dict.fromkeys(top_event_ids))[:5],
        "max_negative_confidence": round(max_neg_confidence, 6),
        "conflict_score": round(max_conflict_score, 6),
    }


def _is_negative_world_direction(value: str) -> bool:
    direction = str(value or "").strip().lower().replace(" ", "_")
    return (
        direction in {
            "negative",
            "down",
            "bearish",
            "loss",
            "negative_impact",
            "risk",
            "decelerating",
        }
        or direction.startswith("down_")
        or direction.startswith("neg_")
    )


def _world_event_confidence_score(value: Any) -> float:
    if isinstance(value, (int, float)):
        return max(0.0, min(1.0, float(value)))
    normalized = str(value or "").strip().lower()
    return {
        "very_low": 0.15,
        "low": 0.30,
        "medium": 0.55,
        "high": 0.80,
        "critical": 0.95,
        "very_high": 0.95,
    }.get(normalized, 0.5)


def _world_materiality_multiplier(value: str) -> float:
    materiality = str(value or "").strip().lower()
    if materiality in {"tier1", "critical", "high"}:
        return 1.1
    if materiality in {"tier2", "medium"}:
        return 0.9
    if materiality in {"tier3", "low"}:
        return 0.7
    return 0.6


def _risk_off_entry_gate(
    *,
    candidate: dict[str, Any],
    world_snapshot: dict[str, Any],
    enabled: bool,
    downsize_multiplier: float = 0.55,
    weak_threshold: float = 0.45,
    allow_weak_multiplier: float = 0.35,
) -> dict[str, Any]:
    regime = world_snapshot.get("market_regime")
    if not enabled or regime != RISK_OFF:
        return {
            "deployment_allowed": True,
            "risk_off_action": "allow",
            "state": "risk_gate_pass",
            "reason": "Risk-off entry filter inactive or regime is not Risk Off.",
            "max_size_multiplier": 1.0,
            "features": {"market_regime": regime},
        }
    grade = str(candidate.get("grade") or "").upper()
    entry_state = str(candidate.get("entry_state") or "").upper()
    flow_gate = str(candidate.get("flow_gate") or "").lower()
    event_gate = str(candidate.get("event_gate") or "").lower()
    strong_setup = (
        grade == "S"
        or entry_state in {"SCALE", "SCALE_ALLOWED"}
        or flow_gate in {"scale_allowed", "strong"}
        or event_gate in {"scale_allowed", "strong"}
    )
    if strong_setup:
        return {
            "deployment_allowed": True,
            "risk_off_action": "allow",
            "state": "risk_off_survivor",
            "reason": "Risk Off allowed full because setup has S/SCALE/strong-flow alignment.",
            "max_size_multiplier": 1.0,
            "features": {
                "market_regime": regime,
                "grade": grade,
                "entry_state": entry_state,
                "flow_gate": flow_gate,
                "event_gate": event_gate,
            },
        }
    size_multiplier = max(0.0, min(2.0, float(downsize_multiplier)))
    weak_threshold = max(0.0, min(1.0, float(weak_threshold)))
    quality_score = _risk_off_entry_quality(
        grade=grade,
        entry_state=entry_state,
        flow_gate=flow_gate,
        event_gate=event_gate,
    )
    if (
        grade in {"A", "B", "C"}
        or entry_state in {"CONFIRMED", "CONSTRUCTIVE", "MONITOR"}
        or flow_gate in {"validate_first", "probe_allowed", "likely"}
        or event_gate in {"validate_first", "probe_allowed", "likely"}
    ) and quality_score >= weak_threshold:
        return {
            "deployment_allowed": True,
            "risk_off_action": "downsize",
            "state": "risk_off_entry_downsize",
            "reason": "Risk Off is open: weak-to-moderate setup receives a sizing haircut.",
            "max_size_multiplier": size_multiplier,
            "features": {
                "market_regime": regime,
                "grade": grade,
                "entry_state": entry_state,
                "flow_gate": flow_gate,
                "event_gate": event_gate,
                "size_multiplier": size_multiplier,
                "risk_off_weak_threshold": weak_threshold,
                "risk_off_quality_score": quality_score,
            },
        }
    return {
        "deployment_allowed": True,
        "risk_off_action": "allow",
        "state": "risk_off_entry_allow_weak",
        "reason": "Risk Off entry filter allows weak setup with minimum capital allocation.",
        "max_size_multiplier": max(0.0, min(2.0, allow_weak_multiplier)),
        "features": {
            "market_regime": regime,
            "grade": grade,
            "entry_state": entry_state,
            "flow_gate": flow_gate,
            "event_gate": event_gate,
            "risk_off_weak_threshold": weak_threshold,
            "risk_off_allow_weak_multiplier": allow_weak_multiplier,
            "risk_off_quality_score": quality_score,
        },
    }


def _risk_off_entry_quality(
    grade: str,
    entry_state: str,
    flow_gate: str,
    event_gate: str,
) -> float:
    # Composite quality is intentionally weighted to avoid one strong signal
    # fully dominating the final score. This keeps the weak-threshold meaningful.
    grade_quality = {"S": 1.0, "A": 0.85, "B": 0.70, "C": 0.55}.get(grade, 0.25)
    state_quality = {
        "SCALE": 1.0,
        "SCALE_ALLOWED": 1.0,
        "CONFIRMED": 0.80,
        "CONSTRUCTIVE": 0.75,
        "MONITOR": 0.70,
        "PROBE": 0.45,
    }.get(entry_state, 0.25)
    gate_quality = {
        "scale_allowed": 1.0,
        "strong": 1.0,
        "probe_allowed": 0.68,
        "likely": 0.62,
        "validate_first": 0.50,
        "watch": 0.35,
        "blocked": 0.20,
    }
    flow_quality = gate_quality.get(flow_gate, 0.25)
    event_quality = gate_quality.get(event_gate, 0.25)
    return (
        0.40 * grade_quality
        + 0.30 * state_quality
        + 0.15 * flow_quality
        + 0.15 * event_quality
    )


def _regime_accuracy(
    world_snapshots: list[dict[str, Any]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for snap in world_snapshots:
        day = date.fromisoformat(snap["date"])
        future = _future_return(benchmark_series, day, 10)
        if future is None:
            continue
        regime = snap["market_regime"]
        hit = (
            future < 0
            if regime == RISK_OFF
            else future > 0
            if regime == RISK_ON
            else abs(future) < 0.02
        )
        rows.append({"regime": regime, "future_10d_qqq_return": future, "hit": hit})
    return _hit_table(rows, "regime", "future_10d_qqq_return")


def _portfolio_exit_decision(
    *,
    ticker: str,
    position: ReplayPosition,
    current_day: date,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
    news_by_ticker: dict[str, list[dict[str, Any]]],
    exit_engine: ExitEngine,
    exit_mode: str,
    catastrophic_stop_pct: float,
    world_snapshot: dict[str, Any],
    hard_stop_shakeout_guard: bool,
) -> dict[str, Any] | None:
    series = price_series.get(ticker, [])
    price_path = [
        _price_point_row(point)
        for point in series
        if position.entry_date <= point.day <= current_day
    ]
    if not price_path:
        return None
    if exit_mode == "catastrophic_hold":
        return _catastrophic_hold_exit_decision(
            position=position,
            price_path=price_path,
            catastrophic_stop_pct=catastrophic_stop_pct,
        )
    benchmark_path = [
        _price_point_row(point)
        for point in benchmark_series
        if position.entry_date <= point.day <= current_day
    ]
    events = []
    for event in news_by_ticker.get(ticker, []):
        published = str(event.get("published_at") or "")[:10]
        if not published:
            continue
        try:
            event_day = date.fromisoformat(published)
        except ValueError:
            continue
        if not (position.entry_date < event_day <= current_day):
            continue
        item = dict(event)
        item["news_quality"] = _news_quality(item)
        events.append(item)
    decision = exit_engine.evaluate(
        ExitPosition(
            ticker=ticker,
            entry_date=position.entry_date,
            entry_price=position.entry_price,
            event_type=position.event_type,
            news_quality=position.news_quality,
            entry_state=position.entry_state,
            position_role="active_profit",
            max_holding_days=60,
        ),
        price_path=price_path,
        benchmark_path=benchmark_path,
        events=events,
        existing_stop=position.existing_stop,
        profit_protection_taken=position.profit_protection_taken,
    )
    if (
        hard_stop_shakeout_guard
        and decision.trigger == "hard_stop"
        and not position.shakeout_watch_used
    ):
        classifier = _hard_stop_shakeout_classifier(
            position=position,
            decision=decision.to_dict(),
            world_snapshot=world_snapshot,
        )
        if classifier["predicted_shakeout"]:
            position.shakeout_watch_used = True
            current_stop = decision.new_stop or position.existing_stop
            if current_stop is not None:
                position.existing_stop = min(
                    current_stop,
                    position.entry_price * 0.80,
                )
            return {
                "ticker": ticker,
                "decision": "hold",
                "size_pct": 0.0,
                "trigger": "shakeout_watch",
                "reason": "Hard stop classified as potential shakeout; skip first stop once.",
                "new_stop": position.existing_stop,
                "evidence": decision.evidence,
                "shakeout_event": {
                    "ticker": ticker,
                    "date": current_day.isoformat(),
                    "entry_date": position.entry_date.isoformat(),
                    "entry_rank": position.entry_rank,
                    "entry_grade": position.entry_grade,
                    "entry_score": round(position.entry_score, 4),
                    "classifier": classifier,
                    "original_exit_reason": decision.reason,
                    "original_stop": decision.new_stop,
                },
            }
    if decision.new_stop is not None:
        position.existing_stop = decision.new_stop
    if decision.trigger == "profit_protection":
        position.profit_protection_taken = True
    return decision.to_dict()


def _hard_stop_shakeout_classifier(
    *,
    position: ReplayPosition,
    decision: dict[str, Any],
    world_snapshot: dict[str, Any],
) -> dict[str, Any]:
    evidence = decision.get("evidence") or {}
    current_return = float(evidence.get("current_return") or 0.0)
    peak_return = float(evidence.get("peak_return") or 0.0)
    benchmark_5d = evidence.get("benchmark_5d_return")
    benchmark_5d = float(benchmark_5d) if benchmark_5d is not None else None
    current_regime = world_snapshot.get("market_regime")
    components = _shakeout_score_components(
        position=position,
        current_regime=current_regime,
    )
    score = sum(int(row["points"]) for row in components.values())
    reasons = [
        f"{name}:{row['label']}={row['points']}"
        for name, row in components.items()
        if int(row["points"]) > 0
    ]
    benchmark_failing = benchmark_5d is not None and benchmark_5d <= -0.03
    deep_loss = current_return < -0.18
    if benchmark_failing:
        reasons.append("benchmark_failure_penalty")
    else:
        reasons.append("benchmark_not_failing")
    if peak_return > 0.03:
        reasons.append("prior_positive_mfe")
    if deep_loss:
        reasons.append("deep_loss_penalty")
    high_mfe_shakeout = (
        score >= 70
        and peak_return >= 0.10
        and -0.14 <= current_return < 0.0
        and not benchmark_failing
        and not deep_loss
    )
    risk_on_s_grade_shakeout = (
        position.entry_grade.upper() == "S"
        and current_regime == RISK_ON
        and -0.16 <= current_return < 0.0
        and score >= 75
        and not benchmark_failing
    )
    predicted = high_mfe_shakeout or risk_on_s_grade_shakeout
    return {
        "shakeout_score": score,
        "predicted_shakeout": predicted,
        "reasons": reasons,
        "classifier_rule": (
            "high_mfe_shakeout" if high_mfe_shakeout
            else "risk_on_s_grade_shakeout" if risk_on_s_grade_shakeout
            else "no_shakeout"
        ),
        "features": {
            "entry_rank": position.entry_rank,
            "entry_grade": position.entry_grade,
            "entry_state": position.entry_state,
            "entry_score": round(position.entry_score, 4),
            "current_regime": current_regime,
            "current_return": round(current_return, 6),
            "peak_return": round(peak_return, 6),
            "benchmark_5d_return": _round_optional(benchmark_5d),
            "flow_gate": position.flow_gate,
            "event_gate": position.event_gate,
        },
        "score_components": components,
    }


def _shakeout_score_components(
    *,
    position: ReplayPosition,
    current_regime: str | None,
) -> dict[str, dict[str, Any]]:
    return {
        "sector_flow": _shakeout_component(
            _gate_points(position.flow_gate, high=20, mid=12, low=4),
            _gate_label(position.flow_gate),
            "Sector/theme flow proxy from the entry flow gate.",
        ),
        "industry_rs": _shakeout_component(
            _grade_points(position.entry_grade, high=20, mid=14, low=6),
            str(position.entry_grade or "unknown"),
            "Industry/peer RS proxy from the opportunity grade.",
        ),
        "relative_strength": _shakeout_component(
            _entry_state_points(position.entry_state, high=20, mid=12, low=4),
            str(position.entry_state or "unknown"),
            "Ticker relative strength proxy from the entry state.",
        ),
        "regime": _shakeout_component(
            15 if current_regime == RISK_ON else 10 if current_regime == NEUTRAL else 0,
            str(current_regime or "unknown"),
            "Market regime at the stop event.",
        ),
        "entry_rank": _shakeout_component(
            10 if position.entry_rank == 1 else 6 if position.entry_rank <= 3 else 2,
            f"rank_{position.entry_rank}",
            "Original opportunity rank.",
        ),
        "flow_quality": _shakeout_component(
            _gate_points(position.event_gate, high=15, mid=12, low=3),
            _gate_label(position.event_gate),
            "Event/flow quality gate at entry.",
        ),
    }


def _shakeout_component(points: int, label: str, rationale: str) -> dict[str, Any]:
    return {
        "points": max(0, min(100, int(points))),
        "label": label,
        "rationale": rationale,
    }


def _gate_points(value: str, *, high: int, mid: int, low: int) -> int:
    gate = str(value or "").lower()
    if gate in {"scale_allowed", "strong"}:
        return high
    if gate == "probe_allowed":
        return mid
    if gate in {"validate_first", "watch"}:
        return low
    return 0


def _grade_points(value: str, *, high: int, mid: int, low: int) -> int:
    grade = str(value or "").upper()
    if grade == "S":
        return high
    if grade == "A":
        return mid
    if grade == "B":
        return low
    return 0


def _entry_state_points(value: str, *, high: int, mid: int, low: int) -> int:
    state = str(value or "").upper()
    if state in {"SCALE", "SCALE_ALLOWED"}:
        return high
    if state == "CONFIRMED":
        return mid
    if state == "PROBE":
        return low
    return 0


def _gate_label(value: str) -> str:
    return str(value or "unknown").lower()


def _catastrophic_hold_exit_decision(
    *,
    position: ReplayPosition,
    price_path: list[dict[str, Any]],
    catastrophic_stop_pct: float,
) -> dict[str, Any]:
    current = float(price_path[-1]["close"])
    entry = float(position.entry_price)
    holding_days = len(price_path) - 1
    stop = entry * (1.0 - max(0.01, float(catastrophic_stop_pct)))
    peak = max(float(row["close"]) for row in price_path)
    evidence = {
        "entry_price": round(entry, 4),
        "current_price": round(current, 4),
        "peak_price": round(peak, 4),
        "current_return": round(_return(entry, current), 6),
        "peak_return": round(_return(entry, peak), 6),
        "holding_days": holding_days,
        "initial_stop": round(stop, 4),
        "max_favorable_excursion": round(max(0.0, _return(entry, peak)), 6),
        "max_adverse_excursion": round(
            min(_return(entry, float(row["close"])) for row in price_path),
            6,
        ),
        "exit_mode": "catastrophic_hold",
    }
    if current <= stop:
        return {
            "ticker": position.ticker,
            "decision": "sell",
            "size_pct": 1.0,
            "trigger": "catastrophic_stop",
            "reason": (
                f"Catastrophic hold stop fired: current {current:.2f} "
                f"<= stop {stop:.2f}."
            ),
            "new_stop": round(stop, 4),
            "evidence": evidence,
        }
    return {
        "ticker": position.ticker,
        "decision": "hold",
        "size_pct": 0.0,
        "trigger": "no_exit",
        "reason": "Catastrophic hold mode: no exit rule fired.",
        "new_stop": round(stop, 4),
        "evidence": evidence,
    }


def _rotation_accuracy(
    world_snapshots: list[dict[str, Any]],
    price_series: dict[str, list[PricePoint]],
) -> dict[str, Any]:
    rows = []
    for snap in world_snapshots:
        day = date.fromisoformat(snap["date"])
        strong = _style_etf(str(snap.get("strongest_sector") or ""))
        weak = _style_etf(str(snap.get("weakest_sector") or ""))
        if not strong or not weak or strong == weak:
            continue
        item = {
            "date": snap["date"],
            "rotation": f"{snap.get('weakest_sector')}->{snap.get('strongest_sector')}",
        }
        for horizon in (5, 10, 20):
            s_ret = _future_return(price_series.get(strong, []), day, horizon)
            w_ret = _future_return(price_series.get(weak, []), day, horizon)
            item[f"alpha_{horizon}d"] = (
                None if s_ret is None or w_ret is None else s_ret - w_ret
            )
        rows.append(item)
    return {
        f"{horizon}d": _mean_win([r[f"alpha_{horizon}d"] for r in rows])
        for horizon in (5, 10, 20)
    } | {"sample_size": len(rows), "examples": rows[:10]}


def _scorecard_alpha(
    rows: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[row["date"]].append(row)
    result: dict[str, Any] = {}
    for top_n in (1, 3, 5, 10):
        bucket = []
        for day_s, day_rows in by_day.items():
            day = date.fromisoformat(day_s)
            bench_ret_by_h = {
                h: _future_return(benchmark_series, day, h)
                for h in (5, 10, 20)
            }
            for row in sorted(day_rows, key=lambda r: r["score"], reverse=True)[:top_n]:
                item = {"ticker": row["ticker"], "date": day_s}
                for horizon in (5, 10, 20):
                    fut = _future_return(price_series.get(row["ticker"], []), day, horizon)
                    bench = bench_ret_by_h[horizon]
                    item[f"alpha_{horizon}d"] = (
                        None if fut is None or bench is None else fut - bench
                    )
                bucket.append(item)
        result[f"top{top_n}"] = {
            f"{horizon}d": _mean_win([r[f"alpha_{horizon}d"] for r in bucket])
            for horizon in (5, 10, 20)
        } | {"sample_size": len(bucket)}
    return result


def _ranking_quality_shadow_audit(
    rows: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[row["date"]].append(row)
    switch_rows = []
    raw_rows = []
    quality_rows = []
    for day_s, day_rows in sorted(by_day.items()):
        day = date.fromisoformat(day_s)
        raw_top = sorted(day_rows, key=lambda r: float(r.get("raw_score") or r.get("score") or 0.0), reverse=True)[0]
        quality_top = sorted(day_rows, key=lambda r: float(r.get("quality_adjusted_score") or r.get("score") or 0.0), reverse=True)[0]
        raw_alpha = _forward_alpha_from_entry(
            ticker=raw_top["ticker"],
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        )
        quality_alpha = _forward_alpha_from_entry(
            ticker=quality_top["ticker"],
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        )
        raw_item = _shadow_candidate_row(raw_top, day_s, raw_alpha)
        quality_item = _shadow_candidate_row(quality_top, day_s, quality_alpha)
        raw_rows.append(raw_item)
        quality_rows.append(quality_item)
        if raw_top["ticker"] == quality_top["ticker"]:
            continue
        delta = None if raw_alpha is None or quality_alpha is None else quality_alpha - raw_alpha
        switch_rows.append({
            "date": day_s,
            "raw_top1": raw_item,
            "quality_top1": quality_item,
            "shadow_delta_20d_alpha": _round_optional(delta),
            "classification": _shadow_switch_classification(raw_alpha, quality_alpha),
            "attribution": _shadow_switch_attribution(raw_item, quality_item, delta),
        })
    deltas = [
        float(row["shadow_delta_20d_alpha"])
        for row in switch_rows
        if row.get("shadow_delta_20d_alpha") is not None
    ]
    return {
        "day_count": len(by_day),
        "switch_count": len(switch_rows),
        "switch_rate": round(len(switch_rows) / len(by_day), 4) if by_day else None,
        "avg_shadow_delta_20d": round(statistics.mean(deltas), 6) if deltas else None,
        "positive_switch_rate": round(sum(v > 0 for v in deltas) / len(deltas), 4) if deltas else None,
        "avoided_loss_count": sum(row["classification"] == "avoided_loss" for row in switch_rows),
        "missed_winner_count": sum(row["classification"] == "missed_winner" for row in switch_rows),
        "raw_top1_profile": _top1_outcome_profile(raw_rows),
        "quality_top1_profile": _top1_outcome_profile(quality_rows),
        "raw_extension_bins": _extension_alpha_bins(raw_rows),
        "quality_extension_bins": _extension_alpha_bins(quality_rows),
        "switch_attribution": _shadow_switch_attribution_summary(switch_rows),
        "winner_loser_profile_mining": _winner_loser_profile_mining(raw_rows),
        "rotation_alignment_refinement": _rotation_alignment_refinement(raw_rows),
        "switch_examples": sorted(
            switch_rows,
            key=lambda row: row["shadow_delta_20d_alpha"]
            if row.get("shadow_delta_20d_alpha") is not None
            else 0.0,
        )[:20],
        "best_switch_examples": sorted(
            switch_rows,
            key=lambda row: row["shadow_delta_20d_alpha"]
            if row.get("shadow_delta_20d_alpha") is not None
            else 0.0,
            reverse=True,
        )[:20],
    }


def _shadow_candidate_row(
    row: dict[str, Any],
    day_s: str,
    alpha_20d: float | None,
) -> dict[str, Any]:
    return {
        "date": day_s,
        "ticker": row.get("ticker"),
        "20d_alpha": _round_optional(alpha_20d),
        "raw_score": row.get("raw_score"),
        "quality_adjusted_score": row.get("quality_adjusted_score"),
        "extension_score": row.get("extension_score"),
        "rotation_alignment_score": row.get("rotation_alignment_score"),
        "rotation_alignment": row.get("rotation_alignment"),
        "grade": row.get("grade"),
        "entry_state": row.get("entry_state"),
        "event_gate": row.get("event_gate"),
        "flow_gate": row.get("flow_gate"),
        "ranking_quality_rules": row.get("ranking_quality_rules"),
        "confidence_decomposition": row.get("confidence_decomposition"),
    }


def _shadow_switch_classification(
    raw_alpha: float | None,
    quality_alpha: float | None,
) -> str:
    if raw_alpha is None or quality_alpha is None:
        return "unknown"
    if raw_alpha < 0 <= quality_alpha:
        return "avoided_loss"
    if raw_alpha > 0 >= quality_alpha:
        return "missed_winner"
    if quality_alpha > raw_alpha:
        return "improved"
    if quality_alpha < raw_alpha:
        return "worsened"
    return "flat"


def _shadow_switch_attribution(
    raw_item: dict[str, Any],
    quality_item: dict[str, Any],
    delta: float | None,
) -> dict[str, Any]:
    return {
        "delta_direction": (
            "unknown" if delta is None
            else "improved" if delta > 0
            else "worsened" if delta < 0
            else "flat"
        ),
        "raw_extension_bin": _extension_bin(raw_item.get("extension_score")),
        "quality_extension_bin": _extension_bin(quality_item.get("extension_score")),
        "raw_rotation_bin": _rotation_bin(raw_item.get("rotation_alignment_score")),
        "quality_rotation_bin": _rotation_bin(quality_item.get("rotation_alignment_score")),
        "raw_rule_set": sorted(raw_item.get("ranking_quality_rules") or []),
        "quality_rule_set": sorted(quality_item.get("ranking_quality_rules") or []),
        "extension_delta": _round_optional(
            _numeric_delta(
                quality_item.get("extension_score"),
                raw_item.get("extension_score"),
            )
        ),
        "rotation_delta": _round_optional(
            _numeric_delta(
                quality_item.get("rotation_alignment_score"),
                raw_item.get("rotation_alignment_score"),
            )
        ),
    }


def _shadow_switch_attribution_summary(switch_rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "by_classification": _switch_group_summary(
            switch_rows,
            lambda row: str(row.get("classification") or "unknown"),
        ),
        "by_raw_extension_bin": _switch_group_summary(
            switch_rows,
            lambda row: str((row.get("attribution") or {}).get("raw_extension_bin") or "unknown"),
        ),
        "by_quality_extension_bin": _switch_group_summary(
            switch_rows,
            lambda row: str((row.get("attribution") or {}).get("quality_extension_bin") or "unknown"),
        ),
        "by_raw_rotation_bin": _switch_group_summary(
            switch_rows,
            lambda row: str((row.get("attribution") or {}).get("raw_rotation_bin") or "unknown"),
        ),
        "by_quality_rotation_bin": _switch_group_summary(
            switch_rows,
            lambda row: str((row.get("attribution") or {}).get("quality_rotation_bin") or "unknown"),
        ),
        "rule_pair_counts": _switch_rule_pair_counts(switch_rows),
    }


def _switch_group_summary(
    switch_rows: list[dict[str, Any]],
    key_fn: Any,
) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in switch_rows:
        groups[key_fn(row)].append(row)
    return {
        key: {
            "switch_count": len(bucket),
            "avg_delta_20d": _mean_optional(
                row.get("shadow_delta_20d_alpha") for row in bucket
            ),
            "positive_switch_rate": _rate(
                row.get("shadow_delta_20d_alpha") is not None
                and float(row["shadow_delta_20d_alpha"]) > 0
                for row in bucket
            ),
            "avoided_loss_count": sum(
                row.get("classification") == "avoided_loss" for row in bucket
            ),
            "missed_winner_count": sum(
                row.get("classification") == "missed_winner" for row in bucket
            ),
        }
        for key, bucket in sorted(groups.items())
    }


def _switch_rule_pair_counts(switch_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    delta_by_pair: dict[str, list[float]] = defaultdict(list)
    for row in switch_rows:
        attr = row.get("attribution") or {}
        raw_rules = ",".join(attr.get("raw_rule_set") or ["none"])
        quality_rules = ",".join(attr.get("quality_rule_set") or ["none"])
        key = f"{raw_rules}->{quality_rules}"
        counts[key] += 1
        if row.get("shadow_delta_20d_alpha") is not None:
            delta_by_pair[key].append(float(row["shadow_delta_20d_alpha"]))
    return [
        {
            "rule_pair": key,
            "switch_count": count,
            "avg_delta_20d": round(statistics.mean(delta_by_pair[key]), 6)
            if delta_by_pair[key] else None,
        }
        for key, count in counts.most_common(20)
    ]


def _extension_alpha_bins(rows: list[dict[str, Any]]) -> dict[str, Any]:
    bins: dict[str, list[dict[str, Any]]] = {
        "0_29": [],
        "30_59": [],
        "60_100": [],
    }
    for row in rows:
        score = int(row.get("extension_score") or 0)
        key = "60_100" if score >= 60 else "30_59" if score >= 30 else "0_29"
        bins[key].append(row)
    return {
        key: {
            "sample_size": len(bucket),
            "avg_20d_alpha": _mean_optional(row.get("20d_alpha") for row in bucket),
            "win_rate_20d": _rate(
                row.get("20d_alpha") is not None and float(row["20d_alpha"]) > 0
                for row in bucket
            ) if bucket else None,
            "avg_extension_score": _mean_optional(row.get("extension_score") for row in bucket),
        }
        for key, bucket in bins.items()
    }


def _extension_bin(value: Any) -> str:
    score = int(value or 0)
    if score >= 60:
        return "60_100"
    if score >= 30:
        return "30_59"
    return "0_29"


def _rotation_bin(value: Any) -> str:
    score = int(value or 0)
    if score >= 95:
        return "leader_95_100"
    if score >= 70:
        return "constructive_70_94"
    if score >= 50:
        return "neutral_50_69"
    return "lagging_0_49"


def _numeric_delta(left: Any, right: Any) -> float | None:
    if left is None or right is None:
        return None
    return float(left) - float(right)


def _winner_loser_profile_mining(rows: list[dict[str, Any]]) -> dict[str, Any]:
    winners = [
        row for row in rows
        if row.get("20d_alpha") is not None and float(row["20d_alpha"]) > 0
    ]
    losers = [
        row for row in rows
        if row.get("20d_alpha") is not None and float(row["20d_alpha"]) < 0
    ]
    return {
        "overall": _winner_loser_diagnostics(winners, losers),
        "by_extension_bin": _profile_pair_by_bucket(
            rows,
            lambda row: _extension_bin(row.get("extension_score")),
        ),
        "by_rotation_bin": _profile_pair_by_bucket(
            rows,
            lambda row: _rotation_bin(row.get("rotation_alignment_score")),
        ),
        "by_grade": _profile_pair_by_bucket(
            rows,
            lambda row: str(row.get("grade") or "unknown"),
        ),
        "by_event_gate": _profile_pair_by_bucket(
            rows,
            lambda row: str(row.get("event_gate") or "unknown"),
        ),
        "by_rule_set": _profile_pair_by_bucket(
            rows,
            lambda row: ",".join(row.get("ranking_quality_rules") or ["none"]),
        ),
    }


def _profile_pair_by_bucket(
    rows: list[dict[str, Any]],
    key_fn: Any,
) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(key_fn(row))].append(row)
    return {
        key: _top1_bucket_profile(bucket)
        for key, bucket in sorted(groups.items())
    }


def _top1_bucket_profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    winners = [
        row for row in rows
        if row.get("20d_alpha") is not None and float(row["20d_alpha"]) > 0
    ]
    losers = [
        row for row in rows
        if row.get("20d_alpha") is not None and float(row["20d_alpha"]) < 0
    ]
    values = [
        float(row["20d_alpha"])
        for row in rows
        if row.get("20d_alpha") is not None
    ]
    return {
        "sample_size": len(rows),
        "winner_count": len(winners),
        "loser_count": len(losers),
        "win_rate_20d": round(len(winners) / len(values), 4) if values else None,
        "avg_20d_alpha": round(statistics.mean(values), 6) if values else None,
        "avg_extension_score": _mean_optional(row.get("extension_score") for row in rows),
        "avg_rotation_alignment_score": _mean_optional(
            row.get("rotation_alignment_score") for row in rows
        ),
    }


def _rotation_alignment_refinement(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "loose_aligned_score_50": _rotation_threshold_profile(rows, threshold=50),
        "constructive_score_70": _rotation_threshold_profile(rows, threshold=70),
        "leader_aligned_score_95": _rotation_threshold_profile(rows, threshold=95),
        "by_rotation_state": _profile_pair_by_bucket(
            rows,
            lambda row: str((row.get("rotation_alignment") or {}).get("state") or "unknown"),
        ),
    }


def _rotation_threshold_profile(
    rows: list[dict[str, Any]],
    *,
    threshold: int,
) -> dict[str, Any]:
    aligned = [
        row for row in rows
        if int(row.get("rotation_alignment_score") or 0) >= threshold
    ]
    not_aligned = [
        row for row in rows
        if int(row.get("rotation_alignment_score") or 0) < threshold
    ]
    aligned_profile = _top1_bucket_profile(aligned)
    not_aligned_profile = _top1_bucket_profile(not_aligned)
    return {
        "threshold": threshold,
        "aligned": aligned_profile,
        "not_aligned": not_aligned_profile,
        "alpha_spread_aligned_minus_not": _round_optional(
            None
            if aligned_profile.get("avg_20d_alpha") is None
            or not_aligned_profile.get("avg_20d_alpha") is None
            else float(aligned_profile["avg_20d_alpha"])
            - float(not_aligned_profile["avg_20d_alpha"])
        ),
        "win_rate_spread_aligned_minus_not": _round_optional(
            None
            if aligned_profile.get("win_rate_20d") is None
            or not_aligned_profile.get("win_rate_20d") is None
            else float(aligned_profile["win_rate_20d"])
            - float(not_aligned_profile["win_rate_20d"])
        ),
    }


def _top1_failure_attribution(
    rows: list[dict[str, Any]],
    *,
    world_snapshots: list[dict[str, Any]],
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    return _decision_journal_style_top1_attribution(
        rows,
        world_snapshots=world_snapshots,
        price_series=price_series,
        benchmark_series=benchmark_series,
    )


def _decision_journal_style_top1_attribution(
    rows: list[dict[str, Any]],
    *,
    world_snapshots: list[dict[str, Any]],
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    world_by_day = {row["date"]: row for row in world_snapshots}
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[row["date"]].append(row)
    candidates = []
    for day_s, day_rows in sorted(by_day.items()):
        day = date.fromisoformat(day_s)
        top = sorted(day_rows, key=lambda r: r["score"], reverse=True)[0]
        alpha_20d = _forward_alpha_from_entry(
            ticker=top["ticker"],
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        )
        world = world_by_day.get(day_s) or {}
        rotation_leader = world.get("strongest_sector")
        reasons = _entry_reasons(
            top,
            {
                "memory_action": "scorecard_only",
                "memory_state": "not_deployment_audit",
            },
            world,
            risk_off_gate=None,
        )
        journal_row = _scorecard_top1_to_decision_journal_row(
            top,
            date_key=day_s,
            world=world,
            rotation_leader=rotation_leader,
            alpha_20d=alpha_20d,
            entry_reason=reasons,
        )
        candidates.append(journal_row)
    winners = [row for row in candidates if row.get("future_20d_alpha") is not None and row["future_20d_alpha"] > 0]
    losers = [row for row in candidates if row.get("future_20d_alpha") is not None and row["future_20d_alpha"] < 0]
    reason_counts = Counter(
        reason
        for row in losers
        for reason in row.get("failure_reasons") or ["unclassified_negative_alpha"]
    )
    layer_counts = Counter(
        _failure_reason_layer(reason)
        for reason, count in reason_counts.items()
        for _ in range(count)
    )
    return {
        "agent": "decision_journal_style_replay",
        "horizon": "20d",
        "rank_max": 1,
        "candidate_count": len(candidates),
        "top1_winners": sorted(winners, key=lambda row: row["20d_alpha"], reverse=True)[:50],
        "top1_losers": sorted(losers, key=lambda row: row["future_20d_alpha"])[:50],
        "top1_failure_reasons": [
            {"reason": reason, "count": count, "layer": _failure_reason_layer(reason)}
            for reason, count in reason_counts.most_common()
        ],
        "layer_failure_counts": dict(layer_counts),
        "winner_loser_diagnostics": _winner_loser_diagnostics(winners, losers),
        "all_top_ranked_candidates": candidates,
        "all_top1_candidates": candidates,
    }


def _scorecard_top1_to_decision_journal_row(
    row: dict[str, Any],
    *,
    date_key: str,
    world: dict[str, Any],
    rotation_leader: Any,
    alpha_20d: float | None,
    entry_reason: list[str],
) -> dict[str, Any]:
    decision_reason_codes = _scorecard_decision_reason_codes(row, world)
    failure_reasons = _top1_failure_reasons(row, world, alpha_20d)
    factor_values = {
        key: value
        for key, value in {
            "rotation_alignment": _rotation_score(row),
            "extension_score": _extension_score(row),
            "capital_flow_score": _to_float(row.get("capital_flow_score")),
        }.items()
        if value is not None
    }
    journal_row = {
        "journal_id": f"replay-top1:{date_key}:{row.get('ticker')}",
        "date": date_key,
        "generated_at": f"{date_key}T23:59:59+00:00",
        "ticker": row.get("ticker"),
        "rank": 1,
        "score": row.get("score"),
        "decision": row.get("decision") or "buy_probe",
        "selection_status": "selected",
        "active_capital_status": "probe",
        "confidence": _to_float((row.get("confidence_decomposition") or {}).get("final_score") or row.get("score")),
        "regime": world.get("market_regime"),
        "theme": row.get("theme") or "unknown",
        "grade": row.get("grade"),
        "entry_state": row.get("entry_state"),
        "flow_gate": row.get("flow_gate"),
        "event_gate": row.get("event_gate"),
        "extension_score": _extension_score(row),
        "rotation_alignment_score": _rotation_score(row),
        "rotation_alignment": _rotation_score(row) >= 50,
        "entry_reason": "; ".join(entry_reason),
        "decision_reason_codes": decision_reason_codes,
        "top_factors": list(row.get("top_factors") or []),
        "factor_contribution": row.get("factor_contribution") or {},
        "factor_values": factor_values,
        "future_5d_alpha": None,
        "future_10d_alpha": None,
        "future_20d_alpha": _round_optional(alpha_20d),
        "future_60d_alpha": None,
        "return_5d": None,
        "return_20d": None,
        "max_gain_20d": None,
        "max_drawdown_20d": None,
        "allowed_action_now": row.get("allowed_action_now"),
        "next_execution_window": row.get("next_execution_window"),
        "event_ids": list(row.get("event_ids") or []),
        "source": "production_workflow_replay",
        "world_model": _world_model_label(world),
        "rotation_leader": rotation_leader,
        "20d_alpha": _round_optional(alpha_20d),
        "raw_score": row.get("raw_score"),
        "ranking_score": row.get("ranking_score"),
        "quality_adjusted_score": row.get("quality_adjusted_score"),
        "chasing_penalty_bucket": row.get("chasing_penalty_bucket"),
        "extension_features": row.get("extension_features"),
        "confidence_decomposition": row.get("confidence_decomposition"),
        "ranking_quality_rules": row.get("ranking_quality_rules"),
        "failure_reasons": failure_reasons,
    }
    return journal_row


def _scorecard_decision_reason_codes(row: dict[str, Any], world: dict[str, Any]) -> list[str]:
    codes: list[str] = []
    if _rotation_score(row) < 50:
        codes.append("rotation_lagging")
    if str(row.get("event_gate") or "").lower() in {"validate_first", "blocked"}:
        codes.append("needs_validation")
    if str(row.get("flow_gate") or "").lower() not in {"probe_allowed", "scale_allowed", "strong", ""}:
        codes.append("cash_hold")
    if _extension_score(row) >= 60:
        codes.append("extended_move")
    if world.get("market_regime") == RISK_OFF:
        codes.append("risk_off_context")
    return list(dict.fromkeys(codes))


def _world_model_label(world: dict[str, Any]) -> str:
    if not world:
        return "missing_world_snapshot"
    calibration = world.get("regime_calibration") or {}
    reasons = calibration.get("reasons") or []
    strongest = world.get("strongest_sector") or "unknown_rotation"
    regime = world.get("market_regime") or "unknown_regime"
    if reasons:
        return f"{regime}; {strongest}; " + " / ".join(str(r) for r in reasons[:2])
    return f"{regime}; {strongest}; no_calibration_warning"


def _top1_failure_reasons(
    row: dict[str, Any],
    world: dict[str, Any],
    alpha_20d: float | None,
) -> list[str]:
    if alpha_20d is None or alpha_20d >= 0:
        return []
    reasons: list[str] = []
    regime = world.get("market_regime")
    entry_state = str(row.get("entry_state") or "").upper()
    grade = str(row.get("grade") or "").upper()
    event_gate = str(row.get("event_gate") or "").lower()
    flow_gate = str(row.get("flow_gate") or "").lower()
    chase = str(row.get("chasing_penalty_bucket") or "").lower()
    decision_codes = {
        str(code).strip().lower()
        for code in (row.get("decision_reason_codes") or [])
        if str(code).strip()
    }
    factor_values = row.get("factor_values") if isinstance(row.get("factor_values"), dict) else {}
    rotation = row.get("rotation_alignment") or {}
    price_features = row.get("price_features") or {}
    return_5d = float(price_features.get("return_5d") or 0.0)
    return_21d = float(price_features.get("return_21d") or 0.0)
    if regime == RISK_OFF:
        reasons.append("regime_risk_off_top1_failed")
    if (
        any(code.startswith("rotation_") for code in decision_codes)
        or "relative_strength_rejected" in decision_codes
        or _rotation_score(row) < 50
    ):
        reasons.append("rotation_leader_mismatch")
    if (
        "needs_validation" in decision_codes
        or event_gate in {"validate_first", "blocked"}
        or str(row.get("allowed_action_now") or "").lower() in {"validate_only", "plan_only"}
    ):
        reasons.append("opportunity_event_gate_warning")
    if (
        "must_not_deploy" in decision_codes
        or "cash_hold" in decision_codes
        or (
            _to_float(factor_values.get("capital_flow_score")) is not None
            and float(factor_values.get("capital_flow_score") or 0.0) < 50.0
        )
        or flow_gate not in {"probe_allowed", "scale_allowed", "strong", ""}
    ):
        reasons.append("opportunity_flow_not_confirmed")
    if (
        int(factor_values.get("extension_score") or row.get("extension_score") or 0) >= 60
        or chase.startswith("extended")
        or return_5d > 0.12
        or return_21d > 0.50
    ):
        reasons.append("opportunity_chasing_extended_move")
    if grade in {"S", "A"} and entry_state in {"CONFIRMED", "SCALE", "SCALE_ALLOWED", "PROBE", "PROBE_ENTRY"}:
        reasons.append("ranking_overtrusted_high_grade_setup")
    if not reasons:
        reasons.append("unclassified_negative_alpha")
    return reasons


def _winner_loser_diagnostics(
    winners: list[dict[str, Any]],
    losers: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "winners": _top1_outcome_profile(winners),
        "losers": _top1_outcome_profile(losers),
        "deltas_loser_minus_winner": _winner_loser_deltas(winners, losers),
    }


def _top1_outcome_profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {
            "sample_size": 0,
            "rotation_aligned_rate": None,
            "avg_extension_score": None,
            "extended_move_rate": None,
            "event_gate_warning_rate": None,
            "high_grade_rate": None,
            "avg_20d_alpha": None,
        }
    return {
        "sample_size": len(rows),
        "rotation_aligned_rate": _rate(
            _is_rotation_aligned(row)
            for row in rows
        ),
        "avg_extension_score": _mean_optional(_extension_score(row) for row in rows),
        "extended_move_rate": _rate(
            _extension_score(row) >= 60
            for row in rows
        ),
        "event_gate_warning_rate": _rate(
            (
                str(row.get("event_gate") or "").lower() in {"validate_first", "blocked"}
                or "needs_validation" in {
                    str(code).strip().lower()
                    for code in (row.get("decision_reason_codes") or [])
                    if str(code).strip()
                }
            )
            for row in rows
        ),
        "high_grade_rate": _rate(
            str(row.get("grade") or "").upper() in {"A", "S"}
            for row in rows
        ),
        "avg_20d_alpha": _mean_optional(row.get("20d_alpha") for row in rows),
    }


def _winner_loser_deltas(
    winners: list[dict[str, Any]],
    losers: list[dict[str, Any]],
) -> dict[str, Any]:
    win = _top1_outcome_profile(winners)
    lose = _top1_outcome_profile(losers)
    return {
        key: _round_optional(
            None if win.get(key) is None or lose.get(key) is None
            else float(lose[key]) - float(win[key])
        )
        for key in (
            "rotation_aligned_rate",
            "avg_extension_score",
            "extended_move_rate",
            "event_gate_warning_rate",
            "high_grade_rate",
            "avg_20d_alpha",
        )
    }


def _is_rotation_aligned(row: dict[str, Any]) -> bool:
    return _rotation_score(row) >= 70


def _rotation_score(row: dict[str, Any]) -> float:
    factor_values = row.get("factor_values") if isinstance(row.get("factor_values"), dict) else {}
    parsed = _to_float(factor_values.get("rotation_alignment"))
    if parsed is not None:
        return parsed
    rotation = row.get("rotation_alignment") or {}
    if isinstance(rotation, dict):
        return float(rotation.get("score") or 0.0)
    if isinstance(rotation, bool):
        return 100.0 if rotation else 0.0
    return 0.0


def _extension_score(row: dict[str, Any]) -> float:
    factor_values = row.get("factor_values") if isinstance(row.get("factor_values"), dict) else {}
    parsed = _to_float(factor_values.get("extension_score"))
    if parsed is not None:
        return parsed
    return float(row.get("extension_score") or 0.0)


def _rate(values: Any) -> float | None:
    clean = [bool(value) for value in values]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 4)


def _mean_optional(values: Any) -> float | None:
    clean = [float(value) for value in values if value is not None]
    return round(statistics.mean(clean), 6) if clean else None


def _failure_reason_layer(reason: str) -> str:
    if reason.startswith("regime_"):
        return "Regime"
    if reason.startswith("rotation_"):
        return "Rotation"
    if reason.startswith("opportunity_") or reason.startswith("ranking_"):
        return "Opportunity Ranking"
    if reason.startswith("deployment_"):
        return "Deployment"
    return "World Model"


def _portfolio_metrics(curve: list[dict[str, Any]], initial_cash: float) -> dict[str, Any]:
    values = [float(row["net_liquidation"]) for row in curve]
    if not values:
        return {}
    returns = [_return(values[i - 1], values[i]) for i in range(1, len(values))]
    downside = [r for r in returns if r < 0]
    mean = statistics.mean(returns) if returns else 0.0
    stdev = statistics.stdev(returns) if len(returns) >= 2 else 0.0
    downside_dev = statistics.stdev(downside) if len(downside) >= 2 else 0.0
    return {
        "start_value": round(initial_cash, 2),
        "end_value": round(values[-1], 2),
        "total_return": round(_return(initial_cash, values[-1]), 6),
        "sharpe_daily": round(mean / stdev, 4) if stdev else None,
        "sortino_daily": round(mean / downside_dev, 4) if downside_dev else None,
        "max_drawdown": round(_max_drawdown(values), 6),
        "points": len(values),
    }


def _thesis_metrics(
    rows: list[dict[str, Any]],
    price_series: dict[str, list[PricePoint]],
) -> dict[str, Any]:
    outcomes = []
    for row in rows:
        day = date.fromisoformat(row["date"])
        ret = _future_return(price_series.get(row["ticker"], []), day, 30)
        if ret is None:
            continue
        outcomes.append({
            "thesis": row["thesis"],
            "success": ret > 0.05,
            "future_30d_return": ret,
        })
    return _hit_table(outcomes, "thesis", "future_30d_return")


def _ticker_memory_summary(memory: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for ticker, data in memory.items():
        alphas = data["alpha_values"]
        returns = data.get("return_values") or []
        rows.append({
            "ticker": ticker,
            "entry_count": data["entry_count"],
            "stop_count": data["stop_count"],
            "avg_alpha": round(statistics.mean(alphas), 6) if alphas else None,
            "avg_return": round(statistics.mean(returns), 6) if returns else None,
            "last_exit_date": data.get("last_exit_date"),
            "last_stop_date": data.get("last_stop_date"),
        })
    rows.sort(key=lambda r: (-r["stop_count"], r["avg_alpha"] or 0))
    return rows


def _ticker_failure_memory_gate(
    *,
    ticker: str,
    day: date,
    memory: dict[str, Any],
    candidate: dict[str, Any],
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
    strict_block: bool = False,
    world_memory: dict[str, Any] | None = None,
    enable_world_model_memory: bool = False,
    failure_memory_strategy: str = "legacy",
    world_snapshot: dict[str, Any] | None = None,
    experience_patterns: dict[str, dict[str, Any]] | None = None,
    experience_read: bool = True,
    enforce_forbidden_decision_fields: bool = True,
) -> dict[str, Any]:
    if enforce_forbidden_decision_fields:
        _assert_forbidden_decision_fields("failure_memory", candidate)
    stop_count = int(memory.get("stop_count") or 0)
    alphas = [float(v) for v in memory.get("alpha_values") or []]
    avg_alpha = statistics.mean(alphas) if alphas else 0.0
    last_stop_date = _parse_date(memory.get("last_stop_date"))
    days_since_stop = (day - last_stop_date).days if last_stop_date else None
    thesis_failures = memory.get("thesis_failures") or {}
    same_thesis_failures = int(thesis_failures.get(candidate.get("thesis"), 0))
    setup_failures = memory.get("setup_failures") or {}
    setup_key = _candidate_setup_key(candidate)
    same_setup_failures = int(setup_failures.get(setup_key, 0))
    event_quality = _candidate_event_quality(candidate)
    entry_state = str(candidate.get("entry_state") or "").upper()
    flow_gate = str(candidate.get("flow_gate") or "").lower()
    reclaim = _reclaim_features(
        ticker=ticker,
        day=day,
        price_series=price_series,
        benchmark_series=benchmark_series,
    )
    flow_recovered = flow_gate in {"probe_allowed", "scale_allowed", "strong"}
    confirmed_entry = entry_state in {"CONFIRMED", "SCALE", "SCALE_ALLOWED"}
    high_quality_reclaim = event_quality == "high" and confirmed_entry and flow_recovered
    technical_reclaim = bool(reclaim["price_reclaimed_20dma"]) and bool(
        reclaim["relative_strength_recovered"]
    )
    reclaim_override = high_quality_reclaim or (technical_reclaim and flow_recovered)
    world_memory = world_memory or {}
    world_conflict_level = str(world_memory.get("conflict_level") or "none")
    world_negative_count = int(world_memory.get("active_negative_count") or 0)
    world_high_materiality_negative = bool(world_memory.get("has_high_materiality_negative"))
    outcome_sample = int(world_memory.get("outcome_sample_20d") or 0)
    outcome_fail_count = int(world_memory.get("outcome_fail_count_20d") or 0)
    outcome_success_count = int(world_memory.get("outcome_success_count_20d") or 0)
    outcome_fail_rate = world_memory.get("outcome_fail_rate_20d")
    if outcome_fail_rate is None:
        outcome_fail_rate = (
            float(outcome_fail_count) / outcome_sample if outcome_sample else None
        )
    outcome_avg_alpha = world_memory.get("outcome_avg_alpha_20d")
    outcome_invalidator_count = int(world_memory.get("outcome_invalidator_count_20d") or 0)
    outcome_alpha_recent_days = world_memory.get("outcome_alpha_20d_recent_days")
    features = {
        "stop_count": stop_count,
        "avg_alpha": round(avg_alpha, 6),
        "days_since_stop": days_since_stop,
        "same_thesis_failures": same_thesis_failures,
        "same_setup_failures": same_setup_failures,
        "setup_key": setup_key,
        "event_quality": event_quality,
        "entry_state": entry_state,
        "flow_gate": flow_gate,
        "outcome_sample_20d": outcome_sample,
        "outcome_fail_count_20d": outcome_fail_count,
        "outcome_success_count_20d": outcome_success_count,
        "outcome_fail_rate_20d": _round_optional(outcome_fail_rate),
        "outcome_avg_alpha_20d": _round_optional(outcome_avg_alpha),
        "outcome_invalidator_count_20d": outcome_invalidator_count,
        "outcome_alpha_20d_recent_days": outcome_alpha_recent_days,
        "world_memory": world_memory,
        **reclaim,
    }
    if failure_memory_strategy == "experience":
        if not experience_read:
            return _memory_gate_result(
                ticker=ticker,
                state="experience_disabled",
                action="allow",
                multiplier=1.0,
                reason="Failure-memory strategy=experience is disabled for this replay variant.",
                features=features,
                memory_adjustment=0.0,
                final_score=_to_float(candidate.get("ranking_score") or candidate.get("score")) or 0.0,
                failure_score=50.0,
                survivor_score=50.0,
            )
        context = _build_failure_memory_context(
            ticker=ticker,
            day=day,
            candidate=candidate,
            world_snapshot=world_snapshot or {},
            price_series=price_series,
            benchmark_series=benchmark_series,
            memory=memory,
        )
        features["memory_context"] = context
        world_context_profiles = (
            world_memory.get("context_profiles")
            if isinstance(world_memory, dict)
            else {}
        ) or {}
        local_pattern_profiles = experience_patterns or {}
        context_profile = _merge_experience_profiles(
            local_profile=local_pattern_profiles.get(context["context_key"], {}),
            world_profile=world_context_profiles.get(context["context_key"], {}),
            day=day,
        )
        return _ticker_experience_memory_gate(
            ticker=ticker,
            day=day,
            candidate=candidate,
            context=context,
            context_profile=context_profile,
            features=features,
            base_score=_to_float(candidate.get("ranking_score") or candidate.get("score")) or 0.0,
        )
    if failure_memory_strategy == "context_v3":
        context = _build_failure_memory_context(
            ticker=ticker,
            day=day,
            candidate=candidate,
            world_snapshot=world_snapshot or {},
            price_series=price_series,
            benchmark_series=benchmark_series,
            memory=memory,
        )
        features["memory_context"] = context
        context_profiles = (
            world_memory.get("context_profiles")
            if isinstance(world_memory, dict)
            else {}
        ) or {}
        context_profile = context_profiles.get(context["context_key"], {})
        return _ticker_failure_memory_gate_context_aware(
            ticker=ticker,
            day=day,
            memory=memory,
            candidate=candidate,
            context=context,
            context_profile=context_profile,
            context_profiles=context_profiles,
            features=features,
            strict_block=strict_block,
            outcome_sample=outcome_sample,
            outcome_fail_rate=outcome_fail_rate,
            outcome_avg_alpha=outcome_avg_alpha,
            world_conflict_level=world_conflict_level,
            world_high_materiality_negative=world_high_materiality_negative,
            stop_count=stop_count,
            avg_alpha=avg_alpha,
            days_since_stop=days_since_stop,
            same_thesis_failures=same_thesis_failures,
            same_setup_failures=same_setup_failures,
            flow_recovered=flow_recovered,
            reclaim_override=reclaim_override,
        )
    if failure_memory_strategy == "outcome" and outcome_sample >= 3:
        if (
            outcome_sample >= 5
            and outcome_fail_rate is not None
            and outcome_fail_rate >= 0.75
            and (outcome_avg_alpha is None or float(outcome_avg_alpha) < -0.03)
        ):
            return _memory_gate_result(
                ticker=ticker,
                state="outcome_memory_block",
                action="block",
                multiplier=0.0,
                reason=(
                    "Failure history block: 3+ high-confidence negative outcomes in outcome memory."
                ),
                features=features,
            )
        if outcome_fail_rate is not None and outcome_fail_rate >= 0.60 and outcome_sample >= 4:
            return _memory_gate_result(
                ticker=ticker,
                state="outcome_memory_probation",
                action="allow_reduced",
                multiplier=0.35,
                reason=(
                    "Failure history: outcome failure rate is elevated; "
                    "gate to reduced size."
                ),
                features=features,
            )
        if outcome_fail_rate is not None and outcome_fail_rate >= 0.50 and outcome_sample >= 3:
            return _memory_gate_result(
                ticker=ticker,
                state="outcome_memory_soft",
                action="allow_reduced",
                multiplier=0.55,
                reason=(
                    "Failure history: mixed but weak outcome profile; "
                    "de-rate sizing until more samples arrive."
                ),
                features=features,
            )
    if enable_world_model_memory and world_negative_count > 0:
        if world_conflict_level == "high" and (
            strict_block
            or stop_count >= 2
            or same_setup_failures >= 2
            or same_thesis_failures >= 2
        ):
            return _memory_gate_result(
                ticker=ticker,
                state="world_model_conflict_block",
                action="block",
                multiplier=0.0,
                reason=(
                    "World model conflict: high-negative interpreted-event context "
                    "plus repeated local failure signal."
                ),
                features=features,
            )
        if world_conflict_level == "high" and world_high_materiality_negative:
            return _memory_gate_result(
                ticker=ticker,
                state="world_model_conflict_watch",
                action="allow_reduced",
                multiplier=0.25,
                reason="World model conflict: high-negative interpreted events reduce sizing.",
                features=features,
            )
        if world_conflict_level == "high":
            return _memory_gate_result(
                ticker=ticker,
                state="world_model_conflict_soft",
                action="allow_reduced",
                multiplier=0.5,
                reason="World model conflict: high-negative interpreted events suggest weaker sizing.",
                features=features,
            )
        if world_conflict_level in {"medium", "low"}:
            return _memory_gate_result(
                ticker=ticker,
                state="world_model_conflict_soft",
                action="allow_reduced",
                multiplier=0.5,
                reason="World model conflict: active interpreted events suggest weaker sizing.",
                features=features,
            )
    if reclaim_override:
        return _memory_gate_result(
            ticker=ticker,
            state="reclaim",
            action="allow_reduced" if stop_count else "allow",
            multiplier=0.75 if stop_count else 1.0,
            reason="Reclaim override: current setup has recovered price/RS/flow or high-quality catalyst.",
            features=features,
        )
    if same_setup_failures >= 2 or same_thesis_failures >= 2:
        weak_setup = (
            event_quality in {"", "none", "low"}
            or not flow_recovered
            or entry_state not in {"PROBE", "CONFIRMED", "SCALE", "SCALE_ALLOWED"}
        )
        if weak_setup:
            return _memory_gate_result(
                ticker=ticker,
                state="setup_block",
                action="block",
                multiplier=0.0,
                reason="Same thesis/setup failed at least twice and current setup has no reclaim confirmation.",
                features=features,
            )
        return _memory_gate_result(
            ticker=ticker,
            state="setup_probation",
            action="allow_reduced",
            multiplier=0.25,
            reason="Same thesis/setup failed at least twice; allow only reduced probe until outcome improves.",
            features=features,
        )
    if stop_count >= 3 and days_since_stop is not None and days_since_stop < 42:
        return _memory_gate_result(
            ticker=ticker,
            state="ticker_penalty_box",
            action="allow_reduced",
            multiplier=0.25,
            reason="3 hard stops recently; ticker-level memory reduces size but does not block new setup discovery.",
            features=features,
        )
    if strict_block and stop_count >= 2 and avg_alpha < -0.05 and (
        days_since_stop is None or days_since_stop < 30
    ):
        return _memory_gate_result(
            ticker=ticker,
            state="strict_ticker_block",
            action="block",
            multiplier=0.0,
            reason="Strict memory block: 2+ hard stops with avg alpha below -5% inside 30 days.",
            features=features,
        )
    if stop_count >= 2 and avg_alpha < -0.05:
        return _memory_gate_result(
            ticker=ticker,
            state="ticker_penalty_box",
            action="allow_reduced",
            multiplier=0.25,
            reason="2+ hard stops with avg alpha below -5%; ticker-level memory caps deployment size.",
            features=features,
        )
    if days_since_stop is not None and days_since_stop < 14:
        return _memory_gate_result(
            ticker=ticker,
            state="cooldown",
            action="allow_reduced",
            multiplier=0.25,
            reason="Recent hard stop; allow only reduced probe instead of full redeployment.",
            features=features,
        )
    if days_since_stop is not None and days_since_stop < 28:
        return _memory_gate_result(
            ticker=ticker,
            state="probation",
            action="allow_reduced",
            multiplier=0.5,
            reason="Recent hard stop; probation keeps size below normal.",
            features=features,
        )
    return _memory_gate_result(
        ticker=ticker,
        state="clean",
        action="allow",
        multiplier=1.0,
        reason="No recent repeated failure memory.",
        features=features,
    )


def _build_failure_memory_context(
    *,
    ticker: str,
    day: date,
    candidate: dict[str, Any],
    world_snapshot: dict[str, Any],
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
    memory: dict[str, Any],
) -> dict[str, Any]:
    rotation = candidate.get("rotation_alignment") or {}
    entry_state = str(candidate.get("entry_state") or "UNKNOWN").upper()
    flow_gate = str(candidate.get("flow_gate") or "").lower()
    event_gate = str(candidate.get("event_gate") or "").lower()
    score = _to_float(candidate.get("ranking_score") or candidate.get("score"))
    entry_rank = int(candidate.get("entry_rank") or 0)
    extensions = candidate.get("extension_score")
    if isinstance(extensions, (int, float)):
        extension_bucket = _bucket_score_level(float(extensions), [25.0, 45.0, 65.0, 85.0], 6)
    else:
        extension_bucket = "unknown"
    sector = _first_style_membership(ticker)
    quality = _to_float(candidate.get("quality") or candidate.get("score"))
    if quality is None:
        quality = _to_float(candidate.get("ranking_score") or candidate.get("score"))
    quality_bucket = _bucket_score_level(quality if quality is not None else 0.0, [40.0, 55.0, 70.0, 85.0], 6)
    context_key = "|".join((
        str(world_snapshot.get("market_regime") or "neutral"),
        str(rotation.get("state") or "unknown"),
        str(rotation.get("score") or "0"),
        str(sector),
        _bucket_rank(entry_rank),
        quality_bucket,
        extension_bucket,
        _normalize_gate(flow_gate),
        _normalize_gate(event_gate),
    ))
    return {
        "context_key": context_key,
        "regime": str(world_snapshot.get("market_regime") or "neutral"),
        "rotation_state": str(rotation.get("state") or "unknown"),
        "rotation_score": rotation.get("score"),
        "sector": sector,
        "entry_rank_bucket": _bucket_rank(entry_rank),
        "entry_quality_bucket": quality_bucket,
        "extension_bucket": extension_bucket,
        "flow_gate": flow_gate,
        "event_gate": event_gate,
        "entry_state": entry_state,
        "entry_score": round(float(score or 0.0), 3),
        "recent_fail_count": int((memory.get("thesis_failures") or {}).get(candidate.get("thesis"), 0)),
        "recent_setup_fail_count": int(
            (memory.get("setup_failures") or {}).get(_candidate_setup_key(candidate), 0)
        ),
    }


def _bucket_rank(rank: int) -> str:
    if rank <= 1:
        return "top1"
    if rank <= 3:
        return "top2_3"
    if rank <= 6:
        return "top4_6"
    return "top7_plus"


def _normalize_gate(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"scale_allowed", "strong"}:
        return "strong"
    if normalized == "probe_allowed":
        return "probe_allowed"
    if normalized in {"likely", "validate_first", "monitor"}:
        return "weak"
    return "unknown"


def _bucket_score_level(
    value: float,
    thresholds: list[float],
    levels: int,
) -> str:
    level_score = 0
    for threshold in thresholds:
        if value >= threshold:
            level_score += 1
    return f"{level_score}_{levels}"


def _merge_experience_profiles(
    *,
    local_profile: dict[str, Any],
    world_profile: dict[str, Any],
    day: date | None = None,
) -> dict[str, Any]:
    local_sample = int(local_profile.get("sample_count") or 0)
    world_sample = int(
        world_profile.get("sample")
        or world_profile.get("sample_count")
        or 0
    )
    local_avg_alpha = local_profile.get("avg_alpha")
    world_avg_alpha = world_profile.get("avg_alpha")
    local_win_rate = local_profile.get("win_rate")
    if local_win_rate is None and local_sample:
        local_wins = int(local_profile.get("win_count") or 0)
        local_win_rate = round(local_wins / max(1, local_sample), 6)
    world_fail_rate = world_profile.get("fail_rate")
    world_win_rate = None
    if world_fail_rate is not None:
        try:
            world_win_rate = 1.0 - float(world_fail_rate)
        except (TypeError, ValueError):
            world_win_rate = None
    local_alpha_sum = local_profile.get("alpha_sum")
    world_alpha_sum = None
    if world_avg_alpha is not None and world_sample:
        world_alpha_sum = float(world_avg_alpha) * world_sample
    combined_alpha_sum: float | None = None
    if local_alpha_sum is not None and world_alpha_sum is not None:
        combined_alpha_sum = float(local_alpha_sum) + float(world_alpha_sum)
    elif local_alpha_sum is not None:
        combined_alpha_sum = float(local_alpha_sum)
    elif world_alpha_sum is not None:
        combined_alpha_sum = float(world_alpha_sum)
    total_sample = local_sample + world_sample
    if total_sample <= 0:
        return {
            "sample_count": 0,
            "avg_alpha": None,
            "win_rate": None,
            "future_20d_alpha": None,
            "last_seen": None,
            "source": [],
        }
    sample_count = total_sample
    avg_alpha = (
        combined_alpha_sum / total_sample
        if combined_alpha_sum is not None
        else None
    )
    win_rate = None
    if local_win_rate is not None and world_win_rate is not None:
        win_rate = round(
            (local_win_rate * local_sample + world_win_rate * world_sample)
            / total_sample,
            6,
        )
    elif local_win_rate is not None:
        win_rate = local_win_rate
    elif world_win_rate is not None:
        win_rate = world_win_rate
    return {
        "sample_count": sample_count,
        "avg_alpha": _round_optional(avg_alpha),
        "win_rate": _round_optional(win_rate),
        "future_20d_alpha": _round_optional(avg_alpha),
        "last_seen": _latest_context_last_seen(
            local_profile.get("last_seen"),
            world_profile.get("latest_outcome_days_ago"),
            day=day,
        ),
        "source": [s for s in ("local" if local_sample else None, "world" if world_sample else None) if s],
        "local_sample": local_sample,
        "world_sample": world_sample,
    }


def _latest_context_last_seen(
    local_last_seen: str | None,
    world_days_ago: int | None,
    day: date | None,
) -> str | None:
    if local_last_seen:
        return str(local_last_seen)
    if world_days_ago is None:
        return None
    if day is None:
        return None
    return str(day - timedelta(days=int(world_days_ago)))


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _ticker_failure_memory_gate_context_aware(
    *,
    ticker: str,
    day: date,
    memory: dict[str, Any],
    candidate: dict[str, Any],
    context: dict[str, Any],
    context_profile: dict[str, Any],
    context_profiles: dict[str, Any],
    features: dict[str, Any],
    strict_block: bool,
    outcome_sample: int,
    outcome_fail_rate: float | None,
    outcome_avg_alpha: float | None,
    world_conflict_level: str,
    world_high_materiality_negative: bool,
    stop_count: int,
    avg_alpha: float,
    days_since_stop: int | None,
    same_thesis_failures: int,
    same_setup_failures: int,
    flow_recovered: bool,
    reclaim_override: bool,
) -> dict[str, Any]:
    del context_profiles  # reserved for future expansion of local pattern aggregation
    entry_rank = int(candidate.get("entry_rank") or 0)
    base_score = _to_float(candidate.get("ranking_score") or candidate.get("score")) or 0.0
    failure_score = 0.0
    survivor_score = 0.0
    context_sample = int(context_profile.get("sample") or 0)
    context_fail_rate = context_profile.get("fail_rate")
    context_avg_alpha = context_profile.get("avg_alpha")
    if stop_count >= 2:
        failure_score += 18
    if same_setup_failures >= 2:
        failure_score += 20
    elif same_setup_failures == 1:
        failure_score += 8
    if same_thesis_failures >= 2:
        failure_score += 14
    elif same_thesis_failures == 1:
        failure_score += 6
    if world_conflict_level in {"high", "medium"}:
        failure_score += 12 if world_conflict_level == "high" else 6
    if world_high_materiality_negative:
        failure_score += 8
    if not flow_recovered or str(candidate.get("entry_state") or "").upper() not in {
        "CONFIRMED",
        "SCALE",
        "SCALE_ALLOWED",
    }:
        failure_score += 10
    if context_sample >= 3 and context_fail_rate is not None:
        failure_score += _clamp(context_fail_rate * 35.0, 0.0, 35.0)
    if context_sample >= 3 and context_avg_alpha is not None and context_avg_alpha < 0:
        failure_score += _clamp(abs(float(context_avg_alpha)) * 60.0, 0.0, 20.0)
    if outcome_sample >= 4 and outcome_fail_rate is not None and outcome_fail_rate >= 0.65:
        failure_score += 10

    if same_setup_failures == 0:
        survivor_score += 12
    if same_thesis_failures == 0:
        survivor_score += 10
    if reclaim_override:
        survivor_score += 20
    if flow_recovered:
        survivor_score += 8
    if days_since_stop is None:
        survivor_score += 10
    elif days_since_stop >= 42:
        survivor_score += 12
    elif days_since_stop >= 28:
        survivor_score += 6
    if context_sample >= 3 and context_fail_rate is not None:
        survivor_score += _clamp((1.0 - float(context_fail_rate)) * 35.0, 0.0, 35.0)
    if context_sample >= 3 and context_avg_alpha is not None and context_avg_alpha > 0:
        survivor_score += _clamp(float(context_avg_alpha) * 60.0, 0.0, 20.0)
    if avg_alpha >= 0:
        survivor_score += 10
    if stop_count <= 1:
        survivor_score += 8
    if outcome_sample >= 4 and outcome_fail_rate is not None and outcome_fail_rate <= 0.35:
        survivor_score += 8

    failure_score = round(_clamp(failure_score, 0.0, 100.0), 3)
    survivor_score = round(_clamp(survivor_score, 0.0, 100.0), 3)
    memory_adjustment = round(_clamp(survivor_score - failure_score, -80.0, 80.0), 3)
    final_score = round(base_score + (memory_adjustment * 0.4), 3)
    if strict_block and memory_adjustment <= -40:
        return _memory_gate_result(
            ticker=ticker,
            state="context_strict_block",
            action="block",
            multiplier=0.0,
            reason="Strict mode: context-aware memory adjustment is deeply negative.",
            features=features,
            memory_adjustment=memory_adjustment,
            final_score=final_score,
            failure_score=failure_score,
            survivor_score=survivor_score,
        )
    if memory_adjustment <= -45:
        return _memory_gate_result(
            ticker=ticker,
            state="context_block",
            action="block",
            multiplier=0.0,
            reason="Context profile shows repeated negative outcomes under same regime/setup.",
            features=features,
            memory_adjustment=memory_adjustment,
            final_score=final_score,
            failure_score=failure_score,
            survivor_score=survivor_score,
        )
    if memory_adjustment <= -20:
        return _memory_gate_result(
            ticker=ticker,
            state="context_probation",
            action="allow_reduced",
            multiplier=max(
                0.20,
                round((100 + memory_adjustment) / 120.0, 3),
            ),
            reason=(
                "Context-aware memory adjustment is negative; apply reduced size only."
            ),
            features=features,
            memory_adjustment=memory_adjustment,
            final_score=final_score,
            failure_score=failure_score,
            survivor_score=survivor_score,
        )
    return _memory_gate_result(
        ticker=ticker,
        state="context_clean",
        action="allow",
        multiplier=1.0,
        reason=(
            "Context-aware memory says history is not prohibitive; keep allocation cap normal."
        ),
        features=features,
        memory_adjustment=memory_adjustment,
        final_score=final_score,
        failure_score=failure_score,
        survivor_score=survivor_score,
    )


def _ticker_experience_memory_gate(
    *,
    ticker: str,
    day: date,
    candidate: dict[str, Any],
    context: dict[str, Any],
    context_profile: dict[str, Any],
    features: dict[str, Any],
    base_score: float,
) -> dict[str, Any]:
    del context
    sample_count = int(context_profile.get("sample_count") or 0)
    avg_alpha = context_profile.get("avg_alpha")
    win_rate = context_profile.get("win_rate")
    confidence = min(1.0, sample_count / 15.0)
    base_experience = 0.0
    if sample_count > 0 and avg_alpha is not None:
        base_experience = float(avg_alpha) * 12.0
        if win_rate is not None:
            try:
                base_experience += (float(win_rate) - 0.5) * 3.0
            except (TypeError, ValueError):
                pass
    # Mild shrinkage for tiny samples.
    experience_score = round(confidence * base_experience, 3)
    experience_score = _clamp(experience_score, -3.0, 3.0)
    final_score = round(base_score + experience_score, 3)
    failure_score = 0.0 if sample_count == 0 else (1.0 - (float(win_rate) if win_rate is not None else 0.5)) * 100.0
    survivor_score = 0.0 if sample_count == 0 else (float(win_rate) if win_rate is not None else 0.5) * 100.0
    if sample_count == 0:
        reason = (
            "Experience Memory has no historical context evidence yet; keep raw score."
        )
    elif sample_count < 5:
        reason = (
            f"Experience Memory sparse signal: sample={sample_count}, "
            f"adjusted_score={experience_score:+.3f}"
        )
    else:
        reason = (
            f"Experience Memory adjustment: sample={sample_count}, "
            f"avg20d={_pct(avg_alpha)}, win={_pct(win_rate)}"
        )
    return _memory_gate_result(
        ticker=ticker,
        state="experience_memory",
        action="allow_adjusted",
        multiplier=1.0,
        reason=reason,
        features=features | {"experience_score": experience_score},
        memory_adjustment=experience_score,
        final_score=final_score,
        failure_score=round(float(failure_score), 6),
        survivor_score=round(float(survivor_score), 6),
    )


def _memory_gate_result(
    *,
    ticker: str,
    state: str,
    action: str,
    multiplier: float,
    reason: str,
    features: dict[str, Any],
    memory_adjustment: float | None = 0.0,
    final_score: float | None = None,
    failure_score: float | None = None,
    survivor_score: float | None = None,
) -> dict[str, Any]:
    return {
            "ticker": ticker,
            "memory_state": state,
            "memory_action": action,
            "deployment_allowed": action != "block",
            "max_size_multiplier": max(0.0, min(1.0, float(multiplier))),
            "reason": reason,
            "features": features,
            "memory_context": features.get("memory_context"),
            "memory_adjustment": round(float(memory_adjustment or 0.0), 3),
            "final_score": final_score,
            "failure_score": round(float(failure_score or 0.0), 3),
            "survivor_score": round(float(survivor_score or 0.0), 3),
        }


def _blocked_deployment_metrics(
    blocked: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for item in blocked:
        day = date.fromisoformat(item["date"])
        ticker = item["ticker"]
        row = {"ticker": ticker, "date": item["date"]}
        for horizon in (5, 10, 20):
            fut = _future_return(price_series.get(ticker, []), day, horizon)
            bench = _future_return(benchmark_series, day, horizon)
            row[f"alpha_{horizon}d"] = (
                None if fut is None or bench is None else fut - bench
            )
        rows.append(row)
    return {
        f"{horizon}d": _mean_win([r[f"alpha_{horizon}d"] for r in rows])
        for horizon in (5, 10, 20)
    } | {"sample_size": len(blocked), "examples": blocked[:10]}


def _constructive_shadow_probe_audit(
    scorecards: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for row in scorecards:
        gate = str(row.get("event_gate") or "").lower()
        entry_state = str(row.get("entry_state") or "").upper()
        decision = str(row.get("decision") or "").lower()
        if gate not in {"validate_first", "blocked"}:
            continue
        if entry_state not in {"CONSTRUCTIVE", "PROBE"}:
            continue
        day = _parse_date(row.get("date"))
        ticker = str(row.get("ticker") or "").upper()
        if day is None or not ticker:
            continue
        alpha_5d = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=5,
        )
        alpha_10d = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=10,
        )
        alpha_20d = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        )
        rows.append({
            "ticker": ticker,
            "date": row.get("date"),
            "entry_state": entry_state,
            "decision": decision,
            "grade": row.get("grade"),
            "flow_gate": row.get("flow_gate"),
            "event_gate": gate,
            "thesis_score": row.get("thesis_score"),
            "failure_memory_score": row.get("failure_memory_score"),
            "future_5d_alpha": _round_optional(alpha_5d),
            "future_10d_alpha": _round_optional(alpha_10d),
            "future_20d_alpha": _round_optional(alpha_20d),
        })

    constructive = [row for row in rows if row["entry_state"] == "CONSTRUCTIVE"]
    probe = [row for row in rows if row["entry_state"] == "PROBE"]

    def _bucket(rows_: list[dict[str, Any]]) -> dict[str, Any]:
        alpha_5d = [row.get("future_5d_alpha") for row in rows_ if row.get("future_5d_alpha") is not None]
        alpha_10d = [row.get("future_10d_alpha") for row in rows_ if row.get("future_10d_alpha") is not None]
        alpha_20d = [row.get("future_20d_alpha") for row in rows_ if row.get("future_20d_alpha") is not None]
        return {
            "sample_size": len(rows_),
            "future_5d_alpha": _mean_win(alpha_5d),
            "future_10d_alpha": _mean_win(alpha_10d),
            "future_20d_alpha": _mean_win(alpha_20d),
            "positive_20d_rate": (
                round(sum(1 for v in alpha_20d if v is not None and v > 0) / len(alpha_20d), 4)
                if alpha_20d
                else None
            ),
            "examples": rows_[:10],
        }

    constructive_bucket = _bucket(constructive)
    probe_bucket = _bucket(probe)
    overall_alpha_20d = [row.get("future_20d_alpha") for row in rows if row.get("future_20d_alpha") is not None]
    overall_20d = _mean_win([row.get("future_20d_alpha") for row in rows])
    overall_positive_rate = (
        round(sum(1 for value in overall_alpha_20d if float(value) > 0) / len(overall_alpha_20d), 4)
        if overall_alpha_20d
        else None
    )
    recommendation = "keep_watch_only"
    reason = "Insufficient constructive shadow-probe evidence."
    if constructive_bucket["sample_size"] >= 5 and constructive_bucket["future_20d_alpha"] is not None:
        if float((constructive_bucket["future_20d_alpha"] or {}).get("mean_alpha") or 0.0) > 0:
            recommendation = "promote_constructive_to_small_probe"
            reason = "Constructive validate_first blocks have positive 20D alpha on average."
        else:
            recommendation = "keep_watch_only"
            reason = "Constructive validate_first blocks do not show positive 20D alpha."
    elif probe_bucket["sample_size"] >= 5 and probe_bucket["future_20d_alpha"] is not None:
        probe_mean = float((probe_bucket["future_20d_alpha"] or {}).get("mean_alpha") or 0.0)
        constructive_mean = float((constructive_bucket["future_20d_alpha"] or {}).get("mean_alpha") or 0.0)
        if probe_mean > 0 and constructive_mean <= 0:
            recommendation = "promote_only_probe_not_constructive"
            reason = "Probe-state blocks appear better than constructive-state blocks."

    return {
        "sample_size": len(rows),
        "constructive": constructive_bucket,
        "probe": probe_bucket,
        "constructive_future_5d_alpha": (constructive_bucket["future_5d_alpha"] or {}).get("mean_alpha"),
        "constructive_future_10d_alpha": (constructive_bucket["future_10d_alpha"] or {}).get("mean_alpha"),
        "constructive_future_20d_alpha": (constructive_bucket["future_20d_alpha"] or {}).get("mean_alpha"),
        "probe_future_5d_alpha": (probe_bucket["future_5d_alpha"] or {}).get("mean_alpha"),
        "probe_future_10d_alpha": (probe_bucket["future_10d_alpha"] or {}).get("mean_alpha"),
        "probe_future_20d_alpha": (probe_bucket["future_20d_alpha"] or {}).get("mean_alpha"),
        "overall_future_5d_alpha": _mean_win([row.get("future_5d_alpha") for row in rows]).get("mean_alpha"),
        "overall_future_10d_alpha": _mean_win([row.get("future_10d_alpha") for row in rows]).get("mean_alpha"),
        "overall_future_20d_alpha": overall_20d.get("mean_alpha"),
        "overall_positive_20d_rate": overall_positive_rate,
        "recommended_policy": recommendation,
        "recommendation_reason": reason,
        "examples": rows[:20],
    }


def _failure_memory_audit(
    blocked: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for item in blocked:
        day = date.fromisoformat(item["date"])
        entry_day = _parse_date(item.get("would_have_entry_date")) or day
        ticker = item["ticker"]
        alpha_20d = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        )
        alpha_10d = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=10,
        )
        rows.append({
            "ticker": ticker,
            "blocked_date": item["date"],
            "blocked": True,
            "would_have_entry_date": item.get("would_have_entry_date"),
            "would_have_amount": item.get("would_have_amount"),
            "memory_state": item.get("memory_state"),
            "memory_action": item.get("memory_action", "block"),
            "memory_adjustment": item.get("memory_adjustment"),
            "memory_final_score": item.get("memory_final_score"),
            "failure_score": item.get("failure_score"),
            "survivor_score": item.get("survivor_score"),
            "memory_context": item.get("memory_context"),
            "would_have_alpha_10d": _round_optional(alpha_10d),
            "would_have_alpha_20d": _round_optional(alpha_20d),
            "future_20d_alpha": _round_optional(alpha_20d),
            "alpha_saved_20d": _round_optional(-alpha_20d if alpha_20d is not None else None),
            "reason": item.get("reason"),
        })
    alpha_20d_values = [
        row["would_have_alpha_20d"]
        for row in rows
        if row.get("would_have_alpha_20d") is not None
    ]
    saved_values = [
        row["alpha_saved_20d"]
        for row in rows
        if row.get("alpha_saved_20d") is not None
    ]
    by_ticker: dict[str, dict[str, Any]] = {}
    for row in rows:
        ticker = row["ticker"]
        bucket = by_ticker.setdefault(
            ticker,
            {"ticker": ticker, "blocked_count": 0, "alpha_saved_20d": []},
        )
        bucket["blocked_count"] += 1
        if row.get("alpha_saved_20d") is not None:
            bucket["alpha_saved_20d"].append(float(row["alpha_saved_20d"]))
    by_action: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_action[str(row.get("memory_action") or "block")].append(row)
    ticker_rows = []
    for bucket in by_ticker.values():
        values = bucket.pop("alpha_saved_20d")
        bucket["avg_alpha_saved_20d"] = round(statistics.mean(values), 6) if values else None
        ticker_rows.append(bucket)
    ticker_rows.sort(
        key=lambda row: (
            row["avg_alpha_saved_20d"] is None,
            -(row["avg_alpha_saved_20d"] or 0.0),
            -row["blocked_count"],
            row["ticker"],
        )
    )
    return {
        "blocked_count": len(rows),
        "avg_blocked_alpha_20d": (
            round(statistics.mean(alpha_20d_values), 6) if alpha_20d_values else None
        ),
        "avg_alpha_saved_20d": (
            round(statistics.mean(saved_values), 6) if saved_values else None
        ),
        "positive_save_rate_20d": (
            round(sum(v > 0 for v in saved_values) / len(saved_values), 4)
            if saved_values else None
        ),
        "by_action": {
            action: _memory_outcome_bucket(group)
            for action, group in sorted(by_action.items())
        },
        "by_ticker": ticker_rows[:20],
        "per_block_audit": rows[:200],
        "examples": rows[:20],
    }


def _memory_intervention_audit(
    interventions: list[dict[str, Any]],
) -> dict[str, Any]:
    if not interventions:
        return {
            "sample_size": 0,
            "blocked_count": 0,
            "memory_saved_alpha": None,
            "memory_lost_alpha": None,
            "memory_saved_alpha_sum": 0.0,
            "memory_lost_alpha_sum": 0.0,
            "blocked_future_alpha": {
                "sample_size": 0,
                "mean_alpha": None,
                "median_alpha": None,
                "win_rate": None,
            },
            "missed_winner_count": 0,
            "missed_winner_rate": None,
            "top_contexts": [],
            "worst_contexts": [],
            "rows": [],
        }
    blocked_rows = [
        item
        for item in interventions
        if bool(item.get("would_block") or item.get("memory_would_block"))
    ]
    blocked_20d_alphas = [
        item.get("future_20d_alpha")
        for item in blocked_rows
        if item.get("future_20d_alpha") is not None
    ]
    saved: list[float] = []
    lost: list[float] = []
    for raw_alpha in blocked_20d_alphas:
        alpha = float(raw_alpha)
        if alpha < 0:
            saved.append(-alpha)
        elif alpha > 0:
            lost.append(alpha)
    missed_winner_count = sum(
        1 for alpha in blocked_20d_alphas if alpha is not None and alpha > 0
    )
    by_context: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in interventions:
        by_context[str(item.get("context_key") or "unknown")].append(item)
    by_context_rows = []
    for key, rows in by_context.items():
        values = [
            float(row["future_20d_alpha"])
            for row in rows
            if row.get("future_20d_alpha") is not None
        ]
        by_context_rows.append({
            "context_key": key,
            "sample_size": len(rows),
            "blocked_count": sum(
                1 for row in rows if bool(row.get("would_block") or row.get("memory_would_block"))
            ),
            "avg_forward_alpha_20d": round(statistics.mean(values), 6) if values else None,
            "win_rate_20d": round(sum(v > 0 for v in values) / len(values), 4) if values else None,
            "examples": rows[:5],
        })
    by_context_rows.sort(
        key=lambda row: (
            -(row["sample_size"] or 0),
            row["context_key"],
        )
    )
    return {
        "sample_size": len(interventions),
        "blocked_count": len(blocked_rows),
        "memory_saved_alpha": round(statistics.mean(saved), 6) if saved else None,
        "memory_lost_alpha": round(statistics.mean(lost), 6) if lost else None,
        "memory_saved_alpha_sum": round(sum(saved), 6) if saved else 0.0,
        "memory_lost_alpha_sum": round(sum(lost), 6) if lost else 0.0,
        "blocked_future_alpha": _mean_win([float(alpha) for alpha in blocked_20d_alphas]),
        "missed_winner_count": missed_winner_count,
        "missed_winner_rate": (
            round(missed_winner_count / len(blocked_20d_alphas), 4)
            if blocked_20d_alphas
            else None
        ),
        "top_contexts": sorted(
            by_context_rows,
            key=lambda row: (
                row["avg_forward_alpha_20d"] is None,
                -(row["avg_forward_alpha_20d"] or 0.0),
                -row["sample_size"],
            ),
        )[:15],
        "worst_contexts": sorted(
            by_context_rows,
            key=lambda row: (
                row["avg_forward_alpha_20d"] is None,
                row["avg_forward_alpha_20d"] or 0.0,
                -row["sample_size"],
            ),
        )[:15],
        "rows": interventions[:200],
    }


def _sync_experience_patterns_for_day(
    *,
    day: date,
    price_series: dict[str, list[PricePoint]],
    interventions: list[dict[str, Any]],
    experience_patterns: dict[str, dict[str, Any]],
    sync_state: dict[str, int],
) -> None:
    next_idx = int(sync_state.get("next_sync_idx") or 0)
    if next_idx >= len(interventions):
        sync_state["next_sync_idx"] = next_idx
        return
    idx = next_idx
    total = len(interventions)
    while idx < total:
        item = interventions[idx]
        context_key = item.get("context_key")
        if not context_key:
            idx += 1
            continue
        entry_day = _parse_date(item.get("entry_date") or item.get("would_have_entry_date"))
        if entry_day is None:
            idx += 1
            continue
        ticker = str(item.get("ticker") or "").upper().strip()
        if not ticker:
            idx += 1
            continue
        future_20d_alpha = item.get("future_20d_alpha")
        if future_20d_alpha is None:
            if not _experience_horizon_reached(
                price_series=price_series.get(ticker, []),
                entry_day=entry_day,
                as_of=day,
                horizon=20,
            ):
                break
            idx += 1
            continue
        _record_experience_pattern(
            ticker=ticker,
            context_key=str(context_key),
            entry_day=entry_day,
            row=item,
            as_of=day,
            experience_patterns=experience_patterns,
        )
        idx += 1
        sync_state["next_sync_idx"] = idx
    sync_state["next_sync_idx"] = idx


def _record_experience_pattern(
    *,
    ticker: str,
    context_key: str,
    entry_day: date,
    row: dict[str, Any],
    as_of: date,
    experience_patterns: dict[str, dict[str, Any]],
) -> None:
    future_5d_alpha = row.get("future_5d_alpha")
    future_10d_alpha = row.get("future_10d_alpha")
    future_20d_alpha = row.get("future_20d_alpha")
    alpha = _to_float(future_20d_alpha)
    if alpha is None:
        return
    pattern = experience_patterns.setdefault(
        context_key,
        {
            "pattern_key": context_key,
            "sample_count": 0,
            "alpha_sum": 0.0,
            "future_20d_values": [],
            "future_5d_values": [],
            "future_10d_values": [],
            "win_count": 0,
            "lose_count": 0,
            "last_seen": None,
            "last_seen_tickers": set(),
            "last_updated": None,
        },
    )
    history_20d = list(pattern.get("future_20d_values") or [])
    history_5d = list(pattern.get("future_5d_values") or [])
    history_10d = list(pattern.get("future_10d_values") or [])
    history_20d.append(alpha)
    if future_5d_alpha is not None:
        history_5d.append(float(future_5d_alpha))
    if future_10d_alpha is not None:
        history_10d.append(float(future_10d_alpha))
    pattern["future_20d_values"] = history_20d
    pattern["future_5d_values"] = history_5d
    pattern["future_10d_values"] = history_10d
    pattern["sample_count"] += 1
    pattern["alpha_sum"] += alpha
    pattern["win_count"] += int(alpha > 0)
    pattern["lose_count"] += int(alpha <= 0)
    last_seen_tickers = pattern.get("last_seen_tickers") or set()
    if not isinstance(last_seen_tickers, set):
        last_seen_tickers = set(last_seen_tickers)
    last_seen_tickers.add(ticker)
    pattern["last_seen_tickers"] = last_seen_tickers
    pattern["last_seen"] = entry_day.isoformat()
    pattern["last_updated"] = as_of.isoformat()
    pattern["avg_alpha"] = round(pattern["alpha_sum"] / pattern["sample_count"], 6)
    values_20d = [float(v) for v in history_20d if v is not None]
    pattern["median_alpha"] = (
        round(statistics.median(values_20d), 6)
        if values_20d
        else None
    )
    pattern["future_20d_alpha"] = (
        round(statistics.mean(values_20d), 6)
        if values_20d
        else None
    )
    pattern["future_5d_alpha"] = (
        round(statistics.mean([float(v) for v in history_5d if v is not None]), 6)
        if history_5d
        else None
    )
    pattern["future_10d_alpha"] = (
        round(statistics.mean([float(v) for v in history_10d if v is not None]), 6)
        if history_10d
        else None
    )
    pattern["win_rate"] = (
        round(pattern["win_count"] / pattern["sample_count"], 6)
        if pattern["sample_count"]
        else None
    )


def _experience_patterns_audit(
    experience_patterns: dict[str, dict[str, Any]],
    interventions: list[dict[str, Any]],
) -> dict[str, Any]:
    if not experience_patterns:
        return {
            "pattern_count": 0,
            "sample_size": 0,
            "best_contexts": [],
            "worst_contexts": [],
            "most_repeated_contexts": [],
            "rows": [],
        }
    rows = []
    for pattern_key, profile in experience_patterns.items():
        history_20d = [float(v) for v in profile.get("future_20d_values") or [] if v is not None]
        sample_count = int(profile.get("sample_count") or 0)
        win_rate = profile.get("win_rate")
        if sample_count <= 0:
            avg_alpha = None
            median_alpha = None
        else:
            values = [float(v) for v in profile.get("future_20d_values") or [] if v is not None]
            avg_alpha = round(statistics.mean(values), 6) if values else None
            median_alpha = round(statistics.median(values), 6) if values else None
            if values and win_rate is None:
                win_rate = round(sum(1 for v in values if v > 0) / len(values), 6)
        rows.append({
            "pattern_key": pattern_key,
            "sample_count": sample_count,
            "avg_alpha": avg_alpha,
            "median_alpha": median_alpha,
            "win_rate": _round_optional(win_rate),
            "future_5d_alpha": profile.get("future_5d_alpha"),
            "future_10d_alpha": profile.get("future_10d_alpha"),
            "future_20d_alpha": profile.get("future_20d_alpha"),
            "last_seen": profile.get("last_seen"),
            "unique_tickers": len(profile.get("last_seen_tickers") or []),
            "examples": history_20d[:3],
        })
    best_contexts = sorted(
        rows,
        key=lambda row: (
            row["avg_alpha"] is None,
            -(row["avg_alpha"] or 0.0),
            -row["sample_count"],
        ),
    )[:15]
    worst_contexts = sorted(
        rows,
        key=lambda row: (
            row["avg_alpha"] is None,
            row["avg_alpha"] or 0.0,
            -row["sample_count"],
        ),
    )[:15]
    most_repeated = sorted(
        rows,
        key=lambda row: (-(row["sample_count"] or 0), row["pattern_key"]),
    )[:15]
    blocked_by_context: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in interventions:
        key = row.get("context_key")
        if not key:
            continue
        blocked_by_context[str(key)].append(row)
    context_rows = []
    for key, group in blocked_by_context.items():
        values = [
            float(item.get("future_20d_alpha"))
            for item in group
            if item.get("future_20d_alpha") is not None
        ]
        context_rows.append({
            "context_key": key,
            "sample_size": len(group),
            "blocked_count": sum(
                1
                for item in group
                if bool(item.get("would_block") or item.get("memory_would_block"))
            ),
            "avg_future_alpha_20d": round(statistics.mean(values), 6) if values else None,
            "win_rate_20d": round(sum(v > 0 for v in values) / len(values), 4) if values else None,
        })
    return {
        "pattern_count": len(rows),
        "sample_size": sum(row["sample_count"] for row in rows),
        "best_contexts": best_contexts,
        "worst_contexts": worst_contexts,
        "most_repeated_contexts": most_repeated,
        "rows": rows[:200],
        "context_summary": sorted(
            context_rows,
            key=lambda row: (
                -(row["sample_size"]),
                row["context_key"],
            ),
        )[:20],
    }


def _experience_horizon_reached(
    *,
    price_series: list[PricePoint],
    entry_day: date,
    as_of: date,
    horizon: int,
) -> bool:
    entry_idx = _index_on_or_before(price_series, entry_day)
    if entry_idx is None:
        return False
    as_of_idx = _index_on_or_before(price_series, as_of)
    if as_of_idx is None:
        return False
    return as_of_idx - entry_idx >= horizon


def _failure_memory_context_audit(
    blocked_deployments: list[dict[str, Any]],
    *,
    interventions: list[dict[str, Any]] | None = None,
    deployments: list[dict[str, Any]] | None = None,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    if interventions is not None:
        sources: list[dict[str, Any]] = list(interventions)
    else:
        sources = list(blocked_deployments or [])
        for item in deployments or []:
            if item.get("action") == "probe":
                sources.append(item)
    for item in sources:
        context = item.get("memory_context") or {}
        context_key = str(item.get("context_key") or context.get("context_key") or "unknown")
        context_state = str(context.get("rotation_state") or "")
        context_sector = context.get("sector")
        context_regime = context.get("regime")
        if interventions is not None:
            event_day = _parse_date(item.get("entry_date") or item.get("would_have_entry_date"))
            alpha_20d = item.get("future_20d_alpha")
            is_blocked = bool(item.get("would_block") or item.get("memory_would_block"))
            memory_action = item.get("memory_action") or "allow"
            memory_final_score = item.get("memory_adjusted_score")
        else:
            event_day = _parse_date(
                item.get("would_have_entry_date")
                or item.get("entry_date")
                or item.get("date")
            )
            alpha_20d = (
                _forward_alpha_from_entry(
                    ticker=str(item.get("ticker") or ""),
                    entry_day=event_day,
                    price_series=price_series,
                    benchmark_series=benchmark_series,
                    horizon=20,
                )
                if event_day is not None
                else None
            )
            is_blocked = item.get("memory_action") == "block"
            memory_action = item.get("memory_action", "block")
            memory_final_score = item.get("memory_final_score") or item.get("memory_adjusted_score")
        if event_day is None:
            continue
        ticker = str(item.get("ticker") or "")
        if not ticker:
            continue
        rows.append({
            "ticker": ticker,
            "date": item.get("date"),
            "entry_date": item.get("entry_date") or item.get("would_have_entry_date"),
            "memory_action": memory_action,
            "memory_state": item.get("memory_state", "unknown"),
            "memory_adjustment": item.get("memory_adjustment"),
            "memory_final_score": memory_final_score,
            "context_key": context_key,
            "context_rotation_state": context_state,
            "context_sector": context_sector,
            "context_regime": context_regime,
            "is_blocked": is_blocked,
            "forward_alpha_20d": _round_optional(alpha_20d),
            "entry_rank_bucket": context.get("entry_rank_bucket") or item.get("entry_rank_bucket"),
            "entry_quality_bucket": context.get("entry_quality_bucket") or item.get("entry_quality_bucket"),
            "extension_bucket": context.get("extension_bucket") or item.get("extension_bucket"),
        })
    by_context: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_context[str(row.get("context_key") or "unknown")].append(row)
    context_rows = []
    for key, group in by_context.items():
        values = [
            float(row["forward_alpha_20d"])
            for row in group
            if row.get("forward_alpha_20d") is not None
        ]
        blocked = sum(1 for row in group if row.get("is_blocked"))
        context_rows.append({
            "context_key": key,
            "sample_size": len(group),
            "blocked_count": blocked,
            "avg_forward_alpha_20d": round(statistics.mean(values), 6) if values else None,
            "win_rate_20d": round(sum(v > 0 for v in values) / len(values), 4) if values else None,
            "examples": group[:5],
        })
    context_rows.sort(key=lambda row: (-(row["sample_size"]), row["context_key"]))
    return {
        "rows": rows[:200],
        "by_context": context_rows[:50],
        "best_contexts": sorted(context_rows, key=lambda row: (
            row["avg_forward_alpha_20d"] is None,
            -(row["avg_forward_alpha_20d"] or 0.0),
            -row["sample_size"],
        ))[:15],
        "worst_contexts": sorted(context_rows, key=lambda row: (
            row["avg_forward_alpha_20d"] is None,
            row["avg_forward_alpha_20d"] or 0.0,
            -row["sample_size"],
        ))[:15],
    }


def _memory_action_audit(
    deployments: list[dict[str, Any]],
    *,
    blocked_deployments: list[dict[str, Any]] | None = None,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for item in deployments:
        if item.get("action") != "probe":
            continue
        entry_day = _parse_date(item.get("entry_date")) or _parse_date(item.get("date"))
        if entry_day is None:
            continue
        ticker = str(item.get("ticker") or "")
        alpha_20d = _forward_alpha_from_entry(
            ticker=ticker,
            entry_day=entry_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            horizon=20,
        )
        rows.append({
            "ticker": ticker,
            "date": item.get("date"),
            "entry_date": item.get("entry_date"),
            "memory_action": item.get("memory_action") or "unknown",
            "memory_state": item.get("memory_state") or "unknown",
            "max_size_multiplier": item.get("max_size_multiplier"),
            "forward_alpha_20d": _round_optional(alpha_20d),
        })
    if blocked_deployments:
        for item in blocked_deployments:
            entry_day = (
                _parse_date(item.get("would_have_entry_date"))
                or _parse_date(item.get("entry_date"))
                or _parse_date(item.get("date"))
            )
            if entry_day is None:
                continue
            ticker = str(item.get("ticker") or "")
            alpha_20d = _forward_alpha_from_entry(
                ticker=ticker,
                entry_day=entry_day,
                price_series=price_series,
                benchmark_series=benchmark_series,
                horizon=20,
            )
            action = str(item.get("memory_action") or "").strip().lower()
            if not action:
                risk_off_action = str(item.get("risk_off_action") or "").lower()
                action = (
                    "block" if risk_off_action == "block"
                    else "allow_reduced" if risk_off_action == "downsize"
                    else "block"
                )
            rows.append({
                "ticker": ticker,
                "date": item.get("date"),
                "entry_date": str(
                    item.get("would_have_entry_date") or item.get("entry_date") or ""
                ),
                "memory_action": action or "block",
                "memory_state": item.get("memory_state") or "blocked",
                "max_size_multiplier": item.get("max_size_multiplier", 0.0),
                "forward_alpha_20d": _round_optional(alpha_20d),
            })
    by_action: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_state: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_action[str(row["memory_action"])].append(row)
        by_state[str(row["memory_state"])].append(row)
    return {
        "by_action": {
            action: _memory_outcome_bucket(group)
            for action, group in sorted(by_action.items())
        },
        "by_state": {
            state: _memory_outcome_bucket(group)
            for state, group in sorted(by_state.items())
        },
    }


def _memory_outcome_bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
    values = [
        float(row["forward_alpha_20d"])
        for row in rows
        if row.get("forward_alpha_20d") is not None
    ]
    return {
        "count": len(rows),
        "sample_size": len(values),
        "avg_forward_alpha_20d": round(statistics.mean(values), 6) if values else None,
        "win_rate_20d": round(sum(v > 0 for v in values) / len(values), 4) if values else None,
        "examples": rows[:10],
    }


def _forward_alpha_from_entry(
    *,
    ticker: str,
    entry_day: date,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
    horizon: int,
) -> float | None:
    ticker_ret = _future_return(price_series.get(ticker, []), entry_day, horizon)
    bench_ret = _future_return(benchmark_series, entry_day, horizon)
    if ticker_ret is None or bench_ret is None:
        return None
    return ticker_ret - bench_ret


def _contribution_analysis(
    trades: list[dict[str, Any]],
    initial_cash: float,
) -> dict[str, Any]:
    by_ticker: dict[str, dict[str, Any]] = {}
    for trade in trades:
        ticker = str(trade.get("ticker") or "unknown")
        bucket = by_ticker.setdefault(
            ticker,
            {
                "ticker": ticker,
                "trade_count": 0,
                "pnl": 0.0,
                "pnl_contribution_pct": 0.0,
                "hard_stop_count": 0,
            },
        )
        pnl = float(trade.get("pnl") or 0.0)
        bucket["trade_count"] += 1
        bucket["pnl"] += pnl
        bucket["pnl_contribution_pct"] += pnl / initial_cash if initial_cash else 0.0
        bucket["hard_stop_count"] += int(trade.get("exit_trigger") == "hard_stop")
    rows = []
    for row in by_ticker.values():
        rows.append({
            **row,
            "pnl": round(row["pnl"], 2),
            "pnl_contribution_pct": round(row["pnl_contribution_pct"], 6),
        })
    rows.sort(key=lambda row: row["pnl_contribution_pct"])
    return {
        "top_loss_contributors": rows[:10],
        "top_gain_contributors": list(reversed(rows[-10:])),
    }


def _trade_attribution_analysis(trades: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for trade in trades:
        contribution = float(
            trade.get("portfolio_contribution_pct")
            if trade.get("portfolio_contribution_pct") is not None
            else trade.get("pnl_contribution_pct") or 0.0
        )
        rows.append({
            "ticker": trade.get("ticker"),
            "entry_date": trade.get("entry_date"),
            "exit_date": trade.get("exit_date"),
            "entry_rank": trade.get("entry_rank"),
            "entry_reason": trade.get("entry_reason") or [],
            "exit_reason": trade.get("exit_reason"),
            "exit_trigger": trade.get("exit_trigger"),
            "return_pct": trade.get("return_pct"),
            "alpha_pct": trade.get("alpha_pct"),
            "portfolio_contribution_pct": round(contribution, 6),
            "pnl": trade.get("pnl"),
        })
    loss_rows = sorted(rows, key=lambda row: row["portfolio_contribution_pct"])
    gain_rows = sorted(
        rows,
        key=lambda row: row["portfolio_contribution_pct"],
        reverse=True,
    )
    total_loss = abs(
        sum(
            row["portfolio_contribution_pct"]
            for row in rows
            if row["portfolio_contribution_pct"] < 0
        )
    )
    top5_loss = abs(
        sum(
            row["portfolio_contribution_pct"]
            for row in loss_rows[:5]
            if row["portfolio_contribution_pct"] < 0
        )
    )
    return {
        "completed_trade_count": len(rows),
        "top_winning_trades": gain_rows[:10],
        "top_losing_trades": loss_rows[:10],
        "top_loss_contributors": loss_rows[:10],
        "top5_loss_share_of_total_trade_losses": (
            round(top5_loss / total_loss, 4) if total_loss else None
        ),
    }


def _exit_attribution_analysis(
    trades: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for trade in trades:
        ticker = str(trade.get("ticker") or "")
        exit_day = _parse_date(trade.get("exit_date"))
        if not ticker or exit_day is None:
            continue
        row = {
            "ticker": ticker,
            "exit_date": exit_day.isoformat(),
            "exit_trigger": trade.get("exit_trigger"),
            "exit_reason": trade.get("exit_reason"),
            "entry_rank": trade.get("entry_rank"),
        }
        for horizon in (5, 10, 20):
            fut = _future_return(price_series.get(ticker, []), exit_day, horizon)
            bench = _future_return(benchmark_series, exit_day, horizon)
            alpha = None if fut is None or bench is None else fut - bench
            row[f"future_{horizon}d_return"] = _round_optional(fut)
            row[f"future_{horizon}d_alpha"] = _round_optional(alpha)
        rows.append(row)
    by_trigger: dict[str, dict[str, Any]] = {}
    for row in rows:
        trigger = str(row.get("exit_trigger") or "unknown")
        bucket = by_trigger.setdefault(trigger, {"trigger": trigger, "rows": []})
        bucket["rows"].append(row)
    grouped = {}
    for trigger, bucket in by_trigger.items():
        trigger_rows = bucket["rows"]
        grouped[trigger] = {
            "exit_count": len(trigger_rows),
            "future_5d_alpha": _mean_win([row.get("future_5d_alpha") for row in trigger_rows]),
            "future_10d_alpha": _mean_win([row.get("future_10d_alpha") for row in trigger_rows]),
            "future_20d_alpha": _mean_win([row.get("future_20d_alpha") for row in trigger_rows]),
            "regret_20d": _mean_win([row.get("future_20d_alpha") for row in trigger_rows]),
            "examples": trigger_rows[:10],
        }
    return {
        "by_trigger": grouped,
        "top_regret_exits": sorted(
            [
                row for row in rows
                if row.get("future_20d_alpha") is not None
            ],
            key=lambda row: row["future_20d_alpha"],
            reverse=True,
        )[:20],
    }


def _shakeout_guard_audit(
    events: list[dict[str, Any]],
    *,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    rows = []
    for event in events:
        day = _parse_date(event.get("date"))
        ticker = str(event.get("ticker") or "")
        if day is None or not ticker:
            continue
        row = dict(event)
        for horizon in (5, 10, 20):
            fut = _future_return(price_series.get(ticker, []), day, horizon)
            bench = _future_return(benchmark_series, day, horizon)
            alpha = None if fut is None or bench is None else fut - bench
            row[f"future_{horizon}d_alpha"] = _round_optional(alpha)
        rows.append(row)
    return {
        "event_count": len(rows),
        "future_5d_alpha": _mean_win([row.get("future_5d_alpha") for row in rows]),
        "future_10d_alpha": _mean_win([row.get("future_10d_alpha") for row in rows]),
        "future_20d_alpha": _mean_win([row.get("future_20d_alpha") for row in rows]),
        "events": rows[:50],
    }


def _risk_budget_multiplier(
    world_snapshot: dict[str, Any],
    enabled: bool,
) -> float:
    if not enabled:
        return 1.0
    calibration = world_snapshot.get("regime_calibration") or {}
    multiplier = calibration.get("risk_budget_multiplier")
    if multiplier is not None:
        return max(0.0, min(1.0, float(multiplier)))
    regime = world_snapshot.get("market_regime")
    if regime == RISK_OFF:
        return 0.4
    if regime == RISK_ON:
        return 0.9
    return 0.7


def _resolve_total_exposure_pct(
    world_snapshot: dict[str, Any],
    enabled: bool,
    max_total_exposure_pct: float | None,
) -> float:
    base = _risk_budget_multiplier(world_snapshot, enabled)
    if max_total_exposure_pct is None:
        return base
    cap = max(0.0, min(1.0, float(max_total_exposure_pct)))
    return min(base, cap)


def _candidate_event_quality(candidate: dict[str, Any]) -> str:
    agent = candidate.get("agent_replay") or {}
    event_gate = agent.get("event_gate") or {}
    return str(event_gate.get("news_quality") or event_gate.get("event_quality") or "").lower()


def _candidate_setup_key(candidate: dict[str, Any]) -> str:
    agent = candidate.get("agent_replay") or {}
    event_gate = agent.get("event_gate") or {}
    event_type = str(event_gate.get("event_type") or "price_action").lower()
    entry_state = str(candidate.get("entry_state") or "unknown").upper()
    return _memory_setup_key(event_type, entry_state)


def _memory_setup_key(event_type: str, entry_state: str) -> str:
    entry_bucket = str(entry_state or "unknown").upper()
    if entry_bucket in {"SCALE", "SCALE_ALLOWED"}:
        entry_bucket = "SCALE"
    elif entry_bucket == "CONFIRMED":
        entry_bucket = "CONFIRMED"
    elif entry_bucket == "PROBE":
        entry_bucket = "PROBE"
    else:
        entry_bucket = "UNCONFIRMED"
    return f"{str(event_type or 'price_action').lower()}:{entry_bucket}"


def _reclaim_features(
    *,
    ticker: str,
    day: date,
    price_series: dict[str, list[PricePoint]],
    benchmark_series: list[PricePoint],
) -> dict[str, Any]:
    series = price_series.get(ticker, [])
    idx = _index_on_or_before(series, day)
    if idx is None:
        return {
            "price_reclaimed_20dma": False,
            "relative_strength_recovered": False,
            "return_10d": None,
            "relative_strength_10d": None,
            "relative_strength_20d": None,
            "price_vs_20dma": None,
        }
    closes = [p.close for p in series[: idx + 1]]
    current = closes[-1]
    sma20 = _sma(closes, 20)
    ret10 = _past_return(series, idx, 10)
    rel10 = _relative_return_from_series(series, benchmark_series, day, 10)
    rel20 = _relative_return_from_series(series, benchmark_series, day, 20)
    price_vs_20dma = _return(sma20, current) if sma20 else None
    return {
        "price_reclaimed_20dma": bool(price_vs_20dma is not None and price_vs_20dma >= 0),
        "relative_strength_recovered": bool(
            (rel10 is not None and rel10 > 0) or (rel20 is not None and rel20 > 0)
        ),
        "return_10d": _round_optional(ret10),
        "relative_strength_10d": _round_optional(rel10),
        "relative_strength_20d": _round_optional(rel20),
        "price_vs_20dma": _round_optional(price_vs_20dma),
    }


def _relative_return_from_series(
    series: list[PricePoint],
    benchmark_series: list[PricePoint],
    day: date,
    horizon: int,
) -> float | None:
    idx = _index_on_or_before(series, day)
    bench_idx = _index_on_or_before(benchmark_series, day)
    if idx is None or bench_idx is None:
        return None
    ret = _past_return(series, idx, horizon)
    bench_ret = _past_return(benchmark_series, bench_idx, horizon)
    if ret is None or bench_ret is None:
        return None
    return ret - bench_ret


def _effective_memory_gate(
    *,
    ticker: str,
    raw_gate: dict[str, Any],
    enabled: bool,
    shadow_only: bool = False,
) -> dict[str, Any]:
    if enabled and shadow_only:
        out = dict(raw_gate)
        out["memory_would_block"] = str(out.get("memory_action") or "").lower() == "block"
        if out["memory_would_block"] and out.get("max_size_multiplier", 1.0) <= 0.0:
            out["max_size_multiplier"] = 1.0
            out["reason"] = (
                f"{out.get('reason', '')} (shadow mode: keep deployment)"
            ).strip()
        return out
    if enabled:
        out = dict(raw_gate)
        out["memory_would_block"] = str(out.get("memory_action") or "").lower() == "block"
        return out
    return {
        "ticker": ticker,
        "memory_state": "disabled",
        "memory_action": "allow",
        "deployment_allowed": True,
        "max_size_multiplier": 1.0,
        "reason": "Failure memory disabled for this replay variant.",
        "features": raw_gate.get("features", {}),
        "memory_adjustment": 0.0,
        "final_score": raw_gate.get("final_score"),
        "failure_score": raw_gate.get("failure_score"),
        "survivor_score": raw_gate.get("survivor_score"),
        "memory_would_block": False,
    }


def _hit_table(rows: list[dict[str, Any]], key: str, value_key: str) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row.get(key) or "unknown")].append(row)
    out = {}
    for name, group in groups.items():
        values = [float(r[value_key]) for r in group if r.get(value_key) is not None]
        hits = [bool(r.get("hit", r.get("success"))) for r in group]
        out[name] = {
            "sample_size": len(group),
            "hit_rate": round(sum(hits) / len(hits), 4) if hits else None,
            "avg_outcome": round(statistics.mean(values), 6) if values else None,
            "median_outcome": round(statistics.median(values), 6) if values else None,
        }
    return out


def _mean_win(values: list[float | None]) -> dict[str, Any]:
    clean = [float(v) for v in values if v is not None and not math.isnan(float(v))]
    return {
        "sample_size": len(clean),
        "mean_alpha": round(statistics.mean(clean), 6) if clean else None,
        "median_alpha": round(statistics.median(clean), 6) if clean else None,
        "win_rate": round(sum(v > 0 for v in clean) / len(clean), 4) if clean else None,
    }


def _run_layer_ablation(
    *,
    start_date: date,
    end_date: date,
    universe: tuple[str, ...],
    benchmark: str,
    rebalance_days: int,
    initial_cash: float,
    max_position_pct: float,
    news_window_days: int,
    min_dollar_volume: float,
    fetch_news: bool,
) -> dict[str, Any]:
    variants = {
        "baseline": ReplayPolicy(),
        "regime_calibrated": ReplayPolicy(enable_regime_calibration=True),
        "failure_memory": ReplayPolicy(enable_failure_memory=True),
        "both": ReplayPolicy(
            enable_regime_calibration=True,
            enable_failure_memory=True,
        ),
    }
    out: dict[str, Any] = {}
    reports: dict[str, dict[str, Any]] = {}
    for name, variant in variants.items():
        report = run_replay(
            start_date=start_date,
            end_date=end_date,
            universe=universe,
            benchmark=benchmark,
            rebalance_days=rebalance_days,
            initial_cash=initial_cash,
            max_position_pct=max_position_pct,
            news_window_days=news_window_days,
            min_dollar_volume=min_dollar_volume,
            fetch_news=fetch_news,
            policy=variant,
        )
        reports[name] = report
        lm = report["layer_metrics"]
        out[name] = {
            "regime": lm["regime"],
            "deployment": lm["deployment"],
            "portfolio": lm["portfolio"],
            "contribution": lm["contribution"],
            "rotation": lm["rotation"],
            "ticker_memory": lm["ticker_memory"][:10],
            "opportunity": lm["opportunity"],
            "thesis": lm["thesis"],
        }
    baseline = reports["baseline"]
    for name, report in reports.items():
        if name == "baseline":
            continue
        out[name]["trade_diff_vs_baseline"] = _trade_diff_report(baseline, report)
    return out


def _trade_diff_report(
    baseline: dict[str, Any],
    variant: dict[str, Any],
) -> dict[str, Any]:
    base_entries = _deployment_entries(baseline.get("deployments") or [])
    var_entries = _deployment_entries(variant.get("deployments") or [])
    base_counter = Counter(_entry_key(row) for row in base_entries)
    var_counter = Counter(_entry_key(row) for row in var_entries)
    removed_keys = list((base_counter - var_counter).elements())
    added_keys = list((var_counter - base_counter).elements())
    removed_entries = _entries_for_keys(base_entries, removed_keys)
    added_entries = _entries_for_keys(var_entries, added_keys)
    resized_entries = _resized_entries(base_entries, var_entries)
    base_by_ticker = Counter(row["ticker"] for row in base_entries)
    var_by_ticker = Counter(row["ticker"] for row in var_entries)
    tickers = sorted(set(base_by_ticker) | set(var_by_ticker))
    ticker_diff = [
        {
            "ticker": ticker,
            "baseline_entries": base_by_ticker.get(ticker, 0),
            "variant_entries": var_by_ticker.get(ticker, 0),
            "delta": var_by_ticker.get(ticker, 0) - base_by_ticker.get(ticker, 0),
        }
        for ticker in tickers
        if base_by_ticker.get(ticker, 0) != var_by_ticker.get(ticker, 0)
    ]
    ticker_diff.sort(key=lambda row: (row["delta"], row["ticker"]))
    blocked = variant.get("blocked_deployments") or []
    removed_tickers = sorted({row["ticker"] for row in removed_entries})
    blocked_tickers = sorted({str(row.get("ticker")) for row in blocked})
    return {
        "baseline_entries": len(base_entries),
        "variant_entries": len(var_entries),
        "baseline_closed_trades": len(baseline.get("trades") or []),
        "variant_closed_trades": len(variant.get("trades") or []),
        "removed_entry_count": len(removed_entries),
        "added_entry_count": len(added_entries),
        "resized_entry_count": len(resized_entries),
        "total_amount_delta": round(
            sum(float(row.get("amount_delta") or 0.0) for row in resized_entries),
            2,
        ),
        "removed_tickers": removed_tickers,
        "added_tickers": sorted({row["ticker"] for row in added_entries}),
        "blocked_tickers": blocked_tickers,
        "blocked_but_not_removed_tickers": sorted(set(blocked_tickers) - set(removed_tickers)),
        "ticker_entry_diff": ticker_diff[:50],
        "removed_entries": removed_entries[:50],
        "added_entries": added_entries[:50],
        "resized_entries": resized_entries[:50],
    }


def _deployment_entries(deployments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in deployments if row.get("action") == "probe"]


def _entry_key(row: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(row.get("ticker") or ""),
        str(row.get("date") or ""),
        str(row.get("entry_date") or row.get("date") or ""),
    )


def _entries_for_keys(
    entries: list[dict[str, Any]],
    keys: list[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    wanted = Counter(keys)
    out = []
    for row in entries:
        key = _entry_key(row)
        if wanted[key] <= 0:
            continue
        wanted[key] -= 1
        out.append({
            "ticker": row.get("ticker"),
            "date": row.get("date"),
            "entry_date": row.get("entry_date"),
            "amount": row.get("amount"),
            "grade": row.get("grade"),
            "score": row.get("score"),
            "market_regime": row.get("market_regime"),
            "memory_state": row.get("memory_state"),
            "memory_action": row.get("memory_action"),
            "max_size_multiplier": row.get("max_size_multiplier"),
            "thesis": row.get("thesis"),
        })
    return out


def _resized_entries(
    baseline_entries: list[dict[str, Any]],
    variant_entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    baseline_by_key = {_entry_key(row): row for row in baseline_entries}
    variant_by_key = {_entry_key(row): row for row in variant_entries}
    rows = []
    for key in sorted(set(baseline_by_key) & set(variant_by_key)):
        base = baseline_by_key[key]
        variant = variant_by_key[key]
        base_amount = float(base.get("amount") or 0.0)
        variant_amount = float(variant.get("amount") or 0.0)
        if abs(base_amount - variant_amount) < 0.01:
            continue
        rows.append({
            "ticker": variant.get("ticker"),
            "date": variant.get("date"),
            "entry_date": variant.get("entry_date"),
            "baseline_amount": round(base_amount, 2),
            "variant_amount": round(variant_amount, 2),
            "amount_delta": round(variant_amount - base_amount, 2),
            "memory_state": variant.get("memory_state"),
            "memory_action": variant.get("memory_action"),
            "max_size_multiplier": variant.get("max_size_multiplier"),
            "memory_reason": variant.get("memory_reason"),
        })
    rows.sort(key=lambda row: (row["amount_delta"], row["ticker"] or ""))
    return rows


def _sma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return statistics.mean(values[-window:])


def _past_return(series: list[PricePoint], idx: int, horizon: int) -> float | None:
    if idx < horizon:
        return None
    return _return(series[idx - horizon].close, series[idx].close)


def _relative_return(
    price_series: dict[str, list[PricePoint]],
    ticker: str,
    benchmark: str,
    day: date,
    horizon: int,
) -> float | None:
    left = price_series.get(ticker, [])
    right = price_series.get(benchmark, [])
    left_idx = _index_on_or_before(left, day)
    right_idx = _index_on_or_before(right, day)
    if left_idx is None or right_idx is None:
        return None
    left_ret = _past_return(left, left_idx, horizon)
    right_ret = _past_return(right, right_idx, horizon)
    if left_ret is None or right_ret is None:
        return None
    return left_ret - right_ret


def _style_breadth(price_series: dict[str, list[PricePoint]], day: date) -> float:
    tickers = ("XLK", "SMH", "IWM", "XLF", "XLV", "XLY", "ITA")
    comparisons = []
    for ticker in tickers:
        rel = _relative_return(price_series, ticker, "SPY", day, 10)
        if rel is not None:
            comparisons.append(rel > 0)
    if not comparisons:
        return 50.0
    return 100.0 * sum(comparisons) / len(comparisons)


def _rotation_score_for(groups: dict[str, Any], name: str) -> float | None:
    row = groups.get(name)
    if not isinstance(row, dict) or row.get("rotation_score") is None:
        return None
    return float(row["rotation_score"])


def _round_optional(value: float | None) -> float | None:
    return None if value is None else round(float(value), 6)


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _portfolio_mark(
    *,
    day: date,
    cash: float,
    positions: dict[str, ReplayPosition],
    price_series: dict[str, list[PricePoint]],
) -> dict[str, Any]:
    pos_value = _positions_value(positions, price_series, day)
    return {
        "date": day.isoformat(),
        "cash": round(cash, 2),
        "positions_value": round(pos_value, 2),
        "net_liquidation": round(cash + pos_value, 2),
        "position_count": len(positions),
        "holdings": sorted(positions),
    }


def _positions_value(
    positions: dict[str, ReplayPosition],
    price_series: dict[str, list[PricePoint]],
    day: date,
) -> float:
    total = 0.0
    for ticker, pos in positions.items():
        if day < pos.entry_date:
            total += pos.shares * pos.entry_price
            continue
        point = _point_on_or_before(price_series.get(ticker, []), day)
        if point:
            total += pos.shares * point.close
    return total


def _ranked_styles(groups: dict[str, Any], *, reverse: bool) -> list[dict[str, Any]]:
    rows = [
        row for row in groups.values()
        if isinstance(row, dict) and row.get("style") != "Cash"
    ]
    return sorted(rows, key=lambda r: float(r.get("rotation_score") or 0), reverse=reverse)


def _style_etf(style: str) -> str | None:
    for group in STYLE_GROUPS:
        if group.name == style and group.tickers:
            return group.tickers[0]
    return None


def _future_return(series: list[PricePoint], day: date, horizon: int) -> float | None:
    idx = _index_on_or_before(series, day)
    if idx is None:
        return None
    future_idx = idx + horizon
    if future_idx >= len(series):
        return None
    return _return(series[idx].close, series[future_idx].close)


def _index_on_or_before(series: list[PricePoint], day: date) -> int | None:
    indexes = [idx for idx, point in enumerate(series) if point.day <= day]
    return indexes[-1] if indexes else None


def _point_on_or_before(series: list[PricePoint], day: date) -> PricePoint | None:
    idx = _index_on_or_before(series, day)
    return None if idx is None else series[idx]


def _previous_point(series: list[PricePoint], day: date) -> PricePoint | None:
    idx = _index_on_or_before(series, day)
    if idx is None or idx <= 0:
        return None
    return series[idx - 1]


def _next_point(series: list[PricePoint], day: date) -> PricePoint | None:
    for point in series:
        if point.day > day:
            return point
    return None


def _trading_days_between(series: list[PricePoint], start: date, end: date) -> int:
    return sum(1 for point in series if start <= point.day <= end)


def _max_drawdown(values: list[float]) -> float:
    peak = values[0] if values else 0.0
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = min(worst, _return(peak, value) if peak else 0.0)
    return worst


def _thesis_from_signal(ticker: str, signal: dict[str, Any]) -> str:
    agent = signal.get("agent_replay") or {}
    event_gate = agent.get("event_gate") or {}
    event_type = event_gate.get("event_type") or "price_action"
    entry = (agent.get("entry_state_machine") or {}).get("state") or "unknown"
    grade = (agent.get("opportunity_grade") or {}).get("grade") or "unknown"
    return f"{ticker}:{event_type}:grade_{grade}:entry_{entry}"


def _normalize_event_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _coarse_event_type_from_row(row: dict[str, Any]) -> str:
    thesis = str(row.get("thesis") or "")
    parts = thesis.split(":")
    if len(parts) >= 2 and parts[1]:
        return parts[1].lower()
    agent = row.get("agent_replay") if isinstance(row.get("agent_replay"), dict) else {}
    event_gate = agent.get("event_gate") if isinstance(agent.get("event_gate"), dict) else {}
    return str(event_gate.get("event_type") or "price_only").lower()


def _labels_from_direct_event(event: dict[str, Any]) -> list[str]:
    text = _normalize_event_text(
        " ".join(
            str(event.get(key) or "")
            for key in ("event_type", "event_subtype", "direction", "source_title", "title")
        )
    )
    labels: list[str] = []
    if "earnings" in text:
        if any(token in text for token in ("miss", "cut", "lower", "downgrade")):
            labels.append("Earnings Miss")
        elif any(token in text for token in ("beat", "strong", "raise", "improve")):
            labels.append("Earnings Beat")
        else:
            labels.append("Earnings Beat")
    if "guidance" in text:
        if any(token in text for token in ("cut", "lower", "miss")):
            labels.append("Guidance Cut")
        elif any(token in text for token in ("raise", "improve", "strong")):
            labels.append("Guidance Raise")
    if "analyst" in text or "target" in text:
        if any(token in text for token in ("downgrade", "underperform", "cut")):
            labels.append("Analyst Downgrade")
        else:
            labels.append("Analyst Upgrade")
    if any(token in text for token in ("contract", "award", "procurement", "government")):
        labels.append("Government Contract")
    if "launch" in text or "unveil" in text or "new chip" in text or "new product" in text:
        labels.append("Product Launch")
    if "partnership" in text or "partner" in text or "collaboration" in text:
        labels.append("Partnership")
    if any(token in text for token in ("acquisition", "acquire", "merger", "m&a")):
        labels.append("M&A")
    if "capex" in text or ("ai" in text and "spend" in text):
        labels.append("AI Capex Announcement")
    if any(token in text for token in ("customer win", "major customer", "large customer")):
        labels.append("Large Customer Win")
    if any(token in text for token in ("approval", "approved", "clearance", "fda")):
        labels.append("Regulatory Approval")
    if not labels and any(token in text for token in ("momentum", "breakout", "crowded", "hot stock")):
        labels.append("Sector Momentum")
    return list(dict.fromkeys(labels))


def _fallback_labels_from_coarse_event_type(event_type: str) -> tuple[list[str], str]:
    mapping = {
        "earnings": ["Earnings Beat"],
        "earnings_report": ["Earnings Beat"],
        "earnings_guidance": ["Earnings Beat", "Guidance Raise"],
        "analyst_rating": ["Analyst Upgrade"],
        "analyst_price_target": ["Analyst Upgrade"],
        "product_launch": ["Product Launch"],
        "customer_win": ["Large Customer Win"],
        "market_chatter": ["Sector Momentum"],
        "price_only": ["None"],
        "competition": ["Sector Momentum"],
        "general_news": ["None"],
        "regulation": ["Regulatory Approval"],
        "regulatory_action": ["Regulatory Approval"],
        "commercial_catalyst": ["Large Customer Win", "Partnership"],
    }
    labels = mapping.get(event_type.lower(), ["None"])
    source = "replay_event_type" if event_type.lower() in mapping else "fallback_none"
    return labels, source


def _audit_event_labels_for_row(row: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    direct_events = row.get("audit_event_direct_events")
    if isinstance(direct_events, list):
        labels: list[str] = []
        for event in direct_events:
            if isinstance(event, dict):
                labels.extend(_labels_from_direct_event(event))
        if labels:
            return list(dict.fromkeys(labels)), {
                "source": "direct_event_match",
                "confidence": "high",
            }

    event_type = _coarse_event_type_from_row(row)
    labels, source = _fallback_labels_from_coarse_event_type(event_type)
    confidence = "medium" if source == "replay_event_type" else "low"
    return list(dict.fromkeys(labels)), {"source": source, "confidence": confidence}


def _filter_candidates_by_allowed_event_labels(
    rows: list[dict[str, Any]],
    *,
    allowed_labels: set[str],
    day: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    allowed = {label.strip() for label in allowed_labels if label.strip()}
    if not allowed:
        return rows, {
            "date": day.isoformat(),
            "allowed_labels": [],
            "kept_count": len(rows),
            "filtered_out_count": 0,
            "filtered_out": [],
        }

    kept: list[dict[str, Any]] = []
    filtered_out: list[dict[str, Any]] = []
    for row in rows:
        labels, meta = _audit_event_labels_for_row(row)
        row["audit_event_labels"] = labels
        row["audit_event_attribution_source"] = meta["source"]
        row["audit_event_attribution_confidence"] = meta["confidence"]
        if allowed.intersection(labels):
            kept.append(row)
        else:
            filtered_out.append(
                {
                    "ticker": row.get("ticker"),
                    "labels": labels,
                    "source": meta["source"],
                    "confidence": meta["confidence"],
                }
            )
    return kept, {
        "date": day.isoformat(),
        "allowed_labels": sorted(allowed),
        "kept_count": len(kept),
        "filtered_out_count": len(filtered_out),
        "filtered_out": filtered_out[:25],
    }


def print_walk_forward_report(report: dict[str, Any]) -> None:
    cfg = report["config"]
    summary = report["summary"]
    print("\nAGENT WALK-FORWARD REPLAY")
    print("=" * 72)
    print(
        f"Profile: {cfg['profile']} | "
        f"Train={cfg['train_months']}m Test={cfg['test_months']}m Step={cfg['step_months']}m"
    )
    print(
        f"Validation: {cfg['start_date']} -> {cfg['validation_end']} | "
        f"Benchmark={cfg['benchmark']}"
    )
    holdout = report.get("holdout")
    if holdout:
        print(
            f"Holdout locked: {holdout['holdout_start']} -> {holdout['holdout_end']} "
            f"({holdout['holdout_days']} days)"
        )
    print("\nSummary")
    print(
        f"- windows={summary['window_count']} positive={summary['positive_window_count']} "
        f"rate={_pct(summary['positive_window_rate'])}"
    )
    print(
        f"- mean_return={_pct(summary['mean_return'])} "
        f"median_return={_pct(summary['median_return'])} "
        f"worst_return={_pct(summary['worst_return'])} "
        f"worst_maxdd={_pct(summary['worst_max_drawdown'])}"
    )
    print(
        f"- total_test_trades={summary['total_test_trades']} "
        f"total_blocked={summary['total_blocked']}"
    )
    print("\nWindows")
    for row in report["windows"]:
        s = row["summary"]
        top1 = s.get("top1_failure") or {}
        shadow = s.get("ranking_shadow") or {}
        top1_reasons = (s.get("top1_failure", {}) or {}).get("failure_reason_counts") or {}
        top1_reason_lines = [
            reason for reason, _ in sorted(
                top1_reasons.items(),
                key=lambda item: item[1],
                reverse=True,
            )[:3]
        ]
        print(
            f"- W{row['window_id']}: train {row['train_start']}->{row['train_end']} | "
            f"test {row['test_start']}->{row['test_end']} | "
            f"return={_pct(s['return'])} maxdd={_pct(s['max_drawdown'])} "
            f"trades={s['trades']} blocked={s['blocked']} "
            f"top1_20d={_pct(s['top1_20d_alpha'])} "
            f"saved20d={_pct(s['alpha_saved_20d'])} "
            f"shakeout20d={_pct(s['shakeout_20d_alpha'])} "
            f"top1_win={_pct(top1.get('top1_win_rate'))} "
            f"shadow_delta20d={_pct(shadow.get('avg_shadow_delta_20d'))}"
        )
        if top1_reason_lines:
            print(f"  - Top1 reasons(top3): {', '.join(top1_reason_lines)}")
        if shadow.get("switch_count"):
            print(
                f"  - Shadow: switch={shadow.get('switch_count')} "
                f"avoided_loss={shadow.get('avoided_loss_count')} "
                f"missed_winner={shadow.get('missed_winner_count')}"
            )


def print_walk_forward_matrix_report(report: dict[str, Any]) -> None:
    cfg = report["config"]
    print("\nAGENT WALK-FORWARD MATRIX")
    print("=" * 72)
    print(
        f"Profile: {cfg['profile']} | "
        f"Validation: {cfg['start_date']} -> {cfg['validation_end']} | "
        f"Benchmark={cfg['benchmark']}"
    )
    holdout = report.get("holdout")
    if holdout:
        print(
            f"Holdout locked: {holdout['holdout_start']} -> {holdout['holdout_end']} "
            f"({holdout['holdout_days']} days)"
        )
    print("\nMatrix")
    for row in report["matrix"]:
        s = row["summary"]
        worst = s.get("worst_window") or {}
        worst_dd = s.get("worst_drawdown_window") or {}
        top1_fail = s.get("top1_failure_summary") or {}
        shadow = s.get("ranking_shadow_summary") or {}
        print(
            f"- Train {row['train_months']}M / Test {row['test_months']}M: "
            f"positive={_pct(s['positive_window_rate'])} "
            f"mean={_pct(s['mean_return'])} median={_pct(s['median_return'])} "
            f"worst={_pct(s['worst_return'])} "
            f"worst_window=W{worst.get('window_id')} "
            f"{worst.get('test_start')}->{worst.get('test_end')} "
            f"worst_dd={_pct(s['worst_max_drawdown'])} "
            f"top1_win={_pct(top1_fail.get('top1_win_rate'))} "
            f"shadow_switches={shadow.get('switch_count')} "
            f"dd_window=W{worst_dd.get('window_id')}"
        )


def print_report(report: dict[str, Any]) -> None:
    lm = report["layer_metrics"]
    print("\nPRODUCTION WORKFLOW REPLAY")
    print("=" * 72)
    cfg = report["config"]
    print(
        f"Period: {cfg['start_date']} -> {cfg['end_date']} | "
        f"rebalance={cfg['rebalance_days']} trading day(s)"
    )
    print(f"World snapshots: {lm['world_model']['snapshot_count']}")
    print("\nRegime Accuracy")
    for regime, row in lm["regime"].items():
        print(
            f"- {regime}: n={row['sample_size']} hit={_pct(row['hit_rate'])} "
            f"avg10d={_pct(row['avg_outcome'])}"
        )
    print("\nRotation Alpha")
    for horizon, row in lm["rotation"].items():
        if not isinstance(row, dict) or horizon == "examples":
            continue
        print(
            f"- {horizon}: n={row['sample_size']} mean={_pct(row['mean_alpha'])} "
            f"win={_pct(row['win_rate'])}"
        )
    print("\nOpportunity Alpha")
    for bucket, row in lm["opportunity"].items():
        print(
            f"- {bucket}: "
            + ", ".join(
                f"{h} mean={_pct(vals['mean_alpha'])} win={_pct(vals['win_rate'])}"
                for h, vals in row.items()
                if h.endswith("d")
            )
        )
    print("\nDeployment / Portfolio")
    trades = lm["deployment"]["trade_metrics"]
    port = lm["portfolio"]
    print(
        f"- deployments={lm['deployment']['deployment_count']} "
        f"blocked={lm['deployment'].get('blocked_count', 0)} "
        f"trades={trades.get('trade_count')} mean_alpha={_pct(trades.get('mean_alpha'))}"
    )
    print(
        f"- net_liq={port.get('end_value')} total_return={_pct(port.get('total_return'))} "
        f"max_dd={_pct(port.get('max_drawdown'))}"
    )
    print("\nContribution")
    contribution = lm.get("contribution") or {}
    winners = contribution.get("top_gain_contributors") or []
    losers = contribution.get("top_loss_contributors") or []
    if winners:
        print("- Top Winners")
        for row in winners[:5]:
            print(
                f"  - {row['ticker']}: pnl={row['pnl']:+.2f} "
                f"contribution={_pct(row['pnl_contribution_pct'])} "
                f"trades={row['trade_count']}"
            )
    if losers:
        print("- Top Losers")
        for row in losers[:5]:
            print(
                f"  - {row['ticker']}: pnl={row['pnl']:+.2f} "
                f"contribution={_pct(row['pnl_contribution_pct'])} "
                f"hard_stops={row['hard_stop_count']}"
            )
    attribution = lm.get("trade_attribution") or {}
    losing_trades = attribution.get("top_losing_trades") or []
    if losing_trades:
        print("- Top Losing Trades")
        for row in losing_trades[:5]:
            print(
                f"  - {row.get('ticker')} rank={row.get('entry_rank')} "
                f"{row.get('entry_date')}->{row.get('exit_date')} "
                f"alpha={_pct((row.get('alpha_pct') or 0) / 100.0)} "
                f"contribution={_pct(row.get('portfolio_contribution_pct'))} "
                f"exit={row.get('exit_trigger')}"
            )
        share = attribution.get("top5_loss_share_of_total_trade_losses")
        print(f"- Top5 losing trades share={_pct(share)}")
    audit = lm["deployment"].get("failure_memory_audit") or {}
    blocked = lm["deployment"].get("blocked_metrics") or {}
    action_audit = (lm["deployment"].get("memory_action_audit") or {}).get("by_action") or {}
    intervention_audit = lm["deployment"].get("memory_intervention_audit") or {}
    intervention_context = lm["deployment"].get("failure_memory_context_audit") or {}
    experience_patterns = (lm["deployment"].get("experience_patterns") or {})
    print("\nAudit")
    print(
        f"- Failure Memory: blocked={audit.get('blocked_count', 0)} "
        f"avg_blocked_alpha20d={_pct(audit.get('avg_blocked_alpha_20d'))} "
        f"avg_saved20d={_pct(audit.get('avg_alpha_saved_20d'))}"
    )
    if blocked.get("examples"):
        print("- Blocked Examples")
        for row in blocked["examples"][:5]:
            print(
                f"  - {row.get('ticker')}: date={row.get('date')} "
                f"reason={row.get('reason')}"
            )
    if action_audit:
        print("- Memory Action Audit")
        for action, row in action_audit.items():
            print(
                f"  - {action}: n={row['count']} "
                f"avg20d={_pct(row.get('avg_forward_alpha_20d'))} "
                f"win={_pct(row.get('win_rate_20d'))}"
            )
    if intervention_audit:
        print(
            f"- Memory Intervention Audit: sample={intervention_audit.get('sample_size')} "
            f"blocked={intervention_audit.get('blocked_count')} "
            f"saved_alpha={_pct(intervention_audit.get('memory_saved_alpha'))} "
            f"lost_alpha={_pct(intervention_audit.get('memory_lost_alpha'))} "
            f"missed_winners={intervention_audit.get('missed_winner_count')} "
            f"missed_rate={_pct(intervention_audit.get('missed_winner_rate'))}"
        )
    if intervention_context:
        best_contexts = intervention_context.get("best_contexts") or []
        worst_contexts = intervention_context.get("worst_contexts") or []
        if best_contexts:
            top = best_contexts[0]
            print(
                "- Best Failure Memory Context: "
                f"{top.get('context_key')} "
                f"sample={top.get('sample_size')} "
                f"blocked={top.get('blocked_count')} "
                f"avg_alpha={_pct(top.get('avg_forward_alpha_20d'))}"
            )
        if worst_contexts:
            low = worst_contexts[0]
            print(
                "- Worst Failure Memory Context: "
                f"{low.get('context_key')} "
                f"sample={low.get('sample_size')} "
                f"blocked={low.get('blocked_count')} "
                f"avg_alpha={_pct(low.get('avg_forward_alpha_20d'))}"
            )
    if experience_patterns:
        best_patterns = experience_patterns.get("best_contexts") or []
        worst_patterns = experience_patterns.get("worst_contexts") or []
        repeated_patterns = experience_patterns.get("most_repeated_contexts") or []
        if best_patterns:
            top = best_patterns[0]
            print(
                "- Best Experience Pattern: "
                f"{top.get('pattern_key')} "
                f"sample={top.get('sample_count')} "
                f"avg_alpha={_pct(top.get('avg_alpha'))} "
                f"win_rate={_pct(top.get('win_rate'))}"
            )
        if worst_patterns:
            low = worst_patterns[0]
            print(
                "- Worst Experience Pattern: "
                f"{low.get('pattern_key')} "
                f"sample={low.get('sample_count')} "
                f"avg_alpha={_pct(low.get('avg_alpha'))} "
                f"win_rate={_pct(low.get('win_rate'))}"
            )
        if repeated_patterns:
            rep = repeated_patterns[0]
            print(
                "- Most Repeated Experience Pattern: "
                f"{rep.get('pattern_key')} "
                f"sample={rep.get('sample_count')} "
                f"avg_alpha={_pct(rep.get('avg_alpha'))}"
            )
    exit_attr = lm.get("exit_attribution") or {}
    if exit_attr.get("by_trigger"):
        print("- Exit Regret Audit")
        for trigger, row in exit_attr["by_trigger"].items():
            print(
                f"  - {trigger}: n={row['exit_count']} "
                f"future20d_alpha={_pct((row.get('future_20d_alpha') or {}).get('mean_alpha'))} "
                f"win={_pct((row.get('future_20d_alpha') or {}).get('win_rate'))}"
            )
    shakeout = lm.get("shakeout_guard") or {}
    if shakeout.get("event_count"):
        print(
            f"- Shakeout Guard: events={shakeout['event_count']} "
            f"future20d_alpha={_pct((shakeout.get('future_20d_alpha') or {}).get('mean_alpha'))} "
            f"win={_pct((shakeout.get('future_20d_alpha') or {}).get('win_rate'))}"
        )
    shadow = lm.get("ranking_quality_shadow_audit") or {}
    if shadow:
        print(
            f"- Ranking Quality Shadow: switches={shadow.get('switch_count')} "
            f"rate={_pct(shadow.get('switch_rate'))} "
            f"avg_delta20d={_pct(shadow.get('avg_shadow_delta_20d'))} "
            f"positive_switches={_pct(shadow.get('positive_switch_rate'))} "
            f"avoided_loss={shadow.get('avoided_loss_count')} "
            f"missed_winner={shadow.get('missed_winner_count')}"
        )
    failure_attr = lm.get("top1_failure_attribution") or {}
    failure_reasons = failure_attr.get("top1_failure_reasons") or []
    if failure_reasons:
        print("\nTop1 Failure Attribution")
        print(
            f"- candidates={failure_attr.get('candidate_count')} "
            f"winners={len(failure_attr.get('top1_winners') or [])} "
            f"losers={len(failure_attr.get('top1_losers') or [])}"
        )
        for row in failure_reasons[:8]:
            print(
                f"  - {row['layer']}: {row['reason']} "
                f"count={row['count']}"
            )
        diagnostics = failure_attr.get("winner_loser_diagnostics") or {}
        winners = diagnostics.get("winners") or {}
        losers = diagnostics.get("losers") or {}
        if winners or losers:
            print("- Winner vs Loser")
            print(
                f"  - rotation_aligned: winners={_pct(winners.get('rotation_aligned_rate'))} "
                f"losers={_pct(losers.get('rotation_aligned_rate'))}"
            )
            print(
                f"  - avg_extension_score: winners={winners.get('avg_extension_score')} "
                f"losers={losers.get('avg_extension_score')}"
            )
            print(
                f"  - extended_move: winners={_pct(winners.get('extended_move_rate'))} "
                f"losers={_pct(losers.get('extended_move_rate'))}"
            )
    print("\nTicker Memory")
    for row in lm["ticker_memory"][:8]:
        print(
            f"- {row['ticker']}: entries={row['entry_count']} "
            f"stops={row['stop_count']} avg_alpha={_pct(row['avg_alpha'])}"
        )
    if report.get("layer_ablation"):
        print("\nLayer Ablation")
        for name, result in report["layer_ablation"].items():
            print(f"\n[{name}]")

            dep = result["deployment"]
            port = result["portfolio"]
            regime = result["regime"]
            rotation = result["rotation"]
            opportunity = result["opportunity"]
            trades = dep["trade_metrics"]

            print(f"- Regime: deployments gated by {name} settings")
            for regime_name, row in regime.items():
                print(
                    f"  - {regime_name}: n={row['sample_size']} "
                    f"hit={_pct(row['hit_rate'])} avg10d={_pct(row['avg_outcome'])}"
                )

            print("- Rotation")
            for horizon, row in rotation.items():
                if not isinstance(row, dict) or horizon == "examples":
                    continue
                print(
                    f"  - {horizon}: n={row['sample_size']} "
                    f"mean={_pct(row['mean_alpha'])} win={_pct(row['win_rate'])}"
                )

            print("- Opportunity")
            for bucket, row in opportunity.items():
                print(
                    f"  - {bucket}: "
                    + ", ".join(
                        f"{h} mean={_pct(vals['mean_alpha'])} win={_pct(vals['win_rate'])}"
                        for h, vals in row.items()
                        if h.endswith("d")
                    )
                )

            print(
                f"- Deployment: deployments={dep['deployment_count']} "
                f"blocked={dep.get('blocked_count', 0)} "
                f"mean_alpha={_pct(trades.get('mean_alpha'))}"
            )
            print(
                f"- Portfolio: net_liq={port.get('end_value')} "
                f"total_return={_pct(port.get('total_return'))} "
                f"max_dd={_pct(port.get('max_drawdown'))}"
            )
            audit = dep.get("failure_memory_audit") or {}
            if audit.get("blocked_count"):
                print(
                    f"- Memory Audit: blocked={audit.get('blocked_count')} "
                    f"avg_blocked_alpha20d={_pct(audit.get('avg_blocked_alpha_20d'))} "
                    f"avg_saved20d={_pct(audit.get('avg_alpha_saved_20d'))}"
                )
            action_audit = (dep.get("memory_action_audit") or {}).get("by_action") or {}
            if action_audit:
                print("- Memory Action Audit")
                for action, row in action_audit.items():
                    print(
                        f"  - {action}: n={row['count']} "
                        f"avg20d={_pct(row.get('avg_forward_alpha_20d'))} "
                        f"win={_pct(row.get('win_rate_20d'))}"
                    )
            diff = result.get("trade_diff_vs_baseline")
            if diff:
                print(
                    f"- Trade Diff: baseline_entries={diff['baseline_entries']} "
                    f"variant_entries={diff['variant_entries']} "
                    f"removed={diff['removed_entry_count']} added={diff['added_entry_count']} "
                    f"resized={diff.get('resized_entry_count', 0)} "
                    f"amount_delta={diff.get('total_amount_delta', 0):+.2f}"
                )
                if diff.get("removed_tickers"):
                    print(f"  - removed_tickers={', '.join(diff['removed_tickers'][:10])}")
                if diff.get("blocked_but_not_removed_tickers"):
                    print(
                        "  - blocked_but_not_removed="
                        + ", ".join(diff["blocked_but_not_removed_tickers"][:10])
                    )
            ticker_memory = result.get("ticker_memory", [])
            print("- Ticker Memory Top")
            for row in ticker_memory[:5]:
                print(
                    f"  - {row['ticker']}: entries={row['entry_count']} "
                    f"stops={row['stop_count']} avg_alpha={_pct(row['avg_alpha'])}"
                )


def _pct(value: Any) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:+.2f}%"


if __name__ == "__main__":
    main()
