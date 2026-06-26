#!/usr/bin/env python3
"""Phase 4 Full-System Portfolio Backtest.

Objective: Economic reality check — compare all major strategy variants against
each other and benchmarks across the full 24m replay window.

Strategies:
  1. original_agent_system        — from full_agent_replay_24m.json
  2. static_emerging_tech         — equal-weight AI/tech basket, monthly rebalance
  3. static_energy                — OKLO-only basket, monthly rebalance
  4. static_emerging_tech_plus_energy — union basket, monthly rebalance
  5. macro_adjusted_theme_score_top1  — top theme by trailing 3m momentum, monthly rotate
  6. macro_adjusted_theme_score_top2  — top 2 themes by trailing momentum
  7. equal_weight_all_theme_baskets   — equal weight all universe tickers, monthly
  8. QQQ                          — buy-and-hold QQQ
  9. SPY                          — buy-and-hold SPY
 10. cash                         — no-trade, 0% return

Transaction cost: 5, 10, 25 bps scenarios (one-way per trade leg).
Slippage:        5, 10, 25 bps scenarios (applied to each entry/exit).
Primary scenario for summary: tc=10bps, slip=10bps.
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
# Theme classification for the 24m universe
# ---------------------------------------------------------------------------

THEME_BASKETS: dict[str, list[str]] = {
    "AI_Infrastructure":    ["NVDA", "AMD", "AVGO", "CRDO", "SMCI", "ALAB", "VRT"],
    "BigTech":              ["MSFT", "GOOGL", "AAPL", "AMZN", "META"],
    "Growth_Tech":          ["TSLA", "PLTR", "APP", "RBRK", "NU"],
    "Health_Biotech":       ["HIMS"],
    "Energy_Nuclear":       ["OKLO"],
    "Quantum":              ["IONQ", "RGTI", "QBTS"],
    "Space_Defense":        ["RKLB", "ASTS"],
}

TICKER_TO_THEMES: dict[str, list[str]] = {}
for _theme, _tickers in THEME_BASKETS.items():
    for _t in _tickers:
        TICKER_TO_THEMES.setdefault(_t, []).append(_theme)

EMERGING_TECH_TICKERS: list[str] = [
    "NVDA", "AMD", "AVGO", "CRDO", "SMCI", "ALAB", "VRT",
    "MSFT", "GOOGL", "AAPL", "AMZN", "META",
    "TSLA", "PLTR", "APP", "RBRK", "NU", "HIMS",
    "IONQ", "RGTI", "QBTS", "RKLB", "ASTS",
]
ENERGY_TICKERS: list[str] = ["OKLO"]
ALL_UNIVERSE: list[str] = EMERGING_TECH_TICKERS + [t for t in ENERGY_TICKERS if t not in EMERGING_TECH_TICKERS]

BENCHMARK_TICKERS: list[str] = ["QQQ", "SPY"]

START_DATE = date(2024, 6, 6)
END_DATE = date(2026, 6, 5)
INITIAL_CASH = 100_000.0

PRIMARY_TC_BPS = 10
PRIMARY_SLIP_BPS = 10
TC_SCENARIOS = [5, 10, 25]
SLIP_SCENARIOS = [5, 10, 25]


# ---------------------------------------------------------------------------
# Price fetching via yfinance (same PriceService the rest of the project uses)
# ---------------------------------------------------------------------------

def fetch_price_series(tickers: list[str], start: date, end: date) -> dict[str, dict[date, float]]:
    """Return {ticker: {date: close_price}} using yfinance."""
    try:
        import yfinance as yf  # type: ignore[import-untyped]
    except ImportError:
        raise RuntimeError("yfinance required. Install with `pip install yfinance`.")

    all_tickers = list(set(tickers))
    warmup_start = start - timedelta(days=100)
    result: dict[str, dict[date, float]] = {}

    print(f"  Fetching prices for {len(all_tickers)} tickers ({warmup_start} → {end})…")
    data = yf.download(
        all_tickers,
        start=warmup_start.isoformat(),
        end=(end + timedelta(days=1)).isoformat(),
        auto_adjust=True,
        progress=False,
    )

    if data.empty:
        raise RuntimeError("yfinance returned empty data")

    closes = data["Close"] if "Close" in data.columns else data
    for ticker in all_tickers:
        if ticker in closes.columns:
            series = closes[ticker].dropna()
            result[ticker] = {
                d.date(): float(p)
                for d, p in series.items()
                if p and not math.isnan(float(p))
            }
        elif len(all_tickers) == 1:
            series = closes.dropna()
            result[ticker] = {
                d.date(): float(p)
                for d, p in series.items()
                if p and not math.isnan(float(p))
            }

    print(f"  Fetched {len(result)} tickers with data.")
    return result


def get_trading_dates(price_data: dict[str, dict[date, float]]) -> list[date]:
    """Return sorted list of dates that appear in QQQ price data."""
    ref = price_data.get("QQQ") or price_data.get("SPY") or {}
    return sorted(d for d in ref if START_DATE <= d <= END_DATE)


def get_price_on_or_after(series: dict[date, float], d: date) -> tuple[date, float] | None:
    """Find the first available price on or after d."""
    for delta in range(5):
        target = d + timedelta(days=delta)
        if target in series:
            return target, series[target]
    return None


def get_price_on_or_before(series: dict[date, float], d: date) -> tuple[date, float] | None:
    """Find the most recent available price on or before d."""
    for delta in range(5):
        target = d - timedelta(days=delta)
        if target in series:
            return target, series[target]
    return None


# ---------------------------------------------------------------------------
# Cost model
# ---------------------------------------------------------------------------

def apply_costs(price: float, tc_bps: int, slip_bps: int, is_buy: bool) -> float:
    """Return the effective execution price after tc + slippage."""
    total_bps = (tc_bps + slip_bps) / 10000.0
    if is_buy:
        return price * (1 + total_bps)
    return price * (1 - total_bps)


# ---------------------------------------------------------------------------
# Portfolio simulator for static basket strategies
# ---------------------------------------------------------------------------

class PortfolioSimulator:
    """Equal-weight, monthly-rebalance portfolio simulator."""

    def __init__(
        self,
        tickers: list[str],
        price_data: dict[str, dict[date, float]],
        trading_dates: list[date],
        tc_bps: int = 10,
        slip_bps: int = 10,
        rebalance_freq: str = "monthly",
        initial_cash: float = INITIAL_CASH,
    ) -> None:
        self.tickers = tickers
        self.prices = price_data
        self.trading_dates = trading_dates
        self.tc_bps = tc_bps
        self.slip_bps = slip_bps
        self.rebalance_freq = rebalance_freq
        self.cash = initial_cash
        self.initial_cash = initial_cash
        self.positions: dict[str, float] = {}  # ticker -> shares
        self.nav_curve: list[tuple[date, float]] = []
        self.trades: list[dict[str, Any]] = []

    def _rebalance_month(self, d: date) -> int:
        return d.year * 100 + d.month

    def _should_rebalance(self, i: int) -> bool:
        if i == 0:
            return True
        if self.rebalance_freq == "weekly":
            prev = self.trading_dates[i - 1]
            cur = self.trading_dates[i]
            return cur.isocalendar()[1] != prev.isocalendar()[1]
        # monthly
        prev = self.trading_dates[i - 1]
        cur = self.trading_dates[i]
        return self._rebalance_month(cur) != self._rebalance_month(prev)

    def _nav(self, d: date) -> float:
        val = self.cash
        for ticker, shares in self.positions.items():
            p = self.prices.get(ticker, {}).get(d)
            if p and shares > 0:
                val += shares * p
        return val

    def _get_valid_tickers(self, d: date, target_tickers: list[str]) -> list[str]:
        return [t for t in target_tickers if self.prices.get(t, {}).get(d)]

    def _liquidate_all(self, d: date) -> None:
        for ticker, shares in list(self.positions.items()):
            if shares <= 0:
                continue
            p = self.prices.get(ticker, {}).get(d)
            if p is None:
                # can't sell today, mark at last known price
                for delta in range(5):
                    pp = self.prices.get(ticker, {}).get(d - timedelta(days=delta))
                    if pp:
                        p = pp
                        break
            if p:
                eff_price = apply_costs(p, self.tc_bps, self.slip_bps, is_buy=False)
                proceeds = shares * eff_price
                self.cash += proceeds
                self.trades.append({
                    "date": d.isoformat(),
                    "ticker": ticker,
                    "action": "sell",
                    "shares": shares,
                    "price": p,
                    "eff_price": eff_price,
                    "proceeds": proceeds,
                })
        self.positions = {}

    def run(self, target_tickers_by_date: dict[date, list[str]] | None = None) -> None:
        """Run the simulation. target_tickers_by_date allows dynamic basket changes."""
        current_tickers = self.tickers[:]

        for i, d in enumerate(self.trading_dates):
            # Update target tickers if dynamic
            if target_tickers_by_date and d in target_tickers_by_date:
                current_tickers = target_tickers_by_date[d]

            if self._should_rebalance(i):
                nav = self._nav(d)
                valid = self._get_valid_tickers(d, current_tickers)
                if not valid:
                    self.nav_curve.append((d, nav))
                    continue

                # Liquidate existing positions
                self._liquidate_all(d)

                # Recompute nav after liquidation
                nav = self.cash
                per_ticker = nav / len(valid)

                # Buy equal weight
                for ticker in valid:
                    p = self.prices[ticker][d]
                    eff_price = apply_costs(p, self.tc_bps, self.slip_bps, is_buy=True)
                    shares = per_ticker / eff_price
                    cost = shares * eff_price
                    if cost <= self.cash:
                        self.cash -= cost
                        self.positions[ticker] = self.positions.get(ticker, 0) + shares
                        self.trades.append({
                            "date": d.isoformat(),
                            "ticker": ticker,
                            "action": "buy",
                            "shares": shares,
                            "price": p,
                            "eff_price": eff_price,
                            "cost": cost,
                        })

            self.nav_curve.append((d, self._nav(d)))

    def get_daily_returns(self) -> list[tuple[date, float]]:
        returns = []
        for i in range(1, len(self.nav_curve)):
            prev_nav = self.nav_curve[i - 1][1]
            cur_nav = self.nav_curve[i][1]
            r = (cur_nav / prev_nav - 1) if prev_nav > 0 else 0.0
            returns.append((self.nav_curve[i][0], r))
        return returns


# ---------------------------------------------------------------------------
# Macro-adjusted theme selector
# ---------------------------------------------------------------------------

def compute_theme_momentum(
    theme_baskets: dict[str, list[str]],
    price_data: dict[str, dict[date, float]],
    as_of: date,
    lookback_days: int = 63,  # ~3 months
) -> dict[str, float]:
    """Return theme -> trailing momentum score (equal-weight avg of ticker returns)."""
    scores: dict[str, float] = {}
    start = as_of - timedelta(days=lookback_days)
    for theme, tickers in theme_baskets.items():
        rets = []
        for t in tickers:
            series = price_data.get(t, {})
            p_start = get_price_on_or_after(series, start)
            p_end = get_price_on_or_before(series, as_of)
            if p_start and p_end and p_start[1] > 0:
                rets.append(p_end[1] / p_start[1] - 1)
        scores[theme] = statistics.mean(rets) if rets else 0.0
    return scores


def build_macro_adjusted_target(
    n_top: int,
    price_data: dict[str, dict[date, float]],
    rebalance_dates: list[date],
    theme_baskets: dict[str, list[str]],
) -> dict[date, list[str]]:
    """Return {rebalance_date: [tickers]} for top-N theme basket strategy."""
    target: dict[date, list[str]] = {}
    for d in rebalance_dates:
        scores = compute_theme_momentum(theme_baskets, price_data, d)
        top_themes = sorted(scores, key=lambda x: scores[x], reverse=True)[:n_top]
        tickers: list[str] = []
        for theme in top_themes:
            tickers.extend(theme_baskets[theme])
        target[d] = list(dict.fromkeys(tickers))  # dedup, preserve order
    return target


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------

def compute_metrics(
    nav_curve: list[tuple[date, float]],
    trades: list[dict[str, Any]],
    initial_cash: float = INITIAL_CASH,
) -> dict[str, Any]:
    if not nav_curve:
        return {}

    daily_rets = []
    for i in range(1, len(nav_curve)):
        prev = nav_curve[i - 1][1]
        cur = nav_curve[i][1]
        r = (cur / prev - 1) if prev > 0 else 0.0
        daily_rets.append((nav_curve[i][0], r))

    # Monthly returns
    monthly_rets: dict[str, float] = {}
    monthly_nav: dict[str, float] = {}
    for d, nav in nav_curve:
        key = f"{d.year}-{d.month:02d}"
        monthly_nav[key] = nav
    sorted_months = sorted(monthly_nav.keys())
    for i in range(1, len(sorted_months)):
        prev_m = sorted_months[i - 1]
        cur_m = sorted_months[i]
        prev_nav = monthly_nav[prev_m]
        cur_nav = monthly_nav[cur_m]
        monthly_rets[cur_m] = (cur_nav / prev_nav - 1) if prev_nav > 0 else 0.0

    final_nav = nav_curve[-1][1]
    total_return = final_nav / initial_cash - 1

    n_days = len(daily_rets)
    n_years = n_days / 252.0
    annualized_return = (final_nav / initial_cash) ** (1 / n_years) - 1 if n_years > 0 else 0.0

    monthly_ret_vals = list(monthly_rets.values())
    mean_monthly = statistics.mean(monthly_ret_vals) if monthly_ret_vals else 0.0
    monthly_vol = statistics.stdev(monthly_ret_vals) if len(monthly_ret_vals) > 1 else 0.0
    sharpe_like = (mean_monthly / monthly_vol) if monthly_vol > 0 else 0.0

    # Drawdown
    peak = initial_cash
    max_dd = 0.0
    for _, nav in nav_curve:
        if nav > peak:
            peak = nav
        dd = (nav - peak) / peak
        if dd < max_dd:
            max_dd = dd

    worst_month = min(monthly_ret_vals) if monthly_ret_vals else 0.0
    best_month = max(monthly_ret_vals) if monthly_ret_vals else 0.0

    # Hit rate from trades (buy-sell pairs or agent trades)
    buy_trades = [t for t in trades if t.get("action") in ("buy", "entry", None) and "shares" in t]
    sell_trades = [t for t in trades if t.get("action") in ("sell", "exit") and "shares" in t]
    trade_count = max(len(buy_trades), len(sell_trades), len([t for t in trades if t.get("pnl") is not None]))

    hit_rets = [t["return"] for t in trades if "return" in t]
    hit_rate = sum(1 for r in hit_rets if r > 0) / len(hit_rets) if hit_rets else None

    wins = [t.get("pnl", 0) for t in trades if t.get("pnl") is not None and t.get("pnl", 0) > 0]
    losses = [abs(t.get("pnl", 0)) for t in trades if t.get("pnl") is not None and t.get("pnl", 0) <= 0]
    profit_factor = (sum(wins) / sum(losses)) if losses and sum(losses) > 0 else None

    holding_days = [t.get("holding_days") for t in trades if t.get("holding_days")]
    avg_holding = statistics.mean(holding_days) if holding_days else None

    pos_counts = [entry for _, entry in nav_curve if isinstance(entry, (int, float))]

    # Exposure / cash days
    exposure_days = n_days
    cash_days = 0

    # Turnover (sum of trades / avg NAV)
    avg_nav = statistics.mean(nav for _, nav in nav_curve) if nav_curve else initial_cash
    total_traded = sum(abs(t.get("proceeds", t.get("cost", 0))) for t in trades)
    turnover = total_traded / avg_nav if avg_nav > 0 else 0.0

    # Rolling 3m / 6m
    dates = [d for d, _ in nav_curve]
    navs = [n for _, n in nav_curve]
    rolling_3m = []
    rolling_6m = []
    for i, (d, nav) in enumerate(nav_curve):
        t3m = d - timedelta(days=63)
        t6m = d - timedelta(days=126)
        # find closest prior
        for j in range(i - 1, -1, -1):
            if nav_curve[j][0] <= t3m:
                r3m = nav / nav_curve[j][1] - 1
                rolling_3m.append((d, r3m))
                break
        for j in range(i - 1, -1, -1):
            if nav_curve[j][0] <= t6m:
                r6m = nav / nav_curve[j][1] - 1
                rolling_6m.append((d, r6m))
                break

    return {
        "total_return": round(total_return, 6),
        "total_return_pct": round(total_return * 100, 4),
        "annualized_return": round(annualized_return, 6),
        "annualized_return_pct": round(annualized_return * 100, 4),
        "final_nav": round(final_nav, 2),
        "mean_monthly_return": round(mean_monthly, 6),
        "monthly_volatility": round(monthly_vol, 6),
        "sharpe_like": round(sharpe_like, 4),
        "max_drawdown": round(max_dd, 6),
        "max_drawdown_pct": round(max_dd * 100, 4),
        "worst_month": round(worst_month, 6),
        "best_month": round(best_month, 6),
        "hit_rate": round(hit_rate, 4) if hit_rate is not None else None,
        "profit_factor": round(profit_factor, 4) if profit_factor is not None else None,
        "trade_count": trade_count,
        "average_holding_days": round(avg_holding, 1) if avg_holding else None,
        "turnover": round(turnover, 4),
        "exposure_days": exposure_days,
        "cash_days": cash_days,
        "monthly_returns": monthly_rets,
    }


def compute_concentration_metrics(
    trades: list[dict[str, Any]],
    nav_curve: list[tuple[date, float]],
    initial_cash: float = INITIAL_CASH,
) -> dict[str, Any]:
    total_return_abs = nav_curve[-1][1] - initial_cash if nav_curve else 0
    if total_return_abs == 0:
        return {"top_5_trade_contribution": None, "top_5_day_contribution": None,
                "max_position_concentration": None, "average_position_count": None}

    # Top 5 trades by PnL contribution
    trade_pnls = [(t.get("ticker", "?"), t.get("pnl", 0)) for t in trades if t.get("pnl") is not None]
    trade_pnls.sort(key=lambda x: abs(x[1]), reverse=True)
    top5_trade_pct = sum(abs(p) for _, p in trade_pnls[:5]) / abs(total_return_abs) if trade_pnls else None

    # Top 5 days by daily PnL
    daily_pnls = []
    for i in range(1, len(nav_curve)):
        d = nav_curve[i][0]
        pnl = nav_curve[i][1] - nav_curve[i - 1][1]
        daily_pnls.append((d, pnl))
    daily_pnls.sort(key=lambda x: abs(x[1]), reverse=True)
    top5_day_pct = sum(abs(p) for _, p in daily_pnls[:5]) / abs(total_return_abs) if daily_pnls and total_return_abs != 0 else None

    return {
        "top_5_trade_contribution": round(top5_trade_pct, 4) if top5_trade_pct is not None else None,
        "top_5_day_contribution": round(top5_day_pct, 4) if top5_day_pct is not None else None,
        "max_position_concentration": None,
        "average_position_count": None,
    }


def compute_theme_contribution(
    trades: list[dict[str, Any]],
    nav_curve: list[tuple[date, float]],
    ticker_to_themes: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """Return per-theme breakdown."""
    theme_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"trade_count": 0, "wins": 0, "total_pnl": 0.0, "pnl_list": [], "alpha_list": []}
    )

    for t in trades:
        ticker = t.get("ticker", "")
        themes = ticker_to_themes.get(ticker, ["Unknown"])
        pnl = t.get("pnl", 0) or 0
        alpha = t.get("alpha", 0) or 0
        ret = t.get("return", 0) or 0

        for theme in themes:
            theme_stats[theme]["trade_count"] += 1
            theme_stats[theme]["total_pnl"] += pnl
            if ret > 0:
                theme_stats[theme]["wins"] += 1
            theme_stats[theme]["pnl_list"].append(pnl)
            theme_stats[theme]["alpha_list"].append(alpha)

    total_abs_pnl = sum(abs(s["total_pnl"]) for s in theme_stats.values()) or 1

    results = []
    for theme, stats in sorted(theme_stats.items()):
        tc = stats["trade_count"]
        hr = stats["wins"] / tc if tc > 0 else 0
        avg_alpha = statistics.mean(stats["alpha_list"]) if stats["alpha_list"] else 0
        results.append({
            "theme": theme,
            "trade_count": tc,
            "total_pnl": round(stats["total_pnl"], 2),
            "return_contribution_pct": round(stats["total_pnl"] / total_abs_pnl * 100, 2),
            "alpha_contribution": round(avg_alpha * 100, 4),
            "hit_rate": round(hr, 4),
        })
    return results


def compute_market_env_breakdown(
    strategy_nav: list[tuple[date, float]],
    benchmark_navs: dict[str, list[tuple[date, float]]],
) -> dict[str, Any]:
    """Split returns by QQQ up/down days, high/low VIX proxy."""
    qqq_rets: dict[date, float] = {}
    qqq_curve = benchmark_navs.get("QQQ", [])
    for i in range(1, len(qqq_curve)):
        prev = qqq_curve[i - 1][1]
        cur = qqq_curve[i][1]
        qqq_rets[qqq_curve[i][0]] = (cur / prev - 1) if prev > 0 else 0.0

    strat_rets: dict[date, float] = {}
    for i in range(1, len(strategy_nav)):
        prev = strategy_nav[i - 1][1]
        cur = strategy_nav[i][1]
        strat_rets[strategy_nav[i][0]] = (cur / prev - 1) if prev > 0 else 0.0

    qqq_up_strat = [strat_rets[d] for d in strat_rets if qqq_rets.get(d, 0) > 0]
    qqq_dn_strat = [strat_rets[d] for d in strat_rets if qqq_rets.get(d, 0) < 0]

    spy_curve = benchmark_navs.get("SPY", [])
    spy_rets: dict[date, float] = {}
    for i in range(1, len(spy_curve)):
        prev = spy_curve[i - 1][1]
        cur = spy_curve[i][1]
        spy_rets[spy_curve[i][0]] = (cur / prev - 1) if prev > 0 else 0.0

    spy_up_strat = [strat_rets[d] for d in strat_rets if spy_rets.get(d, 0) > 0]
    spy_dn_strat = [strat_rets[d] for d in strat_rets if spy_rets.get(d, 0) < 0]

    def safe_mean(lst: list[float]) -> float | None:
        return round(statistics.mean(lst), 6) if lst else None

    return {
        "qqq_up_days": {
            "count": len(qqq_up_strat),
            "mean_return": safe_mean(qqq_up_strat),
            "total_return": round(sum(qqq_up_strat), 6) if qqq_up_strat else None,
        },
        "qqq_down_days": {
            "count": len(qqq_dn_strat),
            "mean_return": safe_mean(qqq_dn_strat),
            "total_return": round(sum(qqq_dn_strat), 6) if qqq_dn_strat else None,
        },
        "spy_up_days": {
            "count": len(spy_up_strat),
            "mean_return": safe_mean(spy_up_strat),
            "total_return": round(sum(spy_up_strat), 6) if spy_up_strat else None,
        },
        "spy_down_days": {
            "count": len(spy_dn_strat),
            "mean_return": safe_mean(spy_dn_strat),
            "total_return": round(sum(spy_dn_strat), 6) if spy_dn_strat else None,
        },
    }


def compute_quarterly_returns(monthly_returns: dict[str, float]) -> dict[str, float]:
    quarterly: dict[str, list[float]] = defaultdict(list)
    for ym, r in monthly_returns.items():
        y, m = ym.split("-")
        q = (int(m) - 1) // 3 + 1
        key = f"{y}-Q{q}"
        quarterly[key].append(r)
    result = {}
    for q, rets in sorted(quarterly.items()):
        compound = 1.0
        for r in rets:
            compound *= (1 + r)
        result[q] = round(compound - 1, 6)
    return result


def compute_ticker_concentration(
    trades: list[dict[str, Any]],
    nav_curve: list[tuple[date, float]],
    initial_cash: float = INITIAL_CASH,
) -> dict[str, Any]:
    """How much return came from top 5 tickers vs largest single winner."""
    total_abs = abs(nav_curve[-1][1] - initial_cash) if nav_curve else 1
    if total_abs == 0:
        total_abs = 1

    ticker_pnl: dict[str, float] = defaultdict(float)
    for t in trades:
        ticker = t.get("ticker", "?")
        pnl = t.get("pnl", 0) or 0
        ticker_pnl[ticker] += pnl

    sorted_tickers = sorted(ticker_pnl.items(), key=lambda x: abs(x[1]), reverse=True)
    top5_pnl = sum(abs(p) for _, p in sorted_tickers[:5])
    top5_pct = top5_pnl / total_abs

    largest_winner = max(ticker_pnl.items(), key=lambda x: x[1], default=("none", 0))
    largest_winner_pct = largest_winner[1] / total_abs if total_abs else 0

    return {
        "top_5_tickers": [{"ticker": t, "pnl": round(p, 2)} for t, p in sorted_tickers[:5]],
        "top_5_tickers_contribution_pct": round(top5_pct * 100, 2),
        "largest_single_winner": largest_winner[0],
        "largest_single_winner_pct": round(largest_winner_pct * 100, 2),
    }


# ---------------------------------------------------------------------------
# Build-and-hold benchmark simulator (QQQ, SPY)
# ---------------------------------------------------------------------------

def simulate_buyandhold(
    ticker: str,
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    tc_bps: int = 0,
    slip_bps: int = 0,
    initial_cash: float = INITIAL_CASH,
) -> tuple[list[tuple[date, float]], list[dict[str, Any]]]:
    series = price_data.get(ticker, {})
    first_date = None
    first_price = None
    for d in trading_dates:
        if d in series:
            first_date = d
            first_price = series[d]
            break
    if first_date is None or first_price is None:
        return [], []

    eff_buy = apply_costs(first_price, tc_bps, slip_bps, is_buy=True)
    shares = initial_cash / eff_buy
    cost = shares * eff_buy
    cash = initial_cash - cost

    nav_curve = []
    for d in trading_dates:
        p = series.get(d, first_price)
        nav = cash + shares * p
        nav_curve.append((d, nav))

    trades = [{
        "ticker": ticker,
        "action": "buy",
        "date": first_date.isoformat(),
        "shares": shares,
        "price": first_price,
        "eff_price": eff_buy,
        "cost": cost,
    }]
    return nav_curve, trades


# ---------------------------------------------------------------------------
# Load original agent system from replay JSON
# ---------------------------------------------------------------------------

def load_agent_replay(replay_path: Path) -> tuple[list[tuple[date, float]], list[dict[str, Any]]]:
    with open(replay_path) as f:
        data = json.load(f)

    portfolio_curve = data.get("portfolio_curve", [])
    nav_curve = [
        (date.fromisoformat(row["date"]), float(row["net_liquidation"]))
        for row in portfolio_curve
        if row.get("date") and row.get("net_liquidation") is not None
    ]
    nav_curve.sort(key=lambda x: x[0])

    # Filter to our window
    nav_curve = [(d, n) for d, n in nav_curve if START_DATE <= d <= END_DATE]

    trades = data.get("trades", [])
    return nav_curve, trades


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------

def build_rebalance_dates(trading_dates: list[date]) -> list[date]:
    """Return first trading date of each month."""
    seen: set[str] = set()
    result = []
    for d in trading_dates:
        key = f"{d.year}-{d.month:02d}"
        if key not in seen:
            seen.add(key)
            result.append(d)
    return result


def run_strategy(
    name: str,
    nav_curve: list[tuple[date, float]],
    trades: list[dict[str, Any]],
    benchmark_navs: dict[str, list[tuple[date, float]]],
    price_data: dict[str, dict[date, float]],
) -> dict[str, Any]:
    metrics = compute_metrics(nav_curve, trades)
    conc = compute_concentration_metrics(trades, nav_curve)
    theme_contrib = compute_theme_contribution(trades, nav_curve, TICKER_TO_THEMES)
    market_env = compute_market_env_breakdown(nav_curve, benchmark_navs)
    ticker_conc = compute_ticker_concentration(trades, nav_curve)
    quarterly = compute_quarterly_returns(metrics.get("monthly_returns", {}))

    # Rolling returns (end-of-month snapshots)
    rolling_3m: list[dict] = []
    rolling_6m: list[dict] = []
    for i, (d, nav) in enumerate(nav_curve):
        if d.day == 1 or i == len(nav_curve) - 1:  # monthly approximation
            t3m = d - timedelta(days=63)
            t6m = d - timedelta(days=126)
            for j in range(i - 1, -1, -1):
                if nav_curve[j][0] <= t3m and nav_curve[j][1] > 0:
                    rolling_3m.append({"date": d.isoformat(), "return": round(nav / nav_curve[j][1] - 1, 6)})
                    break
            for j in range(i - 1, -1, -1):
                if nav_curve[j][0] <= t6m and nav_curve[j][1] > 0:
                    rolling_6m.append({"date": d.isoformat(), "return": round(nav / nav_curve[j][1] - 1, 6)})
                    break

    return {
        "strategy": name,
        "metrics": {**metrics, **conc},
        "theme_contribution": theme_contrib,
        "quarterly_returns": quarterly,
        "rolling_3m": rolling_3m[-12:],  # last 12 data points
        "rolling_6m": rolling_6m[-12:],
        "market_environment": market_env,
        "ticker_concentration": ticker_conc,
        "nav_curve_len": len(nav_curve),
        "trade_count_raw": len(trades),
    }


def determine_verdict(results: dict[str, dict[str, Any]]) -> str:
    """Compare strategies and return the final verdict."""
    agent = results.get("original_agent_system", {}).get("metrics", {})
    static_et = results.get("static_emerging_tech", {}).get("metrics", {})
    static_et_e = results.get("static_emerging_tech_plus_energy", {}).get("metrics", {})

    agent_return = agent.get("annualized_return", 0) or 0
    static_et_return = static_et.get("annualized_return", 0) or 0
    static_et_e_return = static_et_e.get("annualized_return", 0) or 0

    agent_dd = abs(agent.get("max_drawdown", 0) or 0)
    static_et_dd = abs(static_et.get("max_drawdown", 0) or 0)
    static_et_e_dd = abs(static_et_e.get("max_drawdown", 0) or 0)

    agent_sharpe = agent.get("sharpe_like", 0) or 0
    static_et_sharpe = static_et.get("sharpe_like", 0) or 0
    static_et_e_sharpe = static_et_e.get("sharpe_like", 0) or 0

    # Check if agent meaningfully beats static
    agent_beats_et = (
        agent_return > static_et_e_return + 0.01 and  # >1% annualized edge
        agent_dd <= static_et_e_dd + 0.02             # not much worse drawdown
    )

    # Check if concentration is too high (outlier-driven)
    top5_contrib = results.get("original_agent_system", {}).get("metrics", {}).get("top_5_trade_contribution")
    top5_day_contrib = results.get("original_agent_system", {}).get("metrics", {}).get("top_5_day_contribution")
    outlier_driven = (top5_contrib is not None and top5_contrib > 0.5) or \
                     (top5_day_contrib is not None and top5_day_contrib > 0.5)

    cash_return = results.get("cash", {}).get("metrics", {}).get("annualized_return", 0) or 0

    all_underperform_cash = all(
        (results.get(s, {}).get("metrics", {}).get("annualized_return") or 0) <= cash_return + 0.02
        for s in ["original_agent_system", "static_emerging_tech", "static_emerging_tech_plus_energy"]
    )

    if all_underperform_cash:
        return "NO_ROBUST_EDGE_AFTER_COSTS"

    if agent_beats_et and not outlier_driven:
        return "ORIGINAL_AGENT_ECONOMICALLY_SUPERIOR"

    # Check if any theme basket has better risk-adjusted return
    best_basket = max(
        ["static_emerging_tech", "static_energy", "static_emerging_tech_plus_energy",
         "equal_weight_all_theme_baskets"],
        key=lambda s: results.get(s, {}).get("metrics", {}).get("sharpe_like", 0) or 0,
    )
    best_basket_return = results.get(best_basket, {}).get("metrics", {}).get("annualized_return", 0) or 0

    if best_basket_return > agent_return + 0.01:
        best_basket_dd = abs(results.get(best_basket, {}).get("metrics", {}).get("max_drawdown", 0) or 0)
        if best_basket_dd > static_et_dd:
            return "THEME_BASKET_WITH_RISK_CONTROL_SUPERIOR"
        return "STATIC_THEME_BASKET_SUPERIOR"

    if outlier_driven:
        return "INCONCLUSIVE_REQUIRES_LIVE_SHADOW"

    # Marginal difference
    if abs(agent_return - static_et_e_return) < 0.02:
        return "INCONCLUSIVE_REQUIRES_LIVE_SHADOW"

    if agent_return >= static_et_e_return:
        return "ORIGINAL_AGENT_ECONOMICALLY_SUPERIOR"

    return "STATIC_THEME_BASKET_SUPERIOR"


def format_pct(v: float | None) -> str:
    if v is None:
        return "N/A"
    return f"{v * 100:.2f}%"


def main() -> None:
    out_dir = ROOT
    replay_path = ROOT / "full_agent_replay_24m.json"

    if not replay_path.exists():
        print(f"ERROR: {replay_path} not found. Run the 24m replay first.")
        sys.exit(1)

    print("=" * 70)
    print("PHASE 4: FULL-SYSTEM PORTFOLIO BACKTEST")
    print("=" * 70)

    # 1. Load agent replay
    print("\n[1/6] Loading original agent replay…")
    agent_nav, agent_trades = load_agent_replay(replay_path)
    print(f"  Agent: {len(agent_nav)} trading days, {len(agent_trades)} trades")
    print(f"  Period: {agent_nav[0][0]} → {agent_nav[-1][0]}")

    # 2. Fetch price data
    print("\n[2/6] Fetching price data via yfinance…")
    all_fetch_tickers = list(set(ALL_UNIVERSE + BENCHMARK_TICKERS))
    price_data = fetch_price_series(all_fetch_tickers, START_DATE, END_DATE)

    trading_dates = get_trading_dates(price_data)
    print(f"  Trading dates: {len(trading_dates)} ({trading_dates[0]} → {trading_dates[-1]})")

    rebalance_dates = build_rebalance_dates(trading_dates)
    print(f"  Rebalance dates (monthly): {len(rebalance_dates)}")

    # 3. Simulate strategies
    print("\n[3/6] Simulating strategies (primary: tc=10bps, slip=10bps)…")
    tc = PRIMARY_TC_BPS
    slip = PRIMARY_SLIP_BPS

    strategy_results: dict[str, tuple[list[tuple[date, float]], list[dict[str, Any]]]] = {}

    # -- original_agent_system (from replay, no re-simulation needed)
    strategy_results["original_agent_system"] = (agent_nav, agent_trades)
    print("  ✓ original_agent_system (from replay)")

    # -- static_emerging_tech
    sim = PortfolioSimulator(EMERGING_TECH_TICKERS, price_data, trading_dates, tc, slip)
    sim.run()
    strategy_results["static_emerging_tech"] = (sim.nav_curve, sim.trades)
    print(f"  ✓ static_emerging_tech ({len(sim.trades)} rebalance trades)")

    # -- static_energy
    sim = PortfolioSimulator(ENERGY_TICKERS, price_data, trading_dates, tc, slip)
    sim.run()
    strategy_results["static_energy"] = (sim.nav_curve, sim.trades)
    print(f"  ✓ static_energy ({len(sim.trades)} rebalance trades)")

    # -- static_emerging_tech_plus_energy
    combined = list(dict.fromkeys(EMERGING_TECH_TICKERS + ENERGY_TICKERS))
    sim = PortfolioSimulator(combined, price_data, trading_dates, tc, slip)
    sim.run()
    strategy_results["static_emerging_tech_plus_energy"] = (sim.nav_curve, sim.trades)
    print(f"  ✓ static_emerging_tech_plus_energy ({len(sim.trades)} rebalance trades)")

    # -- macro_adjusted_theme_score_top1
    target_top1 = build_macro_adjusted_target(1, price_data, rebalance_dates, THEME_BASKETS)
    sim = PortfolioSimulator(EMERGING_TECH_TICKERS, price_data, trading_dates, tc, slip)
    sim.run(target_tickers_by_date=target_top1)
    strategy_results["macro_adjusted_theme_score_top1"] = (sim.nav_curve, sim.trades)
    print(f"  ✓ macro_adjusted_theme_score_top1 ({len(sim.trades)} trades)")

    # -- macro_adjusted_theme_score_top2
    target_top2 = build_macro_adjusted_target(2, price_data, rebalance_dates, THEME_BASKETS)
    sim = PortfolioSimulator(EMERGING_TECH_TICKERS, price_data, trading_dates, tc, slip)
    sim.run(target_tickers_by_date=target_top2)
    strategy_results["macro_adjusted_theme_score_top2"] = (sim.nav_curve, sim.trades)
    print(f"  ✓ macro_adjusted_theme_score_top2 ({len(sim.trades)} trades)")

    # -- equal_weight_all_theme_baskets
    sim = PortfolioSimulator(ALL_UNIVERSE, price_data, trading_dates, tc, slip)
    sim.run()
    strategy_results["equal_weight_all_theme_baskets"] = (sim.nav_curve, sim.trades)
    print(f"  ✓ equal_weight_all_theme_baskets ({len(sim.trades)} trades)")

    # -- QQQ benchmark
    qqq_nav, qqq_trades = simulate_buyandhold("QQQ", price_data, trading_dates, tc_bps=0, slip_bps=0)
    strategy_results["QQQ"] = (qqq_nav, qqq_trades)
    print("  ✓ QQQ benchmark")

    # -- SPY benchmark
    spy_nav, spy_trades = simulate_buyandhold("SPY", price_data, trading_dates, tc_bps=0, slip_bps=0)
    strategy_results["SPY"] = (spy_nav, spy_trades)
    print("  ✓ SPY benchmark")

    # -- cash
    cash_nav = [(d, INITIAL_CASH) for d in trading_dates]
    strategy_results["cash"] = (cash_nav, [])
    print("  ✓ cash/no-trade baseline")

    # 4. Compute all metrics
    print("\n[4/6] Computing metrics…")
    benchmark_navs = {
        "QQQ": strategy_results["QQQ"][0],
        "SPY": strategy_results["SPY"][0],
    }

    all_results: dict[str, dict[str, Any]] = {}
    for strat_name, (nav_curve, trades) in strategy_results.items():
        print(f"  → {strat_name}…")
        all_results[strat_name] = run_strategy(
            strat_name, nav_curve, trades, benchmark_navs, price_data
        )

    # 5. Transaction cost sensitivity
    print("\n[5/6] Computing cost sensitivity…")
    cost_sensitivity: dict[str, dict[str, Any]] = {}
    for strat_name in ["original_agent_system", "static_emerging_tech", "static_emerging_tech_plus_energy"]:
        cost_sensitivity[strat_name] = {}
        for tc_s in TC_SCENARIOS:
            for slip_s in SLIP_SCENARIOS:
                key = f"tc{tc_s}_slip{slip_s}"
                if strat_name == "original_agent_system":
                    # Agent: approximate by adjusting trade PnLs
                    base_nav = strategy_results["original_agent_system"][0]
                    base_trades = strategy_results["original_agent_system"][1]
                    # Apply cost drag: each trade entry+exit costs (tc+slip)*2 bps
                    cost_per_trade_bps = (tc_s + slip_s) * 2
                    trade_count = len([t for t in base_trades if t.get("entry_price")])
                    total_cost_drag = (cost_per_trade_bps / 10000.0) * INITIAL_CASH
                    final_nav_adj = base_nav[-1][1] - total_cost_drag if base_nav else INITIAL_CASH
                    adj_return = final_nav_adj / INITIAL_CASH - 1
                    cost_sensitivity[strat_name][key] = {"total_return": round(adj_return, 6)}
                else:
                    base_tickers = {
                        "static_emerging_tech": EMERGING_TECH_TICKERS,
                        "static_emerging_tech_plus_energy": combined,
                    }[strat_name]
                    s = PortfolioSimulator(base_tickers, price_data, trading_dates, tc_s, slip_s)
                    s.run()
                    if s.nav_curve:
                        ret = s.nav_curve[-1][1] / INITIAL_CASH - 1
                        cost_sensitivity[strat_name][key] = {"total_return": round(ret, 6)}

    # 6. Determine verdict and write outputs
    print("\n[6/6] Writing outputs…")
    verdict = determine_verdict(all_results)
    print(f"\n  VERDICT: {verdict}")

    # -- phase4_full_system_backtest_report.json
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "window": f"{START_DATE} to {END_DATE}",
            "primary_tc_bps": PRIMARY_TC_BPS,
            "primary_slip_bps": PRIMARY_SLIP_BPS,
            "initial_cash": INITIAL_CASH,
            "verdict": verdict,
        },
        "strategies": all_results,
        "cost_sensitivity": cost_sensitivity,
        "benchmark_comparison": _build_benchmark_comparison(all_results),
        "outlier_flags": _build_outlier_flags(all_results),
    }

    with open(out_dir / "phase4_full_system_backtest_report.json", "w") as f:
        json.dump(report, f, indent=2, default=str)
    print("  ✓ phase4_full_system_backtest_report.json")

    # -- phase4_strategy_scoreboard.csv
    _write_scoreboard_csv(out_dir / "phase4_strategy_scoreboard.csv", all_results)
    print("  ✓ phase4_strategy_scoreboard.csv")

    # -- phase4_monthly_returns.csv
    _write_monthly_returns_csv(out_dir / "phase4_monthly_returns.csv", all_results)
    print("  ✓ phase4_monthly_returns.csv")

    # -- phase4_theme_contribution.csv
    _write_theme_contribution_csv(out_dir / "phase4_theme_contribution.csv", all_results)
    print("  ✓ phase4_theme_contribution.csv")

    # -- phase4_full_system_backtest_summary.md
    _write_summary_md(out_dir / "phase4_full_system_backtest_summary.md", all_results, verdict, report)
    print("  ✓ phase4_full_system_backtest_summary.md")

    print("\n" + "=" * 70)
    print("PHASE 4 COMPLETE")
    print("=" * 70)
    _print_scoreboard(all_results)
    print(f"\nFINAL VERDICT: {verdict}")


# ---------------------------------------------------------------------------
# Benchmark comparison table
# ---------------------------------------------------------------------------

def _build_benchmark_comparison(all_results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    benchmarks = ["QQQ", "SPY", "static_emerging_tech", "static_emerging_tech_plus_energy"]
    strategies = [s for s in all_results if s not in benchmarks]
    rows = []
    for strat in strategies:
        strat_ret = all_results[strat]["metrics"].get("annualized_return", 0) or 0
        strat_dd = all_results[strat]["metrics"].get("max_drawdown", 0) or 0
        strat_sharpe = all_results[strat]["metrics"].get("sharpe_like", 0) or 0
        row: dict[str, Any] = {"strategy": strat}
        for bench in benchmarks:
            if bench in all_results:
                bench_ret = all_results[bench]["metrics"].get("annualized_return", 0) or 0
                excess = strat_ret - bench_ret
                row[f"excess_vs_{bench}"] = round(excess, 6)
        row["annualized_return"] = strat_ret
        row["max_drawdown"] = strat_dd
        row["sharpe_like"] = strat_sharpe
        rows.append(row)
    return rows


def _build_outlier_flags(all_results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    flags: dict[str, Any] = {}
    for strat, result in all_results.items():
        m = result["metrics"]
        tc = result.get("ticker_concentration", {})
        flags_list = []
        top5_trade = m.get("top_5_trade_contribution")
        top5_day = m.get("top_5_day_contribution")
        if top5_trade is not None and top5_trade > 0.5:
            flags_list.append(f"top_5_trades drove {top5_trade*100:.1f}% of abs PnL")
        if top5_day is not None and top5_day > 0.5:
            flags_list.append(f"top_5_days drove {top5_day*100:.1f}% of abs PnL")
        if tc.get("top_5_tickers_contribution_pct", 0) > 70:
            flags_list.append(f"top_5_tickers drove {tc['top_5_tickers_contribution_pct']:.1f}%")
        best_m = m.get("best_month", 0) or 0
        total_r = m.get("total_return", 0) or 0
        if total_r > 0 and best_m > total_r:
            flags_list.append(f"single best month {best_m*100:.1f}% exceeds total return")
        flags[strat] = flags_list or ["none"]
    return flags


# ---------------------------------------------------------------------------
# CSV/MD writers
# ---------------------------------------------------------------------------

def _write_scoreboard_csv(path: Path, all_results: dict[str, dict[str, Any]]) -> None:
    fieldnames = [
        "strategy", "total_return_pct", "annualized_return_pct", "mean_monthly_return",
        "monthly_volatility", "sharpe_like", "max_drawdown_pct", "worst_month",
        "best_month", "hit_rate", "profit_factor", "trade_count",
        "average_holding_days", "turnover", "top_5_trade_contribution",
        "top_5_day_contribution",
    ]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for strat, result in all_results.items():
            m = result["metrics"]
            row = {
                "strategy": strat,
                "total_return_pct": m.get("total_return_pct"),
                "annualized_return_pct": m.get("annualized_return_pct"),
                "mean_monthly_return": m.get("mean_monthly_return"),
                "monthly_volatility": m.get("monthly_volatility"),
                "sharpe_like": m.get("sharpe_like"),
                "max_drawdown_pct": m.get("max_drawdown_pct"),
                "worst_month": m.get("worst_month"),
                "best_month": m.get("best_month"),
                "hit_rate": m.get("hit_rate"),
                "profit_factor": m.get("profit_factor"),
                "trade_count": m.get("trade_count"),
                "average_holding_days": m.get("average_holding_days"),
                "turnover": m.get("turnover"),
                "top_5_trade_contribution": m.get("top_5_trade_contribution"),
                "top_5_day_contribution": m.get("top_5_day_contribution"),
            }
            writer.writerow(row)


def _write_monthly_returns_csv(path: Path, all_results: dict[str, dict[str, Any]]) -> None:
    all_months: set[str] = set()
    for result in all_results.values():
        all_months.update(result["metrics"].get("monthly_returns", {}).keys())
    sorted_months = sorted(all_months)

    strategies = list(all_results.keys())
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["month"] + strategies)
        writer.writeheader()
        for month in sorted_months:
            row: dict[str, Any] = {"month": month}
            for strat in strategies:
                row[strat] = all_results[strat]["metrics"].get("monthly_returns", {}).get(month)
            writer.writerow(row)


def _write_theme_contribution_csv(path: Path, all_results: dict[str, dict[str, Any]]) -> None:
    fieldnames = ["strategy", "theme", "trade_count", "total_pnl",
                  "return_contribution_pct", "alpha_contribution", "hit_rate"]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for strat, result in all_results.items():
            for row in result.get("theme_contribution", []):
                writer.writerow({"strategy": strat, **row})


def _write_summary_md(
    path: Path,
    all_results: dict[str, dict[str, Any]],
    verdict: str,
    report: dict[str, Any],
) -> None:
    lines: list[str] = []
    lines.append("# Phase 4: Full-System Portfolio Backtest Summary")
    lines.append("")
    meta = report["meta"]
    lines.append(f"**Window:** {meta['window']}")
    lines.append(f"**TC:** {meta['primary_tc_bps']} bps | **Slippage:** {meta['primary_slip_bps']} bps | **Initial Capital:** ${meta['initial_cash']:,.0f}")
    lines.append(f"**Generated:** {meta['generated_at']}")
    lines.append("")

    lines.append("## Strategy Scoreboard")
    lines.append("")
    lines.append("| Strategy | Ann. Return | Monthly Vol | Sharpe-Like | Max DD | Hit Rate | Trade Count |")
    lines.append("|----------|-------------|-------------|-------------|--------|----------|-------------|")
    for strat, result in all_results.items():
        m = result["metrics"]
        ann_r = m.get("annualized_return_pct")
        ann_r_str = f"{ann_r:.2f}%" if ann_r is not None else "N/A"
        vol = m.get("monthly_volatility")
        vol_str = f"{vol*100:.2f}%" if vol is not None else "N/A"
        sharpe = m.get("sharpe_like")
        sharpe_str = f"{sharpe:.3f}" if sharpe is not None else "N/A"
        dd = m.get("max_drawdown_pct")
        dd_str = f"{dd:.2f}%" if dd is not None else "N/A"
        hr = m.get("hit_rate")
        hr_str = f"{hr*100:.1f}%" if hr is not None else "N/A"
        tc = m.get("trade_count", 0)
        lines.append(f"| {strat} | {ann_r_str} | {vol_str} | {sharpe_str} | {dd_str} | {hr_str} | {tc} |")
    lines.append("")

    lines.append("## Monthly Returns (Selected Strategies)")
    lines.append("")
    key_strats = ["original_agent_system", "static_emerging_tech", "static_emerging_tech_plus_energy", "QQQ", "SPY"]
    key_strats = [s for s in key_strats if s in all_results]
    all_months: set[str] = set()
    for s in key_strats:
        all_months.update(all_results[s]["metrics"].get("monthly_returns", {}).keys())
    sorted_months = sorted(all_months)
    header = "| Month | " + " | ".join(key_strats) + " |"
    lines.append(header)
    lines.append("|" + "---|" * (len(key_strats) + 1))
    for month in sorted_months:
        cells = []
        for s in key_strats:
            r = all_results[s]["metrics"].get("monthly_returns", {}).get(month)
            cells.append(f"{r*100:.2f}%" if r is not None else "—")
        lines.append(f"| {month} | " + " | ".join(cells) + " |")
    lines.append("")

    lines.append("## Benchmark Comparison (Annualized Excess Return)")
    lines.append("")
    bc = report.get("benchmark_comparison", [])
    if bc:
        bench_keys = [k for k in bc[0].keys() if k.startswith("excess_vs_")]
        bench_names = [k.replace("excess_vs_", "") for k in bench_keys]
        header = "| Strategy | " + " | ".join(bench_names) + " |"
        lines.append(header)
        lines.append("|" + "---|" * (len(bench_names) + 1))
        for row in bc:
            cells = [f"{row.get(bk, 0)*100:.2f}%" for bk in bench_keys]
            lines.append(f"| {row['strategy']} | " + " | ".join(cells) + " |")
    lines.append("")

    lines.append("## Theme Contribution (Original Agent System)")
    lines.append("")
    agent_themes = all_results.get("original_agent_system", {}).get("theme_contribution", [])
    if agent_themes:
        lines.append("| Theme | Trade Count | Total PnL | Return Contribution | Hit Rate |")
        lines.append("|-------|-------------|-----------|---------------------|----------|")
        for t in agent_themes:
            lines.append(
                f"| {t['theme']} | {t['trade_count']} | ${t['total_pnl']:,.2f} "
                f"| {t['return_contribution_pct']:.1f}% | {t['hit_rate']*100:.1f}% |"
            )
    lines.append("")

    lines.append("## Market Environment Breakdown (Original Agent)")
    lines.append("")
    env = all_results.get("original_agent_system", {}).get("market_environment", {})
    if env:
        lines.append("| Environment | Day Count | Mean Return |")
        lines.append("|-------------|-----------|-------------|")
        for env_key, env_data in env.items():
            mr = env_data.get("mean_return")
            mr_str = f"{mr*100:.3f}%" if mr is not None else "N/A"
            lines.append(f"| {env_key} | {env_data.get('count', 0)} | {mr_str} |")
    lines.append("")

    lines.append("## Concentration Diagnostics")
    lines.append("")
    agent_conc = all_results.get("original_agent_system", {}).get("ticker_concentration", {})
    agent_metrics = all_results.get("original_agent_system", {}).get("metrics", {})
    lines.append(f"- **Top 5 trade contribution:** {format_pct(agent_metrics.get('top_5_trade_contribution'))}")
    lines.append(f"- **Top 5 day contribution:** {format_pct(agent_metrics.get('top_5_day_contribution'))}")
    if agent_conc:
        lines.append(f"- **Largest single winner:** {agent_conc.get('largest_single_winner', 'N/A')} "
                     f"({agent_conc.get('largest_single_winner_pct', 0):.1f}% of total PnL)")
        lines.append(f"- **Top 5 tickers:** {', '.join(t['ticker'] for t in agent_conc.get('top_5_tickers', []))}")
    lines.append("")

    lines.append("## Outlier Flags")
    lines.append("")
    for strat, flags in report.get("outlier_flags", {}).items():
        flag_str = "; ".join(flags)
        lines.append(f"- **{strat}:** {flag_str}")
    lines.append("")

    lines.append("## Cost Sensitivity (Total Return)")
    lines.append("")
    cs = report.get("cost_sensitivity", {})
    cs_strats = list(cs.keys())
    if cs_strats:
        scenario_keys = sorted(cs[cs_strats[0]].keys()) if cs_strats else []
        header = "| Strategy | " + " | ".join(scenario_keys) + " |"
        lines.append(header)
        lines.append("|" + "---|" * (len(scenario_keys) + 1))
        for strat in cs_strats:
            cells = [f"{cs[strat].get(k, {}).get('total_return', 0)*100:.2f}%" for k in scenario_keys]
            lines.append(f"| {strat} | " + " | ".join(cells) + " |")
    lines.append("")

    lines.append("## Final Verdict")
    lines.append("")
    lines.append(f"### `{verdict}`")
    lines.append("")
    verdict_explanations = {
        "ORIGINAL_AGENT_ECONOMICALLY_SUPERIOR":
            "The original agent system generates meaningful risk-adjusted excess returns "
            "over static theme baskets after realistic transaction costs. The edge appears "
            "robust (not driven by 1-2 outlier trades or months). Proceed to live shadow trading.",
        "STATIC_THEME_BASKET_SUPERIOR":
            "Simple equal-weight theme baskets outperform the agent system after costs. "
            "The agent's stock selection and timing add no measurable net value beyond "
            "passive theme exposure. Consider deploying a rule-based basket with lower costs.",
        "THEME_BASKET_WITH_RISK_CONTROL_SUPERIOR":
            "Static theme baskets outperform in raw returns but carry higher drawdown. "
            "A theme basket augmented with basic risk controls (stop-loss, volatility sizing) "
            "is likely the most deployable system. Agent's value may be in risk management, "
            "not alpha generation.",
        "NO_ROBUST_EDGE_AFTER_COSTS":
            "After realistic transaction costs and slippage, no strategy meaningfully "
            "outperforms cash or benchmarks on a risk-adjusted basis. The 24m window may "
            "be too short, or the entire strategy set is path-dependent. Do not deploy. "
            "Revisit universe and entry criteria.",
        "INCONCLUSIVE_REQUIRES_LIVE_SHADOW":
            "Performance differences between strategies are within statistical noise given "
            "the short window and concentration of returns. Cannot distinguish skill from "
            "luck. Requires live shadow trading (paper portfolio with real-time signals) "
            "for at least 6-12 additional months before capital allocation.",
    }
    lines.append(verdict_explanations.get(verdict, ""))
    lines.append("")
    lines.append("---")
    lines.append("*Generated by Phase 4 Full-System Portfolio Backtest. "
                 "Do not modify production funnel or optimize parameters based on this report alone.*")

    with open(path, "w") as f:
        f.write("\n".join(lines))


def format_pct(v: float | None) -> str:
    if v is None:
        return "N/A"
    return f"{v * 100:.2f}%"


def _print_scoreboard(all_results: dict[str, dict[str, Any]]) -> None:
    print("\n{:<42} {:>10} {:>10} {:>10} {:>10}".format(
        "Strategy", "Ann.Ret%", "MaxDD%", "Sharpe", "Trades"))
    print("-" * 85)
    for strat, result in all_results.items():
        m = result["metrics"]
        ann_r = m.get("annualized_return_pct", 0) or 0
        dd = m.get("max_drawdown_pct", 0) or 0
        sharpe = m.get("sharpe_like", 0) or 0
        tc = m.get("trade_count", 0) or 0
        print(f"{strat:<42} {ann_r:>10.2f} {dd:>10.2f} {sharpe:>10.3f} {tc:>10}")


if __name__ == "__main__":
    main()
