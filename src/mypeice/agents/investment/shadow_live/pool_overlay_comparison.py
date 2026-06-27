"""Compare Lester replay equity to the fixed-pool buy-hold benchmark.

This module is replay-side analysis only. It aligns existing equity curves on
common trading dates and recomputes timing/risk metrics inside that shared
window, avoiding cross-window return claims.
"""

from __future__ import annotations

from typing import Any

from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import _metrics


def _float_or_none(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0.0 else None


def _buy_hold_by_date(buy_hold: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in buy_hold.get("equity_curve") or []:
        day = str(row.get("date") or "")[:10]
        value = _float_or_none(row.get("value"))
        if day and value is not None:
            out[day] = {"date": day, "value": value}
    return out


def _lester_by_date(lester_report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    metrics = lester_report.get("metrics") or {}
    out: dict[str, dict[str, Any]] = {}
    for row in metrics.get("portfolio_daily_equity_curve") or []:
        day = str(row.get("date") or "")[:10]
        equity = _float_or_none(row.get("equity"))
        if day and equity is not None:
            out[day] = {
                "date": day,
                "value": equity,
                "cash": row.get("cash"),
                "gross_exposure": row.get("gross_exposure"),
                "open_positions": row.get("open_positions"),
            }
    return out


def _window_metrics(rows: list[dict[str, Any]], *, exposure_from_gross: bool) -> dict[str, Any]:
    values = [float(row["value"]) for row in rows]
    metrics = _metrics(values, values[0] if values else 0.0)
    if not rows:
        metrics["exposure_day_pct"] = None
        return metrics
    if exposure_from_gross:
        exposure_days = sum(1 for row in rows if float(row.get("gross_exposure") or 0.0) > 0.0)
    else:
        exposure_days = len(rows)
    metrics["exposure_days"] = exposure_days
    metrics["exposure_day_pct"] = round(exposure_days / len(rows), 10)
    return metrics


def _metric_deltas(lhs: dict[str, Any], rhs: dict[str, Any]) -> dict[str, Any]:
    keys = sorted(set(lhs) | set(rhs))
    deltas: dict[str, Any] = {}
    for key in keys:
        left = lhs.get(key)
        right = rhs.get(key)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            deltas[key] = round(float(left) - float(right), 10)
    return deltas


def compare_lester_overlay_to_buy_hold(
    *,
    buy_hold: dict[str, Any],
    lester_report: dict[str, Any],
    buy_hold_source: str,
    lester_source: str,
) -> dict[str, Any]:
    buy_hold_rows_by_date = _buy_hold_by_date(buy_hold)
    lester_rows_by_date = _lester_by_date(lester_report)
    common_dates = sorted(set(buy_hold_rows_by_date) & set(lester_rows_by_date))
    if not common_dates:
        raise ValueError("No common dates between buy-hold and Lester equity curves.")

    buy_hold_rows = [buy_hold_rows_by_date[day] for day in common_dates]
    lester_rows = [lester_rows_by_date[day] for day in common_dates]
    buy_hold_metrics = _window_metrics(buy_hold_rows, exposure_from_gross=False)
    lester_metrics = _window_metrics(lester_rows, exposure_from_gross=True)

    return {
        "source_contract": "pool_lester_overlay_comparison_v1",
        "sources": {
            "pool_equal_weight_buy_hold": buy_hold_source,
            "lester_current_baseline": lester_source,
        },
        "window": {
            "start_date": common_dates[0],
            "end_date": common_dates[-1],
            "common_days": len(common_dates),
        },
        "strategies": {
            "pool_equal_weight_buy_hold": {
                "equity_curve": buy_hold_rows,
                "metrics": buy_hold_metrics,
            },
            "lester_current_baseline": {
                "equity_curve": lester_rows,
                "metrics": lester_metrics,
            },
        },
        "deltas": {
            "lester_minus_buy_hold": _metric_deltas(lester_metrics, buy_hold_metrics),
        },
        "interpretation_guardrail": (
            "Conditional comparison on the declared AI infrastructure pool and existing Lester replay. "
            "Use for timing/risk-overlay evidence, not unbiased broad-market alpha claims."
        ),
    }


def render_overlay_comparison_markdown(report: dict[str, Any]) -> str:
    window = report.get("window") or {}
    strategies = report.get("strategies") or {}
    deltas = (report.get("deltas") or {}).get("lester_minus_buy_hold") or {}
    metric_keys = [
        "total_return",
        "max_drawdown",
        "return_over_maxdd",
        "annualized_vol",
        "worst_1d",
        "worst_5d",
        "exposure_day_pct",
    ]
    lines = [
        "# Lester Overlay vs Pool Buy-Hold",
        "",
        f"- window: `{window.get('start_date')}` -> `{window.get('end_date')}`",
        f"- common days: `{window.get('common_days')}`",
        "",
        "| strategy | total_return | max_drawdown | return_over_maxdd | annualized_vol | worst_1d | worst_5d | exposure_day_pct |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in ("pool_equal_weight_buy_hold", "lester_current_baseline"):
        metrics = (strategies.get(name) or {}).get("metrics") or {}
        values = [metrics.get(key) for key in metric_keys]
        lines.append(f"| {name} | " + " | ".join(str(value) for value in values) + " |")
    lines.extend([
        "",
        "## Lester Minus Buy-Hold",
        "",
        "| metric | delta |",
        "|---|---:|",
    ])
    for key in metric_keys:
        if key in deltas:
            lines.append(f"| {key} | {deltas[key]} |")
    guardrail = report.get("interpretation_guardrail")
    if guardrail:
        lines.extend(["", "## Guardrail", "", str(guardrail)])
    return "\n".join(lines) + "\n"
