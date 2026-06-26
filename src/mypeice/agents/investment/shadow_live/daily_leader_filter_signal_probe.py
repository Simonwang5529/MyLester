"""Daily signal-only leader filter probe.

Builds point-in-time daily leader-filter rows from OHLCV data, then reuses the
leader-filter edge summary. This is not same-pipeline shadow evidence and does
not produce execution decisions.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any

from mypeice.agents.investment.relative_strength import RelativeStrengthEngine
from mypeice.agents.investment.shadow_live.selector_leader_filter import (
    classify_selector_leader_filter,
)
from mypeice.agents.investment.shadow_live.phase13_leader_filter_edge_summary import (
    build_leader_filter_edge_summary,
)
from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (
    forward_return,
    qqq_alpha,
)


HORIZONS = (5, 10, 21)
LOOKBACK_52W = 252
MIN_HISTORY_DAYS = 63


def build_daily_leader_filter_signal_probe(
    daily_panel_rows: list[dict[str, Any]],
    *,
    start_date: str,
    end_date: str | None = None,
    benchmark: str = "QQQ",
    horizons: tuple[int, ...] = HORIZONS,
    top_n: int = 5,
    min_effective_n: float = 20.0,
    newey_west_lag_by_horizon: dict[int, int] | None = None,
) -> dict[str, Any]:
    panel = _build_panel(daily_panel_rows)
    benchmark = str(benchmark or "QQQ").upper()
    rows = build_daily_leader_rows(
        panel,
        start_date=start_date,
        end_date=end_date,
        benchmark=benchmark,
        horizons=horizons,
    )
    leader_summary = build_leader_filter_edge_summary(
        rows,
        horizons=horizons,
        top_n=top_n,
        min_effective_n=min_effective_n,
        newey_west_lag_by_horizon=newey_west_lag_by_horizon,
    )
    return {
        "source": "daily_leader_filter_signal_probe",
        "warning": "signal-only daily probe; not same-pipeline execution evidence",
        "benchmark": benchmark,
        "start_date": start_date,
        "end_date": end_date,
        "row_count": len(rows),
        "candidate_rows": rows,
        "leader_summary": leader_summary,
        "evidence_grade": {
            "grade": "low_grade_hypothesis_generation",
            "promotion_status": "promotes_nothing",
            "source_contract": "daily_ohlcv_live_formula_signal_only_panel",
            "claim_scope": "daily_close_leader_filter_formula_probe_not_lester_execution_alpha",
            "limitations": [
                "not_same_pipeline_as_lester_30m_shadow",
                "no_orb_vwap_or_selection_trace",
                "current_pool_survivorship_possible",
                "daily_close_signal_assumes_features_known_at_as_of_close",
                "uses_daily_close_quote_proxy_not_intraday_snapshot_quote",
                "uses_raw_relative_strength_score_not_api_adjusted_rs_percentile",
                "requires same-pipeline forward capture before execution promotion",
            ],
        },
    }


def build_daily_leader_rows(
    panel: dict[str, list[dict[str, Any]]],
    *,
    start_date: str,
    end_date: str | None,
    benchmark: str,
    horizons: tuple[int, ...],
) -> list[dict[str, Any]]:
    benchmark = benchmark.upper()
    benchmark_dates = [
        str(row.get("date") or "")
        for row in panel.get(benchmark, [])
        if str(row.get("date") or "") >= start_date
        and (end_date is None or str(row.get("date") or "") <= end_date)
    ]
    out: list[dict[str, Any]] = []
    price_service = _DailyClosePriceService(panel)
    rs_engine = RelativeStrengthEngine(price_service, benchmark=benchmark)
    for as_of in benchmark_dates:
        price_service.set_as_of(as_of)
        raw_rows = []
        symbols = [
            ticker
            for ticker, series in panel.items()
            if ticker != benchmark and _has_date(series, as_of)
        ]
        rs_results = rs_engine.analyze(
            symbols,
            include_5d=False,
            include_21d=True,
            as_of=as_of,
        )
        rs_by_ticker = {
            str(row.get("ticker") or "").upper(): row
            for row in rs_results.get("tickers", [])
        }
        for ticker, series in panel.items():
            if ticker == benchmark:
                continue
            if not _has_date(series, as_of):
                continue
            features = _features_for_ticker(panel, ticker, as_of)
            if not features.get("has_min_history"):
                continue
            rs_row = rs_by_ticker.get(ticker)
            if not rs_row:
                continue
            raw_rows.append({"ticker": ticker, **features, **_live_formula_features(rs_row, features)})
        if not raw_rows:
            continue
        _attach_live_formula_leader_labels(raw_rows)
        for rank, row in enumerate(sorted(raw_rows, key=lambda item: item["leader_filter_score"], reverse=True), start=1):
            candidate = _candidate_row(panel, row, as_of=as_of, rank=rank, benchmark=benchmark, horizons=horizons)
            out.append(candidate)
    return out


def _features_for_ticker(
    panel: dict[str, list[dict[str, Any]]],
    ticker: str,
    as_of: str,
) -> dict[str, Any]:
    series = panel.get(ticker) or []
    idx = _date_index(series, as_of)
    if idx is None:
        return {"has_min_history": False}
    close = _float_or_none(series[idx].get("close"))
    if close is None or close <= 0:
        return {"has_min_history": False}
    history = series[: idx + 1]
    return_21 = _lookback_return(history, 21)
    return_63 = _lookback_return(history, 63)
    return_126 = _lookback_return(history, 126)
    high_252 = _rolling_max(history, "high", LOOKBACK_52W)
    sma20 = _rolling_mean(history, "close", 20)
    sma50 = _rolling_mean(history, "close", 50)
    sma150 = _rolling_mean(history, "close", 150)
    sma200 = _rolling_mean(history, "close", 200)
    adv20 = _avg_dollar_volume(history, 20)
    atr14 = _atr_pct(history, 14)
    has_min_history = len(history) >= MIN_HISTORY_DAYS and return_63 is not None
    near_high = close / high_252 if high_252 and high_252 > 0 else None
    extension_pct = close / sma20 - 1.0 if sma20 and sma20 > 0 else None
    ma_trend = (
        close > sma50 and sma50 > sma150
        if sma50 is not None and sma150 is not None
        else close > sma50
        if sma50 is not None
        else None
    )
    return {
        "has_min_history": has_min_history,
        "close": close,
        "return_21d": return_21,
        "return_63d": return_63,
        "return_126d": return_126,
        "near_52w_high": near_high,
        "sma20": sma20,
        "sma50": sma50,
        "sma150": sma150,
        "sma200": sma200,
        "ma_trend": ma_trend,
        "avg_dollar_volume_20d": adv20,
        "atr_pct_14d": atr14,
        "extension_pct_20d": extension_pct,
    }


def _live_formula_features(rs_row: dict[str, Any], features: dict[str, Any]) -> dict[str, Any]:
    avg_dollar_volume = _float_or_none(features.get("avg_dollar_volume_20d"))
    liquidity_score = _liquidity_score(avg_dollar_volume)
    return_21d = _float_or_none(rs_row.get("ticker_return_21d"))
    momentum = (
        round(max(0.0, min(100.0, 50.0 + return_21d * 120.0)), 2)
        if return_21d is not None else None
    )
    return {
        "rs_score": _float_or_none(rs_row.get("rs_score")),
        "rs_status": rs_row.get("rs_status"),
        "rs_1d": _float_or_none(rs_row.get("rs_1d")),
        "rs_vs_basket": _float_or_none(rs_row.get("rs_vs_basket")),
        "ticker_return_21d": return_21d,
        "momentum": momentum,
        "liquidity_score": liquidity_score,
        "volume_ratio": _float_or_none(rs_row.get("volume_ratio")),
        "range_quality": _float_or_none(rs_row.get("range_quality")),
        "distance_from_low": _float_or_none(rs_row.get("distance_from_low")),
    }


def _attach_live_formula_leader_labels(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        active_values = {
            "rs_score": row.get("rs_score"),
            "momentum": row.get("momentum"),
            "liquidity": row.get("liquidity_score"),
            "price_vs_52w_high": row.get("near_52w_high"),
            "above_20dma": _above_moving_average(row, "sma20"),
            "above_50dma": _above_moving_average(row, "sma50"),
        }
        row.update(classify_selector_leader_filter(
            row={"active_factor_values": active_values},
            score={},
            evidence={},
            unified={},
        ))


def _candidate_row(
    panel: dict[str, list[dict[str, Any]]],
    row: dict[str, Any],
    *,
    as_of: str,
    rank: int,
    benchmark: str,
    horizons: tuple[int, ...],
) -> dict[str, Any]:
    ticker = str(row["ticker"]).upper()
    candidate = {
        "as_of": as_of,
        "timestamp": as_of,
        "ticker": ticker,
        "rank": rank,
        "score": row["leader_filter_score"],
        "leader_filter_pass": row["leader_filter_pass"],
        "leader_filter_status": row["leader_filter_status"],
        "leader_filter_score": row["leader_filter_score"],
        "leader_filter_role": "daily_signal_only_filter_label",
        "leader_filter_alpha_status": "not_validated_for_lester_execution",
        "setup_family": _daily_setup_family(row),
        "raw_signal_source": "daily_leader_filter_live_formula_probe",
        "rs_score": row.get("rs_score"),
        "momentum": row.get("momentum"),
        "liquidity_score": row.get("liquidity_score"),
        "rs_status": row.get("rs_status"),
        "rs_1d": row.get("rs_1d"),
        "rs_vs_basket": row.get("rs_vs_basket"),
        "return_21d": row.get("return_21d"),
        "ticker_return_21d": row.get("ticker_return_21d"),
        "return_63d": row.get("return_63d"),
        "near_52w_high": row.get("near_52w_high"),
        "avg_dollar_volume_20d": row.get("avg_dollar_volume_20d"),
        "extension_pct_20d": row.get("extension_pct_20d"),
        "atr_pct_14d": row.get("atr_pct_14d"),
    }
    for horizon in horizons:
        candidate[f"fwd_{horizon}d_return"] = forward_return(panel, ticker, as_of, horizon)
        candidate[f"fwd_{horizon}d_alpha_vs_{benchmark.lower()}"] = qqq_alpha(panel, ticker, as_of, horizon)
        if benchmark == "QQQ":
            candidate[f"fwd_{horizon}d_alpha_vs_qqq"] = candidate[f"fwd_{horizon}d_alpha_vs_{benchmark.lower()}"]
    return candidate


def _daily_setup_family(row: dict[str, Any]) -> str:
    if row.get("leader_filter_status") == "pass":
        return "daily_leader"
    if (_float_or_none(row.get("extension_pct_20d")) or 0.0) >= 0.25:
        return "daily_extended_risk"
    if row.get("ma_trend") is True:
        return "daily_trend_nonleader"
    return "daily_nonleader"


class _DailyClosePriceService:
    def __init__(self, panel: dict[str, list[dict[str, Any]]]) -> None:
        self.panel = panel
        self.as_of: str | None = None

    def set_as_of(self, as_of: str) -> None:
        self.as_of = as_of

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        return {ticker.upper(): self.get_current_price(ticker) for ticker in tickers}

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        if self.as_of is None:
            return {}
        symbol = ticker.upper()
        series = self.panel.get(symbol) or []
        idx = _date_index(series, self.as_of)
        if idx is None:
            return {}
        row = series[idx]
        close = _float_or_none(row.get("close"))
        if close is None:
            return {}
        prev_close = _float_or_none(series[idx - 1].get("close")) if idx > 0 else None
        change_pct = (
            (close - prev_close) / prev_close * 100.0
            if prev_close is not None and prev_close > 0.0 else 0.0
        )
        return {
            "ticker": symbol,
            "price": close,
            "change_pct": round(change_pct, 4),
            "high": row.get("high"),
            "low": row.get("low"),
            "volume": row.get("volume"),
            "avg_volume_20d": _rolling_mean(series[: idx + 1], "volume", 20),
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        return [
            row for row in (self.panel.get(ticker.upper()) or [])
            if str(row.get("date") or "") >= start_date
            and str(row.get("date") or "") <= end_date
        ]


def _build_panel(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        date = str(row.get("date") or "")
        if not ticker or not date:
            continue
        panel[ticker].append(
            {
                "ticker": ticker,
                "date": date,
                "open": _float_or_none(row.get("open")),
                "high": _float_or_none(row.get("high")),
                "low": _float_or_none(row.get("low")),
                "close": _float_or_none(row.get("close")),
                "volume": _float_or_none(row.get("volume")),
            }
        )
    for series in panel.values():
        series.sort(key=lambda item: str(item.get("date") or ""))
    return dict(panel)


def _has_date(series: list[dict[str, Any]], as_of: str) -> bool:
    return any(str(row.get("date") or "") == as_of for row in series)


def _date_index(series: list[dict[str, Any]], as_of: str) -> int | None:
    for idx, row in enumerate(series):
        if str(row.get("date") or "") == as_of:
            return idx
    return None


def _lookback_return(history: list[dict[str, Any]], days: int) -> float | None:
    if len(history) <= days:
        return None
    start = _float_or_none(history[-days - 1].get("close"))
    end = _float_or_none(history[-1].get("close"))
    if start is None or end is None or start <= 0:
        return None
    return end / start - 1.0


def _rolling_mean(history: list[dict[str, Any]], field: str, days: int) -> float | None:
    values = [_float_or_none(row.get(field)) for row in history[-days:]]
    clean = [value for value in values if value is not None]
    if len(clean) < days:
        return None
    return statistics.fmean(clean)


def _rolling_max(history: list[dict[str, Any]], field: str, days: int) -> float | None:
    values = [_float_or_none(row.get(field)) for row in history[-days:]]
    clean = [value for value in values if value is not None]
    return max(clean) if clean else None


def _avg_dollar_volume(history: list[dict[str, Any]], days: int) -> float | None:
    values = []
    for row in history[-days:]:
        close = _float_or_none(row.get("close"))
        volume = _float_or_none(row.get("volume"))
        if close is not None and volume is not None:
            values.append(close * volume)
    if len(values) < days:
        return None
    return statistics.fmean(values)


def _liquidity_score(avg_dollar_volume: float | None) -> float | None:
    if avg_dollar_volume is None:
        return None
    if avg_dollar_volume >= 100_000_000:
        return 90.0
    if avg_dollar_volume >= 25_000_000:
        return 75.0
    if avg_dollar_volume >= 5_000_000:
        return 55.0
    return 25.0


def _above_moving_average(row: dict[str, Any], field: str) -> bool | None:
    close = _float_or_none(row.get("close"))
    average = _float_or_none(row.get(field))
    if close is None or average is None:
        return None
    return close > average


def _atr_pct(history: list[dict[str, Any]], days: int) -> float | None:
    if len(history) <= days:
        return None
    true_ranges = []
    for idx in range(len(history) - days, len(history)):
        row = history[idx]
        prev = history[idx - 1]
        high = _float_or_none(row.get("high"))
        low = _float_or_none(row.get("low"))
        prev_close = _float_or_none(prev.get("close"))
        close = _float_or_none(row.get("close"))
        if high is None or low is None or prev_close is None or close is None or close <= 0:
            continue
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        true_ranges.append(tr / close)
    if len(true_ranges) < days:
        return None
    return statistics.fmean(true_ranges)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed
