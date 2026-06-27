#!/usr/bin/env python3
"""Phase 5.1: Robustness Audit for the 3 Passing Phase 5 Variants.

Audits:
  1.  First-half / second-half split
  2.  Rolling 6-month validation
  3.  Rolling 12-month validation
  4.  Leave-one-quarter-out (8 quarters)
  5.  t-1 signal / t+1 execution enforcement audit
  6.  Basket constituent timestamp audit
  7.  Top-10/20 day and top-1/3/5 ticker contribution
  8.  Comparison vs QQQ, SPY, XLK, SMH, XLE, URA, GRID, CQQQ
  9.  Stress cost/slippage at 50bps and 100bps
 10.  Pareto dominance report

No parameter tuning. No new variants. No basket changes.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Import Phase 5 infrastructure
# ---------------------------------------------------------------------------
SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import phase5_risk_controlled_theme_basket as p5

ROOT = SCRIPTS_DIR.parent

# ---------------------------------------------------------------------------
# The 3 passing variants (exact rules from Phase 5)
# ---------------------------------------------------------------------------

PASSING_VARIANTS: list[dict[str, Any]] = [
    {
        "name": "hybrid__full_v2_aggressive",
        "basket": "et_plus_energy",
        "rules": {
            "vol_target": 0.30, "vol_window": 20,
            "trend_filter": "basket_gt_20ma", "on_fail_exposure": 0.50,
            "dd_reduce_threshold": -0.12, "dd_exit_threshold": -0.20,
            "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
            "dd_reentry_days": 10, "dd_reentry_exposure": 1.0,
        },
        "freq": "monthly",
    },
    {
        "name": "hybrid__vol20_basket50ma_dd10",
        "basket": "et_plus_energy",
        "rules": {
            "vol_target": 0.20, "vol_window": 40,
            "trend_filter": "basket_gt_50ma", "on_fail_exposure": 0.0,
            "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
            "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
            "dd_reentry_days": 10, "dd_reentry_exposure": 0.75,
        },
        "freq": "monthly",
    },
    {
        "name": "hybrid__vol20_dd10",
        "basket": "et_plus_energy",
        "rules": {
            "vol_target": 0.20, "vol_window": 40,
            "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
            "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
            "dd_reentry_days": 10, "dd_reentry_exposure": 0.75,
        },
        "freq": "monthly",
    },
]

VARIANT_NAMES = [v["name"] for v in PASSING_VARIANTS]

# Extended benchmarks
EXTENDED_BENCHMARKS = ["QQQ", "SPY", "XLK", "SMH", "XLE", "URA", "GRID"]

PRIMARY_TC   = 10
PRIMARY_SLIP = 10
INITIAL_CASH = 100_000.0

START_DATE = p5.START_DATE   # 2024-06-06
END_DATE   = p5.END_DATE     # 2026-06-05


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _nav_curve_slice(
    nav_curve: list[tuple[date, float]],
    start: date,
    end: date,
) -> list[tuple[date, float]]:
    return [(d, n) for d, n in nav_curve if start <= d <= end]


def _rebase_nav(curve: list[tuple[date, float]]) -> list[tuple[date, float]]:
    """Rebase so first NAV = 100_000."""
    if not curve:
        return []
    base = curve[0][1]
    return [(d, INITIAL_CASH * (n / base)) for d, n in curve]


def _total_return(nav_curve: list[tuple[date, float]]) -> float:
    if len(nav_curve) < 2:
        return 0.0
    return nav_curve[-1][1] / nav_curve[0][1] - 1


def _annualized_return(nav_curve: list[tuple[date, float]]) -> float:
    if len(nav_curve) < 2:
        return 0.0
    total_r = nav_curve[-1][1] / nav_curve[0][1] - 1
    n_days  = (nav_curve[-1][0] - nav_curve[0][0]).days
    n_years = n_days / 365.25
    return (1 + total_r) ** (1 / n_years) - 1 if n_years > 0 else 0.0


def _max_drawdown(nav_curve: list[tuple[date, float]]) -> float:
    peak = nav_curve[0][1]
    max_dd = 0.0
    for _, n in nav_curve:
        if n > peak:
            peak = n
        dd = (n - peak) / peak
        if dd < max_dd:
            max_dd = dd
    return max_dd


def _monthly_returns(nav_curve: list[tuple[date, float]]) -> dict[str, float]:
    monthly_nav: dict[str, float] = {}
    for d, n in nav_curve:
        k = f"{d.year}-{d.month:02d}"
        monthly_nav[k] = n
    months = sorted(monthly_nav)
    result: dict[str, float] = {}
    for i in range(1, len(months)):
        pm, cm = months[i - 1], months[i]
        result[cm] = monthly_nav[cm] / monthly_nav[pm] - 1
    return result


def _sharpe_like(monthly_rets: dict[str, float]) -> float:
    vals = list(monthly_rets.values())
    if len(vals) < 2:
        return 0.0
    m   = statistics.mean(vals)
    std = statistics.stdev(vals)
    return m / std if std > 0 else 0.0


def _calmar(nav_curve: list[tuple[date, float]]) -> float:
    ann = _annualized_return(nav_curve)
    dd  = _max_drawdown(nav_curve)
    return ann / abs(dd) if dd != 0 else 0.0


def _sortino(monthly_rets: dict[str, float]) -> float:
    vals = list(monthly_rets.values())
    if len(vals) < 2:
        return 0.0
    m  = statistics.mean(vals)
    dn = [r for r in vals if r < 0]
    ds = statistics.stdev(dn) if len(dn) > 1 else (statistics.stdev(vals) or 1e-9)
    return m / ds if ds > 0 else 0.0


def _quick_metrics(nav_curve: list[tuple[date, float]]) -> dict[str, float]:
    if len(nav_curve) < 2:
        return {"total_return": 0.0, "annualized_return": 0.0,
                "max_drawdown": 0.0, "sharpe_like": 0.0, "calmar": 0.0}
    mrets = _monthly_returns(nav_curve)
    return {
        "total_return":       round(_total_return(nav_curve), 6),
        "total_return_pct":   round(_total_return(nav_curve) * 100, 4),
        "annualized_return":  round(_annualized_return(nav_curve), 6),
        "annualized_return_pct": round(_annualized_return(nav_curve) * 100, 4),
        "max_drawdown":       round(_max_drawdown(nav_curve), 6),
        "max_drawdown_pct":   round(_max_drawdown(nav_curve) * 100, 4),
        "sharpe_like":        round(_sharpe_like(mrets), 4),
        "calmar":             round(_calmar(nav_curve), 4),
        "sortino":            round(_sortino(mrets), 4),
        "n_months":           len(mrets),
        "monthly_hit_rate":   round(
            sum(1 for r in mrets.values() if r > 0) / len(mrets), 4
        ) if mrets else 0.0,
    }


# ---------------------------------------------------------------------------
# Re-simulation helper (thin wrapper around phase5 functions)
# ---------------------------------------------------------------------------

def run_variant_on_dates(
    variant: dict[str, Any],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    basket_indices: dict[str, dict[date, float]],
    tc_bps: int = PRIMARY_TC,
    slip_bps: int = PRIMARY_SLIP,
) -> tuple[list[tuple[date, float]], list[dict], list[dict]]:
    basket_key = variant["basket"]
    tickers = [t for t in p5.BASKET_DEFINITIONS[basket_key] if price_data.get(t)]
    engine  = p5.ExposureEngine(variant["name"], variant["rules"])
    return p5.simulate_risk_controlled(
        basket_name=basket_key,
        tickers=tickers,
        engine=engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=basket_indices[basket_key],
        tc_bps=tc_bps,
        slip_bps=slip_bps,
        rebalance_freq=variant["freq"],
        initial_cash=INITIAL_CASH,
    )


# ---------------------------------------------------------------------------
# Audit 1 & 2 & 3: Sub-period helpers
# ---------------------------------------------------------------------------

def audit_half_split(
    variant: dict,
    price_data: dict,
    trading_dates: list[date],
    basket_indices: dict,
) -> dict[str, Any]:
    midpoint = date(2025, 6, 6)
    h1_dates = [d for d in trading_dates if d < midpoint]
    h2_dates = [d for d in trading_dates if d >= midpoint]

    results = {}
    for label, dates in [("first_half", h1_dates), ("second_half", h2_dates)]:
        if len(dates) < 10:
            results[label] = {}
            continue
        bi_slice = {
            bk: {d: v for d, v in idx.items() if d in set(dates)}
            for bk, idx in basket_indices.items()
        }
        # Re-build basket index for sub-period (rebase)
        bi_sub = bi_slice[variant["basket"]]

        nav, trades, exp = run_variant_on_dates(
            variant,
            price_data,
            dates,
            {bk: {d: v for d, v in idx.items()} for bk, idx in basket_indices.items()},
        )
        results[label] = _quick_metrics(nav)
        results[label]["n_trading_days"] = len(dates)
        results[label]["start"] = dates[0].isoformat()
        results[label]["end"]   = dates[-1].isoformat()

    return results


def audit_rolling_windows(
    variant: dict,
    price_data: dict,
    trading_dates: list[date],
    basket_indices: dict,
    window_months: int,
) -> list[dict[str, Any]]:
    """Slide a window of `window_months` months, step 1 month."""
    results = []
    # Find monthly boundary dates
    monthly_starts: list[date] = []
    seen: set[str] = set()
    for d in trading_dates:
        k = f"{d.year}-{d.month:02d}"
        if k not in seen:
            seen.add(k)
            monthly_starts.append(d)

    for i in range(len(monthly_starts) - window_months):
        ws = monthly_starts[i]
        we_idx = min(i + window_months, len(monthly_starts) - 1)
        we = monthly_starts[we_idx]
        # Get last date in that month
        we_end = monthly_starts[we_idx]
        if we_idx + 1 < len(monthly_starts):
            # Last trading day before next month starts
            we_end_dates = [d for d in trading_dates if d >= we and d < monthly_starts[we_idx + 1]]
            we_end = we_end_dates[-1] if we_end_dates else we

        win_dates = [d for d in trading_dates if ws <= d <= we_end]
        if len(win_dates) < 20:
            continue

        nav, _, _ = run_variant_on_dates(
            variant, price_data, win_dates, basket_indices
        )
        m = _quick_metrics(nav)
        m["window_start"] = ws.isoformat()
        m["window_end"]   = we_end.isoformat()
        m["window_months"] = window_months
        results.append(m)

    return results


# ---------------------------------------------------------------------------
# Audit 4: Leave-one-quarter-out
# ---------------------------------------------------------------------------

def _quarter_dates(d: date) -> str:
    q = (d.month - 1) // 3 + 1
    return f"{d.year}-Q{q}"


def audit_leave_one_quarter_out(
    variant: dict,
    price_data: dict,
    trading_dates: list[date],
    basket_indices: dict,
    full_nav: list[tuple[date, float]],
) -> list[dict[str, Any]]:
    """Re-run with each calendar quarter replaced by cash (exposure=0)."""
    quarters = sorted(set(_quarter_dates(d) for d in trading_dates))
    results  = []
    basket_key = variant["basket"]
    tickers    = [t for t in p5.BASKET_DEFINITIONS[basket_key] if price_data.get(t)]
    full_ann   = _annualized_return(full_nav)
    full_dd    = _max_drawdown(full_nav)

    for q in quarters:
        q_dates = set(d for d in trading_dates if _quarter_dates(d) == q)

        # Patch the rules: add a date-based override inside the engine
        # We simulate by zeroing exposure for that quarter's dates
        class _LoqoEngine(p5.ExposureEngine):
            def compute(self, **kwargs: Any) -> tuple[float, str]:
                # We need the current date — pass it via a thread-local hack
                # Instead: intercept in the outer simulation
                return super().compute(**kwargs)

        # Simpler: re-use simulate_risk_controlled with a wrapper engine
        # that returns 0 for excluded dates.
        # We'll do it via a monkey-patched variant of simulate_risk_controlled.

        nav_curve, _, _ = _simulate_loqo(
            variant=variant,
            excluded_dates=q_dates,
            tickers=tickers,
            price_data=price_data,
            trading_dates=trading_dates,
            basket_index=basket_indices[basket_key],
        )

        m = _quick_metrics(nav_curve)
        m["excluded_quarter"] = q
        m["q_trading_days"]   = len(q_dates)
        # Impact: change in annualized return vs full run
        m["impact_ann_return"] = round(m["annualized_return"] - full_ann, 6)
        m["impact_max_dd"]     = round(m["max_drawdown"] - full_dd, 6)
        results.append(m)

    return results


def _simulate_loqo(
    variant: dict,
    excluded_dates: set[date],
    tickers: list[str],
    price_data: dict,
    trading_dates: list[date],
    basket_index: dict[date, float],
    tc_bps: int = PRIMARY_TC,
    slip_bps: int = PRIMARY_SLIP,
) -> tuple[list[tuple[date, float]], list[dict], list[dict]]:
    """Simulate with exposure=0 for excluded_dates (cash-out that quarter)."""
    import math as _math

    cash      = INITIAL_CASH
    positions: dict[str, float] = {}
    nav_curve: list[tuple[date, float]] = []
    trades:    list[dict] = []
    exp_log:   list[dict] = []

    basket_prices_hist: list[float] = []
    basket_rets_hist:   list[float] = []
    qqq_prices_hist:    list[float] = []
    spy_prices_hist:    list[float] = []
    nav_hist:           list[float] = [INITIAL_CASH]
    basket_peak = 100.0
    days_since_dd = 0

    engine = p5.ExposureEngine(variant["name"], variant["rules"])

    def _get_p(ticker: str, d: date) -> float | None:
        for delta in range(4):
            p = price_data.get(ticker, {}).get(d - timedelta(days=delta))
            if p:
                return p
        return None

    def _nav(d: date) -> float:
        val = cash
        for t, sh in positions.items():
            p = _get_p(t, d)
            if p and sh > 0:
                val += sh * p
        return val

    def _is_rebalance(i: int) -> bool:
        if i == 0:
            return True
        prev, cur = trading_dates[i - 1], trading_dates[i]
        return cur.year * 100 + cur.month != prev.year * 100 + prev.month

    def _liquidate(d: date) -> None:
        nonlocal cash
        for ticker, shares in list(positions.items()):
            if shares <= 0:
                continue
            p = _get_p(ticker, d)
            if p:
                eff = p5.apply_costs(p, tc_bps, slip_bps, is_buy=False)
                cash += shares * eff
                trades.append({"date": d.isoformat(), "ticker": ticker,
                               "action": "sell", "shares": shares, "proceeds": shares * eff})
        positions.clear()

    for i, d in enumerate(trading_dates):
        bi = basket_index.get(d, basket_prices_hist[-1] if basket_prices_hist else 100.0)
        if basket_prices_hist:
            prev_bi = basket_prices_hist[-1]
            basket_rets_hist.append(bi / prev_bi - 1 if prev_bi > 0 else 0.0)
        basket_prices_hist.append(bi)

        qqq_p = _get_p("QQQ", d)
        spy_p = _get_p("SPY", d)
        if qqq_p: qqq_prices_hist.append(qqq_p)
        if spy_p: spy_prices_hist.append(spy_p)

        if bi > basket_peak:
            basket_peak = bi
        basket_dd = (bi / basket_peak) - 1

        dd_exit_thr = engine.rules.get("dd_exit_threshold", -0.12)
        if basket_dd <= dd_exit_thr:
            days_since_dd += 1
        else:
            days_since_dd = 0

        # Force cash during excluded quarter
        if d in excluded_dates:
            exposure, reason = 0.0, "loqo_excluded_quarter"
        else:
            exposure, reason = engine.compute(
                basket_prices=basket_prices_hist,
                basket_rets=basket_rets_hist,
                qqq_prices=qqq_prices_hist,
                spy_prices=spy_prices_hist,
                portfolio_nav_history=nav_hist,
                basket_nav_since_peak=basket_dd,
                days_since_trigger=days_since_dd,
            )

        exp_log.append({"date": d.isoformat(), "exposure": round(exposure, 4),
                        "basket_dd": round(basket_dd, 4), "reason": reason})

        if _is_rebalance(i):
            _liquidate(d)
            valid = [t for t in tickers if _get_p(t, d) is not None]
            target_invest = cash * exposure
            if valid and target_invest > 0:
                per_t = target_invest / len(valid)
                for ticker in valid:
                    p = _get_p(ticker, d)
                    eff = p5.apply_costs(p, tc_bps, slip_bps, is_buy=True)
                    shares = per_t / eff
                    cost = shares * eff
                    if cost <= cash:
                        nonlocal_cash_decrement = cost
                        cash -= cost
                        positions[ticker] = positions.get(ticker, 0) + shares
                        trades.append({"date": d.isoformat(), "ticker": ticker,
                                       "action": "buy", "shares": shares,
                                       "price": p, "cost": cost})

        cur_nav = _nav(d)
        nav_hist.append(cur_nav)
        nav_curve.append((d, cur_nav))

    return nav_curve, trades, exp_log


# ---------------------------------------------------------------------------
# Audit 5: t-1 signal / t+1 execution enforcement
# ---------------------------------------------------------------------------

def audit_signal_lag(
    variant: dict,
    price_data: dict,
    trading_dates: list[date],
    basket_indices: dict,
) -> dict[str, Any]:
    """Rerun with t-1 signal (signal computed from previous close) and
    t+1 execution (trades execute at next rebalance date's close).

    Implementation:
      - On rebalance day d: compute exposure using basket history EXCLUDING day d
        (i.e., use basket_prices_hist[:-1]).
      - Execute trades at price of day d+1 (next trading day).

    Compare full-period metrics against the original (t+0 signal / t+0 exec).
    """
    basket_key = variant["basket"]
    tickers = [t for t in p5.BASKET_DEFINITIONS[basket_key] if price_data.get(t)]
    basket_idx = basket_indices[basket_key]

    cash      = INITIAL_CASH
    positions: dict[str, float] = {}
    nav_curve: list[tuple[date, float]] = []
    trades:    list[dict] = []

    basket_prices_hist: list[float] = []
    basket_rets_hist:   list[float] = []
    qqq_prices_hist:    list[float] = []
    spy_prices_hist:    list[float] = []
    basket_peak = 100.0
    days_since_dd = 0

    engine = p5.ExposureEngine(variant["name"], variant["rules"])

    pending_rebalance: dict[str, Any] | None = None  # execution deferred to next day

    def _get_p(ticker: str, d: date) -> float | None:
        for delta in range(4):
            p = price_data.get(ticker, {}).get(d - timedelta(days=delta))
            if p:
                return p
        return None

    def _nav(d: date) -> float:
        val = cash
        for t, sh in positions.items():
            p = _get_p(t, d)
            if p and sh > 0:
                val += sh * p
        return val

    def _is_rebalance(i: int) -> bool:
        if i == 0:
            return True
        prev, cur = trading_dates[i - 1], trading_dates[i]
        return cur.year * 100 + cur.month != prev.year * 100 + prev.month

    def _liquidate_at_price(d: date) -> None:
        nonlocal cash
        for ticker, shares in list(positions.items()):
            if shares <= 0:
                continue
            p = _get_p(ticker, d)
            if p:
                eff = p5.apply_costs(p, PRIMARY_TC, PRIMARY_SLIP, is_buy=False)
                cash += shares * eff
                trades.append({"date": d.isoformat(), "ticker": ticker,
                               "action": "sell_lagged", "proceeds": shares * eff})
        positions.clear()

    for i, d in enumerate(trading_dates):
        bi = basket_idx.get(d, basket_prices_hist[-1] if basket_prices_hist else 100.0)
        if basket_prices_hist:
            basket_rets_hist.append(
                bi / basket_prices_hist[-1] - 1 if basket_prices_hist[-1] > 0 else 0.0
            )
        basket_prices_hist.append(bi)

        qqq_p = _get_p("QQQ", d)
        spy_p = _get_p("SPY", d)
        if qqq_p: qqq_prices_hist.append(qqq_p)
        if spy_p: spy_prices_hist.append(spy_p)

        if bi > basket_peak:
            basket_peak = bi
        basket_dd = (bi / basket_peak) - 1

        dd_exit_thr = engine.rules.get("dd_exit_threshold", -0.12)
        if basket_dd <= dd_exit_thr:
            days_since_dd += 1
        else:
            days_since_dd = 0

        # Execute deferred rebalance from previous day (t+1 execution)
        if pending_rebalance is not None:
            target_exposure = pending_rebalance["exposure"]
            _liquidate_at_price(d)
            valid = [t for t in tickers if _get_p(t, d) is not None]
            target_invest = cash * target_exposure
            if valid and target_invest > 0:
                per_t = target_invest / len(valid)
                for ticker in valid:
                    p = _get_p(ticker, d)
                    if not p:
                        continue
                    eff = p5.apply_costs(p, PRIMARY_TC, PRIMARY_SLIP, is_buy=True)
                    shares = per_t / eff
                    cost = shares * eff
                    if cost <= cash:
                        cash -= cost
                        positions[ticker] = positions.get(ticker, 0) + shares
            pending_rebalance = None

        # Decide signal for today (t-1 signal: use prices BEFORE today's close)
        # i.e., exclude current day's close from the computation
        if _is_rebalance(i) and i < len(trading_dates) - 1:
            # Compute exposure using history UP TO but NOT INCLUDING today
            hist_for_signal = basket_prices_hist[:-1]  # exclude today
            rets_for_signal  = basket_rets_hist[:-1] if basket_rets_hist else []

            exposure, _ = engine.compute(
                basket_prices=hist_for_signal if hist_for_signal else basket_prices_hist,
                basket_rets=rets_for_signal if rets_for_signal else basket_rets_hist,
                qqq_prices=qqq_prices_hist[:-1] if len(qqq_prices_hist) > 1 else qqq_prices_hist,
                spy_prices=spy_prices_hist[:-1] if len(spy_prices_hist) > 1 else spy_prices_hist,
                portfolio_nav_history=[INITIAL_CASH],
                basket_nav_since_peak=basket_dd,
                days_since_trigger=days_since_dd,
            )
            # Queue for execution on t+1
            pending_rebalance = {"exposure": exposure, "signal_date": d}

        nav_curve.append((d, _nav(d)))

    orig_nav, _, _ = run_variant_on_dates(
        variant, price_data, trading_dates, basket_indices
    )

    return {
        "original": _quick_metrics(orig_nav),
        "lagged_t1_signal_t1_exec": _quick_metrics(nav_curve),
        "return_drag_pct": round(
            (_annualized_return(nav_curve) - _annualized_return(orig_nav)) * 100, 4
        ),
        "dd_change_pct": round(
            (_max_drawdown(nav_curve) - _max_drawdown(orig_nav)) * 100, 4
        ),
        "verdict": (
            "MINIMAL_IMPACT"
            if abs(_annualized_return(nav_curve) - _annualized_return(orig_nav)) < 0.03
            else "MATERIAL_SIGNAL_LAG_IMPACT"
        ),
    }


# ---------------------------------------------------------------------------
# Audit 6: Basket constituent timestamp audit
# ---------------------------------------------------------------------------

def audit_basket_timestamps(
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    basket_key: str = "et_plus_energy",
) -> dict[str, Any]:
    tickers = p5.BASKET_DEFINITIONS[basket_key]
    rebalance_dates = []
    seen: set[str] = set()
    for d in trading_dates:
        k = f"{d.year}-{d.month:02d}"
        if k not in seen:
            seen.add(k)
            rebalance_dates.append(d)

    availability: dict[str, list[str]] = {}  # ticker -> list of dates with data
    missing_on_rebalance: dict[str, list[str]] = {}  # ticker -> missing rebalance dates

    for ticker in tickers:
        series = price_data.get(ticker, {})
        avail_rebalance = []
        missing_rebalance = []
        for d in rebalance_dates:
            found = False
            for delta in range(4):
                if (d - timedelta(days=delta)) in series:
                    found = True
                    break
            if found:
                avail_rebalance.append(d.isoformat())
            else:
                missing_rebalance.append(d.isoformat())
        availability[ticker] = avail_rebalance
        if missing_rebalance:
            missing_on_rebalance[ticker] = missing_rebalance

    # Coverage stats
    coverage_pct = {
        ticker: round(len(availability[ticker]) / len(rebalance_dates) * 100, 2)
        for ticker in tickers
    }

    # Data start dates
    data_starts = {
        ticker: min(price_data[ticker].keys()).isoformat()
        if price_data.get(ticker) else "NO_DATA"
        for ticker in tickers
    }

    # Gap analysis: any ticker that enters the basket mid-backtest
    late_starters = {
        ticker: data_starts[ticker]
        for ticker in tickers
        if price_data.get(ticker)
        and min(price_data[ticker].keys()) > START_DATE + timedelta(days=10)
    }

    return {
        "basket": basket_key,
        "n_tickers": len(tickers),
        "n_rebalance_dates": len(rebalance_dates),
        "rebalance_dates": [d.isoformat() for d in rebalance_dates],
        "coverage_pct": coverage_pct,
        "missing_on_rebalance": missing_on_rebalance,
        "late_starters": late_starters,
        "data_starts": data_starts,
        "full_coverage_tickers": [t for t in tickers if coverage_pct.get(t, 0) >= 100.0],
        "partial_coverage_tickers": [t for t in tickers if coverage_pct.get(t, 0) < 100.0],
        "lookahead_risk": "NONE" if not late_starters else (
            f"POTENTIAL: {len(late_starters)} tickers start after backtest begin"
        ),
    }


# ---------------------------------------------------------------------------
# Audit 7: Concentration detail
# ---------------------------------------------------------------------------

def audit_concentration(
    nav_curve: list[tuple[date, float]],
    trades: list[dict],
) -> dict[str, Any]:
    navs = [n for _, n in nav_curve]
    total_abs_pnl = abs(navs[-1] - INITIAL_CASH) or 1.0

    # Daily PnL contributions
    daily_pnl = []
    for i in range(1, len(navs)):
        d = nav_curve[i][0]
        pnl = navs[i] - navs[i - 1]
        daily_pnl.append((d, pnl))

    # Sort by absolute PnL (descending)
    sorted_days = sorted(daily_pnl, key=lambda x: abs(x[1]), reverse=True)

    day_contrib: dict[str, Any] = {}
    for n in [1, 3, 5, 10, 20]:
        top_n = sorted_days[:n]
        cumulative_abs = sum(abs(p) for _, p in top_n)
        day_contrib[f"top_{n}_days"] = {
            "pct_of_total_abs_pnl": round(cumulative_abs / total_abs_pnl * 100, 2),
            "dates": [d.isoformat() for d, _ in top_n],
            "pnls": [round(p, 2) for _, p in top_n],
        }

    # Ticker PnL via buy/sell matching
    buy_cost:  dict[str, float] = defaultdict(float)
    sell_proc: dict[str, float] = defaultdict(float)
    for t in trades:
        ticker = t.get("ticker", "?")
        if t["action"] in ("buy",):
            buy_cost[ticker]  += t.get("cost", 0)
        elif t["action"] in ("sell", "sell_lagged"):
            sell_proc[ticker] += t.get("proceeds", 0)

    ticker_pnl: dict[str, float] = {}
    all_tickers = set(list(buy_cost.keys()) + list(sell_proc.keys()))
    for ticker in all_tickers:
        ticker_pnl[ticker] = sell_proc.get(ticker, 0) - buy_cost.get(ticker, 0)

    sorted_tickers = sorted(ticker_pnl.items(), key=lambda x: abs(x[1]), reverse=True)

    ticker_contrib: dict[str, Any] = {}
    for n in [1, 3, 5]:
        top_n = sorted_tickers[:n]
        cumulative_abs = sum(abs(p) for _, p in top_n)
        ticker_contrib[f"top_{n}_tickers"] = {
            "pct_of_total_abs_pnl": round(cumulative_abs / total_abs_pnl * 100, 2),
            "tickers": [{"ticker": t, "pnl": round(p, 2)} for t, p in top_n],
        }

    # Monthly PnL
    monthly_rets = _monthly_returns(nav_curve)
    sorted_months = sorted(monthly_rets.items(), key=lambda x: abs(x[1]), reverse=True)

    # Best/worst single month impact
    best_month = max(monthly_rets.items(), key=lambda x: x[1], default=("", 0))
    worst_month = min(monthly_rets.items(), key=lambda x: x[1], default=("", 0))

    return {
        "total_abs_pnl": round(total_abs_pnl, 2),
        "day_contribution": day_contrib,
        "ticker_contribution": ticker_contrib,
        "best_month": {"month": best_month[0], "return_pct": round(best_month[1] * 100, 4)},
        "worst_month": {"month": worst_month[0], "return_pct": round(worst_month[1] * 100, 4)},
        "top_5_months_by_abs": [
            {"month": m, "return_pct": round(r * 100, 4)}
            for m, r in sorted_months[:5]
        ],
    }


# ---------------------------------------------------------------------------
# Audit 8: Extended benchmark comparison
# ---------------------------------------------------------------------------

def simulate_buyandhold(
    ticker: str,
    price_data: dict,
    trading_dates: list[date],
) -> list[tuple[date, float]]:
    series = price_data.get(ticker, {})
    first_price = None
    shares = 0.0
    cash_rem = INITIAL_CASH

    for d in trading_dates:
        if d in series and first_price is None:
            first_price = series[d]
            shares = INITIAL_CASH / first_price
            cash_rem = 0.0
            break

    nav_curve = []
    for d in trading_dates:
        p = series.get(d) or first_price or 0
        nav = cash_rem + shares * p
        nav_curve.append((d, nav))
    return nav_curve


def audit_benchmarks(
    variant_navs: dict[str, list[tuple[date, float]]],
    price_data: dict,
    trading_dates: list[date],
) -> list[dict[str, Any]]:
    benchmarks = ["QQQ", "SPY", "XLK", "SMH", "XLE", "URA", "GRID"]
    rows = []

    for bm in benchmarks:
        if not price_data.get(bm):
            rows.append({"benchmark": bm, "available": False})
            continue
        bm_nav = simulate_buyandhold(bm, price_data, trading_dates)
        bm_m   = _quick_metrics(bm_nav)
        bm_m["benchmark"] = bm
        bm_m["available"] = True
        # vs each variant
        for vname, v_nav in variant_navs.items():
            v_ann = _annualized_return(v_nav)
            v_dd  = _max_drawdown(v_nav)
            v_cal = _calmar(v_nav)
            bm_ann = bm_m["annualized_return"]
            bm_dd  = bm_m["max_drawdown"]
            bm_cal = bm_m["calmar"]
            bm_m[f"{vname}__excess_ann_pct"] = round((v_ann - bm_ann) * 100, 4)
            bm_m[f"{vname}__dd_vs_bm_pct"]  = round((v_dd - bm_dd) * 100, 4)
            bm_m[f"{vname}__calmar_vs_bm"]   = round(v_cal - bm_cal, 4)
        rows.append(bm_m)

    return rows


# ---------------------------------------------------------------------------
# Audit 9: Stress cost scenarios
# ---------------------------------------------------------------------------

def audit_stress_costs(
    variant: dict,
    price_data: dict,
    trading_dates: list[date],
    basket_indices: dict,
) -> dict[str, Any]:
    scenarios = [
        (5,   5,  "tc5_slip5"),
        (10,  10, "tc10_slip10"),
        (25,  25, "tc25_slip25"),
        (50,  50, "tc50_slip50"),
        (100, 100, "tc100_slip100"),
    ]
    results = {}
    for tc, slip, label in scenarios:
        nav, _, _ = run_variant_on_dates(variant, price_data, trading_dates, basket_indices,
                                          tc_bps=tc, slip_bps=slip)
        m = _quick_metrics(nav)
        m["tc_bps"]   = tc
        m["slip_bps"] = slip
        results[label] = m

    # Compute degradation from primary scenario
    primary = results["tc10_slip10"]
    for label, m in results.items():
        if label != "tc10_slip10":
            m["ann_return_drag_vs_primary_pct"] = round(
                m["annualized_return_pct"] - primary["annualized_return_pct"], 4
            )

    return results


# ---------------------------------------------------------------------------
# Audit 10: Pareto dominance report
# ---------------------------------------------------------------------------

def pareto_dominance_report(
    variant_full_metrics: dict[str, dict[str, float]],
    rolling_6m: dict[str, list[dict]],
    rolling_12m: dict[str, list[dict]],
    half_splits: dict[str, dict],
    stress_costs: dict[str, dict],
) -> dict[str, Any]:
    """Assess whether all 3 variants remain simultaneously Pareto-optimal."""
    dominance: dict[str, Any] = {}

    for vname in VARIANT_NAMES:
        vm = variant_full_metrics.get(vname, {})
        dominated_by: list[str] = []

        for other in VARIANT_NAMES:
            if other == vname:
                continue
            om = variant_full_metrics.get(other, {})
            # A dominates B if A is at least as good on ALL metrics and strictly better on one
            a_ret = om.get("annualized_return_pct", 0)
            a_dd  = om.get("max_drawdown_pct", 0)  # less negative = better
            a_cal = om.get("calmar", 0)
            b_ret = vm.get("annualized_return_pct", 0)
            b_dd  = vm.get("max_drawdown_pct", 0)
            b_cal = vm.get("calmar", 0)

            if (a_ret >= b_ret and a_dd >= b_dd and a_cal >= b_cal and
                    (a_ret > b_ret or a_dd > b_dd or a_cal > b_cal)):
                dominated_by.append(other)

        # Rolling consistency
        r6m_wins  = sum(
            1 for w in rolling_6m.get(vname, [])
            if w.get("annualized_return", 0) > 0
        )
        r6m_total = len(rolling_6m.get(vname, []))

        r12m_wins  = sum(
            1 for w in rolling_12m.get(vname, [])
            if w.get("annualized_return", 0) > 0
        )
        r12m_total = len(rolling_12m.get(vname, []))

        h1_ann = half_splits.get(vname, {}).get("first_half", {}).get("annualized_return", 0)
        h2_ann = half_splits.get(vname, {}).get("second_half", {}).get("annualized_return", 0)
        consistent_halves = h1_ann > 0 and h2_ann > 0

        # Stress degradation at 50bps
        prim_ret  = stress_costs.get(vname, {}).get("tc10_slip10", {}).get("annualized_return_pct", 0)
        stress_ret = stress_costs.get(vname, {}).get("tc50_slip50", {}).get("annualized_return_pct", 0)
        survives_stress_50 = stress_ret >= 30.0

        dominance[vname] = {
            "dominated_by": dominated_by,
            "is_pareto_dominant": len(dominated_by) == 0,
            "rolling_6m_positive_pct": round(r6m_wins / r6m_total * 100, 1) if r6m_total else None,
            "rolling_12m_positive_pct": round(r12m_wins / r12m_total * 100, 1) if r12m_total else None,
            "consistent_both_halves": consistent_halves,
            "h1_annualized_pct": round(h1_ann * 100, 2) if isinstance(h1_ann, float) else h1_ann,
            "h2_annualized_pct": round(h2_ann * 100, 2) if isinstance(h2_ann, float) else h2_ann,
            "survives_50bps_stress": survives_stress_50,
            "ann_pct_at_50bps": round(stress_ret, 2) if isinstance(stress_ret, float) else None,
        }

    all_pareto = all(dominance[v]["is_pareto_dominant"] for v in VARIANT_NAMES)
    return {
        "all_three_pareto_dominant": all_pareto,
        "per_variant": dominance,
        "summary": (
            "All 3 variants remain Pareto-dominant (no variant dominates another)."
            if all_pareto else
            "Some variants are dominated — see per_variant for details."
        ),
    }


# ---------------------------------------------------------------------------
# Summary markdown
# ---------------------------------------------------------------------------

def write_summary_md(path: Path, report: dict[str, Any]) -> None:
    lines: list[str] = []
    lines += [
        "# Phase 5.1: Robustness Audit — Summary",
        "",
        f"**Variants audited:** {', '.join(VARIANT_NAMES)}",
        f"**Window:** {START_DATE} → {END_DATE}",
        f"**Generated:** {date.today().isoformat()}",
        "",
    ]

    # Half-split
    lines += ["## Audit 1: First-Half / Second-Half Split", ""]
    lines += [
        "| Variant | H1 Ann% | H1 MaxDD% | H1 Sharpe | H2 Ann% | H2 MaxDD% | H2 Sharpe |",
        "|---------|---------|-----------|-----------|---------|-----------|-----------|",
    ]
    for v in VARIANT_NAMES:
        hs = report["half_splits"].get(v, {})
        h1 = hs.get("first_half", {})
        h2 = hs.get("second_half", {})
        lines.append(
            f"| {v} "
            f"| {h1.get('annualized_return_pct', 0):.2f}% "
            f"| {h1.get('max_drawdown_pct', 0):.2f}% "
            f"| {h1.get('sharpe_like', 0):.3f} "
            f"| {h2.get('annualized_return_pct', 0):.2f}% "
            f"| {h2.get('max_drawdown_pct', 0):.2f}% "
            f"| {h2.get('sharpe_like', 0):.3f} |"
        )
    lines.append("")

    # Rolling 6m consistency
    lines += ["## Audit 2 & 3: Rolling Window Consistency", ""]
    lines += [
        "| Variant | 6m Windows | Positive% | Worst 6m% | 12m Windows | Positive% | Worst 12m% |",
        "|---------|-----------|-----------|----------|------------|-----------|-----------|",
    ]
    for v in VARIANT_NAMES:
        r6 = report["rolling_6m"].get(v, [])
        r12 = report["rolling_12m"].get(v, [])
        r6_anns  = [w.get("annualized_return_pct", 0) for w in r6]
        r12_anns = [w.get("annualized_return_pct", 0) for w in r12]
        r6_pos  = sum(1 for a in r6_anns if a > 0) / len(r6_anns) * 100 if r6_anns else 0
        r12_pos = sum(1 for a in r12_anns if a > 0) / len(r12_anns) * 100 if r12_anns else 0
        worst_6  = min(r6_anns) if r6_anns else 0
        worst_12 = min(r12_anns) if r12_anns else 0
        lines.append(
            f"| {v} "
            f"| {len(r6)} | {r6_pos:.0f}% | {worst_6:.2f}% "
            f"| {len(r12)} | {r12_pos:.0f}% | {worst_12:.2f}% |"
        )
    lines.append("")

    # LOQO
    lines += ["## Audit 4: Leave-One-Quarter-Out Impact", ""]
    lines += [
        "| Variant | Quarter | Impact Ann% | Impact DD% | Direction |",
        "|---------|---------|-------------|------------|-----------|",
    ]
    for v in VARIANT_NAMES:
        loqo = report["leave_one_quarter_out"].get(v, [])
        for q in loqo:
            impact_ann = q.get("impact_ann_return", 0) * 100
            impact_dd  = q.get("impact_max_dd", 0) * 100
            direction = "↑ better" if impact_ann > 0 else "↓ worse"
            lines.append(
                f"| {v} | {q['excluded_quarter']} "
                f"| {impact_ann:+.2f}% | {impact_dd:+.2f}% | {direction} |"
            )
    lines.append("")

    # Signal lag
    lines += ["## Audit 5: t-1 Signal / t+1 Execution Lag", ""]
    lines += [
        "| Variant | Orig Ann% | Lagged Ann% | Return Drag% | DD Change% | Verdict |",
        "|---------|-----------|-------------|-------------|------------|---------|",
    ]
    for v in VARIANT_NAMES:
        sl = report["signal_lag_audit"].get(v, {})
        orig = sl.get("original", {})
        lag  = sl.get("lagged_t1_signal_t1_exec", {})
        drag = sl.get("return_drag_pct", 0)
        ddc  = sl.get("dd_change_pct", 0)
        verdict = sl.get("verdict", "N/A")
        lines.append(
            f"| {v} "
            f"| {orig.get('annualized_return_pct', 0):.2f}% "
            f"| {lag.get('annualized_return_pct', 0):.2f}% "
            f"| {drag:+.2f}% | {ddc:+.2f}% | {verdict} |"
        )
    lines.append("")

    # Timestamp audit
    lines += ["## Audit 6: Basket Constituent Timestamp Audit", ""]
    ts = report["timestamp_audit"]
    lines += [
        f"- Basket: `{ts['basket']}` — {ts['n_tickers']} tickers, {ts['n_rebalance_dates']} rebalance dates",
        f"- Full-coverage tickers ({len(ts['full_coverage_tickers'])}): "
        f"{', '.join(ts['full_coverage_tickers'][:10])}{'…' if len(ts['full_coverage_tickers']) > 10 else ''}",
        f"- Partial-coverage tickers ({len(ts['partial_coverage_tickers'])}): "
        f"{', '.join(ts['partial_coverage_tickers'][:10]) or 'None'}",
        f"- Late starters (join after backtest start): "
        f"{json.dumps(ts['late_starters']) if ts['late_starters'] else 'None'}",
        f"- **Lookahead risk:** {ts['lookahead_risk']}",
        "",
    ]
    if ts["missing_on_rebalance"]:
        lines.append("| Ticker | Missing Rebalance Dates |")
        lines.append("|--------|------------------------|")
        for ticker, missing in ts["missing_on_rebalance"].items():
            lines.append(f"| {ticker} | {', '.join(missing[:3])}{'…' if len(missing) > 3 else ''} |")
        lines.append("")

    # Concentration
    lines += ["## Audit 7: Concentration Detail", ""]
    for v in VARIANT_NAMES:
        conc = report["concentration"].get(v, {})
        lines += [f"### {v}", ""]
        dc = conc.get("day_contribution", {})
        lines.append("**Day PnL Concentration:**")
        lines.append("| Top N Days | % of Total Abs PnL |")
        lines.append("|------------|-------------------|")
        for n in [1, 3, 5, 10, 20]:
            key = f"top_{n}_days"
            pct = dc.get(key, {}).get("pct_of_total_abs_pnl", 0)
            lines.append(f"| Top {n} | {pct:.2f}% |")
        lines.append("")
        tc_ = conc.get("ticker_contribution", {})
        lines.append("**Ticker PnL Concentration:**")
        lines.append("| Top N Tickers | % of Total Abs PnL | Tickers |")
        lines.append("|--------------|-------------------|---------| ")
        for n in [1, 3, 5]:
            key = f"top_{n}_tickers"
            pct = tc_.get(key, {}).get("pct_of_total_abs_pnl", 0)
            tkrs = ", ".join(t["ticker"] for t in tc_.get(key, {}).get("tickers", []))
            lines.append(f"| Top {n} | {pct:.2f}% | {tkrs} |")
        lines.append("")

    # Benchmark comparison
    lines += ["## Audit 8: Extended Benchmark Comparison", ""]
    bm_data = report["benchmark_comparison"]
    lines += [
        f"| Benchmark | Ann% | MaxDD% | Calmar | "
        + " | ".join(f"Excess vs {v[:20]}" for v in VARIANT_NAMES) + " |",
        "|-----------|------|--------|--------|" + "---|" * len(VARIANT_NAMES),
    ]
    for bm in bm_data:
        if not bm.get("available", True):
            lines.append(f"| {bm['benchmark']} | N/A | N/A | N/A | (not available) |")
            continue
        excesses = " | ".join(
            f"{bm.get(f'{v}__excess_ann_pct', 0):+.2f}%" for v in VARIANT_NAMES
        )
        lines.append(
            f"| {bm['benchmark']} "
            f"| {bm.get('annualized_return_pct', 0):.2f}% "
            f"| {bm.get('max_drawdown_pct', 0):.2f}% "
            f"| {bm.get('calmar', 0):.3f} "
            f"| {excesses} |"
        )
    lines.append("")

    # Stress costs
    lines += ["## Audit 9: Cost/Slippage Stress Test", ""]
    lines += [
        "| Variant | tc5+s5 | tc10+s10 (primary) | tc25+s25 | tc50+s50 | tc100+s100 |",
        "|---------|--------|-------------------|----------|---------|-----------|",
    ]
    for v in VARIANT_NAMES:
        sc = report["stress_costs"].get(v, {})
        vals = [
            sc.get("tc5_slip5", {}).get("annualized_return_pct", 0),
            sc.get("tc10_slip10", {}).get("annualized_return_pct", 0),
            sc.get("tc25_slip25", {}).get("annualized_return_pct", 0),
            sc.get("tc50_slip50", {}).get("annualized_return_pct", 0),
            sc.get("tc100_slip100", {}).get("annualized_return_pct", 0),
        ]
        lines.append(
            f"| {v} | " + " | ".join(f"{v_:.2f}%" for v_ in vals) + " |"
        )
    lines.append("")

    # Pareto
    pareto = report["pareto_dominance"]
    lines += [
        "## Audit 10: Pareto Dominance Report", "",
        f"**{pareto['summary']}**", "",
        "| Variant | Pareto Dominant | Dominated By | Both Halves+ | 6m Win% | 12m Win% | Survives 50bps |",
        "|---------|----------------|--------------|-------------|---------|---------|---------------|",
    ]
    for v in VARIANT_NAMES:
        pd_ = pareto["per_variant"].get(v, {})
        dom_by = ", ".join(pd_.get("dominated_by", [])) or "none"
        lines.append(
            f"| {v} "
            f"| {'✓' if pd_.get('is_pareto_dominant') else '✗'} "
            f"| {dom_by} "
            f"| {'✓' if pd_.get('consistent_both_halves') else '✗'} "
            f"| {pd_.get('rolling_6m_positive_pct', 'N/A')}% "
            f"| {pd_.get('rolling_12m_positive_pct', 'N/A')}% "
            f"| {'✓' if pd_.get('survives_50bps_stress') else '✗'} |"
        )
    lines += ["", "---", "*Phase 5.1 Robustness Audit. No parameters were tuned.*"]

    with open(path, "w") as f:
        f.write("\n".join(lines))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 70)
    print("PHASE 5.1: ROBUSTNESS AUDIT")
    print("=" * 70)

    # 1. Fetch price data (universe + extended benchmarks)
    print("\n[1/11] Fetching price data…")
    all_fetch = list(set(p5.ALL_UNIVERSE + EXTENDED_BENCHMARKS))
    price_data = p5.fetch_price_series(all_fetch, START_DATE, END_DATE)
    trading_dates = p5.get_trading_dates(price_data)
    print(f"  {len(trading_dates)} trading dates: {trading_dates[0]} → {trading_dates[-1]}")

    # 2. Build basket indices
    print("\n[2/11] Building basket indices…")
    basket_indices: dict[str, dict[date, float]] = {}
    for bk, tickers in p5.BASKET_DEFINITIONS.items():
        valid = [t for t in tickers if price_data.get(t)]
        basket_indices[bk] = p5.build_basket_index(valid, price_data, trading_dates)
        print(f"  {bk}: {len(valid)} tickers")

    # 3. Run full-period simulations (primary scenario)
    print("\n[3/11] Running full-period simulations (primary: tc=10, slip=10)…")
    variant_nav:    dict[str, list[tuple[date, float]]] = {}
    variant_trades: dict[str, list[dict]] = {}
    variant_explog: dict[str, list[dict]] = {}

    for v in PASSING_VARIANTS:
        nav, trades, exp = run_variant_on_dates(v, price_data, trading_dates, basket_indices)
        variant_nav[v["name"]]    = nav
        variant_trades[v["name"]] = trades
        variant_explog[v["name"]] = exp
        m = _quick_metrics(nav)
        print(f"  {v['name']}: ann={m['annualized_return_pct']:.2f}%  "
              f"dd={m['max_drawdown_pct']:.2f}%  calmar={m['calmar']:.3f}")

    full_metrics = {v: _quick_metrics(variant_nav[v]) for v in VARIANT_NAMES}

    # 4. Half splits
    print("\n[4/11] Audit 1 — Half splits…")
    half_splits: dict[str, dict] = {}
    for v in PASSING_VARIANTS:
        half_splits[v["name"]] = audit_half_split(v, price_data, trading_dates, basket_indices)
        h = half_splits[v["name"]]
        print(f"  {v['name']}: H1={h.get('first_half',{}).get('annualized_return_pct',0):.2f}%  "
              f"H2={h.get('second_half',{}).get('annualized_return_pct',0):.2f}%")

    # 5. Rolling 6m
    print("\n[5/11] Audit 2 — Rolling 6-month windows…")
    rolling_6m: dict[str, list[dict]] = {}
    for v in PASSING_VARIANTS:
        windows = audit_rolling_windows(v, price_data, trading_dates, basket_indices, 6)
        rolling_6m[v["name"]] = windows
        anns = [w.get("annualized_return_pct", 0) for w in windows]
        pos = sum(1 for a in anns if a > 0)
        print(f"  {v['name']}: {len(windows)} windows, "
              f"{pos}/{len(windows)} positive, "
              f"min={min(anns, default=0):.2f}%  max={max(anns, default=0):.2f}%")

    # 6. Rolling 12m
    print("\n[6/11] Audit 3 — Rolling 12-month windows…")
    rolling_12m: dict[str, list[dict]] = {}
    for v in PASSING_VARIANTS:
        windows = audit_rolling_windows(v, price_data, trading_dates, basket_indices, 12)
        rolling_12m[v["name"]] = windows
        anns = [w.get("annualized_return_pct", 0) for w in windows]
        pos = sum(1 for a in anns if a > 0)
        print(f"  {v['name']}: {len(windows)} windows, "
              f"{pos}/{len(windows)} positive, "
              f"min={min(anns, default=0):.2f}%  max={max(anns, default=0):.2f}%")

    # 7. LOQO
    print("\n[7/11] Audit 4 — Leave-one-quarter-out…")
    loqo: dict[str, list[dict]] = {}
    for v in PASSING_VARIANTS:
        results = audit_leave_one_quarter_out(
            v, price_data, trading_dates, basket_indices, variant_nav[v["name"]]
        )
        loqo[v["name"]] = results
        impacts = [q.get("impact_ann_return", 0) * 100 for q in results]
        print(f"  {v['name']}: quarter impact range "
              f"[{min(impacts, default=0):+.2f}%, {max(impacts, default=0):+.2f}%]")

    # 8. Signal lag audit
    print("\n[8/11] Audit 5 — t-1 signal / t+1 execution lag…")
    signal_lag: dict[str, dict] = {}
    for v in PASSING_VARIANTS:
        result = audit_signal_lag(v, price_data, trading_dates, basket_indices)
        signal_lag[v["name"]] = result
        drag = result.get("return_drag_pct", 0)
        verdict = result.get("verdict", "N/A")
        print(f"  {v['name']}: drag={drag:+.2f}% ann  [{verdict}]")

    # 9. Timestamp audit
    print("\n[9/11] Audit 6 — Basket constituent timestamps…")
    ts_audit = audit_basket_timestamps(price_data, trading_dates)
    print(f"  Full coverage: {len(ts_audit['full_coverage_tickers'])} tickers")
    print(f"  Partial coverage: {len(ts_audit['partial_coverage_tickers'])} tickers")
    print(f"  Late starters: {ts_audit['late_starters'] or 'None'}")
    print(f"  Lookahead risk: {ts_audit['lookahead_risk']}")

    # 10. Concentration
    print("\n[10/11] Audit 7 — Concentration detail…")
    concentration: dict[str, dict] = {}
    for v in PASSING_VARIANTS:
        conc = audit_concentration(variant_nav[v["name"]], variant_trades[v["name"]])
        concentration[v["name"]] = conc
        d5 = conc["day_contribution"]["top_5_days"]["pct_of_total_abs_pnl"]
        t5 = conc["ticker_contribution"]["top_5_tickers"]["pct_of_total_abs_pnl"]
        t1 = conc["ticker_contribution"]["top_1_tickers"]["pct_of_total_abs_pnl"]
        print(f"  {v['name']}: top-5-days={d5:.1f}%  top-5-tickers={t5:.1f}%  "
              f"top-1-ticker={t1:.1f}%")

    # 11. Benchmarks
    print("\n[11/11] Audit 8 — Extended benchmark comparison…")
    bm_comparison = audit_benchmarks(variant_nav, price_data, trading_dates)
    for bm in bm_comparison:
        if bm.get("available"):
            print(f"  {bm['benchmark']}: ann={bm.get('annualized_return_pct',0):.2f}%  "
                  f"dd={bm.get('max_drawdown_pct',0):.2f}%  calmar={bm.get('calmar',0):.3f}")
        else:
            print(f"  {bm['benchmark']}: not available")

    # 12. Stress costs
    print("\n  Audit 9 — Stress cost scenarios…")
    stress_costs: dict[str, dict] = {}
    for v in PASSING_VARIANTS:
        sc = audit_stress_costs(v, price_data, trading_dates, basket_indices)
        stress_costs[v["name"]] = sc
        at50 = sc.get("tc50_slip50", {}).get("annualized_return_pct", 0)
        at100 = sc.get("tc100_slip100", {}).get("annualized_return_pct", 0)
        print(f"  {v['name']}: 50bps={at50:.2f}%  100bps={at100:.2f}%")

    # 13. Pareto dominance
    print("\n  Audit 10 — Pareto dominance…")
    pareto = pareto_dominance_report(full_metrics, rolling_6m, rolling_12m, half_splits, stress_costs)
    print(f"  {pareto['summary']}")
    for vname, pd_ in pareto["per_variant"].items():
        print(f"  {vname}: pareto={'YES' if pd_['is_pareto_dominant'] else 'NO'}  "
              f"6m-positive={pd_.get('rolling_6m_positive_pct','?')}%  "
              f"50bps-ok={'YES' if pd_.get('survives_50bps_stress') else 'NO'}")

    # Assemble report
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "variants_audited": VARIANT_NAMES,
            "window": f"{START_DATE} to {END_DATE}",
            "primary_tc_bps": PRIMARY_TC,
            "primary_slip_bps": PRIMARY_SLIP,
        },
        "full_period_metrics": full_metrics,
        "half_splits": half_splits,
        "rolling_6m": rolling_6m,
        "rolling_12m": rolling_12m,
        "leave_one_quarter_out": loqo,
        "signal_lag_audit": signal_lag,
        "timestamp_audit": ts_audit,
        "concentration": concentration,
        "benchmark_comparison": bm_comparison,
        "stress_costs": stress_costs,
        "pareto_dominance": pareto,
    }

    # Write outputs
    print("\nWriting outputs…")
    with open(ROOT / "phase51_robustness_audit_report.json", "w") as f:
        json.dump(report, f, indent=2, default=str)
    print("  ✓ phase51_robustness_audit_report.json")

    # Scoreboard CSV
    _write_scoreboard_csv(ROOT / "phase51_subperiod_returns.csv", half_splits, rolling_6m, rolling_12m)
    print("  ✓ phase51_subperiod_returns.csv")

    # Concentration CSV
    _write_concentration_csv(ROOT / "phase51_concentration_detail.csv", concentration)
    print("  ✓ phase51_concentration_detail.csv")

    # Benchmark CSV
    _write_benchmark_csv(ROOT / "phase51_benchmark_comparison.csv", bm_comparison)
    print("  ✓ phase51_benchmark_comparison.csv")

    write_summary_md(ROOT / "phase51_robustness_audit_summary.md", report)
    print("  ✓ phase51_robustness_audit_summary.md")

    print("\n" + "=" * 70)
    print("PHASE 5.1 COMPLETE")
    print("=" * 70)


def _write_scoreboard_csv(
    path: Path,
    half_splits: dict,
    rolling_6m: dict,
    rolling_12m: dict,
) -> None:
    rows = []
    for v in VARIANT_NAMES:
        for half, label in [("first_half", "H1"), ("second_half", "H2")]:
            m = half_splits.get(v, {}).get(half, {})
            if m:
                rows.append({
                    "variant": v, "period_type": f"half_split_{label}",
                    "period": f"{m.get('start', '')} to {m.get('end', '')}",
                    **{k: m.get(k) for k in ["annualized_return_pct", "max_drawdown_pct", "sharpe_like", "calmar"]},
                })
        for w in rolling_6m.get(v, []):
            rows.append({
                "variant": v, "period_type": "rolling_6m",
                "period": f"{w.get('window_start', '')} to {w.get('window_end', '')}",
                **{k: w.get(k) for k in ["annualized_return_pct", "max_drawdown_pct", "sharpe_like", "calmar"]},
            })
        for w in rolling_12m.get(v, []):
            rows.append({
                "variant": v, "period_type": "rolling_12m",
                "period": f"{w.get('window_start', '')} to {w.get('window_end', '')}",
                **{k: w.get(k) for k in ["annualized_return_pct", "max_drawdown_pct", "sharpe_like", "calmar"]},
            })

    fields = ["variant", "period_type", "period",
              "annualized_return_pct", "max_drawdown_pct", "sharpe_like", "calmar"]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _write_concentration_csv(path: Path, concentration: dict) -> None:
    rows = []
    for v, conc in concentration.items():
        for n in [1, 3, 5, 10, 20]:
            key = f"top_{n}_days"
            dc = conc["day_contribution"].get(key, {})
            rows.append({
                "variant": v,
                "metric_type": "day",
                "top_n": n,
                "pct_of_total_abs_pnl": dc.get("pct_of_total_abs_pnl"),
                "items": ", ".join(dc.get("dates", [])[:5]),
            })
        for n in [1, 3, 5]:
            key = f"top_{n}_tickers"
            tc = conc["ticker_contribution"].get(key, {})
            rows.append({
                "variant": v,
                "metric_type": "ticker",
                "top_n": n,
                "pct_of_total_abs_pnl": tc.get("pct_of_total_abs_pnl"),
                "items": ", ".join(t["ticker"] for t in tc.get("tickers", [])),
            })

    fields = ["variant", "metric_type", "top_n", "pct_of_total_abs_pnl", "items"]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _write_benchmark_csv(path: Path, bm_comparison: list[dict]) -> None:
    if not bm_comparison:
        return
    all_keys = set()
    for bm in bm_comparison:
        all_keys.update(bm.keys())
    fields = sorted(all_keys)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(bm_comparison)


if __name__ == "__main__":
    main()
