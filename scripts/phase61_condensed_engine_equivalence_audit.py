#!/usr/bin/env python3
from __future__ import annotations

import csv
import importlib.util
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover
    raise RuntimeError("PyYAML required for Phase 6.1 audit") from exc


ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
CONDENSED_SRC = ROOT / "mypeice_theme_engine" / "src"
STRATEGY_RULES_PATH = ROOT / "mypeice_theme_engine" / "config" / "strategy_rules.yaml"

REPORT_JSON = ROOT / "phase61_equivalence_audit_report.json"
REPORT_MD = ROOT / "phase61_equivalence_audit_summary.md"
METRIC_DIFF_CSV = ROOT / "phase61_metric_diff.csv"
EXPOSURE_DIFF_CSV = ROOT / "phase61_exposure_diff.csv"
MONTHLY_DIFF_CSV = ROOT / "phase61_monthly_return_diff.csv"

TARGET_STRATEGIES = [
    "hybrid__full_v2_aggressive",
    "hybrid__vol20_basket50ma_dd10",
]

ANNUALIZED_RETURN_DIFF_LIMIT = 3.0
MAX_DRAWDOWN_DIFF_LIMIT = 2.0
CALMAR_DIFF_LIMIT = 0.3
CORRELATION_LIMIT = 0.98


def _load_phase5_module():
    spec = importlib.util.spec_from_file_location(
        "phase5_risk_controlled_theme_basket",
        SCRIPTS_DIR / "phase5_risk_controlled_theme_basket.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["phase5_risk_controlled_theme_basket"] = module
    spec.loader.exec_module(module)
    return module


if str(CONDENSED_SRC) not in sys.path:
    sys.path.insert(0, str(CONDENSED_SRC))

from backtester import simulate_basket
from metrics import compute_metrics as compute_condensed_metrics
from risk_engine import compute_daily_risk_decisions


def load_frozen_strategies(config_path: Path) -> dict[str, dict[str, Any]]:
    config = yaml.safe_load(config_path.read_text())
    return {
        strategy: config["strategies"][strategy]
        for strategy in config.get("frozen_strategies", [])
        if strategy in config.get("strategies", {})
    }


def pearson_corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    sum_xy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    sum_x2 = sum((x - mean_x) ** 2 for x in xs)
    sum_y2 = sum((y - mean_y) ** 2 for y in ys)
    denom = math.sqrt(sum_x2 * sum_y2)
    if denom == 0:
        return None
    return sum_xy / denom


def extract_drawdown_events(rows: list[dict[str, Any]], reason_field: str = "reason") -> dict[str, list[str]]:
    trigger_dates: list[str] = []
    reentry_dates: list[str] = []
    for row in rows:
        reason = str(row.get(reason_field, "") or "")
        parts = [part.strip() for part in reason.split(";")]
        if any(part.startswith(("dd_reduce:", "dd_exit:")) for part in parts):
            trigger_dates.append(str(row["date"]))
        if any(part.startswith("dd_reentry") for part in parts):
            reentry_dates.append(str(row["date"]))
    return {
        "trigger_dates": sorted(set(trigger_dates)),
        "reentry_dates": sorted(set(reentry_dates)),
    }


def compare_keyed_series(
    reference_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    key_field: str,
    reference_value_field: str,
    candidate_value_field: str,
    strategy: str,
    series_name: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ref_map = {str(row[key_field]): float(row[reference_value_field]) for row in reference_rows}
    cand_map = {str(row[key_field]): float(row[candidate_value_field]) for row in candidate_rows}
    common_keys = sorted(set(ref_map) & set(cand_map))
    ref_only = sorted(set(ref_map) - set(cand_map))
    cand_only = sorted(set(cand_map) - set(ref_map))
    diffs: list[dict[str, Any]] = []
    ref_values: list[float] = []
    cand_values: list[float] = []
    for key in common_keys:
        ref_value = ref_map[key]
        cand_value = cand_map[key]
        ref_values.append(ref_value)
        cand_values.append(cand_value)
        diffs.append({
            "strategy": strategy,
            "series_name": series_name,
            "key": key,
            "reference_value": ref_value,
            "candidate_value": cand_value,
            "diff": cand_value - ref_value,
            "abs_diff": abs(cand_value - ref_value),
        })
    correlation = pearson_corr(ref_values, cand_values)
    mean_abs_diff = statistics.mean([row["abs_diff"] for row in diffs]) if diffs else None
    return {
        "strategy": strategy,
        "series_name": series_name,
        "common_points": len(common_keys),
        "reference_only_points": len(ref_only),
        "candidate_only_points": len(cand_only),
        "correlation": correlation,
        "mean_abs_diff": mean_abs_diff,
        "max_abs_diff": max((row["abs_diff"] for row in diffs), default=None),
    }, diffs


def lag1_series_correlation(
    reference_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    reference_value_field: str,
    candidate_value_field: str,
) -> float | None:
    ref_values = [float(row[reference_value_field]) for row in reference_rows]
    cand_values = [float(row[candidate_value_field]) for row in candidate_rows]
    if len(ref_values) < 2 or len(cand_values) < 2:
        return None
    usable = min(len(ref_values) - 1, len(cand_values) - 1)
    if usable < 2:
        return None
    return pearson_corr(ref_values[:usable], cand_values[1:usable + 1])


def compare_event_dates(
    reference_dates: list[str],
    candidate_dates: list[str],
    trading_dates: list[str],
) -> dict[str, Any]:
    exact = reference_dates == candidate_dates
    if exact:
        return {
            "reference_dates": reference_dates,
            "candidate_dates": candidate_dates,
            "exact_match": True,
            "lag_explained": False,
            "max_trading_day_gap": 0,
            "explanation": None,
        }

    date_index = {d: i for i, d in enumerate(trading_dates)}
    if len(reference_dates) != len(candidate_dates):
        return {
            "reference_dates": reference_dates,
            "candidate_dates": candidate_dates,
            "exact_match": False,
            "lag_explained": False,
            "max_trading_day_gap": None,
            "explanation": "Different event counts.",
        }

    gaps: list[int] = []
    for ref_date, cand_date in zip(reference_dates, candidate_dates):
        if ref_date not in date_index or cand_date not in date_index:
            return {
                "reference_dates": reference_dates,
                "candidate_dates": candidate_dates,
                "exact_match": False,
                "lag_explained": False,
                "max_trading_day_gap": None,
                "explanation": "Event date missing from trading calendar.",
            }
        gaps.append(abs(date_index[cand_date] - date_index[ref_date]))

    lag_explained = bool(gaps) and max(gaps) <= 1
    explanation = None
    if lag_explained:
        explanation = "All event-date mismatches are within one trading day, consistent with t-1/t+1 execution lag."
    return {
        "reference_dates": reference_dates,
        "candidate_dates": candidate_dates,
        "exact_match": False,
        "lag_explained": lag_explained,
        "max_trading_day_gap": max(gaps) if gaps else None,
        "explanation": explanation,
    }


def determine_final_verdict(checks: dict[str, bool]) -> str:
    if all(checks.values()):
        return "CONDENSED_ENGINE_EQUIVALENT"
    if (
        checks.get("monthly_corr_pass")
        and checks.get("exposure_corr_pass")
        and checks.get("rebalance_pass")
        and checks.get("drawdown_pass")
    ):
        return "MINOR_NUMERICAL_DRIFT_ACCEPTABLE"
    return "NOT_EQUIVALENT_REQUIRES_FIX"


def read_phase5_report_metrics(path: Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(path.read_text())
    return {
        row["strategy"]: row
        for row in payload.get("passing_variants", [])
        if row.get("strategy") in TARGET_STRATEGIES
    }


def read_phase51_metrics(path: Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(path.read_text())
    return {
        strategy: metrics
        for strategy, metrics in payload.get("full_period_metrics", {}).items()
        if strategy in TARGET_STRATEGIES
    }


def read_phase5_exposure_log(path: Path) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row["strategy"] not in TARGET_STRATEGIES:
                continue
            grouped[row["strategy"]].append({
                "date": row["date"],
                "exposure": float(row["exposure"]),
                "basket_dd": float(row["basket_dd"]),
                "reason": row["reason"],
            })
    return grouped


def read_phase5_monthly_returns(path: Path) -> dict[str, list[dict[str, Any]]]:
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    result: dict[str, list[dict[str, Any]]] = {}
    for strategy in TARGET_STRATEGIES:
        result[strategy] = []
        for row in rows:
            value = row.get(strategy)
            if value in (None, ""):
                continue
            result[strategy].append({"month": row["month"], "value": float(value)})
    return result


def extract_rebalance_dates_from_trades(trades: list[dict[str, Any]]) -> list[str]:
    return sorted({str(trade["date"]) for trade in trades if trade.get("action") == "buy"})


def expected_rebalance_dates(trading_dates: list[date], rebalance_freq: str) -> list[str]:
    dates: list[str] = []
    for i, current in enumerate(trading_dates):
        if i == 0:
            dates.append(current.isoformat())
            continue
        previous = trading_dates[i - 1]
        if rebalance_freq == "weekly":
            changed = current.isocalendar()[1] != previous.isocalendar()[1]
        else:
            changed = (current.year, current.month) != (previous.year, previous.month)
        if changed:
            dates.append(current.isoformat())
    return dates


def build_basket_returns_from_index(
    basket_index: dict[date, float],
    trading_dates: list[date],
) -> dict[date, float]:
    returns: dict[date, float] = {}
    for i in range(1, len(trading_dates)):
        prev_d = trading_dates[i - 1]
        curr_d = trading_dates[i]
        prev_v = basket_index.get(prev_d)
        curr_v = basket_index.get(curr_d)
        if prev_v is None or curr_v is None or prev_v <= 0:
            continue
        returns[curr_d] = curr_v / prev_v - 1
    return returns


def run_original_strategy(
    phase5: Any,
    strategy: str,
    strategy_cfg: dict[str, Any],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    basket_index: dict[date, float],
    baseline_nav: list[tuple[date, float]],
) -> dict[str, Any]:
    tickers = phase5.BASKET_DEFINITIONS[strategy_cfg["basket"]]
    engine = phase5.ExposureEngine(strategy, strategy_cfg)
    nav_curve, trades, exposure_log = phase5.simulate_risk_controlled(
        basket_name=strategy_cfg["basket"],
        tickers=tickers,
        engine=engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=basket_index,
        tc_bps=phase5.PRIMARY_TC_BPS,
        slip_bps=phase5.PRIMARY_SLIP_BPS,
        rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
        initial_cash=phase5.INITIAL_CASH,
    )
    metrics = phase5.compute_metrics(strategy, nav_curve, trades, exposure_log, baseline_nav)
    return {
        "nav_curve": nav_curve,
        "trades": trades,
        "exposure_log": exposure_log,
        "metrics": metrics,
    }


def run_condensed_strategy(
    strategy: str,
    strategy_cfg: dict[str, Any],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    basket_index: dict[date, float],
    baseline_nav: list[tuple[date, float]],
    basket_tickers: list[str],
) -> dict[str, Any]:
    basket_returns = build_basket_returns_from_index(basket_index, trading_dates)
    rules = {
        key: value
        for key, value in strategy_cfg.items()
        if key not in {"phase", "basket", "rebalance_freq"}
    }
    decisions = compute_daily_risk_decisions(
        trading_dates=trading_dates,
        basket_returns=basket_returns,
        basket_index=basket_index,
        rules=rules,
    )
    nav_curve, trades, exposure_log = simulate_basket(
        tickers=basket_tickers,
        price_data=price_data,
        trading_dates=trading_dates,
        decisions=decisions,
        tc_bps=10,
        slip_bps=10,
        rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
        initial_cash=100_000.0,
    )
    metrics = compute_condensed_metrics(strategy, nav_curve, trades, exposure_log, baseline_nav)
    return {
        "nav_curve": nav_curve,
        "trades": trades,
        "exposure_log": exposure_log,
        "metrics": metrics,
        "decisions": decisions,
    }


def build_metric_rows(
    strategy: str,
    condensed_metrics: dict[str, Any],
    original_metrics: dict[str, Any],
    saved_phase5: dict[str, Any],
    saved_phase51: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    rows: list[dict[str, Any]] = []
    threshold_checks: dict[str, bool] = {}
    metric_specs = [
        ("annualized_return_pct", ANNUALIZED_RETURN_DIFF_LIMIT, "pp"),
        ("max_drawdown_pct", MAX_DRAWDOWN_DIFF_LIMIT, "pp"),
        ("calmar", CALMAR_DIFF_LIMIT, "ratio"),
    ]
    references = {
        "original_runtime": original_metrics,
        "phase5_report": saved_phase5,
        "phase51_report": saved_phase51,
    }
    for metric_name, threshold, unit in metric_specs:
        for reference_name, reference_metrics in references.items():
            ref_value = reference_metrics.get(metric_name)
            cand_value = condensed_metrics.get(metric_name)
            if ref_value is None or cand_value is None:
                continue
            abs_diff = abs(float(cand_value) - float(ref_value))
            pass_threshold = abs_diff <= threshold
            rows.append({
                "strategy": strategy,
                "metric": metric_name,
                "reference_name": reference_name,
                "reference_value": ref_value,
                "candidate_value": cand_value,
                "diff": float(cand_value) - float(ref_value),
                "abs_diff": abs_diff,
                "threshold": threshold,
                "threshold_unit": unit,
                "passes_threshold": pass_threshold,
            })
            if reference_name == "phase51_report":
                threshold_checks[metric_name] = pass_threshold
    return rows, threshold_checks


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 6.1 Condensed Engine Equivalence Audit",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        f"Window: `{report['meta']['start_date']}` to `{report['meta']['end_date']}`",
        "",
    ]
    for strategy in TARGET_STRATEGIES:
        detail = report["strategies"][strategy]
        checks = detail["acceptance_checks"]
        lines.extend([
            f"## {strategy}",
            "",
            f"- Annualized return diff vs Phase 5.1: {detail['metric_summary']['annualized_return_pct']['phase51_abs_diff']:.4f} pp",
            f"- Max drawdown diff vs Phase 5.1: {detail['metric_summary']['max_drawdown_pct']['phase51_abs_diff']:.4f} pp",
            f"- Calmar diff vs Phase 5.1: {detail['metric_summary']['calmar']['phase51_abs_diff']:.4f}",
            f"- Monthly return correlation: {detail['monthly_return_comparison']['correlation']:.6f}",
            f"- Exposure path correlation: {detail['exposure_comparison']['correlation']:.6f}",
            f"- Exposure path correlation with +1 day lag diagnostic: {detail['exposure_comparison'].get('lag1_correlation', float('nan')):.6f}",
            f"- Rebalance dates exact: {'yes' if detail['rebalance_comparison']['exact_match'] else 'no'}",
            f"- Drawdown events exact/lag-explained: {'yes' if checks['drawdown_pass'] else 'no'}",
            "",
        ])
    lines.extend([
        "## Acceptance",
        "",
        f"- Annualized return diff <= {ANNUALIZED_RETURN_DIFF_LIMIT} pp",
        f"- Max drawdown diff <= {MAX_DRAWDOWN_DIFF_LIMIT} pp",
        f"- Calmar diff <= {CALMAR_DIFF_LIMIT}",
        f"- Monthly return correlation >= {CORRELATION_LIMIT}",
        f"- Exposure path correlation >= {CORRELATION_LIMIT}",
        "- Rebalance dates must match exactly",
        "- Drawdown trigger/reentry dates must match exactly or be explained by execution lag",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    phase5 = _load_phase5_module()
    frozen_strategies = load_frozen_strategies(STRATEGY_RULES_PATH)
    saved_phase5_metrics = read_phase5_report_metrics(ROOT / "phase5_risk_controlled_theme_basket_report.json")
    saved_phase51_metrics = read_phase51_metrics(ROOT / "phase51_robustness_audit_report.json")
    saved_exposure_logs = read_phase5_exposure_log(ROOT / "phase5_exposure_log.csv")
    saved_monthly_returns = read_phase5_monthly_returns(ROOT / "phase5_monthly_returns.csv")

    all_tickers = list(set(phase5.ALL_UNIVERSE + phase5.POWER_GRID_TICKERS + phase5.BENCHMARK_TICKERS))
    price_data = phase5.fetch_price_series(all_tickers, phase5.START_DATE, phase5.END_DATE)
    trading_dates = phase5.get_trading_dates(price_data)

    baseline_engine = phase5.ExposureEngine("baseline_no_control", {})
    baseline_nav, _, _ = phase5.simulate_risk_controlled(
        basket_name="et_plus_energy",
        tickers=phase5.BASKET_DEFINITIONS["et_plus_energy"],
        engine=baseline_engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=phase5.build_basket_index(
            phase5.BASKET_DEFINITIONS["et_plus_energy"],
            price_data,
            trading_dates,
        ),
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
            "strategies": TARGET_STRATEGIES,
        },
        "strategies": {},
    }
    metric_rows: list[dict[str, Any]] = []
    exposure_rows: list[dict[str, Any]] = []
    monthly_rows: list[dict[str, Any]] = []
    global_checks = {
        "metric_pass": True,
        "monthly_corr_pass": True,
        "exposure_corr_pass": True,
        "rebalance_pass": True,
        "drawdown_pass": True,
    }

    trading_dates_str = [d.isoformat() for d in trading_dates]

    for strategy in TARGET_STRATEGIES:
        strategy_cfg = frozen_strategies[strategy]
        basket_tickers = phase5.BASKET_DEFINITIONS[strategy_cfg["basket"]]
        basket_index = phase5.build_basket_index(basket_tickers, price_data, trading_dates)

        original_run = run_original_strategy(
            phase5,
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
        )
        condensed_run = run_condensed_strategy(
            strategy,
            strategy_cfg,
            price_data,
            trading_dates,
            basket_index,
            baseline_nav,
            basket_tickers,
        )

        saved_phase5 = saved_phase5_metrics[strategy]
        saved_phase51 = saved_phase51_metrics[strategy]

        strategy_metric_rows, metric_thresholds = build_metric_rows(
            strategy,
            condensed_run["metrics"],
            original_run["metrics"],
            saved_phase5,
            saved_phase51,
        )
        metric_rows.extend(strategy_metric_rows)
        metric_pass = all(metric_thresholds.values())

        monthly_reference = saved_monthly_returns[strategy]
        monthly_candidate = [
            {"month": month, "value": value}
            for month, value in condensed_run["metrics"].get("monthly_returns", {}).items()
        ]
        monthly_summary, monthly_diff_rows = compare_keyed_series(
            reference_rows=monthly_reference,
            candidate_rows=monthly_candidate,
            key_field="month",
            reference_value_field="value",
            candidate_value_field="value",
            strategy=strategy,
            series_name="monthly_return",
        )
        monthly_rows.extend(monthly_diff_rows)
        monthly_corr_pass = (
            monthly_summary["correlation"] is not None
            and monthly_summary["correlation"] >= CORRELATION_LIMIT
        )

        exposure_reference = saved_exposure_logs[strategy]
        exposure_candidate = [
            {"date": row["date"], "exposure": row["exposure"]}
            for row in condensed_run["exposure_log"]
        ]
        exposure_summary, exposure_diff_rows = compare_keyed_series(
            reference_rows=exposure_reference,
            candidate_rows=exposure_candidate,
            key_field="date",
            reference_value_field="exposure",
            candidate_value_field="exposure",
            strategy=strategy,
            series_name="exposure",
        )
        exposure_summary["lag1_correlation"] = lag1_series_correlation(
            reference_rows=exposure_reference,
            candidate_rows=exposure_candidate,
            reference_value_field="exposure",
            candidate_value_field="exposure",
        )
        exposure_rows.extend(exposure_diff_rows)
        exposure_corr_pass = (
            exposure_summary["correlation"] is not None
            and exposure_summary["correlation"] >= CORRELATION_LIMIT
        )

        rebalance_reference = expected_rebalance_dates(
            trading_dates,
            strategy_cfg.get("rebalance_freq", "monthly"),
        )
        rebalance_candidate = [
            row["date"]
            for row in condensed_run["exposure_log"]
            if row.get("rebalance")
        ]
        rebalance_exact = rebalance_reference == rebalance_candidate

        ref_events = extract_drawdown_events(saved_exposure_logs[strategy])
        cand_events = extract_drawdown_events(condensed_run["exposure_log"])
        trigger_compare = compare_event_dates(
            ref_events["trigger_dates"],
            cand_events["trigger_dates"],
            trading_dates_str,
        )
        reentry_compare = compare_event_dates(
            ref_events["reentry_dates"],
            cand_events["reentry_dates"],
            trading_dates_str,
        )
        drawdown_pass = (
            (trigger_compare["exact_match"] or trigger_compare["lag_explained"])
            and (reentry_compare["exact_match"] or reentry_compare["lag_explained"])
        )

        global_checks["metric_pass"] &= metric_pass
        global_checks["monthly_corr_pass"] &= monthly_corr_pass
        global_checks["exposure_corr_pass"] &= exposure_corr_pass
        global_checks["rebalance_pass"] &= rebalance_exact
        global_checks["drawdown_pass"] &= drawdown_pass

        metric_summary = {
            "annualized_return_pct": {
                "phase5_abs_diff": abs(condensed_run["metrics"]["annualized_return_pct"] - saved_phase5["annualized_return_pct"]),
                "phase51_abs_diff": abs(condensed_run["metrics"]["annualized_return_pct"] - saved_phase51["annualized_return_pct"]),
            },
            "max_drawdown_pct": {
                "phase5_abs_diff": abs(condensed_run["metrics"]["max_drawdown_pct"] - saved_phase5["max_drawdown_pct"]),
                "phase51_abs_diff": abs(condensed_run["metrics"]["max_drawdown_pct"] - saved_phase51["max_drawdown_pct"]),
            },
            "calmar": {
                "phase5_abs_diff": abs(condensed_run["metrics"]["calmar"] - saved_phase5["calmar"]),
                "phase51_abs_diff": abs(condensed_run["metrics"]["calmar"] - saved_phase51["calmar"]),
            },
        }

        report["strategies"][strategy] = {
            "condensed_metrics": condensed_run["metrics"],
            "original_runtime_metrics": original_run["metrics"],
            "saved_phase5_metrics": saved_phase5,
            "saved_phase51_metrics": saved_phase51,
            "metric_summary": metric_summary,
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
            "acceptance_checks": {
                "metric_pass": metric_pass,
                "monthly_corr_pass": monthly_corr_pass,
                "exposure_corr_pass": exposure_corr_pass,
                "rebalance_pass": rebalance_exact,
                "drawdown_pass": drawdown_pass,
            },
        }

    report["global_acceptance_checks"] = global_checks
    report["final_verdict"] = determine_final_verdict(global_checks)

    REPORT_JSON.write_text(json.dumps(report, indent=2, default=str))
    REPORT_MD.write_text(build_summary_markdown(report))

    write_csv(
        METRIC_DIFF_CSV,
        metric_rows,
        [
            "strategy",
            "metric",
            "reference_name",
            "reference_value",
            "candidate_value",
            "diff",
            "abs_diff",
            "threshold",
            "threshold_unit",
            "passes_threshold",
        ],
    )
    write_csv(
        EXPOSURE_DIFF_CSV,
        exposure_rows,
        [
            "strategy",
            "series_name",
            "key",
            "reference_value",
            "candidate_value",
            "diff",
            "abs_diff",
        ],
    )
    write_csv(
        MONTHLY_DIFF_CSV,
        monthly_rows,
        [
            "strategy",
            "series_name",
            "key",
            "reference_value",
            "candidate_value",
            "diff",
            "abs_diff",
        ],
    )

    print(json.dumps({
        "final_verdict": report["final_verdict"],
        "global_acceptance_checks": global_checks,
    }, indent=2))


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
