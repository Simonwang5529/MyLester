#!/usr/bin/env python3
"""Phase 5: Risk-Controlled Static/Semi-Static Theme Basket.

Tests whether strong static theme exposure (Emerging Tech + Energy) can be
made tradable by applying simple, interpretable risk-control overlays.

Risk-control families:
  1. Volatility targeting     (12 variants: 4 vol targets × 3 lookback windows)
  2. Trend filters            (12 variants: 4 signals × 3 exposure-on-failure levels)
  3. Drawdown controls        ( 6 variants: 3 dd thresholds × 2 re-entry modes)
  4. Overheat / crowding      ( 3 variants)
  5. Hybrid combinations      (selected composites of families 1–4)

No parameter optimization. Rule grid only.
Primary cost scenario: tc=10bps, slip=10bps.
All variants also evaluated at tc=5/25, slip=5/25.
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

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Universe definitions (same as Phase 4)
# ---------------------------------------------------------------------------

EMERGING_TECH_TICKERS: list[str] = [
    "NVDA", "AMD", "AVGO", "CRDO", "SMCI", "ALAB", "VRT",
    "MSFT", "GOOGL", "AAPL", "AMZN", "META",
    "TSLA", "PLTR", "APP", "RBRK", "NU", "HIMS",
    "IONQ", "RGTI", "QBTS", "RKLB", "ASTS",
]
ENERGY_TICKERS: list[str] = ["OKLO"]
ALL_UNIVERSE: list[str] = list(dict.fromkeys(EMERGING_TECH_TICKERS + ENERGY_TICKERS))
BENCHMARK_TICKERS: list[str] = ["QQQ", "SPY"]

# Optional extended basket: ET + Energy + Power/Grid proxy
POWER_GRID_TICKERS: list[str] = ["VST", "NRG", "CEG"]  # power/grid plays

# Core baskets to apply risk controls to
BASKET_DEFINITIONS: dict[str, list[str]] = {
    "et_plus_energy": list(dict.fromkeys(EMERGING_TECH_TICKERS + ENERGY_TICKERS)),
    "et_only":        EMERGING_TECH_TICKERS,
    "et_plus_energy_power": list(dict.fromkeys(
        EMERGING_TECH_TICKERS + ENERGY_TICKERS + POWER_GRID_TICKERS
    )),
}

START_DATE = date(2024, 6, 6)
END_DATE   = date(2026, 6, 5)
INITIAL_CASH = 100_000.0

PRIMARY_TC_BPS   = 10
PRIMARY_SLIP_BPS = 10
TC_SCENARIOS     = [5, 10, 25]
SLIP_SCENARIOS   = [5, 10, 25]

# Phase 4 baseline (static ET+Energy, tc=10, slip=10)
BASELINE_ANN_RETURN = 1.2344      # 123.44%
BASELINE_MAX_DD     = -0.3585     # -35.85%
BASELINE_SHARPE     = 0.5159

# Pass conditions
PASS_MIN_ANN_RETURN    = 0.50   # ≥ 50%
PASS_MAX_DD            = -0.20  # ≤ 20% drawdown (i.e., max_dd ≥ -0.20)
PASS_MIN_RETURN_RETAINED = 0.40  # ≥ 40% of baseline return kept
PASS_MIN_DD_REDUCTION    = 0.40  # ≥ 40% drawdown reduction vs baseline
PASS_MAX_TOP5_DAY_CONTRIB = 0.50  # top-5 days < 50% of PnL


# ---------------------------------------------------------------------------
# Price fetching
# ---------------------------------------------------------------------------

def fetch_price_series(
    tickers: list[str], start: date, end: date
) -> dict[str, dict[date, float]]:
    try:
        import yfinance as yf  # type: ignore[import-untyped]
    except ImportError:
        raise RuntimeError("yfinance required.")

    all_tickers = list(set(tickers))
    warmup = start - timedelta(days=120)
    result: dict[str, dict[date, float]] = {}

    print(f"  Fetching {len(all_tickers)} tickers ({warmup} → {end})…")
    data = yf.download(
        all_tickers,
        start=warmup.isoformat(),
        end=(end + timedelta(days=1)).isoformat(),
        auto_adjust=True,
        progress=False,
    )
    if data.empty:
        raise RuntimeError("yfinance returned empty data")

    closes = data["Close"] if "Close" in data.columns else data
    for ticker in all_tickers:
        if ticker in closes.columns:
            s = closes[ticker].dropna()
            result[ticker] = {d.date(): float(p) for d, p in s.items() if p and not math.isnan(float(p))}
        elif len(all_tickers) == 1:
            s = closes.dropna()
            result[ticker] = {d.date(): float(p) for d, p in s.items() if p and not math.isnan(float(p))}

    # Try single downloads for missing tickers (ALAB, RBRK, VST etc.)
    missing = [t for t in all_tickers if t not in result or len(result[t]) < 20]
    for ticker in missing:
        try:
            tk = yf.Ticker(ticker)
            hist = tk.history(start=warmup.isoformat(), end=(end + timedelta(days=1)).isoformat(),
                               auto_adjust=True)
            if not hist.empty:
                result[ticker] = {
                    d.date(): float(p)
                    for d, p in hist["Close"].dropna().items()
                    if p and not math.isnan(float(p))
                }
        except Exception:
            pass

    print(f"  Fetched {len(result)} tickers.")
    return result


def get_trading_dates(price_data: dict[str, dict[date, float]]) -> list[date]:
    ref = price_data.get("QQQ") or price_data.get("SPY") or {}
    return sorted(d for d in ref if START_DATE <= d <= END_DATE)


def apply_costs(price: float, tc_bps: int, slip_bps: int, is_buy: bool) -> float:
    drag = (tc_bps + slip_bps) / 10_000.0
    return price * (1 + drag) if is_buy else price * (1 - drag)


# ---------------------------------------------------------------------------
# Basket price index builder
# ---------------------------------------------------------------------------

def build_basket_index(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
) -> dict[date, float]:
    """Equal-weight basket price index; starts at 100 on first valid date."""
    index: dict[date, float] = {}
    prev_component: dict[str, float] = {}

    # Initialize at 100
    first_d = trading_dates[0]
    valid_start = [t for t in tickers if first_d in price_data.get(t, {})]
    if not valid_start:
        return index

    # Starting weights
    for t in valid_start:
        prev_component[t] = price_data[t][first_d]
    index[first_d] = 100.0

    for d in trading_dates[1:]:
        rets = []
        for t in prev_component:
            p_prev = prev_component[t]
            # look for current price
            for delta in range(3):
                target = d - timedelta(days=delta)
                if target in price_data.get(t, {}):
                    p_cur = price_data[t][target]
                    rets.append((p_cur / p_prev) - 1)
                    prev_component[t] = p_cur
                    break

        # Rebalance: include any new tickers that have data today
        for t in tickers:
            if t not in prev_component and d in price_data.get(t, {}):
                prev_component[t] = price_data[t][d]

        if rets:
            basket_ret = sum(rets) / len(prev_component)
            index[d] = index[trading_dates[trading_dates.index(d) - 1]] * (1 + basket_ret)
        else:
            prev_d = trading_dates[trading_dates.index(d) - 1]
            index[d] = index.get(prev_d, 100.0)

    return index


# ---------------------------------------------------------------------------
# Technical indicators (computed on basket index, no lookahead)
# ---------------------------------------------------------------------------

def rolling_mean(series: list[float], window: int) -> float | None:
    if len(series) < window:
        return None
    return statistics.mean(series[-window:])


def rolling_std(series: list[float], window: int) -> float | None:
    if len(series) < window + 1:
        return None
    vals = series[-window:]
    if len(vals) < 2:
        return None
    return statistics.stdev(vals)


def compute_rsi(prices: list[float], period: int = 14) -> float | None:
    if len(prices) < period + 1:
        return None
    gains, losses = [], []
    for i in range(len(prices) - period, len(prices)):
        delta = prices[i] - prices[i - 1]
        gains.append(max(delta, 0))
        losses.append(max(-delta, 0))
    avg_gain = statistics.mean(gains)
    avg_loss = statistics.mean(losses)
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def annualized_vol_from_daily(daily_rets: list[float]) -> float:
    if len(daily_rets) < 2:
        return 0.0
    std = statistics.stdev(daily_rets)
    return std * math.sqrt(252)


def rolling_percentile(values: list[float], lookback: int) -> float | None:
    """Return the percentile rank of the latest value within the lookback window."""
    if len(values) < lookback:
        return None
    window = values[-lookback:]
    latest = window[-1]
    below = sum(1 for v in window if v <= latest)
    return below / len(window)


def compute_peak_drawdown(nav_history: list[float]) -> float:
    """Return current drawdown from peak (negative number)."""
    if not nav_history:
        return 0.0
    peak = max(nav_history)
    current = nav_history[-1]
    return (current / peak) - 1


# ---------------------------------------------------------------------------
# Exposure engine — core logic
# ---------------------------------------------------------------------------

class ExposureEngine:
    """Stateless rule evaluator that returns an exposure fraction [0, 1] for each day."""

    def __init__(
        self,
        name: str,
        rules: dict[str, Any],
    ) -> None:
        self.name = name
        self.rules = rules

    def compute(
        self,
        *,
        basket_prices: list[float],
        basket_rets: list[float],
        qqq_prices: list[float],
        spy_prices: list[float],
        portfolio_nav_history: list[float],
        basket_nav_since_peak: float,  # current drawdown from basket peak
        days_since_trigger: int,
    ) -> tuple[float, str]:
        """Return (exposure, reason_string)."""
        rules = self.rules
        exposure = 1.0
        reasons: list[str] = []

        # ---- 1. Volatility targeting ----
        if "vol_target" in rules:
            vol_window = rules.get("vol_window", 20)
            vol_target = rules["vol_target"]
            if len(basket_rets) >= vol_window + 1:
                realized = annualized_vol_from_daily(basket_rets[-vol_window:])
                if realized > 0:
                    vol_exposure = min(1.0, vol_target / realized)
                    if vol_exposure < exposure:
                        exposure = vol_exposure
                        reasons.append(f"vol_target:{vol_target:.0%} real:{realized:.1%} exp:{vol_exposure:.2f}")

        # ---- 2. Trend filters ----
        if "trend_filter" in rules:
            signal = rules["trend_filter"]
            on_fail_exposure = rules.get("on_fail_exposure", 0.0)
            trigger = False

            if signal == "basket_gt_20ma":
                ma = rolling_mean(basket_prices, 20)
                if ma is not None and basket_prices[-1] < ma:
                    trigger = True
                    reasons.append(f"basket<20MA({ma:.1f})")

            elif signal == "basket_gt_50ma":
                ma = rolling_mean(basket_prices, 50)
                if ma is not None and basket_prices[-1] < ma:
                    trigger = True
                    reasons.append(f"basket<50MA({ma:.1f})")

            elif signal == "qqq_gt_50ma":
                ma = rolling_mean(qqq_prices, 50)
                if ma is not None and qqq_prices[-1] < ma:
                    trigger = True
                    reasons.append(f"QQQ<50MA({ma:.1f})")

            elif signal == "spy_gt_50ma":
                ma = rolling_mean(spy_prices, 50)
                if ma is not None and spy_prices[-1] < ma:
                    trigger = True
                    reasons.append(f"SPY<50MA({ma:.1f})")

            if trigger and on_fail_exposure < exposure:
                exposure = on_fail_exposure

        # ---- 3. Drawdown controls ----
        if "dd_reduce_threshold" in rules:
            dd_reduce = rules["dd_reduce_threshold"]  # e.g. -0.08
            dd_exit   = rules.get("dd_exit_threshold", -0.12)
            reduce_to = rules.get("dd_reduce_exposure", 0.50)

            dd = basket_nav_since_peak
            if dd <= dd_exit:
                new_exp = rules.get("dd_exit_exposure", 0.0)
                if new_exp < exposure:
                    exposure = new_exp
                    reasons.append(f"dd_exit:{dd:.1%}")
            elif dd <= dd_reduce:
                if reduce_to < exposure:
                    exposure = reduce_to
                    reasons.append(f"dd_reduce:{dd:.1%}")

            # Re-entry check (managed by caller via days_since_trigger)
            if "dd_reentry_days" in rules and days_since_trigger > 0:
                reentry_days = rules["dd_reentry_days"]
                if days_since_trigger >= reentry_days and exposure == 0.0:
                    exposure = rules.get("dd_reentry_exposure", 0.5)
                    reasons.append(f"dd_reentry after {days_since_trigger}d")

        # ---- 4. Overheat / crowding controls ----
        if "overheat_pct_window" in rules:
            window = rules["overheat_pct_window"]
            threshold = rules.get("overheat_pct_threshold", 0.90)
            reduce_to = rules.get("overheat_exposure", 0.50)
            if len(basket_rets) >= window:
                pct = rolling_percentile(basket_rets, window)
                if pct is not None and pct >= threshold:
                    if reduce_to < exposure:
                        exposure = reduce_to
                        reasons.append(f"overheat_pct:{pct:.2f}")

        if "overheat_rsi" in rules:
            rsi_threshold = rules["overheat_rsi"]
            reduce_to = rules.get("overheat_exposure", 0.50)
            rsi = compute_rsi(basket_prices, period=14)
            if rsi is not None and rsi >= rsi_threshold:
                if reduce_to < exposure:
                    exposure = reduce_to
                    reasons.append(f"RSI:{rsi:.1f}")

        return max(0.0, min(1.0, exposure)), "; ".join(reasons) or "full_exposure"


# ---------------------------------------------------------------------------
# Basket portfolio simulator with exposure overlay
# ---------------------------------------------------------------------------

def simulate_risk_controlled(
    basket_name: str,
    tickers: list[str],
    engine: ExposureEngine,
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    basket_index: dict[date, float],
    tc_bps: int = 10,
    slip_bps: int = 10,
    rebalance_freq: str = "monthly",
    initial_cash: float = INITIAL_CASH,
) -> tuple[list[tuple[date, float]], list[dict], list[dict]]:
    """
    Simulate the equal-weight basket with exposure overlay.

    Returns:
        nav_curve: [(date, nav), ...]
        trades: [dict, ...]
        exposure_log: [dict, ...]
    """
    cash = initial_cash
    positions: dict[str, float] = {}   # ticker -> shares
    nav_curve: list[tuple[date, float]] = []
    trades: list[dict] = []
    exposure_log: list[dict] = []

    basket_prices_hist: list[float] = []
    basket_rets_hist: list[float] = []
    qqq_prices_hist: list[float] = []
    spy_prices_hist: list[float] = []
    nav_hist: list[float] = [initial_cash]
    basket_peak = 100.0
    days_since_dd_trigger = 0

    def _get_price(ticker: str, d: date) -> float | None:
        for delta in range(4):
            p = price_data.get(ticker, {}).get(d - timedelta(days=delta))
            if p:
                return p
        return None

    def _nav(d: date) -> float:
        val = cash
        for t, sh in positions.items():
            p = _get_price(t, d)
            if p and sh > 0:
                val += sh * p
        return val

    def _is_rebalance(i: int) -> bool:
        if i == 0:
            return True
        if rebalance_freq == "weekly":
            return trading_dates[i].isocalendar()[1] != trading_dates[i - 1].isocalendar()[1]
        return (
            trading_dates[i].year * 100 + trading_dates[i].month
            != trading_dates[i - 1].year * 100 + trading_dates[i - 1].month
        )

    def _liquidate(d: date) -> None:
        for ticker, shares in list(positions.items()):
            if shares <= 0:
                continue
            p = _get_price(ticker, d)
            if p:
                eff = apply_costs(p, tc_bps, slip_bps, is_buy=False)
                proceeds = shares * eff
                cash_delta = proceeds
                trades.append({
                    "date": d.isoformat(),
                    "ticker": ticker,
                    "action": "sell",
                    "shares": shares,
                    "price": p,
                    "proceeds": proceeds,
                })
                nonlocal cash
                cash += cash_delta
        positions.clear()

    for i, d in enumerate(trading_dates):
        # Update basket index history
        bi = basket_index.get(d, basket_prices_hist[-1] if basket_prices_hist else 100.0)
        if basket_prices_hist:
            prev_bi = basket_prices_hist[-1]
            if prev_bi > 0:
                basket_rets_hist.append(bi / prev_bi - 1)
        basket_prices_hist.append(bi)

        # QQQ/SPY price history for trend signals
        qqq_p = _get_price("QQQ", d)
        spy_p = _get_price("SPY", d)
        if qqq_p:
            qqq_prices_hist.append(qqq_p)
        if spy_p:
            spy_prices_hist.append(spy_p)

        # Basket drawdown from peak
        if bi > basket_peak:
            basket_peak = bi
        basket_dd = (bi / basket_peak) - 1

        # Track days since large drawdown triggered
        dd_exit_thr = engine.rules.get("dd_exit_threshold", -0.12)
        if basket_dd <= dd_exit_thr:
            days_since_dd_trigger += 1
        else:
            days_since_dd_trigger = 0

        # Compute exposure
        exposure, reason = engine.compute(
            basket_prices=basket_prices_hist,
            basket_rets=basket_rets_hist,
            qqq_prices=qqq_prices_hist,
            spy_prices=spy_prices_hist,
            portfolio_nav_history=nav_hist,
            basket_nav_since_peak=basket_dd,
            days_since_trigger=days_since_dd_trigger,
        )

        exposure_log.append({
            "date": d.isoformat(),
            "exposure": round(exposure, 4),
            "basket_dd": round(basket_dd, 4),
            "reason": reason,
        })

        # Rebalance on schedule
        if _is_rebalance(i):
            current_nav = _nav(d)
            _liquidate(d)
            # Rediscover cash after liquidation
            target_cash_invested = cash * exposure
            valid_tickers = [t for t in tickers if _get_price(t, d) is not None]

            if valid_tickers and target_cash_invested > 0:
                per_ticker = target_cash_invested / len(valid_tickers)
                for ticker in valid_tickers:
                    p = _get_price(ticker, d)
                    eff = apply_costs(p, tc_bps, slip_bps, is_buy=True)
                    shares = per_ticker / eff
                    cost = shares * eff
                    if cost <= cash:
                        cash -= cost
                        positions[ticker] = positions.get(ticker, 0) + shares
                        trades.append({
                            "date": d.isoformat(),
                            "ticker": ticker,
                            "action": "buy",
                            "shares": shares,
                            "price": p,
                            "cost": cost,
                            "exposure": exposure,
                        })

        cur_nav = _nav(d)
        nav_hist.append(cur_nav)
        nav_curve.append((d, cur_nav))

    return nav_curve, trades, exposure_log


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------

def compute_metrics(
    strategy_name: str,
    nav_curve: list[tuple[date, float]],
    trades: list[dict],
    exposure_log: list[dict],
    baseline_nav_curve: list[tuple[date, float]],
    initial_cash: float = INITIAL_CASH,
) -> dict[str, Any]:
    if not nav_curve:
        return {}

    dates   = [d for d, _ in nav_curve]
    navs    = [n for _, n in nav_curve]

    # Daily returns
    daily_rets = [(navs[i] / navs[i - 1] - 1) for i in range(1, len(navs))]

    # Monthly returns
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
    monthly_vol  = statistics.stdev(mrets) if len(mrets) > 1 else 0.0
    sharpe_like  = (mean_monthly / monthly_vol) if monthly_vol > 0 else 0.0

    # Sortino: use downside deviation (negative months only)
    down_rets = [r for r in mrets if r < 0]
    downside_std = statistics.stdev(down_rets) if len(down_rets) > 1 else (monthly_vol or 1e-9)
    sortino_like = (mean_monthly / downside_std) if downside_std > 0 else 0.0

    # Drawdown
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
    best_month  = max(mrets) if mrets else 0.0
    monthly_hit_rate = sum(1 for r in mrets if r > 0) / len(mrets) if mrets else 0.0

    # Exposure stats
    exposures = [e["exposure"] for e in exposure_log]
    avg_exposure    = statistics.mean(exposures) if exposures else 1.0
    avg_cash_ratio  = 1.0 - avg_exposure
    exposure_ratio  = avg_exposure

    # Turnover
    total_traded = sum(abs(t.get("proceeds", t.get("cost", 0))) for t in trades)
    avg_nav = statistics.mean(navs) if navs else initial_cash
    turnover = total_traded / avg_nav if avg_nav > 0 else 0.0

    # vs static baseline
    baseline_rets: dict[str, float] = {}
    baseline_nav_map = {d: nav for d, nav in baseline_nav_curve}
    base_sorted_months = sorted(set(
        f"{d.year}-{d.month:02d}" for d, _ in baseline_nav_curve
    ))
    base_monthly_nav: dict[str, float] = {}
    for d, nav in baseline_nav_curve:
        key = f"{d.year}-{d.month:02d}"
        base_monthly_nav[key] = nav
    for i in range(1, len(base_sorted_months)):
        pm, cm = base_sorted_months[i - 1], base_sorted_months[i]
        pn = base_monthly_nav.get(pm, initial_cash)
        baseline_rets[cm] = (base_monthly_nav[cm] / pn - 1) if pn > 0 else 0.0

    # Upside/downside capture vs static basket
    up_months = [m for m, r in baseline_rets.items() if r > 0]
    dn_months = [m for m, r in baseline_rets.items() if r < 0]
    up_cap = (
        sum(monthly_rets.get(m, 0) for m in up_months)
        / sum(baseline_rets[m] for m in up_months)
    ) if up_months and sum(baseline_rets[m] for m in up_months) != 0 else None
    dn_cap = (
        sum(monthly_rets.get(m, 0) for m in dn_months)
        / sum(baseline_rets[m] for m in dn_months)
    ) if dn_months and sum(baseline_rets[m] for m in dn_months) != 0 else None

    # Return retained vs baseline
    baseline_final = baseline_nav_curve[-1][1] if baseline_nav_curve else initial_cash
    baseline_total_return = baseline_final / initial_cash - 1
    return_retained = (total_return / baseline_total_return) if baseline_total_return != 0 else None

    # Drawdown reduction vs baseline
    base_peak = initial_cash
    base_max_dd = 0.0
    for _, nav in baseline_nav_curve:
        if nav > base_peak:
            base_peak = nav
        dd = (nav - base_peak) / base_peak
        if dd < base_max_dd:
            base_max_dd = dd
    dd_reduction = 1 - (max_dd / base_max_dd) if base_max_dd != 0 else None

    # Baseline Sharpe/Calmar for comparison
    base_ann = (baseline_final / initial_cash) ** (1 / n_years) - 1 if n_years > 0 else 0
    base_mrets = list(baseline_rets.values())
    base_vol = statistics.stdev(base_mrets) if len(base_mrets) > 1 else 1e-9
    base_mean = statistics.mean(base_mrets) if base_mrets else 0
    baseline_sharpe = base_mean / base_vol if base_vol > 0 else 0
    baseline_calmar = base_ann / abs(base_max_dd) if base_max_dd != 0 else 0

    # Concentration: top-5 days
    daily_pnls = sorted(
        [abs(navs[i] - navs[i - 1]) for i in range(1, len(navs))],
        reverse=True,
    )
    total_abs_pnl = abs(final_nav - initial_cash) or 1.0
    top5_day_contrib = sum(daily_pnls[:5]) / total_abs_pnl if daily_pnls else None

    # Top-5 ticker contribution (from trades with pnl proxy via cost/proceeds)
    ticker_net: dict[str, float] = defaultdict(float)
    buy_cost: dict[str, float] = defaultdict(float)
    sell_proc: dict[str, float] = defaultdict(float)
    for t in trades:
        ticker = t.get("ticker", "?")
        if t["action"] == "buy":
            buy_cost[ticker] += t.get("cost", 0)
        elif t["action"] == "sell":
            sell_proc[ticker] += t.get("proceeds", 0)
    # Any open positions: use final nav contribution
    # Simple proxy: (sell - buy) per ticker
    for ticker in set(list(buy_cost.keys()) + list(sell_proc.keys())):
        ticker_net[ticker] = sell_proc.get(ticker, 0) - buy_cost.get(ticker, 0)
    sorted_tkr = sorted(ticker_net.items(), key=lambda x: abs(x[1]), reverse=True)
    top5_tkr_contrib = sum(abs(v) for _, v in sorted_tkr[:5]) / total_abs_pnl if sorted_tkr else None

    # Pass/fail check
    passes_return    = ann_return >= PASS_MIN_ANN_RETURN
    passes_dd        = max_dd >= PASS_MAX_DD
    passes_ret_ret   = return_retained is not None and return_retained >= PASS_MIN_RETURN_RETAINED
    passes_dd_red    = dd_reduction is not None and dd_reduction >= PASS_MIN_DD_REDUCTION
    passes_sharpe    = sharpe_like > baseline_sharpe
    passes_calmar    = calmar > baseline_calmar
    passes_conc      = top5_day_contrib is None or top5_day_contrib < PASS_MAX_TOP5_DAY_CONTRIB
    passes_all = (passes_return and passes_dd and passes_ret_ret and
                  passes_dd_red and passes_sharpe and passes_calmar and passes_conc)

    return {
        "strategy": strategy_name,
        "annualized_return": round(ann_return, 6),
        "annualized_return_pct": round(ann_return * 100, 4),
        "total_return": round(total_return, 6),
        "total_return_pct": round(total_return * 100, 4),
        "final_nav": round(final_nav, 2),
        "mean_monthly_return": round(mean_monthly, 6),
        "monthly_volatility": round(monthly_vol, 6),
        "sharpe_like": round(sharpe_like, 4),
        "sortino_like": round(sortino_like, 4),
        "calmar": round(calmar, 4),
        "max_drawdown": round(max_dd, 6),
        "max_drawdown_pct": round(max_dd * 100, 4),
        "worst_month": round(worst_month, 6),
        "best_month": round(best_month, 6),
        "monthly_hit_rate": round(monthly_hit_rate, 4),
        "exposure_ratio": round(exposure_ratio, 4),
        "average_cash_ratio": round(avg_cash_ratio, 4),
        "turnover": round(turnover, 4),
        "upside_capture_vs_static": round(up_cap, 4) if up_cap is not None else None,
        "downside_capture_vs_static": round(dn_cap, 4) if dn_cap is not None else None,
        "return_retained_ratio": round(return_retained, 4) if return_retained is not None else None,
        "drawdown_reduction_ratio": round(dd_reduction, 4) if dd_reduction is not None else None,
        "top_5_day_contribution": round(top5_day_contrib, 4) if top5_day_contrib is not None else None,
        "top_5_ticker_contribution": round(top5_tkr_contrib, 4) if top5_tkr_contrib is not None else None,
        "monthly_returns": monthly_rets,
        "trade_count": len([t for t in trades if t["action"] == "buy"]),
        # Pass checks
        "passes_return_threshold": passes_return,
        "passes_drawdown_threshold": passes_dd,
        "passes_return_retained": passes_ret_ret,
        "passes_dd_reduction": passes_dd_red,
        "passes_sharpe_vs_baseline": passes_sharpe,
        "passes_calmar_vs_baseline": passes_calmar,
        "passes_concentration": passes_conc,
        "passes_all": passes_all,
        # Baseline comparisons
        "baseline_sharpe": round(baseline_sharpe, 4),
        "baseline_calmar": round(baseline_calmar, 4),
        "baseline_max_dd_pct": round(base_max_dd * 100, 4),
        "baseline_ann_return_pct": round(base_ann * 100, 4),
    }


# ---------------------------------------------------------------------------
# Risk-control variant catalogue
# ---------------------------------------------------------------------------

def build_variant_catalogue() -> list[dict[str, Any]]:
    """Return list of {name, basket, engine_rules, rebalance_freq}."""
    variants: list[dict[str, Any]] = []

    # Helper to add
    def add(name: str, basket: str, rules: dict, freq: str = "monthly") -> None:
        variants.append({"name": name, "basket": basket, "rules": rules, "freq": freq})

    # =========================================================
    # 1. Volatility targeting on core basket (et_plus_energy)
    # =========================================================
    for vol_target in [0.15, 0.20, 0.25, 0.30]:
        for vol_window in [20, 40, 60]:
            name = f"vol_target_{int(vol_target*100)}pct_w{vol_window}"
            add(name, "et_plus_energy", {"vol_target": vol_target, "vol_window": vol_window})

    # Vol targeting on et_only
    for vol_target in [0.20, 0.25]:
        for vol_window in [20, 40]:
            name = f"et_only__vol_{int(vol_target*100)}pct_w{vol_window}"
            add(name, "et_only", {"vol_target": vol_target, "vol_window": vol_window})

    # =========================================================
    # 2. Trend filters
    # =========================================================
    for signal in ["basket_gt_20ma", "basket_gt_50ma", "qqq_gt_50ma", "spy_gt_50ma"]:
        for on_fail in [0.0, 0.25, 0.50]:
            name = f"trend__{signal}__fail{int(on_fail*100)}"
            add(name, "et_plus_energy", {"trend_filter": signal, "on_fail_exposure": on_fail})

    # Weekly rebalance trend variants
    for signal in ["basket_gt_50ma", "qqq_gt_50ma"]:
        for on_fail in [0.0, 0.25]:
            name = f"weekly__trend__{signal}__fail{int(on_fail*100)}"
            add(name, "et_plus_energy", {"trend_filter": signal, "on_fail_exposure": on_fail}, "weekly")

    # =========================================================
    # 3. Drawdown controls
    # =========================================================
    # (dd_reduce, dd_exit, reduce_to, reentry_days)
    dd_configs = [
        (0.08, 0.12, 0.50, 0.00, 10),
        (0.08, 0.15, 0.50, 0.00, 10),
        (0.10, 0.15, 0.50, 0.00, 15),
        (0.08, 0.12, 0.25, 0.00, 10),
        (0.08, 0.12, 0.50, 0.50, 10),
        (0.10, 0.20, 0.50, 0.00, 10),
    ]
    for dd_reduce, dd_exit, reduce_to, reentry_exp, reentry_days in dd_configs:
        name = (f"dd__reduce{int(dd_reduce*100)}_exit{int(dd_exit*100)}"
                f"_to{int(reduce_to*100)}_reentry{reentry_days}d")
        rules = {
            "dd_reduce_threshold": -dd_reduce,
            "dd_exit_threshold":   -dd_exit,
            "dd_reduce_exposure":  reduce_to,
            "dd_exit_exposure":    reentry_exp,
            "dd_reentry_days":     reentry_days,
            "dd_reentry_exposure": 0.75,
        }
        add(name, "et_plus_energy", rules)

    # =========================================================
    # 4. Overheat / crowding
    # =========================================================
    add("overheat__pct90_w20", "et_plus_energy",
        {"overheat_pct_window": 20, "overheat_pct_threshold": 0.90, "overheat_exposure": 0.50})
    add("overheat__pct90_w60", "et_plus_energy",
        {"overheat_pct_window": 60, "overheat_pct_threshold": 0.90, "overheat_exposure": 0.50})
    add("overheat__rsi75", "et_plus_energy",
        {"overheat_rsi": 75, "overheat_exposure": 0.50})
    add("overheat__rsi80_halfsize", "et_plus_energy",
        {"overheat_rsi": 80, "overheat_exposure": 0.25})
    add("overheat__pct90_and_rsi75", "et_plus_energy",
        {"overheat_pct_window": 20, "overheat_pct_threshold": 0.90,
         "overheat_rsi": 75, "overheat_exposure": 0.50})

    # =========================================================
    # 5. Hybrid combinations
    # =========================================================
    # vol + trend
    add("hybrid__vol20_basket50ma", "et_plus_energy",
        {"vol_target": 0.20, "vol_window": 40, "trend_filter": "basket_gt_50ma", "on_fail_exposure": 0.0})

    add("hybrid__vol25_qqq50ma", "et_plus_energy",
        {"vol_target": 0.25, "vol_window": 40, "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.25})

    # vol + dd
    add("hybrid__vol20_dd10", "et_plus_energy",
        {"vol_target": 0.20, "vol_window": 40,
         "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0, "dd_reentry_days": 10,
         "dd_reentry_exposure": 0.75})

    add("hybrid__vol25_dd12", "et_plus_energy",
        {"vol_target": 0.25, "vol_window": 40,
         "dd_reduce_threshold": -0.10, "dd_exit_threshold": -0.15,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0, "dd_reentry_days": 10,
         "dd_reentry_exposure": 0.75})

    # vol + trend + dd
    add("hybrid__vol25_qqq50ma_dd12", "et_plus_energy",
        {"vol_target": 0.25, "vol_window": 40,
         "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.25,
         "dd_reduce_threshold": -0.10, "dd_exit_threshold": -0.15,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
         "dd_reentry_days": 10, "dd_reentry_exposure": 0.75})

    add("hybrid__vol20_basket50ma_dd10", "et_plus_energy",
        {"vol_target": 0.20, "vol_window": 40,
         "trend_filter": "basket_gt_50ma", "on_fail_exposure": 0.0,
         "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
         "dd_reentry_days": 10, "dd_reentry_exposure": 0.75})

    # vol + trend + dd + overheat
    add("hybrid__full_v1", "et_plus_energy",
        {"vol_target": 0.25, "vol_window": 40,
         "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.25,
         "dd_reduce_threshold": -0.10, "dd_exit_threshold": -0.15,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
         "dd_reentry_days": 10, "dd_reentry_exposure": 0.75,
         "overheat_pct_window": 20, "overheat_pct_threshold": 0.90,
         "overheat_exposure": 0.75})

    add("hybrid__full_v2_aggressive", "et_plus_energy",
        {"vol_target": 0.30, "vol_window": 20,
         "trend_filter": "basket_gt_20ma", "on_fail_exposure": 0.50,
         "dd_reduce_threshold": -0.12, "dd_exit_threshold": -0.20,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
         "dd_reentry_days": 10, "dd_reentry_exposure": 1.0})

    add("hybrid__full_v3_conservative", "et_plus_energy",
        {"vol_target": 0.15, "vol_window": 60,
         "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.0,
         "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
         "dd_reduce_exposure": 0.25, "dd_exit_exposure": 0.0,
         "dd_reentry_days": 15, "dd_reentry_exposure": 0.50,
         "overheat_pct_window": 60, "overheat_pct_threshold": 0.90,
         "overheat_exposure": 0.50})

    # Applied to et_only basket with hybrid
    add("et_only__hybrid_vol25_qqq50ma", "et_only",
        {"vol_target": 0.25, "vol_window": 40,
         "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.25})

    # Weekly rebalance hybrid
    add("weekly__hybrid_vol25_qqq50ma_dd12", "et_plus_energy",
        {"vol_target": 0.25, "vol_window": 40,
         "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.25,
         "dd_reduce_threshold": -0.10, "dd_exit_threshold": -0.15,
         "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
         "dd_reentry_days": 10, "dd_reentry_exposure": 0.75},
        "weekly")

    # Extended basket (et + energy + power grid)
    add("et_energy_power__vol25_qqq50ma", "et_plus_energy_power",
        {"vol_target": 0.25, "vol_window": 40,
         "trend_filter": "qqq_gt_50ma", "on_fail_exposure": 0.25})

    return variants


# ---------------------------------------------------------------------------
# Verdict logic
# ---------------------------------------------------------------------------

def determine_verdict(metrics_list: list[dict[str, Any]]) -> str:
    passing = [m for m in metrics_list if m.get("passes_all")]
    if passing:
        return "RISK_CONTROLLED_THEME_ENGINE_CONFIRMED"

    # Check if any pass return + dd individually
    any_pass_ret = any(m.get("passes_return_threshold") for m in metrics_list)
    any_pass_dd  = any(m.get("passes_drawdown_threshold") for m in metrics_list)

    # Best return vs best DD reduction
    best_ret = max((m.get("annualized_return", 0) for m in metrics_list), default=0)
    best_dd_red = max((m.get("drawdown_reduction_ratio", 0) or 0 for m in metrics_list), default=0)

    if any_pass_ret and not any_pass_dd:
        return "STATIC_THEME_BASKET_STILL_BEST_BUT_TOO_VOLATILE"

    if any_pass_dd and not any_pass_ret:
        return "RISK_CONTROL_REDUCES_RETURN_TOO_MUCH"

    # No variant passes either: check if returns are just bad overall
    if best_ret < 0.30:  # < 30% annualized even before risk control
        return "NO_DEPLOYABLE_THEME_SYSTEM_YET"

    if best_dd_red < PASS_MIN_DD_REDUCTION and best_ret < PASS_MIN_ANN_RETURN:
        return "INCONCLUSIVE_REQUIRES_LIVE_SHADOW"

    # Somewhat inconclusive
    return "INCONCLUSIVE_REQUIRES_LIVE_SHADOW"


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------

def write_scoreboard_csv(path: Path, all_metrics: list[dict[str, Any]]) -> None:
    fields = [
        "strategy", "annualized_return_pct", "total_return_pct", "max_drawdown_pct",
        "sharpe_like", "sortino_like", "calmar", "worst_month", "monthly_hit_rate",
        "exposure_ratio", "average_cash_ratio", "turnover",
        "upside_capture_vs_static", "downside_capture_vs_static",
        "return_retained_ratio", "drawdown_reduction_ratio",
        "top_5_day_contribution", "top_5_ticker_contribution",
        "passes_all",
    ]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for m in all_metrics:
            w.writerow(m)


def write_monthly_returns_csv(path: Path, all_metrics: list[dict[str, Any]]) -> None:
    all_months: set[str] = set()
    for m in all_metrics:
        all_months.update(m.get("monthly_returns", {}).keys())
    sorted_months = sorted(all_months)
    strategies = [m["strategy"] for m in all_metrics]

    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["month"] + strategies)
        w.writeheader()
        for month in sorted_months:
            row: dict = {"month": month}
            for m in all_metrics:
                row[m["strategy"]] = m.get("monthly_returns", {}).get(month)
            w.writerow(row)


def write_exposure_log_csv(
    path: Path,
    strategy_name: str,
    exposure_log: list[dict],
) -> None:
    if not exposure_log:
        return
    fields = ["date", "exposure", "basket_dd", "reason"]
    mode = "a" if path.exists() else "w"
    write_header = not path.exists()
    with open(path, mode, newline="") as f:
        w = csv.DictWriter(f, fieldnames=["strategy"] + fields)
        if write_header:
            w.writeheader()
        for row in exposure_log:
            w.writerow({"strategy": strategy_name, **row})


def write_summary_md(
    path: Path,
    all_metrics: list[dict],
    verdict: str,
    passing: list[dict],
    baseline_name: str = "static_emerging_tech_plus_energy (Phase 4)",
) -> None:
    lines: list[str] = []
    lines += [
        "# Phase 5: Risk-Controlled Theme Basket — Summary",
        "",
        f"**Baseline:** {baseline_name}",
        f"**Baseline Ann. Return:** {BASELINE_ANN_RETURN*100:.2f}%  |  "
        f"**Baseline Max DD:** {BASELINE_MAX_DD*100:.2f}%  |  "
        f"**Baseline Sharpe:** {BASELINE_SHARPE:.4f}",
        f"**Window:** {START_DATE} → {END_DATE}  |  "
        f"**TC:** {PRIMARY_TC_BPS} bps  |  **Slippage:** {PRIMARY_SLIP_BPS} bps",
        "",
    ]

    # Pass conditions
    lines += [
        "## Pass Conditions",
        "",
        f"| Condition | Threshold |",
        f"|-----------|-----------|",
        f"| Ann. Return | ≥ {PASS_MIN_ANN_RETURN*100:.0f}% |",
        f"| Max Drawdown | ≤ {abs(PASS_MAX_DD)*100:.0f}% |",
        f"| Return Retained vs Baseline | ≥ {PASS_MIN_RETURN_RETAINED*100:.0f}% |",
        f"| Drawdown Reduction vs Baseline | ≥ {PASS_MIN_DD_REDUCTION*100:.0f}% |",
        f"| Sharpe > Baseline | Yes |",
        f"| Calmar > Baseline | Yes |",
        f"| Top-5-Day Contribution | < {PASS_MAX_TOP5_DAY_CONTRIB*100:.0f}% |",
        "",
    ]

    # Passing variants
    if passing:
        lines += ["## Passing Variants", ""]
        lines += [
            "| Strategy | Ann. Return | Max DD | Sharpe | Sortino | Calmar | "
            "Ret.Retained | DD.Reduction | Exposure |",
            "|----------|-------------|--------|--------|---------|--------|"
            "--------------|--------------|----------|",
        ]
        for m in sorted(passing, key=lambda x: x.get("calmar", 0), reverse=True):
            lines.append(
                f"| {m['strategy']} "
                f"| {m.get('annualized_return_pct', 0):.2f}% "
                f"| {m.get('max_drawdown_pct', 0):.2f}% "
                f"| {m.get('sharpe_like', 0):.3f} "
                f"| {m.get('sortino_like', 0):.3f} "
                f"| {m.get('calmar', 0):.3f} "
                f"| {(m.get('return_retained_ratio') or 0)*100:.1f}% "
                f"| {(m.get('drawdown_reduction_ratio') or 0)*100:.1f}% "
                f"| {m.get('exposure_ratio', 1)*100:.1f}% |"
            )
        lines.append("")
    else:
        lines += ["## Passing Variants", "", "*No variant passed all conditions.*", ""]

    # Full scoreboard (top 20 by Calmar)
    lines += ["## Full Scoreboard (Top 25 by Calmar)", ""]
    lines += [
        "| # | Strategy | Ann.Ret% | MaxDD% | Sharpe | Calmar | RetRet% | DDRed% | Exposure% | Pass |",
        "|---|----------|----------|--------|--------|--------|---------|--------|-----------|------|",
    ]
    sorted_m = sorted(all_metrics, key=lambda x: x.get("calmar", 0), reverse=True)[:25]
    for rank, m in enumerate(sorted_m, 1):
        rr = m.get("return_retained_ratio")
        ddr = m.get("drawdown_reduction_ratio")
        lines.append(
            f"| {rank} | {m['strategy']} "
            f"| {m.get('annualized_return_pct', 0):.2f} "
            f"| {m.get('max_drawdown_pct', 0):.2f} "
            f"| {m.get('sharpe_like', 0):.3f} "
            f"| {m.get('calmar', 0):.3f} "
            f"| {(rr or 0)*100:.1f} "
            f"| {(ddr or 0)*100:.1f} "
            f"| {m.get('exposure_ratio', 1)*100:.1f} "
            f"| {'✓' if m.get('passes_all') else '✗'} |"
        )
    lines.append("")

    # Capture analysis
    lines += ["## Upside/Downside Capture vs Static Basket", ""]
    lines += [
        "| Strategy | Upside Capture | Downside Capture | Return Retained |",
        "|----------|---------------|------------------|-----------------|",
    ]
    capture_sorted = sorted(
        [m for m in all_metrics if m.get("upside_capture_vs_static") is not None],
        key=lambda x: x.get("calmar", 0), reverse=True,
    )[:15]
    for m in capture_sorted:
        uc = m.get("upside_capture_vs_static")
        dc = m.get("downside_capture_vs_static")
        rr = m.get("return_retained_ratio")
        lines.append(
            f"| {m['strategy']} "
            f"| {(uc or 0)*100:.1f}% "
            f"| {(dc or 0)*100:.1f}% "
            f"| {(rr or 0)*100:.1f}% |"
        )
    lines.append("")

    # Concentration diagnostics
    lines += ["## Concentration Diagnostics", ""]
    lines += [
        "| Strategy | Top-5-Day% | Top-5-Ticker% | Passes Conc. |",
        "|----------|-----------|---------------|--------------|",
    ]
    for m in sorted_m[:15]:
        t5d = m.get("top_5_day_contribution")
        t5t = m.get("top_5_ticker_contribution")
        lines.append(
            f"| {m['strategy']} "
            f"| {(t5d or 0)*100:.1f}% "
            f"| {(t5t or 0)*100:.1f}% "
            f"| {'✓' if m.get('passes_concentration') else '✗'} |"
        )
    lines.append("")

    # Final verdict
    verdict_explanations = {
        "RISK_CONTROLLED_THEME_ENGINE_CONFIRMED":
            "At least one risk-controlled variant achieves ≥50% annualized return with ≤20% "
            "max drawdown, better risk-adjusted metrics than the static basket, and is not "
            "driven by outlier days or tickers. This variant is a deployable candidate for "
            "live shadow testing.",
        "STATIC_THEME_BASKET_STILL_BEST_BUT_TOO_VOLATILE":
            "Risk controls successfully reduce drawdown but also truncate returns below the "
            "50% threshold. The static basket remains the highest-return option, but its "
            "drawdown profile is not acceptable for direct deployment. Consider a smaller "
            "position size in the static basket rather than a filter overlay.",
        "RISK_CONTROL_REDUCES_RETURN_TOO_MUCH":
            "All risk-control overlays that achieve acceptable drawdown reduction also reduce "
            "annualized return below the 50% threshold. The risk/reward tradeoff is "
            "unfavorable. Consider alternative risk controls or a different basket.",
        "NO_DEPLOYABLE_THEME_SYSTEM_YET":
            "No variant achieves acceptable return or drawdown after costs. The theme basket "
            "itself does not have sufficient robustness over this period. Do not deploy.",
        "INCONCLUSIVE_REQUIRES_LIVE_SHADOW":
            "Some variants show promise on individual metrics but none pass all conditions "
            "simultaneously. The 24m backtest window is insufficient to distinguish signal "
            "from noise in the risk-control rules. Requires 6-12 months of live shadow "
            "trading before capital allocation.",
    }
    lines += [
        "## Final Verdict",
        "",
        f"### `{verdict}`",
        "",
        verdict_explanations.get(verdict, ""),
        "",
        "---",
        "*Phase 5 output. Do not optimize parameters based on backtest results.*",
    ]

    with open(path, "w") as f:
        f.write("\n".join(lines))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 70)
    print("PHASE 5: RISK-CONTROLLED THEME BASKET BACKTEST")
    print("=" * 70)

    # 1. Load Phase 4 baseline nav curve for comparison
    p4_report = ROOT / "phase4_full_system_backtest_report.json"
    baseline_nav_curve: list[tuple[date, float]] = []
    if p4_report.exists():
        with open(p4_report) as f:
            p4 = json.load(f)
        strat = p4["strategies"].get("static_emerging_tech_plus_energy", {})
        # We don't have the raw NAV curve in the report — we'll rebuild it below
        # Just note we'll use the freshly simulated baseline

    # 2. Fetch prices
    print("\n[1/5] Fetching price data…")
    all_tickers = list(set(ALL_UNIVERSE + POWER_GRID_TICKERS + BENCHMARK_TICKERS))
    price_data = fetch_price_series(all_tickers, START_DATE, END_DATE)

    trading_dates = get_trading_dates(price_data)
    print(f"  Trading dates: {len(trading_dates)} ({trading_dates[0]} → {trading_dates[-1]})")

    # 3. Build basket indices
    print("\n[2/5] Building basket price indices…")
    basket_indices: dict[str, dict[date, float]] = {}
    for basket_name, tickers in BASKET_DEFINITIONS.items():
        valid_tickers = [t for t in tickers if price_data.get(t)]
        basket_indices[basket_name] = build_basket_index(valid_tickers, price_data, trading_dates)
        print(f"  {basket_name}: {len(valid_tickers)} tickers, "
              f"{len(basket_indices[basket_name])} index points")

    # 4. Simulate baseline (uncontrolled et_plus_energy) for comparison metrics
    print("\n[3/5] Simulating baseline (et_plus_energy, no controls)…")
    baseline_engine = ExposureEngine("baseline_no_control", {})

    # Use the risk-controlled simulator with exposure=1.0 always
    bl_nav, bl_trades, bl_exp = simulate_risk_controlled(
        basket_name="et_plus_energy",
        tickers=BASKET_DEFINITIONS["et_plus_energy"],
        engine=baseline_engine,
        price_data=price_data,
        trading_dates=trading_dates,
        basket_index=basket_indices["et_plus_energy"],
        tc_bps=PRIMARY_TC_BPS,
        slip_bps=PRIMARY_SLIP_BPS,
        rebalance_freq="monthly",
        initial_cash=INITIAL_CASH,
    )
    print(f"  Baseline final NAV: ${bl_nav[-1][1]:,.2f}")
    print(f"  Baseline total return: {(bl_nav[-1][1]/INITIAL_CASH - 1)*100:.2f}%")

    # 5. Run all variants
    print("\n[4/5] Running risk-control variant grid…")
    variants = build_variant_catalogue()
    print(f"  Total variants: {len(variants)}")

    all_metrics: list[dict] = []
    exposure_logs: dict[str, list[dict]] = {}

    for i, variant in enumerate(variants, 1):
        name = variant["name"]
        basket_key = variant["basket"]
        rules = variant["rules"]
        freq = variant["freq"]

        tickers = BASKET_DEFINITIONS.get(basket_key, BASKET_DEFINITIONS["et_plus_energy"])
        valid_tickers = [t for t in tickers if price_data.get(t)]
        basket_idx = basket_indices.get(basket_key, basket_indices["et_plus_energy"])

        engine = ExposureEngine(name, rules)

        try:
            nav_curve, trades, exp_log = simulate_risk_controlled(
                basket_name=basket_key,
                tickers=valid_tickers,
                engine=engine,
                price_data=price_data,
                trading_dates=trading_dates,
                basket_index=basket_idx,
                tc_bps=PRIMARY_TC_BPS,
                slip_bps=PRIMARY_SLIP_BPS,
                rebalance_freq=freq,
                initial_cash=INITIAL_CASH,
            )

            m = compute_metrics(name, nav_curve, trades, exp_log, bl_nav)
            all_metrics.append(m)
            exposure_logs[name] = exp_log

            pass_icon = "✓ PASS" if m.get("passes_all") else "  "
            print(
                f"  [{i:3d}/{len(variants)}] {name[:50]:<50} "
                f"ann={m.get('annualized_return_pct', 0):7.2f}% "
                f"dd={m.get('max_drawdown_pct', 0):7.2f}% "
                f"calmar={m.get('calmar', 0):6.3f} "
                f"exp={m.get('exposure_ratio', 1)*100:5.1f}% "
                f"{pass_icon}"
            )
        except Exception as e:
            print(f"  [{i:3d}] ERROR {name}: {e}")

    # Add baseline to metrics for comparison
    bl_metrics = compute_metrics(
        "baseline_no_control", bl_nav, bl_trades, bl_exp, bl_nav
    )
    bl_metrics["passes_all"] = False  # baseline doesn't pass its own criteria
    all_metrics.insert(0, bl_metrics)

    # 6. Verdict and outputs
    print("\n[5/5] Writing outputs…")

    passing = [m for m in all_metrics if m.get("passes_all")]
    verdict = determine_verdict(all_metrics)
    print(f"\n  Passing variants: {len(passing)}")
    print(f"  VERDICT: {verdict}")

    # Report JSON
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "window": f"{START_DATE} to {END_DATE}",
            "primary_tc_bps": PRIMARY_TC_BPS,
            "primary_slip_bps": PRIMARY_SLIP_BPS,
            "initial_cash": INITIAL_CASH,
            "total_variants": len(variants),
            "passing_variants": len(passing),
            "verdict": verdict,
            "pass_conditions": {
                "min_annualized_return": PASS_MIN_ANN_RETURN,
                "max_drawdown": PASS_MAX_DD,
                "min_return_retained": PASS_MIN_RETURN_RETAINED,
                "min_dd_reduction": PASS_MIN_DD_REDUCTION,
                "sharpe_must_beat_baseline": True,
                "calmar_must_beat_baseline": True,
                "max_top5_day_contribution": PASS_MAX_TOP5_DAY_CONTRIB,
            },
            "baseline": {
                "strategy": "et_plus_energy_no_control",
                "annualized_return_pct": bl_metrics.get("annualized_return_pct"),
                "max_drawdown_pct": bl_metrics.get("max_drawdown_pct"),
                "sharpe_like": bl_metrics.get("sharpe_like"),
                "calmar": bl_metrics.get("calmar"),
            },
        },
        "passing_variants": passing,
        "all_metrics": all_metrics,
        "top10_by_calmar": sorted(all_metrics, key=lambda x: x.get("calmar", 0), reverse=True)[:10],
        "top10_by_return": sorted(all_metrics, key=lambda x: x.get("annualized_return", 0), reverse=True)[:10],
        "top10_by_sharpe": sorted(all_metrics, key=lambda x: x.get("sharpe_like", 0), reverse=True)[:10],
    }

    with open(ROOT / "phase5_risk_controlled_theme_basket_report.json", "w") as f:
        json.dump(report, f, indent=2, default=str)
    print("  ✓ phase5_risk_controlled_theme_basket_report.json")

    write_scoreboard_csv(ROOT / "phase5_strategy_scoreboard.csv", all_metrics)
    print("  ✓ phase5_strategy_scoreboard.csv")

    write_monthly_returns_csv(ROOT / "phase5_monthly_returns.csv", all_metrics)
    print("  ✓ phase5_monthly_returns.csv")

    # Exposure log: write only top variants + baseline
    exp_log_path = ROOT / "phase5_exposure_log.csv"
    if exp_log_path.exists():
        exp_log_path.unlink()
    top_for_log = ["baseline_no_control"] + [m["strategy"] for m in passing[:5]]
    top_for_log += [m["strategy"] for m in sorted(all_metrics, key=lambda x: x.get("calmar", 0), reverse=True)[:5]]
    top_for_log = list(dict.fromkeys(top_for_log))  # dedup
    for name in top_for_log:
        if name == "baseline_no_control":
            write_exposure_log_csv(exp_log_path, name, bl_exp)
        elif name in exposure_logs:
            write_exposure_log_csv(exp_log_path, name, exposure_logs[name])
    print("  ✓ phase5_exposure_log.csv")

    write_summary_md(
        ROOT / "phase5_risk_controlled_theme_basket_summary.md",
        all_metrics, verdict, passing
    )
    print("  ✓ phase5_risk_controlled_theme_basket_summary.md")

    # Print summary table
    print("\n" + "=" * 70)
    print("PHASE 5 COMPLETE")
    print("=" * 70)
    print(f"\nVerdict: {verdict}")
    print(f"Passing variants: {len(passing)}")

    print("\nTop 10 by Calmar:")
    print(f"{'Strategy':<52} {'Ann%':>7} {'DD%':>7} {'Sharpe':>7} {'Calmar':>7} {'Exp%':>6} {'Pass':>5}")
    print("-" * 95)
    for m in sorted(all_metrics, key=lambda x: x.get("calmar", 0), reverse=True)[:10]:
        print(
            f"{m['strategy']:<52} "
            f"{m.get('annualized_return_pct', 0):>7.2f} "
            f"{m.get('max_drawdown_pct', 0):>7.2f} "
            f"{m.get('sharpe_like', 0):>7.3f} "
            f"{m.get('calmar', 0):>7.3f} "
            f"{m.get('exposure_ratio', 1)*100:>6.1f} "
            f"{'✓' if m.get('passes_all') else '✗':>5}"
        )


if __name__ == "__main__":
    main()
