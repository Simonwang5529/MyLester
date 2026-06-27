#!/usr/bin/env python3
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import phase61_condensed_engine_equivalence_audit as phase61
import phase7_bear_regime_protection as phase7


ROOT = Path(__file__).resolve().parent.parent
TIMING_MODE = "live_safe"
TARGET_STRATEGIES = [
    "hybrid__full_v2_aggressive",
    "hybrid__vol20_basket50ma_dd10",
]
INITIAL_CASH = 100_000.0
MATERIAL_DRAWDOWN_THRESHOLD = 0.05
DRAWDOWN_THRESHOLDS = (0.05, 0.08, 0.12, 0.15)

EPISODES_CSV = ROOT / "phase75_drawdown_episodes.csv"
THEME_ATTRIBUTION_CSV = ROOT / "phase75_theme_drawdown_attribution.csv"
TICKER_ATTRIBUTION_CSV = ROOT / "phase75_ticker_drawdown_attribution.csv"
CORRELATION_CSV = ROOT / "phase75_theme_correlation_stress.csv"
REMOVAL_CSV = ROOT / "phase75_drawdown_theme_removal.csv"
CONCENTRATION_CSV = ROOT / "phase75_concentration_audit.csv"
SPACE_ENERGY_CSV = ROOT / "phase75_space_energy_special_audit.csv"
SUMMARY_MD = ROOT / "phase75_theme_internal_risk_summary.md"
REPORT_JSON = ROOT / "phase75_theme_internal_risk_report.json"

THEME_BY_TICKER = {
    "NVDA": "AI", "AMD": "AI", "AVGO": "AI", "CRDO": "AI", "SMCI": "AI",
    "ALAB": "AI", "MSFT": "AI", "GOOGL": "AI", "AAPL": "AI", "AMZN": "AI",
    "META": "AI", "TSLA": "AI", "PLTR": "AI", "APP": "AI", "RBRK": "AI",
    "IONQ": "Quantum", "RGTI": "Quantum", "QBTS": "Quantum",
    "RKLB": "Space", "ASTS": "Space",
    "OKLO": "Energy",
    "VRT": "Power/Grid", "VST": "Power/Grid", "NRG": "Power/Grid", "CEG": "Power/Grid",
}
THEME_BUCKETS = ("AI", "Quantum", "Space", "Energy", "Power/Grid", "Other / Uncategorized")


def safe_round(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return round(value, digits)


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def theme_for_ticker(ticker: str) -> str:
    return THEME_BY_TICKER.get(ticker, "Other / Uncategorized")


def build_theme_map(tickers: Iterable[str]) -> dict[str, str]:
    return {ticker: theme_for_ticker(ticker) for ticker in tickers}


def price_on_or_before(price_data: dict[str, dict[date, float]], ticker: str, d: date) -> float | None:
    series = price_data.get(ticker, {})
    for delta in range(4):
        candidate = date.fromordinal(d.toordinal() - delta)
        if candidate in series:
            return series[candidate]
    return None


def simple_return(price_data: dict[str, dict[date, float]], ticker: str, prev: date, cur: date) -> float | None:
    p0 = price_on_or_before(price_data, ticker, prev)
    p1 = price_on_or_before(price_data, ticker, cur)
    if p0 is None or p1 is None or p0 <= 0:
        return None
    return p1 / p0 - 1.0


def exposure_by_date(exposure_log: list[dict[str, Any]]) -> dict[str, float]:
    return {
        str(row["date"]): float(row.get("executed_exposure", row.get("exposure", 1.0)) or 0.0)
        for row in exposure_log
    }


def date_slice(trading_dates: list[date], start: str, end: str) -> list[date]:
    return [d for d in trading_dates if start <= d.isoformat() <= end]


def detect_drawdown_episodes(
    strategy_id: str,
    nav_curve: list[tuple[date, float]],
    exposure_log: list[dict[str, Any]],
    market_context: dict[str, dict[str, Any]],
    material_threshold: float = MATERIAL_DRAWDOWN_THRESHOLD,
) -> list[dict[str, Any]]:
    exposure_map = exposure_by_date(exposure_log)
    episodes: list[dict[str, Any]] = []
    peak_date: date | None = None
    peak_nav = -math.inf
    in_episode = False
    episode_start: date | None = None
    trough_date: date | None = None
    trough_dd = 0.0
    exposures: list[float] = []
    states: list[str] = []

    for d, nav in nav_curve:
        if nav > peak_nav:
            if in_episode and episode_start is not None and trough_date is not None:
                recovery_date = d
                recovery_duration = (recovery_date - trough_date).days
                episodes.append(_episode_row(
                    strategy_id, len(episodes) + 1, episode_start, trough_date, recovery_date,
                    trough_dd, exposures, states, market_context,
                ))
            peak_nav = nav
            peak_date = d
            in_episode = False
            episode_start = None
            trough_date = None
            trough_dd = 0.0
            exposures = []
            states = []
            continue

        drawdown = nav / peak_nav - 1.0 if peak_nav > 0 else 0.0
        if drawdown <= -material_threshold:
            if not in_episode:
                episode_start = d
                trough_date = d
                trough_dd = drawdown
                exposures = []
                states = []
                in_episode = True
            if drawdown < trough_dd:
                trough_dd = drawdown
                trough_date = d
            exposures.append(exposure_map.get(d.isoformat(), 1.0))
            states.append(str(next((row.get("risk_state", "") for row in exposure_log if row["date"] == d.isoformat()), "")))

    if in_episode and episode_start is not None and trough_date is not None:
        episodes.append(_episode_row(
            strategy_id, len(episodes) + 1, episode_start, trough_date, None,
            trough_dd, exposures, states, market_context,
        ))
    return episodes


def _episode_row(
    strategy_id: str,
    ordinal: int,
    start: date,
    trough: date,
    recovery: date | None,
    peak_to_trough_loss: float,
    exposures: list[float],
    states: list[str],
    market_context: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    episode_id = f"{strategy_id}_ep{ordinal:02d}"
    regime_counts: dict[str, int] = defaultdict(int)
    cur = start
    while cur <= trough:
        regime_counts[str(market_context.get(cur.isoformat(), {}).get("regime", "unknown"))] += 1
        cur = date.fromordinal(cur.toordinal() + 1)
    regime = max(regime_counts.items(), key=lambda item: item[1])[0] if regime_counts else "unknown"
    return {
        "strategy_id": strategy_id,
        "episode_id": episode_id,
        "start_date": start.isoformat(),
        "trough_date": trough.isoformat(),
        "recovery_date": recovery.isoformat() if recovery else "",
        "end_date": (recovery or trough).isoformat(),
        "peak_to_trough_loss": safe_round(peak_to_trough_loss),
        "duration_days": (trough - start).days + 1,
        "recovery_duration_days": (recovery - trough).days if recovery else "",
        "regime_label": regime,
        "average_exposure": safe_round(statistics.mean(exposures) if exposures else None),
        "active_exposure": "|".join(sorted(set(states))) if states else "",
        "breached_5pct": abs(peak_to_trough_loss) >= 0.05,
        "breached_8pct": abs(peak_to_trough_loss) >= 0.08,
        "breached_12pct": abs(peak_to_trough_loss) >= 0.12,
        "breached_15pct": abs(peak_to_trough_loss) >= 0.15,
    }


def daily_ticker_contributions(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    exposure_log: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    exposure_map = exposure_by_date(exposure_log)
    rows: list[dict[str, Any]] = []
    for idx in range(1, len(trading_dates)):
        prev = trading_dates[idx - 1]
        cur = trading_dates[idx]
        valid = [ticker for ticker in tickers if simple_return(price_data, ticker, prev, cur) is not None]
        if not valid:
            continue
        exposure = exposure_map.get(cur.isoformat(), 1.0)
        weight = exposure / len(valid)
        for ticker in valid:
            ret = simple_return(price_data, ticker, prev, cur)
            if ret is None:
                continue
            rows.append({
                "date": cur.isoformat(),
                "ticker": ticker,
                "return": ret,
                "weight": weight,
                "contribution": weight * ret,
            })
    return rows


def attribute_episode_by_ticker(
    strategy_id: str,
    episode: dict[str, Any],
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    exposure_log: list[dict[str, Any]],
    theme_map: dict[str, str],
) -> list[dict[str, Any]]:
    daily_rows = [
        row for row in daily_ticker_contributions(tickers, price_data, trading_dates, exposure_log)
        if episode["start_date"] <= row["date"] <= episode["trough_date"]
    ]
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in daily_rows:
        grouped[row["ticker"]].append(row)

    raw_by_ticker = {ticker: sum(row["contribution"] for row in rows) for ticker, rows in grouped.items()}
    raw_total = sum(raw_by_ticker.values())
    target_total = float(episode["peak_to_trough_loss"])
    scale = target_total / raw_total if raw_total else 0.0
    denominator = abs(target_total) if target_total else 1.0
    result: list[dict[str, Any]] = []
    for ticker in sorted(grouped):
        rows = grouped[ticker]
        contribution = raw_by_ticker[ticker] * scale
        worst = min(rows, key=lambda row: row["contribution"])
        result.append({
            "strategy_id": strategy_id,
            "episode_id": episode["episode_id"],
            "ticker": ticker,
            "contribution_to_drawdown": safe_round(contribution),
            "contribution_pct_of_total_drawdown": safe_round(abs(contribution) / denominator),
            "average_weight": safe_round(statistics.mean(row["weight"] for row in rows)),
            "max_weight": safe_round(max(row["weight"] for row in rows)),
            "worst_day_return": safe_round(min(row["return"] for row in rows)),
            "worst_day_contribution": safe_round(worst["contribution"] * scale),
            "theme_bucket": theme_map.get(ticker, "Other / Uncategorized"),
        })
    return result


def attribute_episode_by_theme(ticker_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in ticker_rows:
        grouped[row["theme_bucket"]].append(row)
    total = sum(float(row["contribution_to_drawdown"]) for row in ticker_rows)
    denominator = abs(total) if total else 1.0
    result: list[dict[str, Any]] = []
    for theme in sorted(grouped):
        rows = grouped[theme]
        contribution = sum(float(row["contribution_to_drawdown"]) for row in rows)
        largest = min(rows, key=lambda row: float(row["contribution_to_drawdown"]))
        worst = min(rows, key=lambda row: float(row["worst_day_contribution"]))
        result.append({
            "strategy_id": rows[0]["strategy_id"],
            "episode_id": rows[0]["episode_id"],
            "theme": theme,
            "contribution_to_drawdown": safe_round(contribution),
            "contribution_pct_of_total_drawdown": safe_round(abs(contribution) / denominator),
            "average_weight_during_episode": safe_round(sum(float(row["average_weight"]) for row in rows)),
            "worst_theme_day": worst["worst_day_contribution"],
            "largest_ticker_contributor_in_theme": largest["ticker"],
        })
    return result


def pearson_corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx = sum((x - mx) ** 2 for x in xs)
    sy = sum((y - my) ** 2 for y in ys)
    denom = math.sqrt(sx * sy)
    return sxy / denom if denom else None


def theme_correlation_stats(theme_returns: dict[str, list[float]]) -> dict[str, Any]:
    themes = sorted(theme_returns)
    pairs: list[float] = []
    for i, left in enumerate(themes):
        for right in themes[i + 1:]:
            corr = pearson_corr(theme_returns[left], theme_returns[right])
            if corr is not None:
                pairs.append(corr)
    return {
        "theme_count": len(themes),
        "pair_count": len(pairs),
        "average_pairwise_correlation": statistics.mean(pairs) if pairs else None,
        "max_pairwise_correlation": max(pairs) if pairs else None,
    }


def risk_on_cluster_flag(full_stats: dict[str, Any], stress_stats: dict[str, Any]) -> bool:
    full = full_stats.get("average_pairwise_correlation")
    stress = stress_stats.get("average_pairwise_correlation")
    return full is not None and stress is not None and (stress - full) >= 0.25


def theme_daily_returns(
    tickers: list[str],
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    exposure_log: list[dict[str, Any]],
    theme_map: dict[str, str],
) -> list[dict[str, Any]]:
    rows = daily_ticker_contributions(tickers, price_data, trading_dates, exposure_log)
    by_date_theme: dict[tuple[str, str], float] = defaultdict(float)
    for row in rows:
        by_date_theme[(row["date"], theme_map.get(row["ticker"], "Other / Uncategorized"))] += row["contribution"]
    result: list[dict[str, Any]] = []
    dates = sorted({row["date"] for row in rows})
    for date_str in dates:
        for theme in THEME_BUCKETS:
            result.append({"date": date_str, "theme": theme, "return": by_date_theme.get((date_str, theme), 0.0)})
    return result


def returns_for_dates(theme_rows: list[dict[str, Any]], date_set: set[str]) -> dict[str, list[float]]:
    result: dict[str, list[float]] = defaultdict(list)
    for row in theme_rows:
        if row["date"] in date_set:
            result[row["theme"]].append(float(row["return"]))
    return dict(result)


def max_drawdown_from_returns(returns: list[float]) -> float:
    nav = 1.0
    peak = 1.0
    worst = 0.0
    for ret in returns:
        nav *= 1.0 + ret
        peak = max(peak, nav)
        worst = min(worst, nav / peak - 1.0)
    return worst


def effective_number(shares: list[float]) -> float | None:
    positive = [abs(share) for share in shares if abs(share) > 0]
    total = sum(positive)
    if total <= 0:
        return None
    normalized = [value / total for value in positive]
    hhi = sum(value * value for value in normalized)
    return 1.0 / hhi if hhi else None


def determine_final_verdict(
    history_days: int,
    risk_on_cluster: bool,
    space_energy_drawdown_share: float,
    top_theme_drawdown_share: float,
    top_ticker_drawdown_share: float,
) -> str:
    if history_days < 252:
        return "INCONCLUSIVE_REQUIRES_LONGER_HISTORY"
    if risk_on_cluster:
        return "RISK_ON_CLUSTER_CONFIRMED"
    if space_energy_drawdown_share >= 0.55:
        return "SPACE_ENERGY_DOMINANT_RISK"
    if top_ticker_drawdown_share >= 0.45:
        return "SINGLE_TICKER_DOMINANT_RISK"
    if top_theme_drawdown_share >= 0.50:
        return "SINGLE_THEME_DOMINANT_RISK"
    return "THEME_RISK_WELL_DIVERSIFIED"


def build_summary_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    lines = [
        "# Phase 7.5 Theme Internal Risk Attribution",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        "## Scope",
        "",
        f"- Engine: `mypeice_theme_engine`",
        f"- Timing mode: `{meta['timing_mode']}`",
        f"- Frozen strategies: `{', '.join(meta['strategy_ids'])}`",
        f"- Window: `{meta['start_date']}` to `{meta['end_date']}`",
        f"- Basket constituents changed: `False`",
        f"- Frozen strategy rules changed: `False`",
        f"- Phase5 legacy deployable evaluation used: `False`",
        f"- Theme attribution method: `{meta['theme_attribution_method']}`",
        "",
        "## Headline Findings",
        "",
    ]
    for strategy, data in report["strategies"].items():
        lines.append(
            f"- `{strategy}`: episodes `{data['drawdown_episode_count']}`, "
            f"top theme drawdown share `{safe_round(data['top_theme_drawdown_share'])}`, "
            f"top ticker drawdown share `{safe_round(data['top_ticker_drawdown_share'])}`, "
            f"risk-on cluster `{data['risk_on_cluster_flag']}`"
        )
    lines.extend([
        "",
        "## Uncategorized Tickers",
        "",
        ", ".join(report["uncategorized_tickers"]) if report["uncategorized_tickers"] else "None.",
        "",
        "## Notes",
        "",
        report["notes"],
        "",
    ])
    return "\n".join(lines)


def run_strategy(
    phase5: Any,
    frozen_strategies: dict[str, dict[str, Any]],
    strategy: str,
    price_data: dict[str, dict[date, float]],
    trading_dates: list[date],
    market_context: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    strategy_cfg = frozen_strategies[strategy]
    tickers = phase5.BASKET_DEFINITIONS[strategy_cfg["basket"]]
    theme_map = build_theme_map(tickers)
    basket_index = phase5.build_basket_index(tickers, price_data, trading_dates)
    basket_returns = phase61.build_basket_returns_from_index(basket_index, trading_dates)
    rules = {k: v for k, v in strategy_cfg.items() if k not in {"phase", "basket", "rebalance_freq"}}
    decisions = phase61.compute_daily_risk_decisions(
        trading_dates=trading_dates,
        basket_returns=basket_returns,
        basket_index=basket_index,
        rules=rules,
    )
    nav_curve, trades, exposure_log = phase61.simulate_basket(
        tickers=tickers,
        price_data=price_data,
        trading_dates=trading_dates,
        decisions=decisions,
        tc_bps=10,
        slip_bps=10,
        rebalance_freq=strategy_cfg.get("rebalance_freq", "monthly"),
        initial_cash=INITIAL_CASH,
        timing_mode=TIMING_MODE,
        strategy_id=strategy,
    )
    episodes = detect_drawdown_episodes(strategy, nav_curve, exposure_log, market_context)
    ticker_rows: list[dict[str, Any]] = []
    theme_rows: list[dict[str, Any]] = []
    for episode in episodes:
        per_ticker = attribute_episode_by_ticker(
            strategy, episode, tickers, price_data, trading_dates, exposure_log, theme_map
        )
        ticker_rows.extend(per_ticker)
        theme_rows.extend(attribute_episode_by_theme(per_ticker))

    daily_ticker_rows = daily_ticker_contributions(tickers, price_data, trading_dates, exposure_log)
    theme_return_rows = theme_daily_returns(tickers, price_data, trading_dates, exposure_log, theme_map)
    qqq_returns_by_date = {
        trading_dates[idx].isoformat(): simple_return(price_data, "QQQ", trading_dates[idx - 1], trading_dates[idx]) or 0.0
        for idx in range(1, len(trading_dates))
    }
    all_return_dates = {row["date"] for row in theme_return_rows}
    drawdown_dates = {
        d.isoformat()
        for episode in episodes
        for d in date_slice(trading_dates, episode["start_date"], episode["trough_date"])
    }
    worst_portfolio_days = {
        date_str for date_str, _ in sorted(
            _portfolio_daily_returns(nav_curve).items(),
            key=lambda item: item[1],
        )[:10]
    }
    regime_sets = phase7.regime_date_sets(market_context)
    views = {
        "full_period": all_return_dates,
        "bull_regime": regime_sets.get("bull", set()),
        "bear_regime": regime_sets.get("bear", set()),
        "sideways_regime": regime_sets.get("sideways", set()),
        "drawdown_episodes_only": drawdown_dates,
        "top_10_worst_portfolio_days_only": worst_portfolio_days,
    }
    full_stats = theme_correlation_stats(returns_for_dates(theme_return_rows, views["full_period"]))
    correlation_rows: list[dict[str, Any]] = []
    for view, dates in views.items():
        stats = theme_correlation_stats(returns_for_dates(theme_return_rows, dates))
        delta = None
        if stats["average_pairwise_correlation"] is not None and full_stats["average_pairwise_correlation"] is not None:
            delta = stats["average_pairwise_correlation"] - full_stats["average_pairwise_correlation"]
        correlation_rows.append({
            "strategy_id": strategy,
            "view": view,
            "date_count": len(dates),
            "average_pairwise_correlation": safe_round(stats["average_pairwise_correlation"]),
            "max_pairwise_correlation": safe_round(stats["max_pairwise_correlation"]),
            "correlation_delta_vs_full_period": safe_round(delta),
            "risk_on_cluster_flag": view in {"drawdown_episodes_only", "top_10_worst_portfolio_days_only"} and (delta or 0) >= 0.25,
        })

    removal_rows = build_theme_removal_rows(strategy, tickers, theme_map, theme_return_rows, episodes)
    concentration_row = build_concentration_row(
        strategy, tickers, theme_map, theme_return_rows, daily_ticker_rows, ticker_rows, theme_rows
    )
    special_rows = build_space_energy_rows(strategy, theme_return_rows, ticker_rows, qqq_returns_by_date)
    top_theme_share = concentration_row["top_theme_drawdown_contribution"] or 0.0
    top_ticker_share = concentration_row["top_1_ticker_drawdown_contribution"] or 0.0
    space_energy_share = sum(
        abs(float(row["contribution_to_drawdown"]))
        for row in theme_rows
        if row["theme"] in {"Space", "Energy"}
    ) / (sum(abs(float(row["contribution_to_drawdown"])) for row in theme_rows) or 1.0)
    risk_cluster = any(row["risk_on_cluster_flag"] for row in correlation_rows)
    return {
        "strategy_id": strategy,
        "tickers": tickers,
        "theme_map": theme_map,
        "nav_curve": nav_curve,
        "trades": trades,
        "exposure_log": exposure_log,
        "episodes": episodes,
        "ticker_rows": ticker_rows,
        "theme_rows": theme_rows,
        "correlation_rows": correlation_rows,
        "removal_rows": removal_rows,
        "concentration_row": concentration_row,
        "special_rows": special_rows,
        "summary": {
            "drawdown_episode_count": len(episodes),
            "top_theme_drawdown_share": safe_round(top_theme_share),
            "top_ticker_drawdown_share": safe_round(top_ticker_share),
            "space_energy_drawdown_share": safe_round(space_energy_share),
            "risk_on_cluster_flag": risk_cluster,
        },
    }


def _portfolio_daily_returns(nav_curve: list[tuple[date, float]]) -> dict[str, float]:
    result: dict[str, float] = {}
    for idx in range(1, len(nav_curve)):
        prev = nav_curve[idx - 1][1]
        cur = nav_curve[idx][1]
        if prev > 0:
            result[nav_curve[idx][0].isoformat()] = cur / prev - 1.0
    return result


def build_theme_removal_rows(
    strategy: str,
    tickers: list[str],
    theme_map: dict[str, str],
    theme_return_rows: list[dict[str, Any]],
    episodes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    theme_returns_by_date: dict[str, dict[str, float]] = defaultdict(dict)
    for row in theme_return_rows:
        theme_returns_by_date[row["date"]][row["theme"]] = float(row["return"])
    drawdown_dates = [
        d for episode in episodes
        for d in sorted(theme_returns_by_date)
        if episode["start_date"] <= d <= episode["trough_date"]
    ]
    original_returns = [sum(theme_returns_by_date[d].values()) for d in drawdown_dates]
    original_dd = max_drawdown_from_returns(original_returns) if original_returns else 0.0
    full_totals: dict[str, float] = defaultdict(float)
    for row in theme_return_rows:
        full_totals[row["theme"]] += float(row["return"])
    rows: list[dict[str, Any]] = []
    for theme in THEME_BUCKETS:
        adjusted_returns = [
            sum(value for key, value in theme_returns_by_date[d].items() if key != theme)
            for d in drawdown_dates
        ]
        adjusted_dd = max_drawdown_from_returns(adjusted_returns) if adjusted_returns else 0.0
        reduction = abs(original_dd) - abs(adjusted_dd)
        return_loss = full_totals.get(theme, 0.0)
        rows.append({
            "strategy_id": strategy,
            "removed_theme": theme,
            "original_max_drawdown": safe_round(original_dd),
            "adjusted_max_drawdown": safe_round(adjusted_dd),
            "drawdown_reduction": safe_round(reduction),
            "return_loss_full_period_proxy": safe_round(return_loss),
            "net_benefit_score": safe_round(reduction - max(return_loss, 0.0)),
        })
    return rows


def top_abs_share(values: list[float], count: int) -> float | None:
    denom = sum(abs(value) for value in values)
    if denom <= 0:
        return None
    return sum(sorted((abs(value) for value in values), reverse=True)[:count]) / denom


def build_concentration_row(
    strategy: str,
    tickers: list[str],
    theme_map: dict[str, str],
    theme_return_rows: list[dict[str, Any]],
    daily_ticker_rows: list[dict[str, Any]],
    ticker_rows: list[dict[str, Any]],
    theme_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    theme_returns: dict[str, float] = defaultdict(float)
    for row in theme_return_rows:
        theme_returns[row["theme"]] += float(row["return"])
    ticker_drawdowns: dict[str, float] = defaultdict(float)
    for row in ticker_rows:
        ticker_drawdowns[row["ticker"]] += float(row["contribution_to_drawdown"])
    theme_drawdowns: dict[str, float] = defaultdict(float)
    for row in theme_rows:
        theme_drawdowns[row["theme"]] += float(row["contribution_to_drawdown"])
    ticker_return_proxy: dict[str, float] = defaultdict(float)
    for row in daily_ticker_rows:
        ticker_return_proxy[row["ticker"]] += float(row["contribution"])
    return {
        "strategy_id": strategy,
        "top_theme_return_contribution": safe_round(top_abs_share(list(theme_returns.values()), 1)),
        "top_theme_drawdown_contribution": safe_round(top_abs_share(list(theme_drawdowns.values()), 1)),
        "top_1_ticker_return_contribution": safe_round(top_abs_share(list(ticker_return_proxy.values()), 1)),
        "top_3_ticker_return_contribution": safe_round(top_abs_share(list(ticker_return_proxy.values()), 3)),
        "top_5_ticker_return_contribution": safe_round(top_abs_share(list(ticker_return_proxy.values()), 5)),
        "top_1_ticker_drawdown_contribution": safe_round(top_abs_share(list(ticker_drawdowns.values()), 1)),
        "top_3_ticker_drawdown_contribution": safe_round(top_abs_share(list(ticker_drawdowns.values()), 3)),
        "top_5_ticker_drawdown_contribution": safe_round(top_abs_share(list(ticker_drawdowns.values()), 5)),
        "effective_number_of_themes": safe_round(effective_number(list(theme_drawdowns.values()))),
        "effective_number_of_tickers": safe_round(effective_number(list(ticker_drawdowns.values()))),
    }


def build_space_energy_rows(
    strategy: str,
    theme_return_rows: list[dict[str, Any]],
    ticker_rows: list[dict[str, Any]],
    qqq_returns_by_date: dict[str, float],
) -> list[dict[str, Any]]:
    dates = sorted({row["date"] for row in theme_return_rows})
    by_theme_date: dict[str, dict[str, float]] = defaultdict(dict)
    for row in theme_return_rows:
        by_theme_date[row["theme"]][row["date"]] = float(row["return"])
    returns_by_theme = {
        theme: [by_theme_date[theme].get(date_str, 0.0) for date_str in dates]
        for theme in THEME_BUCKETS
    }
    full_basket = [
        sum(by_theme_date[theme].get(date_str, 0.0) for theme in THEME_BUCKETS)
        for date_str in dates
    ]
    qqq_returns = [qqq_returns_by_date.get(date_str, 0.0) for date_str in dates]
    rows: list[dict[str, Any]] = []
    for theme in ("Space", "Energy"):
        theme_returns = returns_by_theme.get(theme, [])
        other = "Energy" if theme == "Space" else "Space"
        drawdown_rows = [row for row in ticker_rows if row["theme_bucket"] == theme]
        drawdown = sum(float(row["contribution_to_drawdown"]) for row in drawdown_rows)
        total_drawdown = sum(abs(float(row["contribution_to_drawdown"])) for row in ticker_rows) or 1.0
        worst_episode = ""
        if drawdown_rows:
            by_episode: dict[str, float] = defaultdict(float)
            for row in drawdown_rows:
                by_episode[row["episode_id"]] += float(row["contribution_to_drawdown"])
            worst_episode = min(by_episode.items(), key=lambda item: item[1])[0]
        rows.append({
            "strategy_id": strategy,
            "theme": theme,
            "return_contribution": safe_round(sum(theme_returns)),
            "drawdown_contribution": safe_round(drawdown),
            "worst_episode_contribution": worst_episode,
            "correlation_with_QQQ": safe_round(pearson_corr(theme_returns, qqq_returns)),
            "correlation_with_Energy" if theme == "Space" else "correlation_with_Space": safe_round(
                pearson_corr(theme_returns, returns_by_theme.get(other, []))
            ),
            "correlation_with_full_basket": safe_round(pearson_corr(theme_returns, full_basket)),
            "drives_top_drawdown_episodes": abs(drawdown) / total_drawdown >= 0.30,
        })
    return rows


def main() -> None:
    phase5 = phase61._load_phase5_module()
    frozen_strategies = phase61.load_frozen_strategies(phase61.STRATEGY_RULES_PATH)
    all_tickers = list(set(phase5.ALL_UNIVERSE + phase5.POWER_GRID_TICKERS + phase5.BENCHMARK_TICKERS + ["^VIX"]))
    price_data = phase5.fetch_price_series(all_tickers, phase5.START_DATE, phase5.END_DATE)
    trading_dates = phase5.get_trading_dates(price_data)
    market_context = phase7.build_market_context(trading_dates, price_data)

    all_episode_rows: list[dict[str, Any]] = []
    all_theme_rows: list[dict[str, Any]] = []
    all_ticker_rows: list[dict[str, Any]] = []
    all_correlation_rows: list[dict[str, Any]] = []
    all_removal_rows: list[dict[str, Any]] = []
    all_concentration_rows: list[dict[str, Any]] = []
    all_special_rows: list[dict[str, Any]] = []
    strategy_summaries: dict[str, Any] = {}
    uncategorized: set[str] = set()

    for strategy in TARGET_STRATEGIES:
        result = run_strategy(phase5, frozen_strategies, strategy, price_data, trading_dates, market_context)
        all_episode_rows.extend(result["episodes"])
        all_theme_rows.extend(result["theme_rows"])
        all_ticker_rows.extend(result["ticker_rows"])
        all_correlation_rows.extend(result["correlation_rows"])
        all_removal_rows.extend(result["removal_rows"])
        all_concentration_rows.append(result["concentration_row"])
        all_special_rows.extend(result["special_rows"])
        strategy_summaries[strategy] = result["summary"]
        uncategorized.update(ticker for ticker, theme in result["theme_map"].items() if theme == "Other / Uncategorized")

    risk_cluster = any(row["risk_on_cluster_flag"] for row in all_correlation_rows)
    top_theme = max((row["top_theme_drawdown_contribution"] or 0.0 for row in all_concentration_rows), default=0.0)
    top_ticker = max((row["top_1_ticker_drawdown_contribution"] or 0.0 for row in all_concentration_rows), default=0.0)
    space_energy = max((summary["space_energy_drawdown_share"] or 0.0 for summary in strategy_summaries.values()), default=0.0)
    final_verdict = determine_final_verdict(len(trading_dates), risk_cluster, space_energy, top_theme, top_ticker)
    report = {
        "meta": {
            "generated_at": date.today().isoformat(),
            "start_date": trading_dates[0].isoformat(),
            "end_date": trading_dates[-1].isoformat(),
            "history_days": len(trading_dates),
            "timing_mode": TIMING_MODE,
            "strategy_ids": TARGET_STRATEGIES,
            "theme_attribution_method": "primary_theme_map_equal_weight_constituent_returns_scaled_to_realized_strategy_drawdown",
            "phase5_legacy_deployable_evaluation_used": False,
            "strategy_rule_changes": False,
            "basket_constituent_changes": False,
        },
        "final_verdict": final_verdict,
        "strategies": strategy_summaries,
        "uncategorized_tickers": sorted(uncategorized),
        "acceptance_checks": {
            "live_safe_only": True,
            "frozen_strategies_only": True,
            "drawdown_episodes_traceable": bool(all_episode_rows),
            "theme_attribution_rows": len(all_theme_rows),
            "ticker_attribution_rows": len(all_ticker_rows),
            "correlation_views": sorted({row["view"] for row in all_correlation_rows}),
            "uncategorized_tickers_explicitly_listed": True,
        },
        "notes": "This audit does not modify basket constituents, frozen rules, strategies, thresholds, rotation, or LLM scoring. Contributions are diagnostic attribution, not a deployable strategy change.",
    }

    write_csv(EPISODES_CSV, all_episode_rows, [
        "strategy_id", "episode_id", "start_date", "trough_date", "recovery_date", "end_date",
        "peak_to_trough_loss", "duration_days", "recovery_duration_days", "regime_label",
        "average_exposure", "active_exposure", "breached_5pct", "breached_8pct",
        "breached_12pct", "breached_15pct",
    ])
    write_csv(THEME_ATTRIBUTION_CSV, all_theme_rows, [
        "strategy_id", "episode_id", "theme", "contribution_to_drawdown",
        "contribution_pct_of_total_drawdown", "average_weight_during_episode",
        "worst_theme_day", "largest_ticker_contributor_in_theme",
    ])
    write_csv(TICKER_ATTRIBUTION_CSV, all_ticker_rows, [
        "strategy_id", "episode_id", "ticker", "contribution_to_drawdown",
        "contribution_pct_of_total_drawdown", "average_weight", "max_weight",
        "worst_day_return", "worst_day_contribution", "theme_bucket",
    ])
    write_csv(CORRELATION_CSV, all_correlation_rows, [
        "strategy_id", "view", "date_count", "average_pairwise_correlation",
        "max_pairwise_correlation", "correlation_delta_vs_full_period", "risk_on_cluster_flag",
    ])
    write_csv(REMOVAL_CSV, all_removal_rows, [
        "strategy_id", "removed_theme", "original_max_drawdown", "adjusted_max_drawdown",
        "drawdown_reduction", "return_loss_full_period_proxy", "net_benefit_score",
    ])
    write_csv(CONCENTRATION_CSV, all_concentration_rows, [
        "strategy_id", "top_theme_return_contribution", "top_theme_drawdown_contribution",
        "top_1_ticker_return_contribution", "top_3_ticker_return_contribution",
        "top_5_ticker_return_contribution", "top_1_ticker_drawdown_contribution",
        "top_3_ticker_drawdown_contribution", "top_5_ticker_drawdown_contribution",
        "effective_number_of_themes", "effective_number_of_tickers",
    ])
    special_fields = [
        "strategy_id", "theme", "return_contribution", "drawdown_contribution",
        "worst_episode_contribution", "correlation_with_QQQ", "correlation_with_Energy",
        "correlation_with_Space", "correlation_with_full_basket", "drives_top_drawdown_episodes",
    ]
    normalized_special = []
    for row in all_special_rows:
        normalized_special.append({field: row.get(field, "") for field in special_fields})
    write_csv(SPACE_ENERGY_CSV, normalized_special, special_fields)
    REPORT_JSON.write_text(json.dumps(report, indent=2))
    SUMMARY_MD.write_text(build_summary_markdown(report))
    print(json.dumps({"final_verdict": final_verdict, "episodes": len(all_episode_rows)}, indent=2))


if __name__ == "__main__":
    main()
