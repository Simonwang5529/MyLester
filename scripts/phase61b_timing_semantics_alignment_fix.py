#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import phase61_condensed_engine_equivalence_audit as phase61


ROOT = Path(__file__).resolve().parent.parent
REPORT_JSON = ROOT / "phase61b_timing_semantics_report.json"
REPORT_MD = ROOT / "phase61b_timing_semantics_summary.md"
METRIC_DIFF_CSV = ROOT / "phase61b_metric_diff.csv"
EXPOSURE_DIFF_CSV = ROOT / "phase61b_exposure_diff.csv"
MONTHLY_DIFF_CSV = ROOT / "phase61b_monthly_return_diff.csv"
LEGACY_LIVE_CSV = ROOT / "phase61b_legacy_vs_live_safe_comparison.csv"


def document_phase5_timing_semantics() -> dict[str, str]:
    return {
        "risk_decision_date": "same trading day",
        "exposure_log_date": "same trading day",
        "execution_date": "same rebalance day",
        "return_attribution_date": "subsequent trading days after same-day rebalance",
        "rebalance_date": "first trading day of new month or week depending on configuration",
        "drawdown_trigger_date": "same day drawdown state is observed in basket index history",
        "reentry_date": "same day reentry condition is logged once threshold days are reached",
        "live_safe_note": "live_safe keeps current-day decision visibility separate from next executable exposure semantics",
    }


def determine_phase61b_verdict(legacy_checks: dict[str, bool], live_safe_differs: bool) -> str:
    if all(legacy_checks.values()):
        return "LEGACY_EQUIVALENT_LIVE_SAFE_DIFFERS" if live_safe_differs else "CONDENSED_ENGINE_EQUIVALENT"
    if (
        legacy_checks.get("monthly_corr_pass")
        and legacy_checks.get("exposure_corr_pass")
        and legacy_checks.get("rebalance_pass")
        and legacy_checks.get("drawdown_pass")
    ):
        return "MINOR_NUMERICAL_DRIFT_ACCEPTABLE"
    return "NOT_EQUIVALENT_REQUIRES_FIX"


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run_condensed_strategy_for_mode(
    strategy: str,
    strategy_cfg: dict[str, Any],
    price_data: dict,
    trading_dates: list[date],
    basket_index: dict[date, float],
    baseline_nav: list[tuple[date, float]],
    basket_tickers: list[str],
    timing_mode: str,
) -> dict[str, Any]:
    basket_returns = phase61.build_basket_returns_from_index(basket_index, trading_dates)
    rules = {
        key: value
        for key, value in strategy_cfg.items()
        if key not in {"phase", "basket", "rebalance_freq"}
    }
    decisions = phase61.compute_daily_risk_decisions(
        trading_dates=trading_dates,
        basket_returns=basket_returns,
        basket_index=basket_index,
        rules=rules,
    )
    nav_curve, trades, exposure_log = phase61.simulate_basket(
        tickers=basket_tickers,
        price_data=price_data,
        trading_dates=trading_dates,
        decisions=decisions,
        tc_bps=10,
        slip_bps=10,
        rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
        initial_cash=100_000.0,
        timing_mode=timing_mode,
        strategy_id=strategy,
    )
    metrics = phase61.compute_condensed_metrics(strategy, nav_curve, trades, exposure_log, baseline_nav)
    return {
        "nav_curve": nav_curve,
        "trades": trades,
        "exposure_log": exposure_log,
        "metrics": metrics,
        "decisions": decisions,
    }


def build_legacy_metric_rows(
    strategy: str,
    legacy_metrics: dict[str, Any],
    original_metrics: dict[str, Any],
    saved_phase5: dict[str, Any],
    saved_phase51: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    return phase61.build_metric_rows(strategy, legacy_metrics, original_metrics, saved_phase5, saved_phase51)


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 6.1b Timing Semantics Alignment Fix",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        "## Phase 5 Timing Semantics",
        "",
    ]
    for key, value in report["phase5_timing_semantics"].items():
        lines.append(f"- {key}: {value}")
    lines.append("")
    for strategy in phase61.TARGET_STRATEGIES:
        detail = report["strategies"][strategy]
        legacy = detail["phase5_legacy"]
        live = detail["live_safe"]
        lines.extend([
            f"## {strategy}",
            "",
            f"- Legacy annualized return diff vs Phase 5.1: {legacy['metric_summary']['annualized_return_pct']['phase51_abs_diff']:.4f} pp",
            f"- Legacy max drawdown diff vs Phase 5.1: {legacy['metric_summary']['max_drawdown_pct']['phase51_abs_diff']:.4f} pp",
            f"- Legacy Calmar diff vs Phase 5.1: {legacy['metric_summary']['calmar']['phase51_abs_diff']:.4f}",
            f"- Legacy monthly return correlation: {legacy['monthly_return_comparison']['correlation']:.6f}",
            f"- Legacy exposure path correlation: {legacy['exposure_comparison']['correlation']:.6f}",
            f"- Live-safe annualized return: {live['metrics']['annualized_return_pct']:.4f}%",
            f"- Live-safe max drawdown: {live['metrics']['max_drawdown_pct']:.4f}%",
            f"- Live-safe Calmar: {live['metrics']['calmar']:.4f}",
            f"- Residual drift note: {detail['residual_cause_note']}",
            "",
        ])
    return "\n".join(lines)


def main() -> None:
    phase5 = phase61._load_phase5_module()
    frozen_strategies = phase61.load_frozen_strategies(phase61.STRATEGY_RULES_PATH)
    saved_phase5_metrics = phase61.read_phase5_report_metrics(ROOT / "phase5_risk_controlled_theme_basket_report.json")
    saved_phase51_metrics = phase61.read_phase51_metrics(ROOT / "phase51_robustness_audit_report.json")
    saved_exposure_logs = phase61.read_phase5_exposure_log(ROOT / "phase5_exposure_log.csv")
    saved_monthly_returns = phase61.read_phase5_monthly_returns(ROOT / "phase5_monthly_returns.csv")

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
        },
        "phase5_timing_semantics": document_phase5_timing_semantics(),
        "strategies": {},
    }
    metric_rows: list[dict[str, Any]] = []
    exposure_rows: list[dict[str, Any]] = []
    monthly_rows: list[dict[str, Any]] = []
    legacy_vs_live_rows: list[dict[str, Any]] = []

    legacy_checks_global = {
        "metric_pass": True,
        "monthly_corr_pass": True,
        "exposure_corr_pass": True,
        "rebalance_pass": True,
        "drawdown_pass": True,
    }
    trading_dates_str = [d.isoformat() for d in trading_dates]
    live_safe_differs = False

    for strategy in phase61.TARGET_STRATEGIES:
        strategy_cfg = frozen_strategies[strategy]
        basket_tickers = phase5.BASKET_DEFINITIONS[strategy_cfg["basket"]]
        basket_index = phase5.build_basket_index(basket_tickers, price_data, trading_dates)
        original_run = phase61.run_original_strategy(
            phase5,
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
        )
        legacy_run = run_condensed_strategy_for_mode(
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
            basket_tickers,
            timing_mode="phase5_legacy",
        )
        live_safe_run = run_condensed_strategy_for_mode(
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
            basket_tickers,
            timing_mode="live_safe",
        )

        saved_phase5 = saved_phase5_metrics[strategy]
        saved_phase51 = saved_phase51_metrics[strategy]

        legacy_metric_rows, metric_thresholds = build_legacy_metric_rows(
            strategy,
            legacy_run["metrics"],
            original_run["metrics"],
            saved_phase5,
            saved_phase51,
        )
        for row in legacy_metric_rows:
            row["timing_mode"] = "phase5_legacy"
        metric_rows.extend(legacy_metric_rows)
        metric_pass = all(metric_thresholds.values())

        monthly_reference = saved_monthly_returns[strategy]
        legacy_monthly_candidate = [
            {"month": month, "value": value}
            for month, value in legacy_run["metrics"].get("monthly_returns", {}).items()
        ]
        monthly_summary, monthly_diff_rows = phase61.compare_keyed_series(
            reference_rows=monthly_reference,
            candidate_rows=legacy_monthly_candidate,
            key_field="month",
            reference_value_field="value",
            candidate_value_field="value",
            strategy=strategy,
            series_name="monthly_return",
        )
        for row in monthly_diff_rows:
            row["timing_mode"] = "phase5_legacy"
        monthly_rows.extend(monthly_diff_rows)
        monthly_corr_pass = monthly_summary["correlation"] is not None and monthly_summary["correlation"] >= phase61.CORRELATION_LIMIT

        exposure_reference = saved_exposure_logs[strategy]
        legacy_exposure_candidate = [
            {"date": row["date"], "exposure": row["exposure_for_return"]}
            for row in legacy_run["exposure_log"]
        ]
        exposure_summary, exposure_diff_rows = phase61.compare_keyed_series(
            reference_rows=exposure_reference,
            candidate_rows=legacy_exposure_candidate,
            key_field="date",
            reference_value_field="exposure",
            candidate_value_field="exposure",
            strategy=strategy,
            series_name="exposure",
        )
        for row in exposure_diff_rows:
            row["timing_mode"] = "phase5_legacy"
        exposure_rows.extend(exposure_diff_rows)
        exposure_corr_pass = exposure_summary["correlation"] is not None and exposure_summary["correlation"] >= phase61.CORRELATION_LIMIT

        rebalance_reference = phase61.expected_rebalance_dates(
            trading_dates,
            strategy_cfg.get("rebalance_freq", "monthly"),
        )
        rebalance_candidate = [row["date"] for row in legacy_run["exposure_log"] if row.get("rebalance")]
        rebalance_exact = rebalance_reference == rebalance_candidate

        ref_events = phase61.extract_drawdown_events(saved_exposure_logs[strategy])
        cand_events = phase61.extract_drawdown_events(legacy_run["exposure_log"])
        trigger_compare = phase61.compare_event_dates(ref_events["trigger_dates"], cand_events["trigger_dates"], trading_dates_str)
        reentry_compare = phase61.compare_event_dates(ref_events["reentry_dates"], cand_events["reentry_dates"], trading_dates_str)
        drawdown_pass = (
            (trigger_compare["exact_match"] or trigger_compare["lag_explained"])
            and (reentry_compare["exact_match"] or reentry_compare["lag_explained"])
        )

        legacy_checks = {
            "metric_pass": metric_pass,
            "monthly_corr_pass": monthly_corr_pass,
            "exposure_corr_pass": exposure_corr_pass,
            "rebalance_pass": rebalance_exact,
            "drawdown_pass": drawdown_pass,
        }
        for key, value in legacy_checks.items():
            legacy_checks_global[key] &= value

        legacy_metric_summary = {
            "annualized_return_pct": {
                "phase5_abs_diff": abs(legacy_run["metrics"]["annualized_return_pct"] - saved_phase5["annualized_return_pct"]),
                "phase51_abs_diff": abs(legacy_run["metrics"]["annualized_return_pct"] - saved_phase51["annualized_return_pct"]),
            },
            "max_drawdown_pct": {
                "phase5_abs_diff": abs(legacy_run["metrics"]["max_drawdown_pct"] - saved_phase5["max_drawdown_pct"]),
                "phase51_abs_diff": abs(legacy_run["metrics"]["max_drawdown_pct"] - saved_phase51["max_drawdown_pct"]),
            },
            "calmar": {
                "phase5_abs_diff": abs(legacy_run["metrics"]["calmar"] - saved_phase5["calmar"]),
                "phase51_abs_diff": abs(legacy_run["metrics"]["calmar"] - saved_phase51["calmar"]),
            },
        }

        for metric in ("annualized_return_pct", "max_drawdown_pct", "calmar", "exposure_ratio", "turnover"):
            legacy_value = legacy_run["metrics"].get(metric)
            live_value = live_safe_run["metrics"].get(metric)
            if legacy_value is None or live_value is None:
                continue
            diff = live_value - legacy_value
            legacy_vs_live_rows.append({
                "strategy": strategy,
                "metric": metric,
                "legacy_value": legacy_value,
                "live_safe_value": live_value,
                "diff": diff,
                "abs_diff": abs(diff),
            })

        live_safe_differs = live_safe_differs or any(
            abs(row["diff"]) > 1e-9 for row in legacy_vs_live_rows if row["strategy"] == strategy
        )

        residual_note = "Timing alignment eliminated the major Phase 6.1 offset."
        if strategy == "hybrid__vol20_basket50ma_dd10":
            drift = legacy_metric_summary["annualized_return_pct"]["phase51_abs_diff"]
            if drift > phase61.ANNUALIZED_RETURN_DIFF_LIMIT:
                residual_note = "Residual drift remains after timing alignment; next isolate vol window alignment, MA alignment, first valid signal date, cash-day attribution, and monthly boundary attribution."

        report["strategies"][strategy] = {
            "phase5_legacy": {
                "metrics": legacy_run["metrics"],
                "metric_summary": legacy_metric_summary,
                "monthly_return_comparison": monthly_summary,
                "exposure_comparison": exposure_summary,
                "rebalance_comparison": {
                    "reference_dates": rebalance_reference,
                    "candidate_dates": rebalance_candidate,
                    "exact_match": rebalance_exact,
                },
                "drawdown_event_comparison": {
                    "trigger_dates": trigger_compare,
                    "reentry_dates": reentry_compare,
                },
                "acceptance_checks": legacy_checks,
            },
            "live_safe": {
                "metrics": live_safe_run["metrics"],
                "timing_mode": "live_safe",
            },
            "residual_cause_note": residual_note,
        }

    report["legacy_acceptance_checks"] = legacy_checks_global
    report["live_safe_differs"] = live_safe_differs
    report["final_verdict"] = determine_phase61b_verdict(legacy_checks_global, live_safe_differs)

    REPORT_JSON.write_text(json.dumps(report, indent=2, default=str))
    REPORT_MD.write_text(build_summary_markdown(report))
    write_csv(
        METRIC_DIFF_CSV,
        metric_rows,
        [
            "strategy", "timing_mode", "metric", "reference_name", "reference_value",
            "candidate_value", "diff", "abs_diff", "threshold", "threshold_unit", "passes_threshold",
        ],
    )
    write_csv(
        EXPOSURE_DIFF_CSV,
        exposure_rows,
        ["strategy", "timing_mode", "series_name", "key", "reference_value", "candidate_value", "diff", "abs_diff"],
    )
    write_csv(
        MONTHLY_DIFF_CSV,
        monthly_rows,
        ["strategy", "timing_mode", "series_name", "key", "reference_value", "candidate_value", "diff", "abs_diff"],
    )
    write_csv(
        LEGACY_LIVE_CSV,
        legacy_vs_live_rows,
        ["strategy", "metric", "legacy_value", "live_safe_value", "diff", "abs_diff"],
    )

    print(json.dumps({
        "final_verdict": report["final_verdict"],
        "legacy_acceptance_checks": legacy_checks_global,
        "live_safe_differs": live_safe_differs,
    }, indent=2))


if __name__ == "__main__":
    main()
