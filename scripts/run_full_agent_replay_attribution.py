#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_SCRIPTS = _ROOT / "scripts"
for path in (str(_SRC), str(_SCRIPTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.full_agent_attribution import (  # noqa: E402
    WINDOW_MONTHS,
    build_engine_attribution_summary,
    build_engine_contribution_report,
    build_window_summary,
    compare_portfolio_to_benchmarks,
    load_report,
    write_report,
)
from mypeice.agents.investment.portfolio_conversion_audit import (  # noqa: E402
    build_deployment_funnel,
    build_portfolio_participation,
    build_sizing_comparison,
)
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE  # noqa: E402

if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from run_production_workflow_replay import run_replay  # noqa: E402


def _subtract_months(day: date, months: int) -> date:
    month_index = day.month - 1 - int(months)
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    if month <= 0:
        month += 12
        year -= 1
    # clamp to month length
    import calendar

    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def _default_universe() -> tuple[str, ...]:
    return tuple(DEFAULT_ALPHA_UNIVERSE)


def _report_path(out_dir: Path, horizon: str) -> Path:
    return out_dir / f"full_agent_replay_{horizon.lower()}.json"


def _variant_report_path(out_dir: Path, horizon: str, variant: str) -> Path:
    return out_dir / f"{variant}_replay_{horizon.lower()}.json"


def _maybe_load_existing(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return load_report(path)


def _budget_variant_tag(max_position_pct: float) -> str:
    return f"deployment_budget_{int(round(max(0.0, float(max_position_pct)) * 100))}pct"


def _capital_participation_variant_tag(profile_name: str) -> str:
    return f"capital_participation_{profile_name.lower()}"


def _exposure_cap_variant_tag(label: str) -> str:
    return f"exposure_cap_{label}pct"


def _portfolio_metric_snapshot(report: dict[str, Any], benchmark_comparison: dict[str, Any]) -> dict[str, Any]:
    lm = report.get("layer_metrics") or {}
    portfolio = lm.get("portfolio") or {}
    deployment = lm.get("deployment") or {}
    participation = build_portfolio_participation(report)
    qqq = ((benchmark_comparison.get("benchmarks") or {}).get("QQQ") or {})
    spy = ((benchmark_comparison.get("benchmarks") or {}).get("SPY") or {})
    return {
        "total_return": portfolio.get("total_return"),
        "qqq_alpha": qqq.get("alpha_pct"),
        "spy_alpha": spy.get("alpha_pct"),
        "max_dd": portfolio.get("max_drawdown"),
        "sharpe": portfolio.get("sharpe_daily"),
        "sortino": portfolio.get("sortino_daily"),
        "trade_count": (deployment.get("trade_metrics") or {}).get("trade_count"),
        "avg_cash_pct": participation.get("avg_cash_pct"),
        "avg_deployed_pct": participation.get("avg_deployed_pct"),
        "capital_deployment_pct": (
            round(float(participation.get("avg_deployed_pct") or 0.0) * 100.0, 2)
            if participation.get("avg_deployed_pct") is not None
            else None
        ),
        "days_fully_invested": participation.get("days_fully_invested"),
        "days_under_25pct_invested": participation.get("days_under_25pct_invested"),
        "days_under_10pct_invested": participation.get("days_under_10pct_invested"),
        "days_over_50pct_invested": participation.get("days_over_50pct_invested"),
        "blocked_count": deployment.get("blocked_count"),
    }


def _profile_grid_summary(profiles: dict[str, dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for profile_name, profile_windows in profiles.items():
        rows = list(profile_windows.values())
        summary[profile_name] = {
            "windows": len(rows),
            "mean_return": _mean_or_none([_to_float(row.get("total_return")) for row in rows]),
            "mean_qqq_alpha": _mean_or_none([_to_float(row.get("qqq_alpha")) for row in rows]),
            "mean_sharpe": _mean_or_none([_to_float(row.get("sharpe")) for row in rows]),
            "mean_sortino": _mean_or_none([_to_float(row.get("sortino")) for row in rows]),
            "mean_max_dd": _mean_or_none([_to_float(row.get("max_dd")) for row in rows]),
            "mean_avg_deployed_pct": _mean_or_none(
                [_to_float(row.get("avg_deployed_pct")) for row in rows]
            ),
            "mean_avg_cash_pct": _mean_or_none([_to_float(row.get("avg_cash_pct")) for row in rows]),
            "mean_trade_count": _mean_or_none([_to_float(row.get("trade_count")) for row in rows]),
        }
    return summary


def _deployment_policy_comparison(
    *,
    baseline_report: dict[str, Any],
    variant_report: dict[str, Any],
    benchmark_comparison_baseline: dict[str, Any],
    benchmark_comparison_variant: dict[str, Any],
) -> dict[str, Any]:
    baseline = _portfolio_metric_snapshot(baseline_report, benchmark_comparison_baseline)
    variant = _portfolio_metric_snapshot(variant_report, benchmark_comparison_variant)
    return {
        "baseline": baseline,
        "variant": variant,
        "delta": {
            key: _delta(variant.get(key), baseline.get(key))
            for key in (
                "total_return",
                "qqq_alpha",
                "spy_alpha",
                "max_dd",
                "sharpe",
                "sortino",
                "trade_count",
                "avg_cash_pct",
                "avg_deployed_pct",
                "capital_deployment_pct",
                "days_fully_invested",
                "days_under_25pct_invested",
                "days_under_10pct_invested",
                "days_over_50pct_invested",
                "blocked_count",
            )
        },
    }


def _delta(new: Any, old: Any) -> float | None:
    if new is None or old is None:
        return None
    try:
        return round(float(new) - float(old), 6)
    except Exception:
        return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean_or_none(values: list[float | None]) -> float | None:
    numbers = [value for value in values if value is not None]
    if not numbers:
        return None
    return round(sum(numbers) / len(numbers), 6)


def _run_or_load_window(
    *,
    horizon: str,
    out_dir: Path,
    end_date: date,
    universe: tuple[str, ...],
    no_news_fetch: bool,
    force_rerun: bool,
    max_position_pct: float = 0.02,
    constructive_small_probe: bool = False,
    variant_tag: str | None = None,
    policy: Any = None,
    add_sentinel_features: bool = False,
    add_sentinel_seed: int = 1729,
    shuffle_future_alpha_labels: bool = False,
    label_shuffle_seed: int = 1730,
    enforce_forbidden_decision_fields: bool = True,
) -> dict[str, Any]:
    out_path = _report_path(out_dir, horizon)
    if variant_tag is not None:
        out_path = _variant_report_path(out_dir, horizon, variant_tag)
    elif constructive_small_probe:
        out_path = _variant_report_path(out_dir, horizon, "constructive_small_probe")
    if not force_rerun:
        existing = _maybe_load_existing(out_path)
        if existing is not None:
            return existing

        if not constructive_small_probe and variant_tag is None:
            source = _source_report_for_horizon(horizon)
            if source is not None:
                report = load_report(source)
                write_report(out_path, report)
                return report

    resolved_policy = policy if policy is not None else _default_policy(
        constructive_small_probe=constructive_small_probe
    )
    start_date = _subtract_months(end_date, WINDOW_MONTHS[horizon])
    report = run_replay(
        start_date=start_date,
        end_date=end_date,
        universe=universe,
        benchmark="QQQ",
        rebalance_days=1,
        initial_cash=100_000.0,
        max_position_pct=max_position_pct,
        news_window_days=3,
        min_dollar_volume=5_000_000.0,
        fetch_news=not no_news_fetch,
        policy=resolved_policy,
        ranking_mode="NEXTGEN",
        add_sentinel_features=add_sentinel_features,
        add_sentinel_seed=add_sentinel_seed,
        shuffle_future_alpha_labels=shuffle_future_alpha_labels,
        label_shuffle_seed=label_shuffle_seed,
        enforce_forbidden_decision_fields=enforce_forbidden_decision_fields,
    )
    write_report(out_path, report)
    return report


def _source_report_for_horizon(horizon: str) -> Path | None:
    patterns = [
        f"production_workflow_replay_{horizon.lower()}*.json",
        f"real_news_*{horizon.lower()}*.json",
        f"A5_*{horizon.lower()}*.json",
    ]
    for pattern in patterns:
        matches = sorted((_ROOT / "tmp").glob(pattern))
        if matches:
            return matches[0]
    return None


_REGIME_BUDGET_MAP: dict[str, float] = {
    "Risk On": 0.40,
    "Neutral": 0.25,
    "Risk Off": 0.10,
}

_CAPITAL_PARTICIPATION_GRID: dict[str, dict[str, float]] = {
    "A": {"Risk Off": 0.20, "Neutral": 0.40, "Risk On": 0.60},
    "B": {"Risk Off": 0.20, "Neutral": 0.50, "Risk On": 0.70},
    "C": {"Risk Off": 0.30, "Neutral": 0.60, "Risk On": 0.90},
}

_EXPOSURE_CAP_GRID: dict[str, float] = {
    "20": 0.20,
    "40": 0.40,
    "60": 0.60,
    "80": 0.80,
    "100": 1.00,
}


def _default_policy(*, constructive_small_probe: bool = False) -> Any:
    from run_production_workflow_replay import ReplayPolicy

    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        constructive_small_probe=constructive_small_probe,
        constructive_probe_multiplier=0.25,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
    )


def _regime_varying_policy() -> Any:
    from run_production_workflow_replay import ReplayPolicy

    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        regime_budget_map=_REGIME_BUDGET_MAP,
    )


def _capital_participation_policy(regime_budget_map: dict[str, float]) -> Any:
    from run_production_workflow_replay import ReplayPolicy

    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        regime_budget_map=regime_budget_map,
    )


def _exposure_cap_policy(max_total_exposure_pct: float) -> Any:
    from run_production_workflow_replay import ReplayPolicy

    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        max_total_exposure_pct=max_total_exposure_pct,
    )


def _gate_unlock_policy() -> Any:
    from run_production_workflow_replay import ReplayPolicy

    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        allow_probe_allowed_invalid=True,
        allow_validate_first_gate=True,
    )


def _find_variant_report(out_dir: Path, horizon: str, suffix: str) -> dict[str, Any] | None:
    candidates = sorted(out_dir.glob(f"*{horizon.lower()}*{suffix}*.json"))
    if not candidates:
        return None
    return load_report(candidates[0])


def main() -> None:
    today = datetime.now(timezone.utc).date()
    parser = argparse.ArgumentParser(description="Build full agent replay attribution artifacts.")
    parser.add_argument("--end-date", default=(today - timedelta(days=1)).isoformat())
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--no-news-fetch", action="store_true")
    parser.add_argument("--force-rerun", action="store_true")
    parser.add_argument(
        "--constructive-small-probe-compare",
        action="store_true",
        help="Run a second replay family that promotes constructive validate_first entries to small probes.",
    )
    parser.add_argument(
        "--deployment-budget-compare",
        action="store_true",
        help="Run portfolio exposure variants at 10%%, 25%%, and 40%% max active exposure.",
    )
    parser.add_argument(
        "--regime-varying-budget",
        action="store_true",
        help=(
            "Run a regime-varying budget variant: Risk On=40%%, Neutral=25%%, Risk Off=10%% "
            "per-position sizing, switching daily based on market_regime."
        ),
    )
    parser.add_argument(
        "--capital-participation-grid",
        action="store_true",
        help=(
            "Run a budget grid search for capital participation using three regime maps: "
            "A (20/40/60), B (20/50/70), C (30/60/90)."
        ),
    )
    parser.add_argument(
        "--exposure-cap-grid",
        action="store_true",
        help="Run a max exposure grid search using 20/40/60/80/100 percent caps.",
    )
    parser.add_argument(
        "--gate-unlock",
        action="store_true",
        help=(
            "Run gate-unlock variant: admits INVALID+probe_allowed (50%% slot) and "
            "CONSTRUCTIVE/CONFIRMED+validate_first (25%%/75%% slot) into deployment pool."
        ),
    )
    parser.add_argument(
        "--sentinel-leakage-test",
        action="store_true",
        help="Run baseline + sentinel-feature replay pair for leakage audit.",
    )
    parser.add_argument(
        "--randomized-label-test",
        action="store_true",
        help="Run baseline + randomized-future-label replay pair for leakage audit.",
    )
    parser.add_argument("--sentinel-seed", type=int, default=1729)
    parser.add_argument("--label-shuffle-seed", type=int, default=1730)
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    end_date = date.fromisoformat(args.end_date)
    universe = _default_universe()

    price_service = PriceService()
    window_reports: dict[str, dict[str, Any]] = {}
    variant_window_reports: dict[str, dict[str, Any]] = {}
    budget_variant_reports: dict[str, dict[str, dict[str, Any]]] = {}
    regime_varying_budget_reports: dict[str, dict[str, Any]] = {}
    capital_participation_grid_reports: dict[str, dict[str, dict[str, Any]]] = {}
    exposure_cap_grid_reports: dict[str, dict[str, dict[str, Any]]] = {}
    gate_unlock_reports: dict[str, dict[str, Any]] = {}

    for horizon in ("3M", "6M", "12M", "18M", "24M"):
        out_path = _report_path(out_dir, horizon)
        report = None
        if not args.force_rerun:
            report = _maybe_load_existing(out_path)
        if report is None:
            report = _run_or_load_window(
                horizon=horizon,
                out_dir=out_dir,
                end_date=end_date,
                universe=universe,
                no_news_fetch=args.no_news_fetch,
                force_rerun=args.force_rerun,
            )
        else:
            # normalize filename to the requested deliverable.
            write_report(out_path, report)
        window_reports[horizon] = report
        if args.constructive_small_probe_compare:
            variant_report = _run_or_load_window(
                horizon=horizon,
                out_dir=out_dir,
                end_date=end_date,
                universe=universe,
                no_news_fetch=args.no_news_fetch,
                force_rerun=args.force_rerun,
                max_position_pct=0.02,
                constructive_small_probe=True,
            )
            variant_window_reports[horizon] = variant_report
        if args.deployment_budget_compare:
            budget_variant_reports[horizon] = {}
            for pct in (0.10, 0.25, 0.40):
                tag = _budget_variant_tag(pct)
                budget_variant_reports[horizon][tag] = _run_or_load_window(
                    horizon=horizon,
                    out_dir=out_dir,
                    end_date=end_date,
                    universe=universe,
                    no_news_fetch=args.no_news_fetch,
                    force_rerun=args.force_rerun,
                    max_position_pct=pct,
                    variant_tag=tag,
                )
        if args.regime_varying_budget:
            regime_varying_budget_reports[horizon] = _run_or_load_window(
                horizon=horizon,
                out_dir=out_dir,
                end_date=end_date,
                universe=universe,
                no_news_fetch=args.no_news_fetch,
                force_rerun=args.force_rerun,
                max_position_pct=0.25,
                variant_tag="regime_varying_budget",
                policy=_regime_varying_policy(),
            )
        if args.capital_participation_grid:
            capital_participation_grid_reports[horizon] = {}
            for profile_name, regime_budget_map in _CAPITAL_PARTICIPATION_GRID.items():
                capital_participation_grid_reports[horizon][profile_name] = _run_or_load_window(
                    horizon=horizon,
                    out_dir=out_dir,
                    end_date=end_date,
                    universe=universe,
                    no_news_fetch=args.no_news_fetch,
                    force_rerun=args.force_rerun,
                    max_position_pct=0.25,
                    variant_tag=_capital_participation_variant_tag(profile_name),
                    policy=_capital_participation_policy(regime_budget_map),
                )
        if args.exposure_cap_grid:
            exposure_cap_grid_reports[horizon] = {}
            for label, cap in _EXPOSURE_CAP_GRID.items():
                exposure_cap_grid_reports[horizon][label] = _run_or_load_window(
                    horizon=horizon,
                    out_dir=out_dir,
                    end_date=end_date,
                    universe=universe,
                    no_news_fetch=args.no_news_fetch,
                    force_rerun=args.force_rerun,
                    max_position_pct=0.25,
                    variant_tag=_exposure_cap_variant_tag(label),
                    policy=_exposure_cap_policy(cap),
                )
        if args.gate_unlock:
            gate_unlock_reports[horizon] = _run_or_load_window(
                horizon=horizon,
                out_dir=out_dir,
                end_date=end_date,
                universe=universe,
                no_news_fetch=args.no_news_fetch,
                force_rerun=args.force_rerun,
                max_position_pct=0.25,
                variant_tag="gate_unlock",
                policy=_gate_unlock_policy(),
            )

    if args.sentinel_leakage_test:
        _run_or_load_window(
            horizon="6M",
            out_dir=out_dir,
            end_date=end_date,
            universe=universe,
            no_news_fetch=args.no_news_fetch,
            force_rerun=args.force_rerun,
            variant_tag="sentinel_control",
            add_sentinel_features=False,
            add_sentinel_seed=args.sentinel_seed,
            enforce_forbidden_decision_fields=False,
        )
        _run_or_load_window(
            horizon="6M",
            out_dir=out_dir,
            end_date=end_date,
            universe=universe,
            no_news_fetch=args.no_news_fetch,
            force_rerun=args.force_rerun,
            variant_tag="sentinel_test",
            add_sentinel_features=True,
            add_sentinel_seed=args.sentinel_seed,
            enforce_forbidden_decision_fields=False,
        )
        write_report(
            out_dir / "sentinel_leakage_test_manifest.json",
            {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "horizon": "6M",
                "seed": args.sentinel_seed,
                "baseline": str(_variant_report_path(out_dir, "6M", "sentinel_control")),
                "test": str(_variant_report_path(out_dir, "6M", "sentinel_test")),
            },
        )

    if args.randomized_label_test:
        _run_or_load_window(
            horizon="6M",
            out_dir=out_dir,
            end_date=end_date,
            universe=universe,
            no_news_fetch=args.no_news_fetch,
            force_rerun=args.force_rerun,
            variant_tag="shuffle_control",
            shuffle_future_alpha_labels=False,
            label_shuffle_seed=args.label_shuffle_seed,
            enforce_forbidden_decision_fields=False,
        )
        _run_or_load_window(
            horizon="6M",
            out_dir=out_dir,
            end_date=end_date,
            universe=universe,
            no_news_fetch=args.no_news_fetch,
            force_rerun=args.force_rerun,
            variant_tag="shuffle_test",
            shuffle_future_alpha_labels=True,
            label_shuffle_seed=args.label_shuffle_seed,
            enforce_forbidden_decision_fields=False,
        )
        write_report(
            out_dir / "randomized_label_test_manifest.json",
            {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "horizon": "6M",
                "seed": args.label_shuffle_seed,
                "baseline": str(_variant_report_path(out_dir, "6M", "shuffle_control")),
                "test": str(_variant_report_path(out_dir, "6M", "shuffle_test")),
            },
        )

    # Sizing attribution is best evidenced by the narrow-vs-wide portfolio family
    # already present in tmp/. We fold those into the 6M report if available.
    sizing_proxies = {
        "fixed": _find_variant_report(_ROOT / "tmp", "6M", "top1_portfolio")
        or _find_variant_report(out_dir, "6M", "top1_portfolio"),
        "confidence": _find_variant_report(_ROOT / "tmp", "6M", "top10_portfolio")
        or _find_variant_report(out_dir, "6M", "top10_portfolio"),
    }
    sizing_comparison: dict[str, Any] | None = None
    if sizing_proxies["fixed"] and sizing_proxies["confidence"]:
        fixed_benchmark = compare_portfolio_to_benchmarks(
            price_provider=price_service,
            report=sizing_proxies["fixed"],
            benchmarks=("QQQ", "SPY"),
        )
        confidence_benchmark = compare_portfolio_to_benchmarks(
            price_provider=price_service,
            report=sizing_proxies["confidence"],
            benchmarks=("QQQ", "SPY"),
        )
        sizing_comparison = build_sizing_comparison(
            fixed_report=sizing_proxies["fixed"],
            confidence_report=sizing_proxies["confidence"],
            fixed_benchmark_comparison=fixed_benchmark,
            confidence_benchmark_comparison=confidence_benchmark,
        )
    window_summaries: dict[str, dict[str, Any]] = {}
    for horizon, report in window_reports.items():
        window_summaries[horizon] = build_window_summary(
            horizon=horizon,
            report=report,
            benchmark_comparison=compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=report,
                benchmarks=("QQQ", "SPY"),
            ),
            sizing_comparison=sizing_comparison if horizon == "6M" else None,
        )

    if sizing_comparison is not None:
        window_summaries["6M"]["sizing"]["comparison"] = sizing_comparison
    attribution_summary = build_engine_attribution_summary(window_summaries)
    contribution_report = build_engine_contribution_report(window_summaries)

    write_report(out_dir / "engine_attribution_summary.json", attribution_summary)
    write_report(out_dir / "engine_contribution_report.json", contribution_report)

    if args.constructive_small_probe_compare and variant_window_reports:
        comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy",
                "variant": "constructive_small_probe",
            },
            "windows": {},
        }
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            variant_report = variant_window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            variant_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=variant_report,
                benchmarks=("QQQ", "SPY"),
            )
            comparison["windows"][horizon] = {
                "baseline": _portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                "variant": _portfolio_metric_snapshot(variant_report, variant_benchmark),
                "delta": _deployment_policy_comparison(
                    baseline_report=baseline_report,
                    variant_report=variant_report,
                    benchmark_comparison_baseline=baseline_benchmark,
                    benchmark_comparison_variant=variant_benchmark,
                )["delta"],
                "constructive_shadow_probe_baseline": (
                    (baseline_report.get("layer_metrics") or {})
                    .get("deployment", {})
                    .get("constructive_shadow_probe_audit", {})
                ),
                "constructive_shadow_probe_variant": (
                    (variant_report.get("layer_metrics") or {})
                    .get("deployment", {})
                    .get("constructive_shadow_probe_audit", {})
                ),
            }
        write_report(out_dir / "constructive_small_probe_comparison.json", comparison)
        write_report(out_dir / "constructive_small_probe_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variant": str(_variant_report_path(out_dir, name, "constructive_small_probe")),
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "constructive_small_probe_comparison.json"),
        })

    if args.deployment_budget_compare and budget_variant_reports:
        comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy_2pct",
                "variants": ["10pct", "25pct", "40pct"],
            },
            "windows": {},
        }
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            window_entry: dict[str, Any] = {
                "baseline": _portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                "variants": {},
            }
            for tag, variant_report in budget_variant_reports[horizon].items():
                variant_benchmark = compare_portfolio_to_benchmarks(
                    price_provider=price_service,
                    report=variant_report,
                    benchmarks=("QQQ", "SPY"),
                )
                window_entry["variants"][tag] = _portfolio_metric_snapshot(
                    variant_report,
                    variant_benchmark,
                )
            comparison["windows"][horizon] = window_entry
        write_report(out_dir / "deployment_budget_comparison.json", comparison)
        write_report(out_dir / "deployment_budget_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variants": {
                        tag: str(_variant_report_path(out_dir, name, tag))
                        for tag in budget_variant_reports[name]
                    },
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "deployment_budget_comparison.json"),
        })

    if args.regime_varying_budget and regime_varying_budget_reports:
        rvb_comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy_2pct",
                "variant": "regime_varying_budget",
                "regime_budget_map": _REGIME_BUDGET_MAP,
            },
            "windows": {},
        }
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            variant_report = regime_varying_budget_reports.get(horizon)
            if not variant_report:
                continue
            variant_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=variant_report,
                benchmarks=("QQQ", "SPY"),
            )
            rvb_comparison["windows"][horizon] = {
                "baseline": _portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                "regime_varying_budget": _portfolio_metric_snapshot(variant_report, variant_benchmark),
                "regime_budget_stats": (variant_report.get("config") or {}).get("regime_budget"),
            }
        write_report(out_dir / "regime_varying_budget_comparison.json", rvb_comparison)
        write_report(out_dir / "regime_varying_budget_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "regime_budget_map": _REGIME_BUDGET_MAP,
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variant": str(_variant_report_path(out_dir, name, "regime_varying_budget")),
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "regime_varying_budget_comparison.json"),
        })

    if args.gate_unlock and gate_unlock_reports:
        gu_comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy_2pct",
                "variant": "gate_unlock",
                "allow_probe_allowed_invalid": True,
                "allow_validate_first_gate": True,
                "slot_multipliers": {
                    "probe_allowed_invalid": 0.50,
                    "validate_first_constructive": 0.25,
                    "validate_first_confirmed": 0.75,
                },
            },
            "windows": {},
        }
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            variant_report = gate_unlock_reports.get(horizon)
            if not variant_report:
                continue
            variant_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=variant_report,
                benchmarks=("QQQ", "SPY"),
            )
            gu_comparison["windows"][horizon] = {
                "baseline": _portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                "gate_unlock": _portfolio_metric_snapshot(variant_report, variant_benchmark),
                "delta": {
                    k: _delta(
                        _portfolio_metric_snapshot(variant_report, variant_benchmark).get(k),
                        _portfolio_metric_snapshot(baseline_report, baseline_benchmark).get(k),
                    )
                    for k in ("total_return", "qqq_alpha", "avg_deployed_pct", "max_dd", "trade_count")
                },
            }
        write_report(out_dir / "gate_unlock_comparison.json", gu_comparison)
        write_report(out_dir / "gate_unlock_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variant": str(_variant_report_path(out_dir, name, "gate_unlock")),
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "gate_unlock_comparison.json"),
        })

    if args.capital_participation_grid and capital_participation_grid_reports:
        grid_comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy_2pct",
                "profiles": _CAPITAL_PARTICIPATION_GRID,
            },
            "windows": {},
        }
        profile_window_snapshots: dict[str, dict[str, Any]] = {name: {} for name in _CAPITAL_PARTICIPATION_GRID}
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            window_entry: dict[str, Any] = {
                "baseline": {
                    **_portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                    "deployment_funnel": build_deployment_funnel(baseline_report),
                },
                "variants": {},
            }
            for profile_name, variant_report in capital_participation_grid_reports[horizon].items():
                variant_benchmark = compare_portfolio_to_benchmarks(
                    price_provider=price_service,
                    report=variant_report,
                    benchmarks=("QQQ", "SPY"),
                )
                variant_snapshot = {
                    **_portfolio_metric_snapshot(variant_report, variant_benchmark),
                    "deployment_funnel": build_deployment_funnel(variant_report),
                    "regime_budget_stats": (variant_report.get("config") or {}).get("regime_budget"),
                }
                window_entry["variants"][profile_name] = variant_snapshot
                profile_window_snapshots[profile_name][horizon] = variant_snapshot
            grid_comparison["windows"][horizon] = window_entry
        grid_comparison["summary"] = _profile_grid_summary(profile_window_snapshots)
        write_report(out_dir / "capital_participation_grid_comparison.json", grid_comparison)
        write_report(out_dir / "capital_participation_grid_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "profiles": _CAPITAL_PARTICIPATION_GRID,
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variants": {
                        profile: str(
                            _variant_report_path(
                                out_dir,
                                name,
                                _capital_participation_variant_tag(profile),
                            )
                        )
                        for profile in capital_participation_grid_reports[name]
                    },
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "capital_participation_grid_comparison.json"),
        })

    if args.exposure_cap_grid and exposure_cap_grid_reports:
        exposure_comparison: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "policy_pair": {
                "baseline": "current_policy_2pct",
                "caps": _EXPOSURE_CAP_GRID,
            },
            "windows": {},
        }
        profile_window_snapshots: dict[str, dict[str, Any]] = {label: {} for label in _EXPOSURE_CAP_GRID}
        for horizon in window_reports:
            baseline_report = window_reports[horizon]
            baseline_benchmark = compare_portfolio_to_benchmarks(
                price_provider=price_service,
                report=baseline_report,
                benchmarks=("QQQ", "SPY"),
            )
            window_entry: dict[str, Any] = {
                "baseline": {
                    **_portfolio_metric_snapshot(baseline_report, baseline_benchmark),
                },
                "variants": {},
            }
            for label, variant_report in exposure_cap_grid_reports[horizon].items():
                variant_benchmark = compare_portfolio_to_benchmarks(
                    price_provider=price_service,
                    report=variant_report,
                    benchmarks=("QQQ", "SPY"),
                )
                variant_snapshot = _portfolio_metric_snapshot(variant_report, variant_benchmark)
                window_entry["variants"][label] = variant_snapshot
                profile_window_snapshots[label][horizon] = variant_snapshot
            exposure_comparison["windows"][horizon] = window_entry
        exposure_comparison["summary"] = _profile_grid_summary(profile_window_snapshots)
        write_report(out_dir / "exposure_cap_grid_comparison.json", exposure_comparison)
        write_report(out_dir / "exposure_cap_grid_manifest.json", {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "end_date": end_date.isoformat(),
            "caps": _EXPOSURE_CAP_GRID,
            "windows": {
                name: {
                    "baseline": str(_report_path(out_dir, name)),
                    "variants": {
                        label: str(_variant_report_path(out_dir, name, _exposure_cap_variant_tag(label)))
                        for label in exposure_cap_grid_reports[name]
                    },
                }
                for name in window_reports
            },
            "comparison_path": str(out_dir / "exposure_cap_grid_comparison.json"),
        })

    # Also emit a compact run manifest for quick inspection.
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "end_date": end_date.isoformat(),
        "windows": {name: {"path": str(_report_path(out_dir, name))} for name in window_summaries},
        "summary_path": str(out_dir / "engine_attribution_summary.json"),
        "contribution_path": str(out_dir / "engine_contribution_report.json"),
    }
    write_report(out_dir / "full_agent_replay_manifest.json", manifest)

    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
