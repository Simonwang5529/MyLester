"""Real-price alpha validation for price-momentum gem signals.

This module intentionally uses only historical prices available at each event
date to create signals, then measures future benchmark-adjusted alpha. It is a
local research harness, not a live trading rule.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Protocol

from mypeice.agents.investment.alpha_backtest import (
    HORIZONS,
    AlphaBacktestFramework,
    EventRow,
    SimConfig,
)
from mypeice.agents.investment.dynamic_core import LARGE_CAP_POOL
from mypeice.agents.investment.watchlist import GEM_WATCHLIST

Frequency = Literal["daily", "weekly", "monthly"]


DEFAULT_ALPHA_UNIVERSE: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            "NVDA",
            "MSFT",
            "GOOGL",
            "TSLA",
            "PLTR",
            "AMD",
            "AVGO",
            *LARGE_CAP_POOL,
            *GEM_WATCHLIST,
            "NU",
        )
    )
)


class PriceProvider(Protocol):
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class RealAlphaConfig:
    start_date: date
    end_date: date
    universe: tuple[str, ...] = DEFAULT_ALPHA_UNIVERSE
    benchmark: str = "QQQ"
    frequency: Frequency = "weekly"
    one_month_threshold: float = 0.12
    three_month_threshold: float = 0.20
    breakdown_threshold: float = -0.15
    min_price: float = 2.0
    min_dollar_volume: float = 5_000_000.0
    include_breakdown_signals: bool = True


def build_real_momentum_dataset(
    price_provider: PriceProvider,
    config: RealAlphaConfig,
) -> tuple[list[EventRow], dict[str, Any]]:
    """Build EventRows from real yfinance prices without look-ahead.

    Signal construction uses only price/volume history up to ``event_date``:
    - 1-month breakout: 21-trading-day return above threshold and near 21D high.
    - 3-month breakout: 63-trading-day return above threshold and near 63D high.
    - momentum breakdown: 21D return below threshold and near 21D low.

    Future returns are filled only after the signal row is created.
    """
    if config.end_date < config.start_date:
        raise ValueError("end_date must be on or after start_date.")

    warmup_start = config.start_date - timedelta(days=150)
    today = datetime.now(timezone.utc).date()
    forward_end = min(config.end_date + timedelta(days=100), today)
    benchmark_series = _fetch_series(
        price_provider, config.benchmark, warmup_start, forward_end
    )
    benchmark_by_date = {p.day: p for p in benchmark_series}

    rows: list[EventRow] = []
    fetch_errors: dict[str, str] = {}
    ticker_counts: dict[str, int] = {}

    for ticker in config.universe:
        symbol = ticker.upper()
        if symbol == config.benchmark.upper():
            continue
        try:
            series = _fetch_series(price_provider, symbol, warmup_start, forward_end)
        except Exception as exc:
            fetch_errors[symbol] = f"{type(exc).__name__}: {exc}"
            continue

        generated = _generate_rows_for_ticker(
            ticker=symbol,
            series=series,
            benchmark_by_date=benchmark_by_date,
            config=config,
        )
        rows.extend(generated)
        ticker_counts[symbol] = len(generated)

    framework = AlphaBacktestFramework(
        price_provider=price_provider,
        benchmark=config.benchmark,
    )
    framework.assign_splits(rows)
    rows.sort(key=lambda r: (r.event_date, r.ticker, r.event_type))

    meta = {
        "universe_size": len(config.universe),
        "rows": len(rows),
        "fetch_errors": fetch_errors,
        "signals_by_ticker": dict(sorted(ticker_counts.items())),
        "method": (
            "Signals are generated from prior price/volume history only; "
            "future returns are used only for scoring after signal creation."
        ),
    }
    return rows, meta


def run_real_alpha_report(
    price_provider: PriceProvider,
    config: RealAlphaConfig,
    live_months: float = 0.0,
    portfolio_config: SimConfig | None = None,
) -> dict[str, Any]:
    """Return a compact report for local real-price alpha validation."""
    rows, meta = build_real_momentum_dataset(price_provider, config)
    framework = AlphaBacktestFramework(
        price_provider=price_provider,
        benchmark=config.benchmark,
    )
    report = framework.full_report(
        rows,
        live_months=live_months,
        portfolio_config=portfolio_config,
    )
    report["real_alpha_config"] = {
        "start_date": config.start_date.isoformat(),
        "end_date": config.end_date.isoformat(),
        "benchmark": config.benchmark,
        "frequency": config.frequency,
        "one_month_threshold": config.one_month_threshold,
        "three_month_threshold": config.three_month_threshold,
        "breakdown_threshold": config.breakdown_threshold,
        "min_price": config.min_price,
        "min_dollar_volume": config.min_dollar_volume,
        "include_breakdown_signals": config.include_breakdown_signals,
        "universe": list(config.universe),
    }
    if portfolio_config is not None:
        report["real_alpha_config"]["portfolio_config"] = {
            "label": portfolio_config.label,
            "max_position_pct": portfolio_config.max_position_pct,
            "stop_loss_pct": portfolio_config.stop_loss_pct,
            "slippage_bps": portfolio_config.slippage_bps,
            "spread_bps": portfolio_config.spread_bps,
            "use_tier_costs": portfolio_config.use_tier_costs,
            "regime_filter_pct": portfolio_config.regime_filter_pct,
            "vol_sizing": portfolio_config.vol_sizing,
        }
    report["real_alpha_meta"] = meta
    report["stability_diagnostics"] = _stability_diagnostics(rows)
    report["data_leakage_checks"] = [
        "Signal features use closes and volume at or before event_date.",
        "Forward 1D/5D/20D/60D returns are calculated only after the event row exists.",
        "Walk-forward windows train on earlier dates and test on later quarter windows.",
        "No current news, analyst targets, or future fundamentals are used in this test.",
    ]
    return report


def _stability_diagnostics(rows: list[EventRow]) -> dict[str, Any]:
    """Show where train/validation/test performance diverges."""
    return {
        "by_event_type": _group_stability(rows, lambda row: row.event_type, min_n=5),
        "by_ticker": _group_stability(rows, lambda row: row.ticker, min_n=3),
        "by_regime": _group_stability(rows, _regime_bucket, min_n=5),
        "worst_test_tickers": _worst_test_tickers(rows, limit=8),
        "interpretation": (
            "Use this to locate instability. Groups with strong train alpha but "
            "negative test alpha are likely overfit or regime-dependent."
        ),
    }


def _group_stability(
    rows: list[EventRow],
    key_fn: Any,
    *,
    min_n: int,
) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        if row.alpha_20d is None:
            continue
        key = str(key_fn(row))
        groups.setdefault(key, {"train": [], "val": [], "test": []})
        if row.split in groups[key]:
            groups[key][row.split].append(row.alpha_20d)

    out: list[dict[str, Any]] = []
    for key, split_values in groups.items():
        train = _split_stats(split_values["train"])
        val = _split_stats(split_values["val"])
        test = _split_stats(split_values["test"])
        if max(train["n"], val["n"], test["n"]) < min_n:
            continue
        out.append({
            "group": key,
            "train": train,
            "val": val,
            "test": test,
            "train_to_test_delta": _round_or_none(
                None if train["mean_alpha_20d"] is None or test["mean_alpha_20d"] is None
                else train["mean_alpha_20d"] - test["mean_alpha_20d"]
            ),
            "flag": _stability_flag(train, test),
        })

    out.sort(
        key=lambda item: (
            item["flag"] != "train_good_test_bad",
            -(item["train_to_test_delta"] or 0),
        )
    )
    return out


def _split_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean_alpha_20d": None, "positive_alpha_pct": None}
    positive = sum(1 for value in values if value > 0) / len(values)
    return {
        "n": len(values),
        "mean_alpha_20d": round(statistics.mean(values), 4),
        "positive_alpha_pct": round(positive, 4),
    }


def _stability_flag(train: dict[str, Any], test: dict[str, Any]) -> str:
    train_mean = train.get("mean_alpha_20d")
    test_mean = test.get("mean_alpha_20d")
    if train["n"] < 5 or test["n"] < 3 or train_mean is None or test_mean is None:
        return "small_sample"
    if train_mean > 0.03 and test_mean < 0:
        return "train_good_test_bad"
    if train_mean > 0 and test_mean > 0:
        return "stable_positive"
    return "unstable"


def _regime_bucket(row: EventRow) -> str:
    qqq_ret = row.qqq_return_20d
    if qqq_ret is None:
        return "unknown"
    if qqq_ret < 0:
        return "qqq_down"
    if qqq_ret < 0.03:
        return "qqq_flat_to_mild_up"
    return "qqq_strong_up"


def _worst_test_tickers(rows: list[EventRow], *, limit: int) -> list[dict[str, Any]]:
    test_rows = [row for row in rows if row.split == "test" and row.alpha_20d is not None]
    grouped: dict[str, list[float]] = {}
    for row in test_rows:
        grouped.setdefault(row.ticker, []).append(row.alpha_20d or 0.0)

    out = [
        {
            "ticker": ticker,
            **_split_stats(values),
        }
        for ticker, values in grouped.items()
    ]
    out.sort(key=lambda item: (item["mean_alpha_20d"] or 0))
    return out[:limit]


def _round_or_none(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def _generate_rows_for_ticker(
    ticker: str,
    series: list[_PricePoint],
    benchmark_by_date: dict[date, _PricePoint],
    config: RealAlphaConfig,
) -> list[EventRow]:
    rows: list[EventRow] = []
    step = _frequency_step(config.frequency)

    for idx in range(63, len(series) - max(HORIZONS)):
        point = series[idx]
        if point.day < config.start_date or point.day > config.end_date:
            continue
        if (idx - 63) % step != 0:
            continue
        if point.close < config.min_price:
            continue
        if _avg_dollar_volume(series[max(0, idx - 20): idx + 1]) < config.min_dollar_volume:
            continue

        ret_21 = _return(series[idx - 21].close, point.close)
        ret_63 = _return(series[idx - 63].close, point.close)
        high_21 = max(p.close for p in series[idx - 20: idx + 1])
        high_63 = max(p.close for p in series[idx - 62: idx + 1])
        low_21 = min(p.close for p in series[idx - 20: idx + 1])

        signals: list[tuple[str, str, float, int]] = []
        if ret_63 >= config.three_month_threshold and point.close >= high_63 * 0.98:
            signals.append(("3_month_breakout", "bullish", 0.85, 85))
        if ret_21 >= config.one_month_threshold and point.close >= high_21 * 0.98:
            signals.append(("1_month_breakout", "bullish", 0.75, 75))
        if (
            config.include_breakdown_signals
            and ret_21 <= config.breakdown_threshold
            and point.close <= low_21 * 1.02
        ):
            signals.append(("momentum_breakdown", "bearish", 0.65, 65))

        for event_type, direction, confidence, score in signals:
            row = EventRow(
                ticker=ticker,
                event_date=point.day,
                event_type=event_type,
                direction=direction,
                confidence=confidence,
                source_tier="real_yfinance_price_only",
                impact_score=score,
            )
            _fill_forward_returns(row, series, idx, benchmark_by_date)
            if row.alpha_20d is not None:
                rows.append(row)

    return rows


def _fill_forward_returns(
    row: EventRow,
    series: list[_PricePoint],
    idx: int,
    benchmark_by_date: dict[date, _PricePoint],
) -> None:
    base = series[idx].close
    base_benchmark = benchmark_by_date.get(row.event_date)
    if base <= 0 or base_benchmark is None or base_benchmark.close <= 0:
        return

    q_dates = sorted(benchmark_by_date)
    q_index = {day: i for i, day in enumerate(q_dates)}
    base_q_idx = q_index.get(row.event_date)
    if base_q_idx is None:
        return

    for horizon in HORIZONS:
        if idx + horizon >= len(series) or base_q_idx + horizon >= len(q_dates):
            continue
        future = series[idx + horizon]
        future_q = benchmark_by_date[q_dates[base_q_idx + horizon]]
        ticker_return = _return(base, future.close)
        benchmark_return = _return(base_benchmark.close, future_q.close)
        alpha = (
            benchmark_return - ticker_return
            if row.direction == "bearish"
            else ticker_return - benchmark_return
        )
        setattr(row, f"future_return_{horizon}d", round(ticker_return, 6))
        setattr(row, f"qqq_return_{horizon}d", round(benchmark_return, 6))
        setattr(row, f"alpha_{horizon}d", round(alpha, 6))


@dataclass(frozen=True)
class _PricePoint:
    day: date
    close: float
    volume: int


def _fetch_series(
    price_provider: PriceProvider,
    ticker: str,
    start_date: date,
    end_date: date,
) -> list[_PricePoint]:
    rows = price_provider.get_price_range(
        ticker,
        start_date.isoformat(),
        end_date.isoformat(),
    )
    series = [
        _PricePoint(
            day=date.fromisoformat(str(row["date"])[:10]),
            close=float(row["close"]),
            volume=int(row.get("volume") or 0),
        )
        for row in rows
        if row.get("date") and row.get("close")
    ]
    series.sort(key=lambda p: p.day)
    return series


def _frequency_step(frequency: Frequency) -> int:
    if frequency == "daily":
        return 1
    if frequency == "weekly":
        return 5
    if frequency == "monthly":
        return 21
    raise ValueError("frequency must be daily, weekly, or monthly")


def _return(start: float, end: float) -> float:
    return (end - start) / start if start else 0.0


def _avg_dollar_volume(points: list[_PricePoint]) -> float:
    if not points:
        return 0.0
    return statistics.mean(p.close * p.volume for p in points)
