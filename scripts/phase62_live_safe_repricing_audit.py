#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import phase61_condensed_engine_equivalence_audit as phase61
import phase61b_timing_semantics_alignment_fix as phase61b


ROOT = Path(__file__).resolve().parent.parent
REPORT_JSON = ROOT / "phase62_live_safe_repricing_report.json"
REPORT_MD = ROOT / "phase62_live_safe_repricing_summary.md"
METRICS_CSV = ROOT / "phase62_legacy_vs_live_safe_metrics.csv"
MONTHLY_CSV = ROOT / "phase62_legacy_vs_live_safe_monthly_returns.csv"
EXPOSURE_CSV = ROOT / "phase62_legacy_vs_live_safe_exposure_diff.csv"

MATERIAL_EXPOSURE_DIFF_THRESHOLD = 0.01


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def count_materially_different_exposure_days(
    legacy_exposure_log: list[dict[str, Any]],
    live_safe_exposure_log: list[dict[str, Any]],
    threshold: float = MATERIAL_EXPOSURE_DIFF_THRESHOLD,
) -> int:
    legacy_map = {row["date"]: float(row["exposure_for_return"]) for row in legacy_exposure_log}
    live_map = {row["date"]: float(row["exposure_for_return"]) for row in live_safe_exposure_log}
    common_dates = set(legacy_map) & set(live_map)
    return sum(1 for d in common_dates if abs(live_map[d] - legacy_map[d]) > threshold)


def determine_strategy_verdict(
    return_drag_pp: float,
    drawdown_worsening_pp: float,
    live_safe_metrics: dict[str, Any],
) -> str:
    if return_drag_pp <= 10.0 and drawdown_worsening_pp <= 3.0:
        return "LIVE_SAFE_TIMING_ACCEPTABLE"

    materially_better_than_static = (
        live_safe_metrics.get("calmar", 0.0) > live_safe_metrics.get("baseline_calmar", 0.0)
        and live_safe_metrics.get("max_drawdown_pct", 0.0) > live_safe_metrics.get("baseline_max_dd_pct", 0.0)
    )
    if return_drag_pp <= 20.0 and materially_better_than_static:
        return "LIVE_SAFE_TIMING_USABLE_WITH_CAUTION"

    return "LIVE_SAFE_TIMING_BREAKS_STRATEGY"


def determine_overall_verdict(strategy_verdicts: list[str]) -> str:
    if any(v == "LIVE_SAFE_TIMING_BREAKS_STRATEGY" for v in strategy_verdicts):
        return "LIVE_SAFE_TIMING_BREAKS_STRATEGY"
    if any(v == "LIVE_SAFE_TIMING_USABLE_WITH_CAUTION" for v in strategy_verdicts):
        return "LIVE_SAFE_TIMING_USABLE_WITH_CAUTION"
    return "LIVE_SAFE_TIMING_ACCEPTABLE"


def build_metric_comparison_rows(
    strategy: str,
    legacy_metrics: dict[str, Any],
    live_metrics: dict[str, Any],
) -> list[dict[str, Any]]:
    metric_names = [
        "annualized_return_pct",
        "total_return",
        "total_return_pct",
        "max_drawdown_pct",
        "sharpe_like",
        "sortino_like",
        "calmar",
        "worst_month",
        "monthly_hit_rate",
        "exposure_ratio",
        "average_cash_ratio",
        "turnover",
        "upside_capture_vs_static",
        "downside_capture_vs_static",
    ]
    rows: list[dict[str, Any]] = []
    for metric in metric_names:
        legacy_value = legacy_metrics.get(metric)
        live_value = live_metrics.get(metric)
        if legacy_value is None or live_value is None:
            continue
        diff = float(live_value) - float(legacy_value)
        rows.append({
            "strategy": strategy,
            "metric": metric,
            "legacy_value": legacy_value,
            "live_safe_value": live_value,
            "diff": diff,
            "abs_diff": abs(diff),
        })
    return rows


def build_monthly_rows(
    strategy: str,
    legacy_metrics: dict[str, Any],
    live_metrics: dict[str, Any],
) -> tuple[list[dict[str, Any]], float | None]:
    legacy_rows = [{"month": month, "value": value} for month, value in legacy_metrics.get("monthly_returns", {}).items()]
    live_rows = [{"month": month, "value": value} for month, value in live_metrics.get("monthly_returns", {}).items()]
    summary, diff_rows = phase61.compare_keyed_series(
        reference_rows=legacy_rows,
        candidate_rows=live_rows,
        key_field="month",
        reference_value_field="value",
        candidate_value_field="value",
        strategy=strategy,
        series_name="legacy_vs_live_safe_monthly_return",
    )
    rows = []
    for row in diff_rows:
        rows.append({
            "strategy": strategy,
            "month": row["key"],
            "legacy_return": row["reference_value"],
            "live_safe_return": row["candidate_value"],
            "diff": row["diff"],
            "abs_diff": row["abs_diff"],
        })
    return rows, summary["correlation"]


def build_exposure_rows(
    strategy: str,
    legacy_exposure_log: list[dict[str, Any]],
    live_safe_exposure_log: list[dict[str, Any]],
    threshold: float = MATERIAL_EXPOSURE_DIFF_THRESHOLD,
) -> tuple[list[dict[str, Any]], float | None, int]:
    legacy_rows = [{"date": row["date"], "value": row["exposure_for_return"]} for row in legacy_exposure_log]
    live_rows = [{"date": row["date"], "value": row["exposure_for_return"]} for row in live_safe_exposure_log]
    summary, diff_rows = phase61.compare_keyed_series(
        reference_rows=legacy_rows,
        candidate_rows=live_rows,
        key_field="date",
        reference_value_field="value",
        candidate_value_field="value",
        strategy=strategy,
        series_name="legacy_vs_live_safe_exposure",
    )
    rows = []
    for row in diff_rows:
        rows.append({
            "strategy": strategy,
            "date": row["key"],
            "legacy_exposure": row["reference_value"],
            "live_safe_exposure": row["candidate_value"],
            "diff": row["diff"],
            "abs_diff": row["abs_diff"],
            "materially_different": row["abs_diff"] > threshold,
        })
    material_count = sum(1 for row in rows if row["materially_different"])
    return rows, summary["correlation"], material_count


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 6.2 Live-Safe Repricing Audit",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
    ]
    for strategy in phase61.TARGET_STRATEGIES:
        detail = report["strategies"][strategy]
        lines.extend([
            f"## {strategy}",
            "",
            f"- Strategy verdict: `{detail['strategy_verdict']}`",
            f"- Annualized return drag from live_safe: {detail['return_drag_pp']:.4f} pp",
            f"- Max drawdown worsening from live_safe: {detail['drawdown_worsening_pp']:.4f} pp",
            f"- Monthly return correlation: {detail['monthly_return_correlation']:.6f}",
            f"- Exposure path correlation: {detail['exposure_path_correlation']:.6f}",
            f"- Materially different exposure days: {detail['materially_different_exposure_days']}",
            f"- Legacy ann/maxdd/calmar: {detail['legacy_metrics']['annualized_return_pct']:.4f}% / {detail['legacy_metrics']['max_drawdown_pct']:.4f}% / {detail['legacy_metrics']['calmar']:.4f}",
            f"- Live-safe ann/maxdd/calmar: {detail['live_safe_metrics']['annualized_return_pct']:.4f}% / {detail['live_safe_metrics']['max_drawdown_pct']:.4f}% / {detail['live_safe_metrics']['calmar']:.4f}",
            "",
        ])
    return "\n".join(lines)


def main() -> None:
    phase5 = phase61._load_phase5_module()
    frozen_strategies = phase61.load_frozen_strategies(phase61.STRATEGY_RULES_PATH)

    all_tickers = list(set(phase5.ALL_UNIVERSE + phase5.POWER_GRID_TICKERS + phase5.BENCHMARK_TICKERS))
    price_data = phase5.fetch_price_series(all_tickers, phase5.START_DATE, phase5.END_DATE)
    trading_dates = phase5.get_trading_dates(price_data)

    baseline_engine = phase5.ExposureEngine("baseline_no_control", {})
    baseline_index = phase5.build_basket_index(
        phase5.BASKET_DEFINITIONS["et_plus_energy"],
        price_data,
        trading_dates,
    )
    baseline_nav, _, _ = phase5.simulate_risk_controlled(
        basket_name="et_plus_energy",
        tickers=phase5.BASKET_DEFINITIONS["et_plus_energy"],
        engine=baseline_engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=baseline_index,
        tc_bps=phase5.PRIMARY_TC_BPS,
        slip_bps=phase5.PRIMARY_SLIP_BPS,
        rebalance_freq="monthly",
        initial_cash=phase5.INITIAL_CASH,
    )

    report: dict[str, Any] = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "start_date": phase5.START_DATE.isoformat(),
            "end_date": phase5.END_DATE.isoformat(),
            "trading_days": len(trading_dates),
            "material_exposure_diff_threshold": MATERIAL_EXPOSURE_DIFF_THRESHOLD,
        },
        "strategies": {},
    }
    metrics_rows: list[dict[str, Any]] = []
    monthly_rows: list[dict[str, Any]] = []
    exposure_rows: list[dict[str, Any]] = []
    verdicts: list[str] = []

    for strategy in phase61.TARGET_STRATEGIES:
        strategy_cfg = frozen_strategies[strategy]
        basket_tickers = phase5.BASKET_DEFINITIONS[strategy_cfg["basket"]]
        basket_index = phase5.build_basket_index(basket_tickers, price_data, trading_dates)
        legacy_run = phase61b.run_condensed_strategy_for_mode(
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
            basket_tickers,
            timing_mode="phase5_legacy",
        )
        live_run = phase61b.run_condensed_strategy_for_mode(
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
            basket_tickers,
            timing_mode="live_safe",
        )

        legacy_metrics = legacy_run["metrics"]
        live_metrics = live_run["metrics"]
        metrics_rows.extend(build_metric_comparison_rows(strategy, legacy_metrics, live_metrics))

        monthly_diff_rows, monthly_corr = build_monthly_rows(strategy, legacy_metrics, live_metrics)
        monthly_rows.extend(monthly_diff_rows)

        exposure_diff_rows, exposure_corr, material_days = build_exposure_rows(
            strategy,
            legacy_run["exposure_log"],
            live_run["exposure_log"],
        )
        exposure_rows.extend(exposure_diff_rows)

        return_drag_pp = legacy_metrics["annualized_return_pct"] - live_metrics["annualized_return_pct"]
        drawdown_worsening_pp = abs(live_metrics["max_drawdown_pct"]) - abs(legacy_metrics["max_drawdown_pct"])
        strategy_verdict = determine_strategy_verdict(
            return_drag_pp=return_drag_pp,
            drawdown_worsening_pp=drawdown_worsening_pp,
            live_safe_metrics=live_metrics,
        )
        verdicts.append(strategy_verdict)

        report["strategies"][strategy] = {
            "legacy_metrics": legacy_metrics,
            "live_safe_metrics": live_metrics,
            "monthly_return_correlation": monthly_corr,
            "exposure_path_correlation": exposure_corr,
            "materially_different_exposure_days": material_days,
            "return_drag_pp": return_drag_pp,
            "drawdown_worsening_pp": drawdown_worsening_pp,
            "strategy_verdict": strategy_verdict,
        }

    report["final_verdict"] = determine_overall_verdict(verdicts)

    REPORT_JSON.write_text(json.dumps(report, indent=2, default=str))
    REPORT_MD.write_text(build_summary_markdown(report))
    write_csv(
        METRICS_CSV,
        metrics_rows,
        ["strategy", "metric", "legacy_value", "live_safe_value", "diff", "abs_diff"],
    )
    write_csv(
        MONTHLY_CSV,
        monthly_rows,
        ["strategy", "month", "legacy_return", "live_safe_return", "diff", "abs_diff"],
    )
    write_csv(
        EXPOSURE_CSV,
        exposure_rows,
        ["strategy", "date", "legacy_exposure", "live_safe_exposure", "diff", "abs_diff", "materially_different"],
    )

    print(json.dumps({
        "final_verdict": report["final_verdict"],
        "strategy_verdicts": {k: v["strategy_verdict"] for k, v in report["strategies"].items()},
    }, indent=2))


if __name__ == "__main__":
    main()
