#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import math
import statistics
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import phase61_condensed_engine_equivalence_audit as phase61

from risk_engine import DailyRiskDecision


ROOT = Path(__file__).resolve().parent.parent
REPORT_JSON = ROOT / "phase7_bear_regime_protection_report.json"
SUMMARY_MD = ROOT / "phase7_bear_regime_protection_summary.md"
SCOREBOARD_CSV = ROOT / "phase7_overlay_scoreboard.csv"
REGIME_CSV = ROOT / "phase7_regime_comparison.csv"
EXPOSURE_CSV = ROOT / "phase7_exposure_log.csv"
FALSE_EXIT_CSV = ROOT / "phase7_false_exit_analysis.csv"

TIMING_MODE = "live_safe"
TARGET_STRATEGIES = [
    "hybrid__full_v2_aggressive",
    "hybrid__vol20_basket50ma_dd10",
]
INITIAL_CASH = 100_000.0


@dataclass(frozen=True)
class OverlaySpec:
    overlay_id: str
    overlay_type: str
    benchmark: str
    rules: tuple[tuple[Any, float], ...]
    requires: tuple[str, ...] = ()


def safe_round(value: float | None, digits: int = 6) -> float | None:
    return round(value, digits) if value is not None else None


def rolling_mean(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def annualized_vol(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance * 252)


def max_drawdown_from_values(values: list[float]) -> float:
    peak = values[0] if values else 1.0
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1.0)
    return worst


def nav_return_for_dates(nav_curve: list[tuple[date, float]], date_set: set[str]) -> float | None:
    points = [(d, nav) for d, nav in nav_curve if d.isoformat() in date_set]
    if len(points) < 2 or points[0][1] <= 0:
        return None
    return points[-1][1] / points[0][1] - 1.0


def nav_max_drawdown_for_dates(nav_curve: list[tuple[date, float]], date_set: set[str]) -> float | None:
    values = [nav for d, nav in nav_curve if d.isoformat() in date_set]
    if len(values) < 2:
        return None
    return max_drawdown_from_values(values)


def build_market_context(
    trading_dates: list[date],
    price_data: dict[str, dict[date, float]],
) -> dict[str, dict[str, Any]]:
    context: dict[str, dict[str, Any]] = {}
    qqq_prices: list[float] = []
    spy_prices: list[float] = []
    qqq_returns: list[float] = []
    qqq_peak = 0.0
    spy_peak = 0.0
    previous_qqq: float | None = None

    for d in trading_dates:
        qqq = price_data.get("QQQ", {}).get(d)
        spy = price_data.get("SPY", {}).get(d)
        vix = price_data.get("^VIX", {}).get(d) or price_data.get("VIX", {}).get(d)
        if qqq is not None:
            qqq_peak = max(qqq_peak, qqq)
            if previous_qqq and previous_qqq > 0:
                qqq_returns.append(qqq / previous_qqq - 1.0)
            previous_qqq = qqq
            qqq_prices.append(qqq)
        if spy is not None:
            spy_peak = max(spy_peak, spy)
            spy_prices.append(spy)

        qqq_ma100 = rolling_mean(qqq_prices, 100)
        qqq_ma200 = rolling_mean(qqq_prices, 200)
        spy_ma100 = rolling_mean(spy_prices, 100)
        spy_ma200 = rolling_mean(spy_prices, 200)
        qqq_vol20 = annualized_vol(qqq_returns[-20:]) if len(qqq_returns) >= 20 else None
        qqq_drawdown = qqq / qqq_peak - 1.0 if qqq is not None and qqq_peak > 0 else None
        spy_drawdown = spy / spy_peak - 1.0 if spy is not None and spy_peak > 0 else None
        regime = "sideways"
        if qqq_drawdown is not None:
            if qqq_drawdown <= -0.08 or (qqq_ma200 is not None and qqq is not None and qqq < qqq_ma200) or (qqq_vol20 or 0.0) > 0.30:
                regime = "bear"
            elif qqq_drawdown > -0.05 and qqq_ma100 is not None and qqq_ma200 is not None and qqq is not None and qqq >= qqq_ma100 and qqq >= qqq_ma200:
                regime = "bull"
        context[d.isoformat()] = {
            "QQQ_drawdown": qqq_drawdown,
            "SPY_drawdown": spy_drawdown,
            "QQQ_below_100d": qqq is not None and qqq_ma100 is not None and qqq < qqq_ma100,
            "QQQ_below_200d": qqq is not None and qqq_ma200 is not None and qqq < qqq_ma200,
            "SPY_below_100d": spy is not None and spy_ma100 is not None and spy < spy_ma100,
            "SPY_below_200d": spy is not None and spy_ma200 is not None and spy < spy_ma200,
            "QQQ_vol20": qqq_vol20,
            "VIX": vix,
            "regime": regime,
        }
    return context


def build_overlay_specs(vix_available: bool) -> list[OverlaySpec]:
    specs = [
        OverlaySpec("qqq_drawdown_cap", "market_drawdown", "QQQ", ((-0.08, 0.50), (-0.12, 0.25), (-0.18, 0.0))),
        OverlaySpec("qqq_trend_cap", "market_trend", "QQQ", (("below_100d", 0.50), ("below_200d", 0.25))),
        OverlaySpec("spy_trend_cap", "market_trend", "SPY", (("below_100d", 0.50), ("below_200d", 0.25))),
        OverlaySpec("qqq_vol_stress_cap", "volatility_stress", "QQQ", ((0.30, 0.50), (0.40, 0.25))),
        OverlaySpec(
            "hybrid_bear_cap",
            "hybrid_bear",
            "QQQ",
            ((-0.08, 0.50), (-0.12, 0.25), (-0.18, 0.0), ("below_200d", 0.25), (0.30, 0.50), (0.40, 0.25)),
        ),
    ]
    if vix_available:
        specs.append(OverlaySpec("vix_risk_off_cap", "vix", "VIX", ((25.0, 0.50), (35.0, 0.25))))
    return specs


def overlay_cap_for_context(overlay: OverlaySpec, context: dict[str, Any]) -> tuple[float | None, str]:
    candidates: list[tuple[float, str]] = []
    if overlay.overlay_type == "market_drawdown":
        dd = context.get(f"{overlay.benchmark}_drawdown")
        if dd is None:
            return None, f"{overlay.benchmark}_drawdown_unavailable"
        for threshold, cap in overlay.rules:
            if dd <= float(threshold):
                candidates.append((cap, f"{overlay.benchmark}_drawdown<={float(threshold):.0%}"))
    elif overlay.overlay_type == "market_trend":
        for threshold, cap in overlay.rules:
            key = f"{overlay.benchmark}_{threshold}"
            if context.get(key):
                label = "100d" if "100" in str(threshold) else "200d"
                candidates.append((cap, f"{overlay.benchmark}<{label}_MA"))
    elif overlay.overlay_type == "volatility_stress":
        vol = context.get(f"{overlay.benchmark}_vol20")
        if vol is None:
            return None, f"{overlay.benchmark}_vol20_unavailable"
        for threshold, cap in overlay.rules:
            if vol > float(threshold):
                candidates.append((cap, f"{overlay.benchmark}_vol20>{float(threshold):.0%}"))
    elif overlay.overlay_type == "vix":
        vix = context.get("VIX")
        if vix is None:
            return None, "VIX_unavailable"
        for threshold, cap in overlay.rules:
            if vix > float(threshold):
                candidates.append((cap, f"VIX>{float(threshold):.0f}"))
    elif overlay.overlay_type == "hybrid_bear":
        dd = context.get("QQQ_drawdown")
        vol = context.get("QQQ_vol20")
        for threshold, cap in overlay.rules:
            if isinstance(threshold, str):
                if threshold == "below_200d" and context.get("QQQ_below_200d"):
                    candidates.append((cap, "QQQ<200d_MA"))
            elif float(threshold) < 0 and dd is not None and dd <= float(threshold):
                candidates.append((cap, f"QQQ_drawdown<={float(threshold):.0%}"))
            elif float(threshold) > 0 and vol is not None and vol > float(threshold):
                candidates.append((cap, f"QQQ_vol20>{float(threshold):.0%}"))
        vix = context.get("VIX")
        if vix is not None:
            if vix > 35:
                candidates.append((0.25, "VIX>35"))
            elif vix > 25:
                candidates.append((0.50, "VIX>25"))
    if not candidates:
        return None, "no_overlay_trigger"
    return min(candidates, key=lambda item: item[0])


def risk_state_for_exposure(exposure: float, base_state: str) -> str:
    if exposure == 0.0:
        return "CASH"
    if exposure < 0.90:
        return "REDUCED"
    return base_state


def apply_overlay_decisions(
    decisions: list[DailyRiskDecision],
    overlay: OverlaySpec,
    market_context: dict[str, dict[str, Any]],
) -> list[DailyRiskDecision]:
    adjusted: list[DailyRiskDecision] = []
    for decision in decisions:
        context = market_context.get(decision.date, {})
        cap, reason = overlay_cap_for_context(overlay, context)
        exposure = decision.target_exposure
        active_controls = list(decision.active_controls)
        trigger_reason = decision.trigger_reason
        if cap is not None and exposure > cap:
            exposure = cap
            active_controls.append(f"bear_overlay:{overlay.overlay_id}")
            trigger_reason = f"{trigger_reason}; bear_overlay:{reason}"
        adjusted.append(DailyRiskDecision(
            date=decision.date,
            target_exposure=round(exposure, 6),
            risk_state=risk_state_for_exposure(exposure, decision.risk_state),
            trigger_reason=trigger_reason,
            active_controls=active_controls,
            basket_drawdown_pct=decision.basket_drawdown_pct,
            realized_volatility_pct=decision.realized_volatility_pct,
            reentry_days_remaining=decision.reentry_days_remaining,
        ))
    return adjusted


def regime_date_sets(market_context: dict[str, dict[str, Any]]) -> dict[str, set[str]]:
    grouped = {"bear": set(), "sideways": set(), "bull": set()}
    for date_str, context in market_context.items():
        grouped.setdefault(str(context.get("regime", "sideways")), set()).add(date_str)
    return grouped


def regime_metrics(nav_curve: list[tuple[date, float]], market_context: dict[str, dict[str, Any]]) -> dict[str, float | None]:
    groups = regime_date_sets(market_context)
    return {
        "bear_regime_return": safe_round(nav_return_for_dates(nav_curve, groups["bear"])),
        "bear_regime_max_drawdown": safe_round(nav_max_drawdown_for_dates(nav_curve, groups["bear"])),
        "sideways_regime_return": safe_round(nav_return_for_dates(nav_curve, groups["sideways"])),
        "bull_regime_return": safe_round(nav_return_for_dates(nav_curve, groups["bull"])),
    }


def bear_loss_reduction(baseline_bear_return: float | None, overlay_bear_return: float | None) -> float | None:
    if baseline_bear_return is None or overlay_bear_return is None or baseline_bear_return >= 0:
        return None
    return 1.0 - (abs(min(overlay_bear_return, 0.0)) / abs(baseline_bear_return))


def false_exit_count(
    baseline_exposure_log: list[dict[str, Any]],
    overlay_exposure_log: list[dict[str, Any]],
    market_context: dict[str, dict[str, Any]],
) -> int:
    baseline_by_date = {row["date"]: float(row.get("executed_exposure", row.get("exposure", 1.0))) for row in baseline_exposure_log}
    count = 0
    for row in overlay_exposure_log:
        if market_context.get(row["date"], {}).get("regime") != "bull":
            continue
        overlay_exposure = float(row.get("executed_exposure", row.get("exposure", 1.0)))
        if overlay_exposure + 1e-9 < baseline_by_date.get(row["date"], 1.0):
            count += 1
    return count


def drawdown_improvement_ratio(baseline_dd: float, overlay_dd: float) -> float | None:
    if baseline_dd >= 0:
        return None
    return 1.0 - (abs(overlay_dd) / abs(baseline_dd))


def overlay_pass_status(row: dict[str, Any]) -> str:
    bear_dd_reduction = row.get("bear_drawdown_reduction_ratio")
    full_dd_reduction = row.get("drawdown_reduction_ratio")
    retained = row.get("return_retained_ratio")
    calmar_delta = row.get("calmar_delta")
    bull_destroyed = row.get("false_defensive_exits_bull", 0) > 40 and (row.get("bull_regime_return_delta") or 0) < -0.10
    if (
        bear_dd_reduction is not None and bear_dd_reduction >= 0.30
        and full_dd_reduction is not None and full_dd_reduction >= 0.20
        and retained is not None and retained >= 0.50
        and calmar_delta is not None and calmar_delta > 0
        and not bull_destroyed
    ):
        return "PASS"
    if retained is not None and retained < 0.50:
        return "RETURN_TOO_LOW"
    if (
        bear_dd_reduction is not None and bear_dd_reduction >= 0.30
        and full_dd_reduction is not None and full_dd_reduction >= 0.20
    ):
        return "USEFUL_BUT_COSTLY"
    return "FAIL"


def determine_final_verdict(summary: dict[str, Any]) -> str:
    if summary.get("history_days", 0) < 252:
        return "INCONCLUSIVE_NEEDS_LONGER_HISTORY"
    if summary.get("pass_count", 0) > 0:
        return "BEAR_OVERLAY_CONFIRMED"
    if summary.get("useful_but_costly_count", 0) > 0:
        return "BEAR_OVERLAY_USEFUL_BUT_COSTLY"
    if summary.get("return_too_low_count", 0) > 0:
        return "BEAR_OVERLAY_REDUCES_RETURN_TOO_MUCH"
    if summary.get("evaluated_overlay_count", 0) == 0:
        return "INCONCLUSIVE_NEEDS_LONGER_HISTORY"
    return "NO_BEAR_OVERLAY_FOUND"


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 7 Bear Regime Protection Layer",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        "## Scope",
        "",
        f"- Timing mode: `{report['meta']['timing_mode']}`",
        f"- Strategy IDs: `{', '.join(report['meta']['strategy_ids'])}`",
        f"- History: `{report['meta']['start_date']}` to `{report['meta']['end_date']}`",
        f"- Phase5 legacy deployable evaluation used: `False`",
        f"- VIX available: `{report['meta']['vix_available']}`",
        "",
        "## Top Candidates",
        "",
    ]
    for row in report["top_candidates"][:6]:
        lines.append(
            f"- `{row['strategy_id']}` / `{row['overlay_id']}`: status `{row['pass_status']}`, "
            f"ann `{row['annualized_return']}`, maxDD `{row['max_drawdown']}`, "
            f"bear maxDD `{row['bear_regime_max_drawdown']}`, Calmar `{row['calmar']}`"
        )
    lines.extend([
        "",
        "## Interpretation",
        "",
        report["notes"],
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    phase5 = phase61._load_phase5_module()
    frozen_strategies = phase61.load_frozen_strategies(phase61.STRATEGY_RULES_PATH)
    all_tickers = list(set(phase5.ALL_UNIVERSE + phase5.POWER_GRID_TICKERS + phase5.BENCHMARK_TICKERS + ["^VIX"]))
    price_data = phase5.fetch_price_series(all_tickers, phase5.START_DATE, phase5.END_DATE)
    trading_dates = phase5.get_trading_dates(price_data)
    market_context = build_market_context(trading_dates, price_data)
    vix_available = any(context.get("VIX") is not None for context in market_context.values())
    overlays = build_overlay_specs(vix_available)

    scoreboard_rows: list[dict[str, Any]] = []
    regime_rows: list[dict[str, Any]] = []
    exposure_rows: list[dict[str, Any]] = []
    false_exit_rows: list[dict[str, Any]] = []
    strategy_reports: dict[str, Any] = {}

    for strategy in TARGET_STRATEGIES:
        strategy_cfg = frozen_strategies[strategy]
        basket_tickers = phase5.BASKET_DEFINITIONS[strategy_cfg["basket"]]
        basket_index = phase5.build_basket_index(basket_tickers, price_data, trading_dates)
        basket_returns = phase61.build_basket_returns_from_index(basket_index, trading_dates)
        rules = {k: v for k, v in strategy_cfg.items() if k not in {"phase", "basket", "rebalance_freq"}}
        baseline_decisions = phase61.compute_daily_risk_decisions(
            trading_dates=trading_dates,
            basket_returns=basket_returns,
            basket_index=basket_index,
            rules=rules,
        )
        baseline_nav, baseline_trades, baseline_exposure = phase61.simulate_basket(
            tickers=basket_tickers,
            price_data=price_data,
            trading_dates=trading_dates,
            decisions=baseline_decisions,
            tc_bps=10,
            slip_bps=10,
            rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
            initial_cash=INITIAL_CASH,
            timing_mode=TIMING_MODE,
            strategy_id=strategy,
        )
        baseline_metrics = phase61.compute_condensed_metrics(
            f"{strategy}__baseline_live_safe",
            baseline_nav,
            baseline_trades,
            baseline_exposure,
            baseline_nav,
            INITIAL_CASH,
        )
        baseline_regime = regime_metrics(baseline_nav, market_context)
        strategy_reports[strategy] = {
            "baseline_live_safe": {**baseline_metrics, **baseline_regime},
            "overlays": {},
        }

        for row in baseline_exposure:
            exposure_rows.append({
                "strategy_id": strategy,
                "overlay_id": "baseline_live_safe",
                "date": row["date"],
                "timing_mode": TIMING_MODE,
                "decision_exposure": row["decision_exposure"],
                "executed_exposure": row["executed_exposure"],
                "risk_state": row["risk_state"],
                "reason": row["reason"],
                "regime": market_context.get(row["date"], {}).get("regime", "unknown"),
            })

        for overlay in overlays:
            overlay_decisions = apply_overlay_decisions(baseline_decisions, overlay, market_context)
            overlay_nav, overlay_trades, overlay_exposure = phase61.simulate_basket(
                tickers=basket_tickers,
                price_data=price_data,
                trading_dates=trading_dates,
                decisions=overlay_decisions,
                tc_bps=10,
                slip_bps=10,
                rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
                initial_cash=INITIAL_CASH,
                timing_mode=TIMING_MODE,
                strategy_id=f"{strategy}__{overlay.overlay_id}",
            )
            metrics = phase61.compute_condensed_metrics(
                f"{strategy}__{overlay.overlay_id}",
                overlay_nav,
                overlay_trades,
                overlay_exposure,
                baseline_nav,
                INITIAL_CASH,
            )
            reg_metrics = regime_metrics(overlay_nav, market_context)
            false_exits = false_exit_count(baseline_exposure, overlay_exposure, market_context)
            additional_cash_days = sum(
                float(row.get("executed_exposure", 1.0)) < float(base.get("executed_exposure", 1.0))
                for row, base in zip(overlay_exposure, baseline_exposure)
            )
            row = {
                "strategy_id": strategy,
                "overlay_id": overlay.overlay_id,
                "overlay_type": overlay.overlay_type,
                "annualized_return": metrics["annualized_return"],
                "total_return": metrics["total_return"],
                "max_drawdown": metrics["max_drawdown"],
                "bear_regime_return": reg_metrics["bear_regime_return"],
                "bear_regime_max_drawdown": reg_metrics["bear_regime_max_drawdown"],
                "sideways_regime_return": reg_metrics["sideways_regime_return"],
                "bull_regime_return": reg_metrics["bull_regime_return"],
                "calmar": metrics["calmar"],
                "sortino_like": metrics["sortino_like"],
                "exposure_ratio": metrics["exposure_ratio"],
                "average_cash_ratio": metrics["average_cash_ratio"],
                "turnover": metrics["turnover"],
                "return_retained_ratio": safe_round(metrics["total_return"] / baseline_metrics["total_return"]) if baseline_metrics["total_return"] else None,
                "drawdown_reduction_ratio": safe_round(drawdown_improvement_ratio(baseline_metrics["max_drawdown"], metrics["max_drawdown"])),
                "bear_loss_reduction_ratio": safe_round(bear_loss_reduction(baseline_regime["bear_regime_return"], reg_metrics["bear_regime_return"])),
                "bear_drawdown_reduction_ratio": safe_round(drawdown_improvement_ratio(baseline_regime["bear_regime_max_drawdown"] or 0.0, reg_metrics["bear_regime_max_drawdown"] or 0.0)),
                "calmar_delta": safe_round(metrics["calmar"] - baseline_metrics["calmar"]),
                "bull_regime_return_delta": safe_round((reg_metrics["bull_regime_return"] or 0.0) - (baseline_regime["bull_regime_return"] or 0.0)),
                "additional_cash_days": additional_cash_days,
                "false_defensive_exits_bull": false_exits,
                "rules_interpretable": True,
            }
            row["pass_status"] = overlay_pass_status(row)
            scoreboard_rows.append(row)
            strategy_reports[strategy]["overlays"][overlay.overlay_id] = row

            for regime_name in ("bear", "sideways", "bull"):
                regime_rows.append({
                    "strategy_id": strategy,
                    "overlay_id": overlay.overlay_id,
                    "regime": regime_name,
                    "baseline_return": baseline_regime.get(f"{regime_name}_regime_return"),
                    "overlay_return": reg_metrics.get(f"{regime_name}_regime_return"),
                    "baseline_max_drawdown": baseline_regime.get(f"{regime_name}_regime_max_drawdown") if regime_name == "bear" else None,
                    "overlay_max_drawdown": reg_metrics.get(f"{regime_name}_regime_max_drawdown") if regime_name == "bear" else None,
                })
            false_exit_rows.append({
                "strategy_id": strategy,
                "overlay_id": overlay.overlay_id,
                "false_defensive_exits_bull": false_exits,
                "bull_regime_return_delta": row["bull_regime_return_delta"],
                "additional_cash_days": additional_cash_days,
            })
            for exposure in overlay_exposure:
                exposure_rows.append({
                    "strategy_id": strategy,
                    "overlay_id": overlay.overlay_id,
                    "date": exposure["date"],
                    "timing_mode": TIMING_MODE,
                    "decision_exposure": exposure["decision_exposure"],
                    "executed_exposure": exposure["executed_exposure"],
                    "risk_state": exposure["risk_state"],
                    "reason": exposure["reason"],
                    "regime": market_context.get(exposure["date"], {}).get("regime", "unknown"),
                })

            cost_sensitivity: dict[str, Any] = {}
            for cost_bps in (5, 10, 25):
                cost_nav, cost_trades, cost_exposure = phase61.simulate_basket(
                    tickers=basket_tickers,
                    price_data=price_data,
                    trading_dates=trading_dates,
                    decisions=overlay_decisions,
                    tc_bps=cost_bps,
                    slip_bps=cost_bps,
                    rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
                    initial_cash=INITIAL_CASH,
                    timing_mode=TIMING_MODE,
                    strategy_id=f"{strategy}__{overlay.overlay_id}__cost{cost_bps}",
                )
                cost_metrics = phase61.compute_condensed_metrics(
                    f"{strategy}__{overlay.overlay_id}__cost{cost_bps}",
                    cost_nav,
                    cost_trades,
                    cost_exposure,
                    baseline_nav,
                    INITIAL_CASH,
                )
                cost_sensitivity[f"tc_slip_{cost_bps}bps"] = {
                    "annualized_return": cost_metrics["annualized_return"],
                    "max_drawdown": cost_metrics["max_drawdown"],
                    "calmar": cost_metrics["calmar"],
                    "turnover": cost_metrics["turnover"],
                }
            strategy_reports[strategy]["overlays"][overlay.overlay_id]["cost_slippage_sensitivity"] = cost_sensitivity

    pass_count = sum(row["pass_status"] == "PASS" for row in scoreboard_rows)
    useful_count = sum(row["pass_status"] == "USEFUL_BUT_COSTLY" for row in scoreboard_rows)
    return_low_count = sum(row["pass_status"] == "RETURN_TOO_LOW" for row in scoreboard_rows)
    verdict_inputs = {
        "pass_count": pass_count,
        "useful_but_costly_count": useful_count,
        "return_too_low_count": return_low_count,
        "evaluated_overlay_count": len(scoreboard_rows),
        "history_days": len(trading_dates),
    }
    final_verdict = determine_final_verdict(verdict_inputs)
    top_candidates = sorted(
        scoreboard_rows,
        key=lambda row: (
            row["pass_status"] != "PASS",
            -(row["bear_drawdown_reduction_ratio"] or -99),
            -row["calmar"],
        ),
    )
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "start_date": trading_dates[0].isoformat(),
            "end_date": trading_dates[-1].isoformat(),
            "history_days": len(trading_dates),
            "timing_mode": TIMING_MODE,
            "strategy_ids": TARGET_STRATEGIES,
            "vix_available": vix_available,
            "phase5_legacy_deployable_evaluation_used": False,
        },
        "verdict_inputs": verdict_inputs,
        "final_verdict": final_verdict,
        "strategies": strategy_reports,
        "top_candidates": top_candidates,
        "notes": "Phase 7 tested only interpretable exposure-cap overlays on top of frozen live_safe strategy decisions; no basket, ranking, LLM, or theme-rotation changes were made.",
    }

    REPORT_JSON.write_text(json.dumps(report, indent=2))
    SUMMARY_MD.write_text(build_summary_markdown(report))
    write_csv(SCOREBOARD_CSV, scoreboard_rows, list(scoreboard_rows[0].keys()) if scoreboard_rows else [])
    write_csv(REGIME_CSV, regime_rows, list(regime_rows[0].keys()) if regime_rows else [])
    write_csv(EXPOSURE_CSV, exposure_rows, list(exposure_rows[0].keys()) if exposure_rows else [])
    write_csv(FALSE_EXIT_CSV, false_exit_rows, list(false_exit_rows[0].keys()) if false_exit_rows else [])
    print(json.dumps({"final_verdict": final_verdict, "pass_count": pass_count, "evaluated_overlay_count": len(scoreboard_rows)}, indent=2))


if __name__ == "__main__":
    main()
