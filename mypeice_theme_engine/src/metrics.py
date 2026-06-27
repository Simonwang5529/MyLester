from __future__ import annotations
import statistics
from collections import defaultdict
from datetime import date
from typing import Any


def compute_metrics(
    strategy_name: str,
    nav_curve: list[tuple[date, float]],
    trades: list[dict],
    exposure_log: list[dict],
    baseline_nav_curve: list[tuple[date, float]],
    initial_cash: float = 100_000.0,
) -> dict[str, Any]:
    if not nav_curve:
        return {}

    navs = [n for _, n in nav_curve]

    daily_rets = [(navs[i] / navs[i - 1] - 1) for i in range(1, len(navs))]

    monthly_nav: dict[str, float] = {}
    for d, nav in nav_curve:
        key = f"{d.year}-{d.month:02d}"
        monthly_nav[key] = nav
    sorted_months = sorted(monthly_nav)
    monthly_rets: dict[str, float] = {}
    for i in range(1, len(sorted_months)):
        pm, cm = sorted_months[i - 1], sorted_months[i]
        prev_nav = monthly_nav[pm]
        monthly_rets[cm] = (monthly_nav[cm] / prev_nav - 1) if prev_nav > 0 else 0.0

    final_nav = navs[-1]
    total_return = final_nav / initial_cash - 1
    n_years = len(daily_rets) / 252.0
    ann_return = (final_nav / initial_cash) ** (1 / n_years) - 1 if n_years > 0 else 0.0

    mrets = list(monthly_rets.values())
    mean_monthly = statistics.mean(mrets) if mrets else 0.0
    monthly_vol = statistics.stdev(mrets) if len(mrets) > 1 else 0.0
    sharpe_like = (mean_monthly / monthly_vol) if monthly_vol > 0 else 0.0

    down_rets = [r for r in mrets if r < 0]
    downside_std = statistics.stdev(down_rets) if len(down_rets) > 1 else (monthly_vol or 1e-9)
    sortino_like = (mean_monthly / downside_std) if downside_std > 0 else 0.0

    peak = initial_cash
    max_dd = 0.0
    for nav in navs:
        if nav > peak:
            peak = nav
        dd = (nav - peak) / peak
        if dd < max_dd:
            max_dd = dd

    calmar = ann_return / abs(max_dd) if max_dd != 0 else 0.0
    worst_month = min(mrets) if mrets else 0.0
    best_month = max(mrets) if mrets else 0.0
    monthly_hit_rate = sum(1 for r in mrets if r > 0) / len(mrets) if mrets else 0.0

    exposures = [
        e.get("exposure_for_return", e.get("executed_exposure", e.get("exposure", 1.0)))
        for e in exposure_log
    ]
    avg_exposure = statistics.mean(exposures) if exposures else 1.0
    exposure_ratio = avg_exposure
    average_cash_ratio = 1.0 - avg_exposure

    # Turnover: double-sided (buy cost + sell proceeds both counted), consistent with Phase 5.
    # Uses proceeds for sells, cost for buys; prefers 'proceeds' key to avoid double-count on
    # dicts that carry both fields.
    total_traded = sum(abs(t.get("proceeds", t.get("cost", 0))) for t in trades)
    avg_nav = statistics.mean(navs) if navs else initial_cash
    turnover = total_traded / avg_nav if avg_nav > 0 else 0.0

    base_monthly_nav: dict[str, float] = {}
    for d, nav in baseline_nav_curve:
        key = f"{d.year}-{d.month:02d}"
        base_monthly_nav[key] = nav
    base_sorted = sorted(base_monthly_nav)
    baseline_rets: dict[str, float] = {}
    for i in range(1, len(base_sorted)):
        pm, cm = base_sorted[i - 1], base_sorted[i]
        pn = base_monthly_nav.get(pm, initial_cash)
        baseline_rets[cm] = (base_monthly_nav[cm] / pn - 1) if pn > 0 else 0.0

    up_months = [m for m, r in baseline_rets.items() if r > 0]
    dn_months = [m for m, r in baseline_rets.items() if r < 0]
    up_sum = sum(baseline_rets[m] for m in up_months)
    dn_sum = sum(baseline_rets[m] for m in dn_months)
    upside_capture = (
        sum(monthly_rets.get(m, 0) for m in up_months) / up_sum
    ) if up_sum != 0 else None
    downside_capture = (
        sum(monthly_rets.get(m, 0) for m in dn_months) / dn_sum
    ) if dn_sum != 0 else None

    baseline_final = baseline_nav_curve[-1][1] if baseline_nav_curve else initial_cash
    baseline_total = baseline_final / initial_cash - 1
    return_retained = (total_return / baseline_total) if baseline_total != 0 else None

    base_peak = initial_cash
    base_max_dd = 0.0
    for _, nav in baseline_nav_curve:
        if nav > base_peak:
            base_peak = nav
        dd = (nav - base_peak) / base_peak
        if dd < base_max_dd:
            base_max_dd = dd
    dd_reduction = 1 - (max_dd / base_max_dd) if base_max_dd != 0 else None

    # top_N_day_contribution: uses absolute daily P&L magnitude (both up and down days count).
    # Denominator is abs(net P&L) — ratio can exceed 1.0 for oscillating strategies.
    # Consistent with Phase 5 concentration metric intent.
    daily_pnls = sorted(
        [abs(navs[i] - navs[i - 1]) for i in range(1, len(navs))],
        reverse=True,
    )
    total_abs_pnl = abs(final_nav - initial_cash) or 1.0
    top5_day = sum(daily_pnls[:5]) / total_abs_pnl if daily_pnls else None
    top10_day = sum(daily_pnls[:10]) / total_abs_pnl if daily_pnls else None

    buy_cost: dict[str, float] = defaultdict(float)
    sell_proc: dict[str, float] = defaultdict(float)
    for t in trades:
        ticker = t.get("ticker", "?")
        if t["action"] == "buy":
            buy_cost[ticker] += t.get("cost", 0)
        elif t["action"] == "sell":
            sell_proc[ticker] += t.get("proceeds", 0)
    ticker_net = {
        t: sell_proc.get(t, 0) - buy_cost.get(t, 0)
        for t in set(list(buy_cost.keys()) + list(sell_proc.keys()))
    }
    sorted_tkr = sorted(ticker_net.items(), key=lambda x: abs(x[1]), reverse=True)
    top5_ticker = (
        sum(abs(v) for _, v in sorted_tkr[:5]) / total_abs_pnl
    ) if sorted_tkr else None

    # n_years uses len(daily_rets)=len(navs)-1 (return periods); n_years_base uses len(navs) (nav
    # observations). Consistent with Phase 5 script; difference is negligible for >1yr backtests.
    n_years_base = len(baseline_nav_curve) / 252.0
    base_ann = (baseline_final / initial_cash) ** (1 / n_years_base) - 1 if n_years_base > 0 else 0
    base_mrets = list(baseline_rets.values())
    base_vol = statistics.stdev(base_mrets) if len(base_mrets) > 1 else 1e-9
    base_mean = statistics.mean(base_mrets) if base_mrets else 0
    baseline_sharpe = base_mean / base_vol if base_vol > 0 else 0
    baseline_calmar = base_ann / abs(base_max_dd) if base_max_dd != 0 else 0

    return {
        "strategy": strategy_name,
        "total_return": round(total_return, 6),
        "annualized_return": round(ann_return, 6),
        "annualized_return_pct": round(ann_return * 100, 4),
        "max_drawdown": round(max_dd, 6),
        "max_drawdown_pct": round(max_dd * 100, 4),
        "sharpe_like": round(sharpe_like, 4),
        "sortino_like": round(sortino_like, 4),
        "calmar": round(calmar, 4),
        "worst_month": round(worst_month, 6),
        "best_month": round(best_month, 6),
        "monthly_hit_rate": round(monthly_hit_rate, 4),
        "exposure_ratio": round(exposure_ratio, 4),
        "average_cash_ratio": round(average_cash_ratio, 4),
        "turnover": round(turnover, 4),
        "upside_capture_vs_static": round(upside_capture, 4) if upside_capture is not None else None,
        "downside_capture_vs_static": round(downside_capture, 4) if downside_capture is not None else None,
        "return_retained_ratio": round(return_retained, 4) if return_retained is not None else None,
        "drawdown_reduction_ratio": round(dd_reduction, 4) if dd_reduction is not None else None,
        "top_5_day_contribution": round(top5_day, 4) if top5_day is not None else None,
        "top_10_day_contribution": round(top10_day, 4) if top10_day is not None else None,
        "top_5_ticker_contribution": round(top5_ticker, 4) if top5_ticker is not None else None,
        "monthly_returns": monthly_rets,
        "trade_count": len([t for t in trades if t["action"] == "buy"]),
        "baseline_sharpe": round(baseline_sharpe, 4),
        "baseline_calmar": round(baseline_calmar, 4),
        "baseline_ann_return_pct": round(base_ann * 100, 4),
        "baseline_max_dd_pct": round(base_max_dd * 100, 4),
    }
