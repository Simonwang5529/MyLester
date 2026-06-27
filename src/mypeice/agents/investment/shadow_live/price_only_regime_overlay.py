"""Price-only cash-timing overlay for the fixed AI infrastructure pool.

This is deliberately narrower than full Lester replay: it uses only price-derived
regime state and the existing pool buy-hold curve. It can test cash-timing /
drawdown-control behavior over long price history without pretending to validate
PIT candidate selection.
"""

from __future__ import annotations

from typing import Any

from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import _metrics


def build_moving_average_regime(
    index_rows: list[dict[str, Any]],
    *,
    lookback_days: int = 200,
    risk_on_exposure: float = 1.0,
    risk_off_exposure: float = 0.0,
) -> list[dict[str, Any]]:
    rows = sorted(index_rows, key=lambda row: str(row.get("date") or ""))
    out: list[dict[str, Any]] = []
    closes: list[float] = []
    for row in rows:
        day = str(row.get("date") or "")[:10]
        close = _positive_float(row.get("close"))
        if not day or close is None:
            continue
        closes.append(close)
        if len(closes) < lookback_days:
            out.append({
                "date": day,
                "close": close,
                "moving_average": None,
                "signal_state": "warming_up",
                "exposure": risk_on_exposure,
            })
            continue
        moving_average = sum(closes[-lookback_days:]) / lookback_days
        risk_on = close >= moving_average
        out.append({
            "date": day,
            "close": close,
            "moving_average": round(moving_average, 10),
            "signal_state": "risk_on" if risk_on else "risk_off",
            "exposure": risk_on_exposure if risk_on else risk_off_exposure,
        })
    return out


def apply_price_only_cash_overlay(
    *,
    buy_hold: dict[str, Any],
    regime: list[dict[str, Any]],
    buy_hold_source: str,
    regime_source: str,
) -> dict[str, Any]:
    buy_hold_by_date = _curve_by_date(buy_hold.get("equity_curve") or [])
    regime_by_date = _regime_detail_by_date(regime)
    common_dates = sorted(set(buy_hold_by_date) & set(regime_by_date))
    if not common_dates:
        raise ValueError("No common dates between buy-hold curve and regime signal.")

    buy_hold_rows = [{"date": day, "value": buy_hold_by_date[day]} for day in common_dates]
    overlay_rows: list[dict[str, Any]] = []
    period_rows: list[dict[str, Any]] = []
    overlay_value = buy_hold_rows[0]["value"]
    overlay_rows.append({
        "date": common_dates[0],
        "value": round(overlay_value, 6),
        "signal_exposure": regime_by_date[common_dates[0]]["exposure"],
        "signal_state": regime_by_date[common_dates[0]]["signal_state"],
        "applied_exposure": None,
        "applied_signal_state": None,
    })
    for idx in range(1, len(common_dates)):
        prev_day = common_dates[idx - 1]
        day = common_dates[idx]
        prev_buy_hold = buy_hold_by_date[prev_day]
        current_buy_hold = buy_hold_by_date[day]
        underlying_return = current_buy_hold / prev_buy_hold - 1.0
        applied_exposure = regime_by_date[prev_day]["exposure"]
        applied_signal_state = regime_by_date[prev_day]["signal_state"]
        overlay_return = applied_exposure * underlying_return
        overlay_value *= 1.0 + applied_exposure * underlying_return
        period_rows.append({
            "date": day,
            "underlying_return": underlying_return,
            "applied_exposure": applied_exposure,
            "applied_signal_state": applied_signal_state,
            "overlay_return": overlay_return,
        })
        overlay_rows.append({
            "date": day,
            "value": round(overlay_value, 6),
            "signal_exposure": regime_by_date[day]["exposure"],
            "signal_state": regime_by_date[day]["signal_state"],
            "applied_exposure": applied_exposure,
            "applied_signal_state": applied_signal_state,
        })

    buy_hold_metrics = _window_metrics(buy_hold_rows, exposure_day_pct=1.0)
    overlay_exposure_days = sum(1 for day in common_dates if regime_by_date[day]["exposure"] > 0.0)
    overlay_metrics = _window_metrics(
        overlay_rows,
        exposure_day_pct=round(overlay_exposure_days / len(common_dates), 10),
    )
    overlay_metrics["exposure_days"] = overlay_exposure_days

    return {
        "source_contract": "price_only_regime_overlay_v1",
        "sources": {
            "pool_equal_weight_buy_hold": buy_hold_source,
            "regime_signal": regime_source,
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
            "price_only_regime_cash_overlay": {
                "equity_curve": overlay_rows,
                "metrics": overlay_metrics,
            },
        },
        "deltas": {
            "overlay_minus_buy_hold": _metric_deltas(overlay_metrics, buy_hold_metrics),
        },
        "cash_timing_attribution": _cash_timing_attribution(period_rows),
        "regime_conditional_attribution": _regime_conditional_attribution(period_rows),
        "interpretation_guardrail": (
            "This is price-only regime/cash timing evidence, not full Lester selection evidence."
        ),
    }


def render_price_only_regime_overlay_markdown(report: dict[str, Any]) -> str:
    window = report.get("window") or {}
    strategies = report.get("strategies") or {}
    deltas = (report.get("deltas") or {}).get("overlay_minus_buy_hold") or {}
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
        "# Price-Only Regime Overlay vs Pool Buy-Hold",
        "",
        f"- window: `{window.get('start_date')}` -> `{window.get('end_date')}`",
        f"- common days: `{window.get('common_days')}`",
        "",
        "| strategy | total_return | max_drawdown | return_over_maxdd | annualized_vol | worst_1d | worst_5d | exposure_day_pct |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in ("pool_equal_weight_buy_hold", "price_only_regime_cash_overlay"):
        metrics = (strategies.get(name) or {}).get("metrics") or {}
        values = [metrics.get(key) for key in metric_keys]
        lines.append(f"| {name} | " + " | ".join(str(value) for value in values) + " |")
    lines.extend(["", "## Overlay Minus Buy-Hold", "", "| metric | delta |", "|---|---:|"])
    for key in metric_keys:
        if key in deltas:
            lines.append(f"| {key} | {deltas[key]} |")
    attribution = report.get("cash_timing_attribution") or {}
    if attribution:
        lines.extend([
            "",
            "## Cash Timing Attribution",
            "",
            f"- applied_cash_days: `{attribution.get('applied_cash_days')}`",
            f"- buy_hold_return_while_overlay_in_cash: `{attribution.get('buy_hold_return_while_overlay_in_cash')}`",
            f"- overlay_return_while_in_cash: `{attribution.get('overlay_return_while_in_cash')}`",
            f"- interpretation: `{attribution.get('cash_timing_interpretation')}`",
        ])
    regime_attribution = report.get("regime_conditional_attribution") or {}
    buckets = regime_attribution.get("buckets") or {}
    if buckets:
        lines.extend([
            "",
            "## Regime Conditional Attribution",
            "",
            "| applied_regime | periods | buy_hold_return | overlay_return | overlay_minus_buy_hold |",
            "|---|---:|---:|---:|---:|",
        ])
        for name in ("risk_on", "risk_off", "warming_up", "unknown"):
            if name not in buckets:
                continue
            row = buckets[name]
            lines.append(
                f"| {name} | {row.get('period_count')} | {row.get('buy_hold_return')} | "
                f"{row.get('overlay_return')} | {row.get('overlay_minus_buy_hold')} |"
            )
        summary = regime_attribution.get("insurance_summary") or {}
        if summary:
            lines.extend([
                "",
                "## Insurance Summary",
                "",
                f"- up_regime_premium: `{summary.get('up_regime_premium')}`",
                f"- down_regime_payout: `{summary.get('down_regime_payout')}`",
                f"- interpretation: `{summary.get('insurance_interpretation')}`",
            ])
    guardrail = report.get("interpretation_guardrail")
    if guardrail:
        lines.extend(["", "## Guardrail", "", str(guardrail)])
    return "\n".join(lines) + "\n"


def _cash_timing_attribution(period_rows: list[dict[str, Any]]) -> dict[str, Any]:
    cash_rows = [row for row in period_rows if float(row.get("applied_exposure") or 0.0) == 0.0]
    if not cash_rows:
        return {
            "applied_cash_days": 0,
            "buy_hold_return_while_overlay_in_cash": None,
            "overlay_return_while_in_cash": None,
            "cash_timing_interpretation": "no_cash_days",
        }
    buy_hold_return = _compound_return(float(row["underlying_return"]) for row in cash_rows)
    overlay_return = _compound_return(float(row["overlay_return"]) for row in cash_rows)
    if buy_hold_return > 0.0:
        interpretation = "cash_missed_upside"
    elif buy_hold_return < 0.0:
        interpretation = "cash_avoided_loss"
    else:
        interpretation = "cash_neutral"
    return {
        "applied_cash_days": len(cash_rows),
        "buy_hold_return_while_overlay_in_cash": round(buy_hold_return, 10),
        "overlay_return_while_in_cash": round(overlay_return, 10),
        "cash_timing_interpretation": interpretation,
    }


def _regime_conditional_attribution(period_rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in period_rows:
        state = str(row.get("applied_signal_state") or "unknown")
        grouped.setdefault(state, []).append(row)

    buckets = {
        state: _period_bucket(rows)
        for state, rows in sorted(grouped.items())
    }
    risk_on = buckets.get("risk_on") or {}
    risk_off = buckets.get("risk_off") or {}
    up_regime_premium = max(
        0.0,
        float(risk_on.get("buy_hold_return") or 0.0) - float(risk_on.get("overlay_return") or 0.0),
    )
    down_regime_payout = (
        float(risk_off.get("overlay_return") or 0.0) - float(risk_off.get("buy_hold_return") or 0.0)
        if risk_off
        else None
    )
    if down_regime_payout is None:
        interpretation = "no_down_regime_periods"
    elif down_regime_payout > 0.0:
        interpretation = "positive_payout_in_down_regime"
    elif down_regime_payout < 0.0:
        interpretation = "negative_payout_in_down_regime"
    else:
        interpretation = "neutral_payout_in_down_regime"
    return {
        "bucket_timing": "prior_day_signal_state_applied_to_next_close_to_close_return",
        "buckets": buckets,
        "insurance_summary": {
            "up_regime_premium": round(up_regime_premium, 10),
            "down_regime_payout": round(down_regime_payout, 10) if down_regime_payout is not None else None,
            "insurance_interpretation": interpretation,
        },
    }


def _period_bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
    buy_hold_return = _compound_return(float(row["underlying_return"]) for row in rows)
    overlay_return = _compound_return(float(row["overlay_return"]) for row in rows)
    return {
        "period_count": len(rows),
        "buy_hold_return": round(buy_hold_return, 10),
        "overlay_return": round(overlay_return, 10),
        "overlay_minus_buy_hold": round(overlay_return - buy_hold_return, 10),
    }


def _compound_return(returns: Any) -> float:
    value = 1.0
    for ret in returns:
        value *= 1.0 + float(ret)
    return value - 1.0


def _window_metrics(rows: list[dict[str, Any]], *, exposure_day_pct: float) -> dict[str, Any]:
    values = [float(row["value"]) for row in rows]
    metrics = _metrics(values, values[0] if values else 0.0)
    metrics["exposure_day_pct"] = exposure_day_pct if rows else None
    return metrics


def _metric_deltas(lhs: dict[str, Any], rhs: dict[str, Any]) -> dict[str, Any]:
    deltas: dict[str, Any] = {}
    for key in sorted(set(lhs) | set(rhs)):
        left = lhs.get(key)
        right = rhs.get(key)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            deltas[key] = round(float(left) - float(right), 10)
    return deltas


def _curve_by_date(rows: list[dict[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for row in rows:
        day = str(row.get("date") or "")[:10]
        value = _positive_float(row.get("value"))
        if day and value is not None:
            out[day] = value
    return out


def _regime_detail_by_date(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = str(row.get("date") or "")[:10]
        exposure = _nonnegative_float(row.get("exposure"))
        if day and exposure is not None:
            out[day] = {
                "exposure": exposure,
                "signal_state": str(row.get("signal_state") or "unknown"),
            }
    return out


def _positive_float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0.0 else None


def _nonnegative_float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out >= 0.0 else None
