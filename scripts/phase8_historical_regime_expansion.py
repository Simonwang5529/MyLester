#!/usr/bin/env python3
"""Phase 8 – Historical Regime Expansion Audit.

Tests whether the live_safe theme engine survives outside the 2024-2026 regime.
Two basket modes:
  strict_fixed_basket       — only tickers with valid data from window start
  availability_aware_basket — tickers enter when data arrives; weight redistributed
"""
from __future__ import annotations

import csv
import io
import json
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

# ── Resolve project paths ──────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
THEME_SRC = ROOT / "mypeice_theme_engine" / "src"
THEME_CFG = ROOT / "mypeice_theme_engine" / "config"
sys.path.insert(0, str(THEME_SRC))

from basket_builder import (
    build_basket_index,
    build_equal_weight_basket_returns,
    load_basket_definitions,
)
from backtester import simulate_basket
from data_loader import fetch_price_series, get_trading_dates
from metrics import compute_metrics
from risk_engine import compute_daily_risk_decisions

# ── Output paths ───────────────────────────────────────────────────────────
OUT_REPORT_JSON  = ROOT / "phase8_historical_regime_expansion_report.json"
OUT_SUMMARY_MD   = ROOT / "phase8_historical_regime_expansion_summary.md"
OUT_WINDOW_CSV   = ROOT / "phase8_window_scoreboard.csv"
OUT_REGIME_CSV   = ROOT / "phase8_regime_scoreboard.csv"
OUT_STRESS_CSV   = ROOT / "phase8_2022_stress_report.csv"
OUT_AVAIL_CSV    = ROOT / "phase8_availability_audit.csv"
OUT_EXPOSURE_CSV = ROOT / "phase8_exposure_log.csv"
OUT_MONTHLY_CSV  = ROOT / "phase8_monthly_returns.csv"
OUT_FAILURE_CSV  = ROOT / "phase8_failure_modes.csv"

# ── Configuration ──────────────────────────────────────────────────────────
TIMING_MODE  = "live_safe"
INITIAL_CASH = 100_000.0
TC_BPS       = 10
SLIP_BPS     = 10
BASKET_NAME  = "et_plus_energy"

STRATEGIES: dict[str, dict] = {
    "hybrid__full_v2_aggressive": {
        "vol_target": 0.30, "vol_window": 20,
        "trend_filter": "basket_gt_20ma", "on_fail_exposure": 0.50,
        "dd_reduce_threshold": -0.12, "dd_exit_threshold": -0.20,
        "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10, "dd_reentry_exposure": 1.0,
    },
    "hybrid__vol20_basket50ma_dd10": {
        "vol_target": 0.20, "vol_window": 40,
        "trend_filter": "basket_gt_50ma", "on_fail_exposure": 0.0,
        "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
        "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10, "dd_reentry_exposure": 0.75,
    },
}

BENCHMARKS = ["QQQ", "SPY", "SMH", "XLK", "XLE", "ARKK"]

WINDOWS = [
    ("2018-2026", date(2018, 1, 1), date(2026, 6, 5)),
    ("2019-2026", date(2019, 1, 1), date(2026, 6, 5)),
    ("2020-2026", date(2020, 1, 1), date(2026, 6, 5)),
    ("2021-2026", date(2021, 1, 1), date(2026, 6, 5)),
    ("2022-2026", date(2022, 1, 1), date(2026, 6, 5)),
    ("2024-2026", date(2024, 6, 6), date(2026, 6, 5)),
]

STRESS_WINDOWS = [
    ("2022-full",   date(2022, 1, 1),  date(2022, 12, 31)),
    ("2021q4-2022", date(2021, 11, 1), date(2022, 12, 31)),
    ("2022-2023h1", date(2022, 1, 1),  date(2023, 6, 30)),
]


# ── Availability audit ─────────────────────────────────────────────────────

def audit_ticker_availability(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    window_start: date,
    trading_dates: list[date],
) -> dict[str, dict]:
    """Return per-ticker availability metadata for a window."""
    result: dict[str, dict] = {}
    for ticker in tickers:
        td = price_data.get(ticker, {})
        if not td:
            result[ticker] = {
                "has_data_from_start": False,
                "first_available_date": None,
                "total_days_available": 0,
                "total_window_days": len(trading_dates),
                "coverage_pct": 0.0,
                "status": "NO_DATA",
            }
            continue
        earliest = min(td.keys())
        has_from_start = earliest <= window_start
        available_in_window = sum(1 for d in trading_dates if d in td)
        result[ticker] = {
            "has_data_from_start": has_from_start,
            "first_available_date": earliest.isoformat(),
            "total_days_available": available_in_window,
            "total_window_days": len(trading_dates),
            "coverage_pct": round(available_in_window / max(len(trading_dates), 1), 4),
            "status": "FULL" if has_from_start else "LATE_ENTRY",
        }
    return result


def build_strict_basket(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    window_start: date,
    trading_dates: list[date],
) -> tuple[list[str], list[str]]:
    """Return (included, excluded) for strict_fixed_basket mode."""
    avail = audit_ticker_availability(tickers, price_data, window_start, trading_dates)
    included = [t for t in tickers if avail.get(t, {}).get("has_data_from_start")]
    excluded  = [t for t in tickers if not avail.get(t, {}).get("has_data_from_start")]
    return included, excluded


def build_availability_aware_returns(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    window_start: date,
    trading_dates: list[date],
) -> tuple[dict[date, float], list[dict]]:
    """
    Availability-aware basket: tickers enter when they have price data.
    Before a ticker has data, its weight is redistributed to available members.
    Returns (basket_returns, weight_log).
    """
    avail = audit_ticker_availability(tickers, price_data, window_start, trading_dates)
    first_dates: dict[str, date | None] = {}
    for ticker in tickers:
        fd = avail[ticker].get("first_available_date")
        first_dates[ticker] = date.fromisoformat(fd) if fd else None

    basket_returns: dict[date, float] = {}
    weight_log: list[dict] = []

    for i in range(1, len(trading_dates)):
        prev_d = trading_dates[i - 1]
        curr_d = trading_dates[i]
        active = [
            t for t in tickers
            if first_dates[t] is not None and first_dates[t] <= curr_d
        ]
        if not active:
            weight_log.append({
                "date": curr_d.isoformat(),
                "active_tickers": 0,
                "tickers": "",
                "per_ticker_weight": 0.0,
            })
            continue
        daily: list[float] = []
        for ticker in active:
            prices = price_data.get(ticker, {})
            p0 = prices.get(prev_d)
            p1 = prices.get(curr_d)
            if p0 is not None and p1 is not None and p0 > 0:
                daily.append((p1 - p0) / p0)
        if daily:
            basket_returns[curr_d] = sum(daily) / len(daily)
        weight_log.append({
            "date": curr_d.isoformat(),
            "active_tickers": len(active),
            "tickers": ",".join(active),
            "per_ticker_weight": round(1.0 / len(active), 6),
        })

    return basket_returns, weight_log


# ── Regime classification ──────────────────────────────────────────────────

def _rolling_mean(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def classify_regime_for_date(
    benchmark_prices: dict[date, float],
    trading_dates: list[date],
    target_date: date,
    ma_short: int = 50,
    ma_long: int = 200,
) -> str:
    """
    Classify a single date as bull / bear / sideways using benchmark MA logic.

    bull:     price > 200d MA AND price > 50d MA
    bear:     price < 200d MA AND price < 50d MA (or insufficient short history)
    sideways: mixed signals
    """
    if target_date not in trading_dates:
        return "unknown"
    idx = trading_dates.index(target_date)
    history = [
        benchmark_prices[trading_dates[j]]
        for j in range(idx + 1)
        if trading_dates[j] in benchmark_prices
    ]
    if not history:
        return "unknown"
    current = history[-1]
    ma_long_val = _rolling_mean(history, ma_long)
    ma_short_val = _rolling_mean(history, ma_short)
    if ma_long_val is None:
        # Insufficient history — use only short MA
        if ma_short_val is not None:
            return "bull" if current > ma_short_val else "bear"
        return "unknown"
    above_long = current > ma_long_val
    above_short = ma_short_val is not None and current > ma_short_val
    if above_long and above_short:
        return "bull"
    if not above_long and (ma_short_val is None or not above_short):
        return "bear"
    return "sideways"


def build_regime_map(
    benchmark_prices: dict[date, float],
    trading_dates: list[date],
) -> dict[str, str]:
    """Return {date_iso: regime} for all trading dates."""
    return {
        d.isoformat(): classify_regime_for_date(benchmark_prices, trading_dates, d)
        for d in trading_dates
    }


# ── Regime metrics ─────────────────────────────────────────────────────────

def compute_regime_metrics(
    nav_curve: list[tuple[date, float]],
    regime_map: dict[str, str],
    exposure_log: list[dict] | None = None,
) -> dict[str, dict]:
    """Compute return, max_drawdown, exposure_ratio, and n_days per regime."""
    regimes = ["bull", "bear", "sideways"]
    result: dict[str, dict] = {}
    for regime in regimes:
        dates_in_regime = {iso for iso, r in regime_map.items() if r == regime}
        navs = [(d, nav) for d, nav in nav_curve if d.isoformat() in dates_in_regime]
        if len(navs) < 2:
            result[regime] = {
                "return": None,
                "max_drawdown": None,
                "exposure_ratio": None,
                "n_days": len(navs),
            }
            continue
        nav_vals = [nav for _, nav in navs]
        ret = nav_vals[-1] / nav_vals[0] - 1 if nav_vals[0] > 0 else None
        peak = nav_vals[0]
        worst = 0.0
        for v in nav_vals:
            peak = max(peak, v)
            if peak > 0:
                worst = min(worst, v / peak - 1.0)
        exp_ratio = None
        if exposure_log:
            exps = [
                e.get("exposure_for_return", e.get("executed_exposure", 1.0))
                for e in exposure_log
                if e.get("date") in dates_in_regime
            ]
            exp_ratio = round(statistics.mean(exps), 4) if exps else None
        result[regime] = {
            "return": round(ret, 6) if ret is not None else None,
            "max_drawdown": round(worst, 6),
            "exposure_ratio": exp_ratio,
            "n_days": len(navs),
        }
    return result


def compute_recovery_tests(
    nav_curve: list[tuple[date, float]],
    exposure_log: list[dict],
    drawdown_threshold: float = -0.10,
) -> list[dict]:
    """
    Detect major drawdown events and measure recovery behavior.
    A drawdown event starts when portfolio falls > threshold from a rolling peak.
    """
    if len(nav_curve) < 2:
        return []

    navs = [(d.isoformat(), nav) for d, nav in nav_curve]
    exposure_by_date = {
        e["date"]: e.get("exposure_for_return", e.get("executed_exposure", 1.0))
        for e in exposure_log
    }

    events: list[dict] = []
    peak_nav = navs[0][1]
    in_drawdown = False
    dd_start_date: str | None = None
    trough_nav: float = 0.0
    trough_date: str | None = None

    for iso, nav in navs:
        if nav > peak_nav:
            if in_drawdown:
                events.append({
                    "drawdown_start": dd_start_date,
                    "trough_date": trough_date,
                    "recovery_date": iso,
                    "peak_nav": peak_nav,
                    "trough_nav": trough_nav,
                    "max_drawdown_pct": round((trough_nav / peak_nav - 1) * 100, 2),
                    "days_to_trough": None,
                    "days_to_recover": None,
                    "avg_exposure_in_drawdown": None,
                })
                in_drawdown = False
            peak_nav = nav
        else:
            dd = nav / peak_nav - 1.0
            if dd <= drawdown_threshold and not in_drawdown:
                in_drawdown = True
                dd_start_date = iso
                trough_nav = nav
                trough_date = iso
            elif in_drawdown and nav < trough_nav:
                trough_nav = nav
                trough_date = iso

    if in_drawdown:
        events.append({
            "drawdown_start": dd_start_date,
            "trough_date": trough_date,
            "recovery_date": None,
            "peak_nav": peak_nav,
            "trough_nav": trough_nav,
            "max_drawdown_pct": round((trough_nav / peak_nav - 1) * 100, 2),
            "days_to_trough": None,
            "days_to_recover": None,
            "avg_exposure_in_drawdown": None,
        })

    date_list = [iso for iso, _ in navs]
    for ev in events:
        if ev["drawdown_start"] and ev["trough_date"] and ev["drawdown_start"] in date_list and ev["trough_date"] in date_list:
            idx0 = date_list.index(ev["drawdown_start"])
            idx1 = date_list.index(ev["trough_date"])
            ev["days_to_trough"] = idx1 - idx0
            dd_dates = date_list[idx0: idx1 + 1]
            exps = [exposure_by_date.get(d, 1.0) for d in dd_dates]
            ev["avg_exposure_in_drawdown"] = round(statistics.mean(exps), 4) if exps else None
        if ev["drawdown_start"] and ev["recovery_date"] and ev["drawdown_start"] in date_list and ev["recovery_date"] in date_list:
            idx0 = date_list.index(ev["drawdown_start"])
            idx2 = date_list.index(ev["recovery_date"])
            ev["days_to_recover"] = idx2 - idx0

    return events


# ── Failure mode detection ─────────────────────────────────────────────────

FAILURE_CODES = {
    "CROSS_CYCLE_FAIL":           "annualized_return < 0 in any window before 2024",
    "2022_FAIL":                  "2022 max_drawdown >= static basket max_drawdown",
    "BEAR_EXPOSURE_TOO_HIGH":     "avg_exposure_in_drawdown > 0.6 during bear regime",
    "REENTRY_TOO_EARLY":          "avg days_to_recover < 10 after large drawdown",
    "THEME_UNIVERSE_TOO_RECENT":  "strict_fixed_basket excludes > 50% of tickers in early windows",
    "SURVIVORSHIP_RISK_HIGH":     "strict_fixed_basket has < 5 tickers in any window",
    "DATA_COVERAGE_INSUFFICIENT": "any ticker has coverage_pct < 0.50 in a window",
}


def detect_failure_modes(
    window_metrics: list[dict],
    stress_metrics: list[dict],
    availability_audit: dict[str, dict],
    regime_metrics: dict[str, dict],
) -> list[dict]:
    """Return list of {code, description, severity, detail} dicts."""
    flags: list[dict] = []

    # CROSS_CYCLE_FAIL: any pre-2024 window has negative annualized return
    pre2024 = [
        m for m in window_metrics
        if not m.get("window_label", "").startswith("2024")
    ]
    for m in pre2024:
        if m.get("annualized_return", 0) < 0:
            flags.append({
                "code": "CROSS_CYCLE_FAIL",
                "description": FAILURE_CODES["CROSS_CYCLE_FAIL"],
                "severity": "HIGH",
                "detail": f"window={m.get('window_label')} strategy={m.get('strategy')} ann_ret={m.get('annualized_return', 0):.4f}",
            })

    # 2022_FAIL: strategy drawdown >= static basket drawdown (both negative fractions)
    for m in stress_metrics:
        strat_dd = m.get("max_drawdown", 0)
        static_dd = m.get("static_max_drawdown", 0)
        if static_dd != 0 and strat_dd <= static_dd:
            flags.append({
                "code": "2022_FAIL",
                "description": FAILURE_CODES["2022_FAIL"],
                "severity": "HIGH",
                "detail": f"window={m.get('stress_window')} strategy_dd={strat_dd:.4f} static_dd={static_dd:.4f}",
            })

    # BEAR_EXPOSURE_TOO_HIGH
    bear = regime_metrics.get("bear", {})
    if bear.get("exposure_ratio") is not None and bear["exposure_ratio"] > 0.6:
        flags.append({
            "code": "BEAR_EXPOSURE_TOO_HIGH",
            "description": FAILURE_CODES["BEAR_EXPOSURE_TOO_HIGH"],
            "severity": "MEDIUM",
            "detail": f"bear_exposure={bear['exposure_ratio']:.4f}",
        })

    # THEME_UNIVERSE_TOO_RECENT and SURVIVORSHIP_RISK_HIGH
    for window_label, ticker_map in availability_audit.items():
        if window_label.startswith("2024"):
            continue
        total = len(ticker_map)
        late_entries = sum(1 for v in ticker_map.values() if not v.get("has_data_from_start"))
        included = total - late_entries
        if total > 0 and late_entries / total > 0.5:
            flags.append({
                "code": "THEME_UNIVERSE_TOO_RECENT",
                "description": FAILURE_CODES["THEME_UNIVERSE_TOO_RECENT"],
                "severity": "HIGH",
                "detail": f"window={window_label} excluded={late_entries}/{total}",
            })
        if included < 5:
            flags.append({
                "code": "SURVIVORSHIP_RISK_HIGH",
                "description": FAILURE_CODES["SURVIVORSHIP_RISK_HIGH"],
                "severity": "HIGH",
                "detail": f"window={window_label} strict_included={included}",
            })

    # DATA_COVERAGE_INSUFFICIENT
    for window_label, ticker_map in availability_audit.items():
        for ticker, meta in ticker_map.items():
            if meta.get("coverage_pct", 1.0) < 0.50:
                flags.append({
                    "code": "DATA_COVERAGE_INSUFFICIENT",
                    "description": FAILURE_CODES["DATA_COVERAGE_INSUFFICIENT"],
                    "severity": "MEDIUM",
                    "detail": f"window={window_label} ticker={ticker} coverage={meta.get('coverage_pct', 0):.4f}",
                })

    return flags


# ── Final verdict ──────────────────────────────────────────────────────────

def determine_final_verdict(
    failure_codes: list[str],
    window_metrics: list[dict],
    stress_metrics: list[dict],
) -> str:
    """
    Return one of:
      CROSS_CYCLE_THEME_ENGINE_CONFIRMED
      THEME_ENGINE_SURVIVES_BUT_2022_WEAK
      THEME_ENGINE_IS_2024_2026_REGIME_ARTIFACT
      INCONCLUSIVE_DUE_TO_DATA_AVAILABILITY
      HISTORICAL_EXTENSION_FAILS
    """
    codes = set(failure_codes)

    # Data makes the test untrustworthy
    if codes.issuperset({"THEME_UNIVERSE_TOO_RECENT", "SURVIVORSHIP_RISK_HIGH"}):
        return "INCONCLUSIVE_DUE_TO_DATA_AVAILABILITY"

    # Regime artifact: multiple cross-cycle failures and worse than static in stress
    # Count distinct pre-2024 windows with negative annualized return (not deduplicated codes)
    cross_cycle_count = len({
        m.get("window_label")
        for m in window_metrics
        if not m.get("window_label", "").startswith("2024")
        and m.get("annualized_return", 0) < 0
    })
    fail_2022 = "2022_FAIL" in codes
    if cross_cycle_count >= 2 and fail_2022:
        return "THEME_ENGINE_IS_2024_2026_REGIME_ARTIFACT"

    # All pre-2024 windows negative
    pre2024 = [
        m for m in window_metrics
        if not m.get("window_label", "").startswith("2024")
    ]
    all_negative = pre2024 and all(m.get("annualized_return", 0) < 0 for m in pre2024)
    if all_negative:
        return "HISTORICAL_EXTENSION_FAILS"

    # Weak pass: survives but 2022 is weak
    if fail_2022 or "BEAR_EXPOSURE_TOO_HIGH" in codes:
        return "THEME_ENGINE_SURVIVES_BUT_2022_WEAK"

    # Strong pass: most pre-2024 windows profitable and stress drawdown better than static
    profitable_windows = [m for m in pre2024 if m.get("annualized_return", 0) > 0]
    stress_ok = all(
        m.get("max_drawdown", 0) > m.get("static_max_drawdown", 0)
        for m in stress_metrics
        if m.get("static_max_drawdown", 0) != 0
    )
    if len(profitable_windows) >= max(len(pre2024) - 1, 1) and stress_ok:
        return "CROSS_CYCLE_THEME_ENGINE_CONFIRMED"

    return "THEME_ENGINE_SURVIVES_BUT_2022_WEAK"


def simulate_static_basket(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    initial_cash: float = 100_000.0,
    tc_bps: int = 10,
    slip_bps: int = 10,
) -> list[tuple[date, float]]:
    """Equal-weight buy-and-hold from day 1, no rebalance, no risk controls."""
    if not tickers or not trading_dates:
        return [(d, initial_cash) for d in trading_dates]
    valid = [t for t in tickers if trading_dates[0] in price_data.get(t, {})]
    if not valid:
        return [(d, initial_cash) for d in trading_dates]

    cash = initial_cash
    per_ticker = cash / len(valid)
    positions: dict[str, float] = {}
    for ticker in valid:
        p0 = price_data[ticker][trading_dates[0]]
        eff = p0 * (1 + (tc_bps + slip_bps) / 10_000.0)
        positions[ticker] = per_ticker / eff

    nav_curve: list[tuple[date, float]] = []
    for d in trading_dates:
        val = 0.0
        for ticker, shares in positions.items():
            prices = price_data.get(ticker, {})
            p = prices.get(d)
            if p is None:
                for delta in range(1, 4):
                    p = prices.get(d - timedelta(days=delta))
                    if p is not None:
                        break
            if p is not None:
                val += shares * p
        nav_curve.append((d, max(val, 0.01)))
    return nav_curve


def compute_benchmark_return(
    benchmark_prices: dict[date, float],
    trading_dates: list[date],
    start: date,
    end: date,
) -> float | None:
    """Simple price-relative return of a benchmark over the window."""
    window_dates = [d for d in trading_dates if start <= d <= end]
    if len(window_dates) < 2:
        return None
    p0 = benchmark_prices.get(window_dates[0])
    p1 = benchmark_prices.get(window_dates[-1])
    return (p1 / p0 - 1) if (p0 and p1 and p0 > 0) else None


def run_single_window(
    label: str,
    window_start: date,
    window_end: date,
    all_tickers: list[str],
    price_data: dict[str, dict[date, float]],
    benchmark_price_data: dict[str, dict[date, float]],
    strategy_id: str,
    rules: dict,
    basket_mode: str,
) -> dict:
    """
    Run one strategy/window/basket-mode combination.
    Returns a metrics dict with all required fields.
    """
    trading_dates = get_trading_dates(price_data, window_start, window_end)
    if len(trading_dates) < 20:
        return {"error": "insufficient_trading_dates", "n_dates": len(trading_dates)}

    weight_log: list[dict] = []
    if basket_mode == "strict_fixed_basket":
        tickers, excluded = build_strict_basket(all_tickers, price_data, window_start, trading_dates)
        basket_returns = build_equal_weight_basket_returns(tickers, price_data, trading_dates)
    else:  # availability_aware_basket
        tickers = all_tickers
        excluded = []
        basket_returns, weight_log = build_availability_aware_returns(
            all_tickers, price_data, window_start, trading_dates
        )

    basket_index = build_basket_index(basket_returns, trading_dates)
    if len(basket_index) < 20:
        return {"error": "insufficient_basket_data"}

    qqq_prices = benchmark_price_data.get("QQQ", {})
    benchmark_prices_for_engine = {"QQQ": qqq_prices} if qqq_prices else None

    decisions = compute_daily_risk_decisions(
        trading_dates=trading_dates,
        basket_returns=basket_returns,
        basket_index=basket_index,
        rules=rules,
        benchmark_prices=benchmark_prices_for_engine,
    )

    nav_curve, trades, exposure_log = simulate_basket(
        tickers=tickers,
        price_data=price_data,
        trading_dates=trading_dates,
        decisions=decisions,
        tc_bps=TC_BPS,
        slip_bps=SLIP_BPS,
        rebalance_freq="monthly",
        initial_cash=INITIAL_CASH,
        timing_mode=TIMING_MODE,
        strategy_id=strategy_id,
    )

    static_tickers = tickers if basket_mode == "strict_fixed_basket" else all_tickers
    static_nav = simulate_static_basket(
        static_tickers, price_data, trading_dates, INITIAL_CASH, TC_BPS, SLIP_BPS
    )

    m = compute_metrics(
        strategy_name=f"{strategy_id}__{basket_mode}__{label}",
        nav_curve=nav_curve,
        trades=trades,
        exposure_log=exposure_log,
        baseline_nav_curve=static_nav,
        initial_cash=INITIAL_CASH,
    )

    bench_returns: dict[str, float | None] = {}
    for bname, bprices in benchmark_price_data.items():
        bench_returns[f"benchmark_{bname}_return"] = compute_benchmark_return(
            bprices, trading_dates, window_start, window_end
        )

    recovery = compute_recovery_tests(nav_curve, exposure_log)

    regime_map: dict[str, str] = {}
    if qqq_prices:
        regime_map = build_regime_map(qqq_prices, trading_dates)
    regime_m = compute_regime_metrics(nav_curve, regime_map, exposure_log)

    avail_audit = audit_ticker_availability(all_tickers, price_data, window_start, trading_dates)

    return {
        "window_label": label,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "strategy": strategy_id,
        "basket_mode": basket_mode,
        "tickers_included": tickers,
        "tickers_excluded": excluded,
        "n_tickers_included": len(tickers),
        "n_tickers_excluded": len(excluded),
        "n_trading_days": len(trading_dates),
        **m,
        **bench_returns,
        "regime_metrics": regime_m,
        "recovery_tests": recovery,
        "availability_audit": avail_audit,
        "weight_log": weight_log,
        "exposure_log": exposure_log,
        "monthly_returns": m.get("monthly_returns", {}),
    }


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------

def _write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    if not rows:
        path.write_text("")
        return
    keys = fieldnames or list(rows[0].keys())
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(buf.getvalue())


def write_window_scoreboard(all_results: list[dict]) -> None:
    rows = []
    for r in all_results:
        if "error" in r:
            continue
        rows.append({
            "window_label": r.get("window_label"),
            "window_start": r.get("window_start"),
            "window_end": r.get("window_end"),
            "strategy": r.get("strategy"),
            "basket_mode": r.get("basket_mode"),
            "n_tickers_included": r.get("n_tickers_included"),
            "n_tickers_excluded": r.get("n_tickers_excluded"),
            "total_return": r.get("total_return"),
            "annualized_return": r.get("annualized_return"),
            "annualized_return_pct": r.get("annualized_return_pct"),
            "max_drawdown": r.get("max_drawdown"),
            "max_drawdown_pct": r.get("max_drawdown_pct"),
            "sharpe_like": r.get("sharpe_like"),
            "sortino_like": r.get("sortino_like"),
            "calmar": r.get("calmar"),
            "worst_month": r.get("worst_month"),
            "monthly_hit_rate": r.get("monthly_hit_rate"),
            "exposure_ratio": r.get("exposure_ratio"),
            "average_cash_ratio": r.get("average_cash_ratio"),
            "turnover": r.get("turnover"),
            "return_retained_ratio": r.get("return_retained_ratio"),
            "drawdown_reduction_ratio": r.get("drawdown_reduction_ratio"),
            "benchmark_QQQ_return": r.get("benchmark_QQQ_return"),
            "benchmark_SPY_return": r.get("benchmark_SPY_return"),
            "benchmark_SMH_return": r.get("benchmark_SMH_return"),
            "baseline_ann_return_pct": r.get("baseline_ann_return_pct"),
            "baseline_max_dd_pct": r.get("baseline_max_dd_pct"),
        })
    _write_csv(OUT_WINDOW_CSV, rows)


def write_regime_scoreboard(all_results: list[dict]) -> None:
    rows = []
    for r in all_results:
        if "error" in r:
            continue
        for regime, rm in r.get("regime_metrics", {}).items():
            rows.append({
                "window_label": r.get("window_label"),
                "strategy": r.get("strategy"),
                "basket_mode": r.get("basket_mode"),
                "regime": regime,
                "n_days": rm.get("n_days"),
                "return": rm.get("return"),
                "max_drawdown": rm.get("max_drawdown"),
                "exposure_ratio": rm.get("exposure_ratio"),
            })
    _write_csv(OUT_REGIME_CSV, rows)


def write_stress_report(stress_results: list[dict]) -> None:
    rows = []
    for r in stress_results:
        if "error" in r:
            continue
        rows.append({
            "stress_window": r.get("stress_window"),
            "strategy": r.get("strategy"),
            "basket_mode": r.get("basket_mode"),
            "annualized_return_pct": r.get("annualized_return_pct"),
            "max_drawdown_pct": r.get("max_drawdown_pct"),
            "worst_month": r.get("worst_month"),
            "exposure_ratio": r.get("exposure_ratio"),
            "static_max_drawdown_pct": r.get("static_max_drawdown_pct"),
            "drawdown_reduction_ratio": r.get("drawdown_reduction_ratio"),
            "benchmark_QQQ_return": r.get("benchmark_QQQ_return"),
            "benchmark_SMH_return": r.get("benchmark_SMH_return"),
            "benchmark_ARKK_return": r.get("benchmark_ARKK_return"),
            "benchmark_XLK_return": r.get("benchmark_XLK_return"),
        })
    _write_csv(OUT_STRESS_CSV, rows)


def write_availability_audit(all_results: list[dict]) -> None:
    rows = []
    seen: set[str] = set()
    for r in all_results:
        if "error" in r or r.get("basket_mode") != "strict_fixed_basket":
            continue
        key = r.get("window_label", "")
        if key in seen:
            continue
        seen.add(key)
        for ticker, meta in r.get("availability_audit", {}).items():
            rows.append({
                "window_label": r.get("window_label"),
                "ticker": ticker,
                "has_data_from_start": meta.get("has_data_from_start"),
                "first_available_date": meta.get("first_available_date"),
                "total_days_available": meta.get("total_days_available"),
                "total_window_days": meta.get("total_window_days"),
                "coverage_pct": meta.get("coverage_pct"),
                "status": meta.get("status"),
            })
    _write_csv(OUT_AVAIL_CSV, rows)


def write_exposure_log(all_results: list[dict]) -> None:
    rows = []
    for r in all_results:
        if "error" in r:
            continue
        for e in r.get("exposure_log", []):
            rows.append({
                **e,
                "window_label": r.get("window_label"),
                "basket_mode": r.get("basket_mode"),
            })
    _write_csv(OUT_EXPOSURE_CSV, rows)


def write_monthly_returns(all_results: list[dict]) -> None:
    rows = []
    for r in all_results:
        if "error" in r:
            continue
        for month, ret in r.get("monthly_returns", {}).items():
            rows.append({
                "window_label": r.get("window_label"),
                "strategy": r.get("strategy"),
                "basket_mode": r.get("basket_mode"),
                "month": month,
                "monthly_return": ret,
            })
    _write_csv(OUT_MONTHLY_CSV, rows)


def write_failure_modes(failure_flags: list[dict]) -> None:
    _write_csv(OUT_FAILURE_CSV, failure_flags)


def _write_summary_md(
    report: dict,
    all_results: list[dict],
    stress_results: list[dict],
    failure_flags: list[dict],
    verdict: str,
) -> None:
    lines = [
        "# Phase 8 — Historical Regime Expansion Audit",
        "",
        f"**Generated:** {report['generated']}",
        f"**Timing mode:** {TIMING_MODE}",
        f"**Strategies:** {', '.join(report['strategies'])}",
        f"**Basket:** {report['basket']}",
        "",
        f"## Final Verdict: `{verdict}`",
        "",
    ]

    if failure_flags:
        lines += ["## Failure Flags", ""]
        for f in failure_flags:
            lines.append(f"- **{f['code']}** ({f['severity']}): {f['detail']}")
        lines.append("")

    lines += ["## Window Scoreboard", ""]
    lines += [
        "| Window | Strategy | Mode | Ann% | MaxDD% | Sharpe | Calmar | Exp% |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in all_results:
        if "error" in r:
            continue
        lines.append(
            f"| {r.get('window_label')} | {r.get('strategy')} | {r.get('basket_mode')} "
            f"| {r.get('annualized_return_pct', 0):.1f} | {r.get('max_drawdown_pct', 0):.1f} "
            f"| {r.get('sharpe_like', 0):.3f} | {r.get('calmar', 0):.3f} "
            f"| {(r.get('exposure_ratio', 0) or 0) * 100:.1f} |"
        )

    lines += ["", "## 2022 Stress Summary", ""]
    lines += [
        "| Window | Strategy | Mode | Ann% | MaxDD% | StaticDD% | ΔDD |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in stress_results:
        if "error" in r:
            continue
        static_dd = r.get("static_max_drawdown_pct", 0) or 0
        strat_dd = r.get("max_drawdown_pct", 0) or 0
        delta = round(strat_dd - static_dd, 2)
        lines.append(
            f"| {r.get('stress_window')} | {r.get('strategy')} | {r.get('basket_mode')} "
            f"| {r.get('annualized_return_pct', 0):.1f} | {strat_dd:.1f} "
            f"| {static_dd:.1f} | {delta} |"
        )

    lines += [
        "",
        "## Acceptance Interpretation",
        "",
        "| Criterion | Result |",
        "|---|---|",
        f"| Profitable pre-2024 windows | {'PASS' if not any(f['code'] == 'CROSS_CYCLE_FAIL' for f in failure_flags) else 'FAIL'} |",
        f"| 2022 drawdown < static basket | {'PASS' if not any(f['code'] == '2022_FAIL' for f in failure_flags) else 'FAIL'} |",
        f"| Survivorship risk low | {'PASS' if not any(f['code'] in ('THEME_UNIVERSE_TOO_RECENT', 'SURVIVORSHIP_RISK_HIGH') for f in failure_flags) else 'FAIL'} |",
        f"| Bear exposure controlled | {'PASS' if not any(f['code'] == 'BEAR_EXPOSURE_TOO_HIGH' for f in failure_flags) else 'FAIL'} |",
        "",
    ]

    OUT_SUMMARY_MD.write_text("\n".join(lines))


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main() -> None:
    import time
    t0 = time.time()
    print("Phase 8 — Historical Regime Expansion Audit")
    print(f"Windows: {len(WINDOWS)}, Strategies: {len(STRATEGIES)}, Basket modes: 2")

    basket_defs = load_basket_definitions(THEME_CFG / "basket_definitions.yaml")
    all_tickers = basket_defs[BASKET_NAME]
    print(f"Basket: {BASKET_NAME}, {len(all_tickers)} tickers")

    global_start = date(2017, 6, 1)
    global_end   = date(2026, 6, 5)

    print(f"Fetching price data {global_start} → {global_end}…")
    all_price_data = fetch_price_series(all_tickers, global_start, global_end, warmup_days=0)
    print(f"  Fetched {len(all_price_data)} tickers")

    print("Fetching benchmark data…")
    bench_tickers = BENCHMARKS
    bench_price_data = fetch_price_series(bench_tickers, global_start, global_end, warmup_days=0)
    print(f"  Fetched {len(bench_price_data)} benchmarks")

    all_results: list[dict] = []
    stress_results: list[dict] = []
    availability_audit_by_window: dict[str, dict] = {}

    for label, wstart, wend in WINDOWS:
        for strategy_id, rules in STRATEGIES.items():
            for basket_mode in ["strict_fixed_basket", "availability_aware_basket"]:
                print(f"  Running {label} / {strategy_id} / {basket_mode}…")
                result = run_single_window(
                    label=label,
                    window_start=wstart,
                    window_end=wend,
                    all_tickers=all_tickers,
                    price_data=all_price_data,
                    benchmark_price_data=bench_price_data,
                    strategy_id=strategy_id,
                    rules=rules,
                    basket_mode=basket_mode,
                )
                all_results.append(result)
                if basket_mode == "strict_fixed_basket" and "error" not in result:
                    availability_audit_by_window[label] = result.get("availability_audit", {})

    for stress_label, sstart, send in STRESS_WINDOWS:
        for strategy_id, rules in STRATEGIES.items():
            for basket_mode in ["strict_fixed_basket", "availability_aware_basket"]:
                print(f"  Stress {stress_label} / {strategy_id} / {basket_mode}…")
                result = run_single_window(
                    label=stress_label,
                    window_start=sstart,
                    window_end=send,
                    all_tickers=all_tickers,
                    price_data=all_price_data,
                    benchmark_price_data=bench_price_data,
                    strategy_id=strategy_id,
                    rules=rules,
                    basket_mode=basket_mode,
                )
                result["stress_window"] = stress_label
                if "error" not in result:
                    result["static_max_drawdown"] = (result.get("baseline_max_dd_pct") or 0) / 100
                    result["static_max_drawdown_pct"] = result.get("baseline_max_dd_pct") or 0
                stress_results.append(result)

    pre2024_strict = [
        r for r in all_results
        if not r.get("window_label", "").startswith("2024")
        and "error" not in r
        and r.get("basket_mode") == "strict_fixed_basket"
    ]
    combined_regime: dict[str, dict] = {}
    for r in pre2024_strict:
        for regime, rm in r.get("regime_metrics", {}).items():
            if regime not in combined_regime or rm.get("n_days", 0) > combined_regime[regime].get("n_days", 0):
                combined_regime[regime] = rm

    failure_flags = detect_failure_modes(
        window_metrics=[r for r in all_results if "error" not in r],
        stress_metrics=[r for r in stress_results if "error" not in r],
        availability_audit=availability_audit_by_window,
        regime_metrics=combined_regime,
    )
    failure_codes = list({f["code"] for f in failure_flags})

    verdict = determine_final_verdict(
        failure_codes=failure_codes,
        window_metrics=[r for r in all_results if "error" not in r],
        stress_metrics=[r for r in stress_results if "error" not in r],
    )

    elapsed = round(time.time() - t0, 1)
    print(f"\nFinal verdict: {verdict}")
    print(f"Failure codes: {failure_codes}")
    print(f"Elapsed: {elapsed}s")

    write_window_scoreboard(all_results)
    write_regime_scoreboard(all_results)
    write_stress_report(stress_results)
    write_availability_audit(all_results)
    write_exposure_log(all_results + stress_results)
    write_monthly_returns(all_results + stress_results)
    write_failure_modes(failure_flags)

    report = {
        "generated": date.today().isoformat(),
        "timing_mode": TIMING_MODE,
        "strategies": list(STRATEGIES.keys()),
        "basket": BASKET_NAME,
        "windows": [l for l, _, _ in WINDOWS],
        "stress_windows": [l for l, _, _ in STRESS_WINDOWS],
        "basket_modes": ["strict_fixed_basket", "availability_aware_basket"],
        "failure_flags": failure_flags,
        "failure_codes": failure_codes,
        "verdict": verdict,
        "window_results": [
            {k: v for k, v in r.items() if k not in ("exposure_log", "weight_log", "availability_audit")}
            for r in all_results
        ],
        "stress_results": [
            {k: v for k, v in r.items() if k not in ("exposure_log", "weight_log", "availability_audit")}
            for r in stress_results
        ],
        "availability_audit_by_window": availability_audit_by_window,
        "elapsed_seconds": elapsed,
    }
    OUT_REPORT_JSON.write_text(json.dumps(report, indent=2, default=str))
    _write_summary_md(report, all_results, stress_results, failure_flags, verdict)
    print(f"Outputs written to {ROOT}")


if __name__ == "__main__":
    main()
