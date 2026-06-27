#!/usr/bin/env python3
"""
Historical Flow Intelligence Engine V1 replay audit.

This audit reconstructs historical 1min OHLCV contexts and runs the actual
FlowIntelligenceEngine pipeline. It does not use historical replay
capital_flow.score or any proxy flow signal.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from mypeice.agents.investment.flow_intelligence import FlowIntelligenceEngine
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.style_rotation import STYLE_GROUPS
from pit_phase_report_diff import build_pit_phase_report_diff, write_pit_phase_report_diff


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_OUT_JSON = REPO_ROOT / "flow_intelligence_historical_replay_report.json"
DEFAULT_OUT_MD = REPO_ROOT / "flow_intelligence_historical_replay_summary.md"
DEFAULT_REPLAY_CSV = REPO_ROOT / "flow_intelligence_historical_replay_signals.csv"
DEFAULT_BUCKET_CSV = REPO_ROOT / "flow_intelligence_historical_replay_buckets.csv"
DEFAULT_PORTFOLIO_CSV = REPO_ROOT / "flow_intelligence_historical_replay_topn.csv"
DEFAULT_STATE_CSV = REPO_ROOT / "flow_intelligence_historical_replay_states.csv"
DEFAULT_INTRADAY_CACHE = REPO_ROOT / "tmp" / "flow_intelligence_historical_1min_cache.json"
DEFAULT_FORWARD_LEDGER = REPO_ROOT / "flow_intelligence_v1_signal_ledger.jsonl"
DEFAULT_TICKERS = ("NVDA", "AVGO", "AMD", "MRVL", "MSFT", "PLTR", "SMH")
HORIZONS = (1, 3, 5)
TOP_N = (1, 3, 5)
BUCKETS = ((0, 20), (20, 40), (40, 60), (60, 80), (80, 100))
ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class PitReplayContext:
    replay_timestamp: datetime
    replay_date: date
    calendar_session_type: str
    daily_context_as_of: date
    daily_bar_is_completed: bool


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0.0) / len(values), 6) if values else None


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _sharpe(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return round(statistics.mean(values) / stdev * math.sqrt(252), 6)


def _max_drawdown(values: list[float]) -> float | None:
    if not values:
        return None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in values:
        equity *= 1.0 + value
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return round(worst, 6)


def _parse_dt(value: str) -> datetime:
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _parse_day(value: str) -> date:
    return date.fromisoformat(str(value)[:10])


def _bucket_label(score: float) -> str:
    clipped = max(0.0, min(100.0, score))
    for lower, upper in BUCKETS:
        if lower <= clipped < upper or (upper == 100 and clipped <= 100):
            return f"{lower}-{upper}"
    return "unknown"


def _month_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (occurrence - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        first_next = date(year + 1, 1, 1)
    else:
        first_next = date(year, month + 1, 1)
    candidate = first_next - timedelta(days=1)
    while candidate.weekday() != weekday:
        candidate -= timedelta(days=1)
    return candidate


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed_holiday(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _nyse_holidays_for_year(year: int) -> set[date]:
    holidays = {
        _observed_holiday(date(year, 1, 1)),
        _month_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _month_weekday(year, 2, 0, 3),  # Presidents' Day
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed_holiday(date(year, 7, 4)),  # Independence Day
        _month_weekday(year, 9, 0, 1),  # Labor Day
        _month_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed_holiday(date(year, 12, 25)),  # Christmas Day
    }
    if year >= 2022:
        holidays.add(_observed_holiday(date(year, 6, 19)))  # Juneteenth
    return holidays


def _is_nyse_holiday(day: date) -> bool:
    holiday_years = {
        *_nyse_holidays_for_year(day.year - 1),
        *_nyse_holidays_for_year(day.year),
        *_nyse_holidays_for_year(day.year + 1),
    }
    return day in holiday_years


def _is_nyse_half_day(day: date) -> bool:
    if day.weekday() >= 5 or _is_nyse_holiday(day):
        return False
    thanksgiving = _month_weekday(day.year, 11, 3, 4)
    if day == thanksgiving + timedelta(days=1):
        return True
    if day.month == 7 and day.day == 3 and date(day.year, 7, 4).weekday() < 5:
        return True
    if day.month == 12 and day.day == 24:
        return True
    return False


def _nyse_session_type(day: date) -> str:
    if day.weekday() >= 5:
        return "weekend"
    if _is_nyse_holiday(day):
        return "holiday"
    if _is_nyse_half_day(day):
        return "half_day"
    return "regular"


def _previous_nyse_session(day: date) -> date:
    candidate = day - timedelta(days=1)
    while _nyse_session_type(candidate) in {"weekend", "holiday"}:
        candidate -= timedelta(days=1)
    return candidate


def _pit_replay_context(replay_time: datetime) -> PitReplayContext:
    local = replay_time.astimezone(ET)
    replay_date = local.date()
    session_type = _nyse_session_type(replay_date)
    if session_type in {"weekend", "holiday"}:
        return PitReplayContext(
            replay_timestamp=local,
            replay_date=replay_date,
            calendar_session_type=session_type,
            daily_context_as_of=_previous_nyse_session(replay_date),
            daily_bar_is_completed=False,
        )
    close_time = datetime.strptime("13:00", "%H:%M").time() if session_type == "half_day" else datetime.strptime("16:00", "%H:%M").time()
    if local.time() >= close_time:
        return PitReplayContext(
            replay_timestamp=local,
            replay_date=replay_date,
            calendar_session_type=session_type,
            daily_context_as_of=replay_date,
            daily_bar_is_completed=True,
        )
    return PitReplayContext(
        replay_timestamp=local,
        replay_date=replay_date,
        calendar_session_type=session_type,
        daily_context_as_of=_previous_nyse_session(replay_date),
        daily_bar_is_completed=False,
    )


class HistoricalIntradayReplayProvider:
    """Replay provider that returns only bars visible at the replay timestamp."""

    def __init__(self, bars_by_ticker: dict[str, list[dict[str, Any]]]) -> None:
        self.bars_by_ticker = {
            symbol.upper(): sorted(rows, key=lambda row: str(row.get("bar_time") or row.get("datetime") or row.get("date")))
            for symbol, rows in bars_by_ticker.items()
        }
        self.current_replay_time: datetime | None = None
        self.last_audit_by_ticker: dict[str, dict[str, Any]] = {}

    def set_replay_time(self, replay_time: str | datetime) -> None:
        self.current_replay_time = _parse_dt(replay_time) if isinstance(replay_time, str) else replay_time
        self.last_audit_by_ticker = {}

    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        symbol = str(ticker).upper()
        cutoff = self.current_replay_time
        if cutoff is None and as_of and "T" in str(as_of):
            cutoff = _parse_dt(str(as_of))
        rows: list[dict[str, Any]] = []
        future_count = 0
        for row in self.bars_by_ticker.get(symbol, []):
            raw_time = row.get("bar_time") or row.get("datetime") or row.get("date")
            if not raw_time:
                continue
            bar_time = _parse_dt(str(raw_time))
            if cutoff is not None and bar_time > cutoff:
                future_count += 1
                continue
            if cutoff is not None and bar_time.astimezone(timezone.utc).date() != cutoff.astimezone(timezone.utc).date():
                continue
            enriched = dict(row)
            enriched["ticker"] = symbol
            enriched["frequency_min"] = int(frequency)
            rows.append(enriched)
        self.last_audit_by_ticker[symbol] = {
            "replay_timestamp": cutoff.isoformat() if cutoff is not None else None,
            "max_intraday_bar_timestamp_used": rows[-1].get("bar_time") if rows else None,
            "number_of_intraday_bars_used": len(rows),
            "future_intraday_bars_detected": future_count > 0,
        }
        return rows


class PointInTimePriceService:
    """Clamp quote and range reads to the replay date."""

    def __init__(self, price_service: Any) -> None:
        self.price_service = price_service
        self.as_of: date | None = None

    def set_as_of(self, as_of: str | date | datetime) -> None:
        if isinstance(as_of, datetime):
            self.as_of = as_of.date()
        elif isinstance(as_of, date):
            self.as_of = as_of
        else:
            self.as_of = date.fromisoformat(str(as_of)[:10])

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        end = _parse_day(end_date)
        if self.as_of is not None:
            end = min(end, self.as_of)
        try:
            rows = self.price_service.get_price_range(ticker, start_date, end.isoformat())
        except Exception:
            return []
        return [
            row for row in rows
            if row.get("date") and _parse_day(str(row["date"])) <= end
        ]

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        if self.as_of is None:
            try:
                return self.price_service.get_current_price(ticker) or {}
            except Exception:
                return {}
        start = self.as_of - timedelta(days=35)
        rows = self.get_price_range(ticker, start.isoformat(), self.as_of.isoformat())
        rows = [row for row in rows if row.get("close") is not None]
        if not rows:
            return {}
        latest = rows[-1]
        previous = rows[-2] if len(rows) >= 2 else latest
        close = _safe_float(latest.get("close"))
        prev_close = _safe_float(previous.get("close"))
        volume = _safe_float(latest.get("volume"))
        prior_volumes = [
            _safe_float(row.get("volume"))
            for row in rows[-21:-1]
            if _safe_float(row.get("volume")) is not None
        ]
        avg_volume = sum(prior_volumes) / len(prior_volumes) if prior_volumes else None
        return {
            "ticker": str(ticker).upper(),
            "price": close,
            "change_pct": round((close - prev_close) / prev_close * 100, 4)
            if close is not None and prev_close not in (None, 0)
            else 0.0,
            "volume": volume,
            "high": _safe_float(latest.get("high")),
            "low": _safe_float(latest.get("low")),
            "open_price": _safe_float(latest.get("open")),
            "avg_volume_20d": avg_volume,
            "timestamp": latest.get("date"),
        }

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        return {
            str(ticker).upper(): self.get_current_price(str(ticker).upper())
            for ticker in tickers
        }


class YFinanceHistorical1MinProvider(HistoricalIntradayReplayProvider):
    """Historical 1min adapter with a JSON cache.

    yfinance usually limits 1m lookback depth, so coverage is recorded by the
    caller instead of silently claiming a full 90 trading-day sample.
    """

    def __init__(
        self,
        *,
        symbols: list[str],
        start: date,
        end: date,
        cache_path: Path = DEFAULT_INTRADAY_CACHE,
    ) -> None:
        self.cache_path = cache_path
        bars = self._load_or_fetch(symbols=symbols, start=start, end=end)
        super().__init__(bars)

    def _load_or_fetch(self, *, symbols: list[str], start: date, end: date) -> dict[str, list[dict[str, Any]]]:
        cache = self._read_cache()
        changed = False
        for symbol in sorted(set(symbols)):
            key = f"{symbol.upper()}|{start.isoformat()}|{end.isoformat()}|1m"
            if key in cache and cache[key]:
                continue
            cache[key] = self._fetch_symbol(symbol.upper(), start, end)
            changed = True
        if changed:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n")
        merged: dict[str, list[dict[str, Any]]] = {}
        for symbol in sorted(set(symbols)):
            key = f"{symbol.upper()}|{start.isoformat()}|{end.isoformat()}|1m"
            merged[symbol.upper()] = cache.get(key, [])
        return merged

    def _read_cache(self) -> dict[str, list[dict[str, Any]]]:
        if not self.cache_path.exists():
            return {}
        with self.cache_path.open() as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _fetch_symbol(symbol: str, start: date, end: date) -> list[dict[str, Any]]:
        rows_by_time: dict[str, dict[str, Any]] = {}
        for chunk_start, chunk_end in _date_chunks(start, end, max_days=7):
            for row in YFinanceHistorical1MinProvider._fetch_symbol_chunk(symbol, chunk_start, chunk_end):
                rows_by_time[str(row["bar_time"])] = row
        return [rows_by_time[key] for key in sorted(rows_by_time)]

    @staticmethod
    def _fetch_symbol_chunk(symbol: str, start: date, end: date) -> list[dict[str, Any]]:
        import yfinance as yf  # type: ignore[import-untyped]

        hist = yf.Ticker(symbol).history(
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            interval="1m",
            auto_adjust=True,
            prepost=True,
            timeout=20,
        )
        rows: list[dict[str, Any]] = []
        if hist is None or getattr(hist, "empty", True):
            return rows
        for idx, row in hist.iterrows():
            rows.append(
                {
                    "ticker": symbol,
                    "bar_time": idx.to_pydatetime().astimezone(timezone.utc).isoformat(),
                    "open": _safe_float(row.get("Open")),
                    "high": _safe_float(row.get("High")),
                    "low": _safe_float(row.get("Low")),
                    "close": _safe_float(row.get("Close")),
                    "volume": _safe_float(row.get("Volume")),
                    "provider": "yfinance_1m",
                }
            )
        return [row for row in rows if row["bar_time"] and row["open"] is not None and row["close"] is not None]


def _date_chunks(start: date, end: date, *, max_days: int = 7) -> list[tuple[date, date]]:
    if end < start:
        return []
    chunks: list[tuple[date, date]] = []
    current = start
    while current <= end:
        chunk_end = min(end, current + timedelta(days=max_days - 1))
        chunks.append((current, chunk_end))
        current = chunk_end + timedelta(days=1)
    return chunks


def _sector_etfs_for_symbols(symbols: list[str]) -> list[str]:
    etfs: set[str] = {"SPY", "QQQ"}
    all_group_tickers = {ticker for group in STYLE_GROUPS for ticker in group.tickers}
    for symbol in symbols:
        if symbol.upper() in all_group_tickers:
            etfs.add(symbol.upper())
    for group in STYLE_GROUPS:
        if group.tickers:
            etfs.add(group.tickers[0])
    return sorted(etfs)


def _flatten_replay_opportunity(
    opportunity: dict[str, Any],
    *,
    timestamp: str,
    as_of: str,
    daily_context_as_of: str,
    calendar_session_type: str,
    daily_bar_is_completed: bool,
    intraday_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    flow = opportunity.get("flow") or {}
    structure = opportunity.get("structure") or {}
    rs = opportunity.get("relative_strength") or {}
    sector = opportunity.get("sector_rotation") or {}
    catalyst = opportunity.get("catalyst") or {}
    llm_input = opportunity.get("llm_explanation_input") or {}
    intraday = opportunity.get("phase1_intraday") or {}
    risk = opportunity.get("risk") or {}
    audit = intraday_audit or {}
    return {
        "engine": "flow_intelligence_v1_historical_replay",
        "replay_timestamp": timestamp,
        "timestamp": timestamp,
        "as_of": as_of,
        "daily_context_as_of": daily_context_as_of,
        "calendar_session_type": calendar_session_type,
        "daily_bar_is_completed": daily_bar_is_completed,
        "ticker": opportunity.get("ticker"),
        "flow_score": _safe_float(opportunity.get("score")),
        "status": opportunity.get("status"),
        "risk_state": risk.get("risk_level"),
        "risk_gate_decision": risk.get("recommended_action"),
        "risk_reasons": "|".join(str(item) for item in risk.get("reasons") or []),
        "raw_flow_score": _safe_float(llm_input.get("flow_score") or flow.get("flow_score")),
        "raw_structure_score": _safe_float(llm_input.get("structure_score") or structure.get("structure_score")),
        "raw_relative_strength_score": _safe_float(llm_input.get("relative_strength") or rs.get("relative_strength_score")),
        "raw_sector_score": _safe_float(llm_input.get("sector_strength") or sector.get("sector_strength")),
        "raw_catalyst_score": _safe_float(llm_input.get("catalyst_strength") or catalyst.get("catalyst_strength")),
        "flow_component_score": _safe_float(flow.get("flow_score")),
        "intraday_flow_score": _safe_float(intraday.get("flow_score_1min")),
        "flow_status": flow.get("flow_status"),
        "daily_flow_score": _safe_float(flow.get("daily_flow_score")),
        "daily_flow_volume_ratio_1d": _safe_float(flow.get("daily_flow_volume_ratio_1d")),
        "daily_flow_accumulation_distribution_score": _safe_float(flow.get("daily_flow_accumulation_distribution_score")),
        "rs_score": _safe_float(rs.get("relative_strength_score")),
        "structure_score": _safe_float(structure.get("structure_score")),
        "catalyst_score": _safe_float(catalyst.get("catalyst_strength")),
        "rs_spy": _safe_float(flow.get("rs_spy")),
        "rs_qqq": _safe_float(flow.get("rs_qqq")),
        "rs_sector": _safe_float(flow.get("rs_sector")),
        "intraday_volume_ratio": _safe_float(flow.get("relative_volume") or intraday.get("rvol")),
        "rvol": _safe_float(flow.get("relative_volume") or intraday.get("rvol")),
        "intraday_vwap": _safe_float(structure.get("vwap") or intraday.get("vwap")),
        "vwap": _safe_float(structure.get("vwap") or intraday.get("vwap")),
        "vwap_distance": _safe_float(flow.get("distance_from_vwap_pct") or structure.get("price_vs_vwap_pct")),
        "intraday_momentum_1m": _safe_float(intraday.get("return_1m")),
        "intraday_momentum_5m": _safe_float(intraday.get("return_5m")),
        "intraday_opening_range_break": bool(intraday.get("opening_range_break")),
        "intraday_volume_acceleration_status": (flow.get("volume_acceleration") or {}).get("status"),
        "intraday_volume_acceleration_slope_5m": _safe_float((flow.get("volume_acceleration") or {}).get("slope_5m")),
        "sector_strength": _safe_float(sector.get("sector_strength")),
        "sector_name": sector.get("sector_name"),
        "sector_etf": intraday.get("sector_etf"),
        "sector_intraday_return": _safe_float(intraday.get("sector_etf_intraday_return")),
        "volume_acceleration_status": (flow.get("volume_acceleration") or {}).get("status"),
        "volume_acceleration_slope_5m": _safe_float((flow.get("volume_acceleration") or {}).get("slope_5m")),
        "distance_from_vwap": _safe_float(flow.get("distance_from_vwap_pct") or structure.get("price_vs_vwap_pct")),
        "data_frequency_min": flow.get("data_frequency_min"),
        "frequency_min": intraday.get("frequency_min"),
        "number_of_intraday_bars_used": audit.get("number_of_intraday_bars_used"),
        "bar_count": intraday.get("bar_count"),
        "max_intraday_bar_timestamp_used": audit.get("max_intraday_bar_timestamp_used") or intraday.get("latest_bar_time"),
        "latest_bar_time": intraday.get("latest_bar_time"),
        "future_intraday_bars_detected": bool(audit.get("future_intraday_bars_detected")),
        "used_proxy_signal": False,
        "used_capital_flow_score": False,
    }


def run_historical_fie_replay(
    *,
    engine: FlowIntelligenceEngine,
    tickers: list[str],
    replay_times: list[str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    provider = getattr(engine, "intraday_provider", None)
    for replay_time in replay_times:
        parsed = _parse_dt(replay_time)
        pit_context = _pit_replay_context(parsed)
        daily_context_as_of = pit_context.daily_context_as_of.isoformat()
        if hasattr(provider, "set_replay_time"):
            provider.set_replay_time(parsed)
        if hasattr(engine.price_service, "set_as_of"):
            engine.price_service.set_as_of(daily_context_as_of)
        result = engine.analyze_many(tickers, as_of=daily_context_as_of, now=parsed)
        for opportunity in result.get("opportunities", []):
            ticker = str(opportunity.get("ticker") or "").upper()
            intraday_audit = getattr(provider, "last_audit_by_ticker", {}).get(ticker, {}) if provider is not None else {}
            rows.append(
                _flatten_replay_opportunity(
                    opportunity,
                    timestamp=parsed.isoformat(),
                    as_of=parsed.date().isoformat(),
                    daily_context_as_of=daily_context_as_of,
                    calendar_session_type=pit_context.calendar_session_type,
                    daily_bar_is_completed=pit_context.daily_bar_is_completed,
                    intraday_audit=intraday_audit,
                )
            )
    return rows


def compare_realtime_replay_fidelity(
    realtime_rows: list[dict[str, Any]],
    replay_rows: list[dict[str, Any]],
    *,
    score_tolerance: float = 1.0,
) -> dict[str, Any]:
    replay_lookup = {
        (str(row.get("timestamp")), str(row.get("ticker")).upper()): row
        for row in replay_rows
    }
    overlaps: list[dict[str, Any]] = []
    non_comparable: list[dict[str, Any]] = []
    diffs: list[float] = []
    status_mismatch = 0
    risk_mismatch = 0
    for realtime in realtime_rows:
        key = (str(realtime.get("timestamp")), str(realtime.get("ticker")).upper())
        replay = replay_lookup.get(key)
        if not replay:
            continue
        if not _fidelity_comparable(realtime, replay):
            non_comparable.append({"key": key, "reason": "missing_intraday_coverage"})
            continue
        rt_score = _safe_float(realtime.get("flow_score"))
        rp_score = _safe_float(replay.get("flow_score"))
        diff = abs(rt_score - rp_score) if rt_score is not None and rp_score is not None else None
        if diff is not None:
            diffs.append(round(diff, 6))
        rt_status = realtime.get("status")
        rp_status = replay.get("status")
        rt_risk = realtime.get("risk_state") or realtime.get("risk_level")
        rp_risk = replay.get("risk_state") or replay.get("risk_level")
        if rt_status != rp_status:
            status_mismatch += 1
        if rt_risk != rp_risk:
            risk_mismatch += 1
        overlaps.append({"key": key, "score_abs_diff": diff, "status_match": rt_status == rp_status, "risk_match": rt_risk == rp_risk})
    max_diff = max(diffs) if diffs else None
    passed = bool(overlaps) and (max_diff is not None and max_diff <= score_tolerance) and status_mismatch == 0 and risk_mismatch == 0
    reason = "PASSED" if passed else "FAILED"
    if not overlaps and non_comparable:
        reason = "NO_COMPARABLE_OVERLAPS"
    elif not overlaps:
        reason = "NO_OVERLAPS"
    return {
        "overlap_count": len(overlaps) + len(non_comparable),
        "comparable_overlap_count": len(overlaps),
        "non_comparable_count": len(non_comparable),
        "passed": passed,
        "reason": reason,
        "score_tolerance": score_tolerance,
        "max_score_abs_diff": max_diff,
        "mean_score_abs_diff": _mean(diffs),
        "status_mismatch_count": status_mismatch,
        "risk_mismatch_count": risk_mismatch,
        "samples": overlaps[:20],
        "non_comparable_samples": non_comparable[:20],
    }


def _fidelity_comparable(realtime: dict[str, Any], replay: dict[str, Any]) -> bool:
    def has_intraday(row: dict[str, Any]) -> bool:
        bar_count = _safe_float(row.get("bar_count"))
        if bar_count is not None and bar_count > 0:
            return True
        if row.get("latest_bar_time") and _safe_float(row.get("vwap_distance")) is not None:
            return True
        return _safe_float(row.get("vwap")) is not None and _safe_float(row.get("vwap_distance")) is not None

    return has_intraday(realtime) and has_intraday(replay)


def _metric(values: list[float]) -> dict[str, Any]:
    return {
        "sample_size": len(values),
        "mean": _mean(values),
        "median": _median(values),
        "hit_rate": _hit_rate(values),
        "t_stat": _t_stat(values),
    }


def _future_key(horizon: int, field: str) -> str:
    return f"future_{horizon}d_{field}"


def entry_allowed_event_study(rows: list[dict[str, Any]]) -> dict[str, Any]:
    event_rows = [row for row in rows if row.get("status") == "ENTRY_ALLOWED"]
    report: dict[str, Any] = {"event_count": len(event_rows)}
    for horizon in HORIZONS:
        returns = [float(row[_future_key(horizon, "return")]) for row in event_rows if row.get(_future_key(horizon, "return")) is not None]
        report[f"t_plus_{horizon}_return"] = _metric(returns)
        for benchmark in ("spy", "qqq"):
            key = _future_key(horizon, f"alpha_vs_{benchmark}")
            alphas = [float(row[key]) for row in event_rows if row.get(key) is not None]
            report[f"t_plus_{horizon}_alpha_vs_{benchmark}"] = _metric(alphas)
    return report


def flow_bucket_analysis(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    csv_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for lower, upper in BUCKETS:
        label = f"{lower}-{upper}"
        bucket = [
            row for row in rows
            if row.get("flow_score") is not None and _bucket_label(float(row["flow_score"])) == label
        ]
        out: dict[str, Any] = {"bucket": label, "sample_size": len(bucket)}
        for horizon in HORIZONS:
            returns = [float(row[_future_key(horizon, "return")]) for row in bucket if row.get(_future_key(horizon, "return")) is not None]
            out[f"future_{horizon}d_mean_return"] = _mean(returns)
            out[f"future_{horizon}d_hit_rate"] = _hit_rate(returns)
        csv_rows.append(out)
        summary[label] = out
    return csv_rows, summary


def topn_portfolios(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    by_time: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_time[str(row.get("timestamp"))].append(row)
    csv_rows: list[dict[str, Any]] = []
    values: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for timestamp, time_rows in sorted(by_time.items()):
        ranked = sorted(
            [row for row in time_rows if row.get("flow_score") is not None],
            key=lambda row: (float(row["flow_score"]), str(row.get("ticker") or "")),
            reverse=True,
        )
        for n in TOP_N:
            selected = ranked[:n]
            if not selected:
                continue
            for horizon in HORIZONS:
                returns = [float(row[_future_key(horizon, "return")]) for row in selected if row.get(_future_key(horizon, "return")) is not None]
                spy_alpha = [float(row[_future_key(horizon, "alpha_vs_spy")]) for row in selected if row.get(_future_key(horizon, "alpha_vs_spy")) is not None]
                qqq_alpha = [float(row[_future_key(horizon, "alpha_vs_qqq")]) for row in selected if row.get(_future_key(horizon, "alpha_vs_qqq")) is not None]
                if not returns:
                    continue
                key = f"top{n}_{horizon}d"
                values[key]["return"].append(statistics.mean(returns))
                if spy_alpha:
                    values[key]["alpha_vs_spy"].append(statistics.mean(spy_alpha))
                if qqq_alpha:
                    values[key]["alpha_vs_qqq"].append(statistics.mean(qqq_alpha))
                csv_rows.append(
                    {
                        "timestamp": timestamp,
                        "portfolio": f"top{n}",
                        "holding_days": horizon,
                        "tickers": ",".join(str(row.get("ticker") or "") for row in selected),
                        "mean_return": _mean(returns),
                        "mean_alpha_vs_spy": _mean(spy_alpha),
                        "mean_alpha_vs_qqq": _mean(qqq_alpha),
                    }
                )
    summary = {
        key: {
            "observations": len(items.get("return", [])),
            "mean_return": _mean(items.get("return", [])),
            "mean_alpha_vs_spy": _mean(items.get("alpha_vs_spy", [])),
            "mean_alpha_vs_qqq": _mean(items.get("alpha_vs_qqq", [])),
            "sharpe": _sharpe(items.get("return", [])),
            "hit_rate": _hit_rate(items.get("return", [])),
            "max_drawdown": _max_drawdown(items.get("return", [])),
        }
        for key, items in values.items()
    }
    return csv_rows, summary


def state_analysis(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[f"{row.get('status')}|{row.get('risk_state')}"].append(row)
    csv_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for state, state_rows in sorted(grouped.items()):
        out: dict[str, Any] = {"state": state, "sample_size": len(state_rows)}
        for horizon in HORIZONS:
            alphas = [
                float(row[_future_key(horizon, "alpha_vs_qqq")])
                for row in state_rows
                if row.get(_future_key(horizon, "alpha_vs_qqq")) is not None
            ]
            out[f"future_{horizon}d_mean_alpha_vs_qqq"] = _mean(alphas)
            out[f"future_{horizon}d_hit_rate_alpha_vs_qqq"] = _hit_rate(alphas)
        csv_rows.append(out)
        summary[state] = out
    return csv_rows, summary


def evaluate_reconstructed_signals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    usable = [row for row in rows if row.get("future_5d_alpha_vs_qqq") is not None]
    bucket_rows, bucket_summary = flow_bucket_analysis(usable)
    portfolio_rows, portfolio_summary = topn_portfolios(usable)
    state_rows, state_summary = state_analysis(usable)
    return {
        "coverage": {
            "reconstructed_signal_rows": len(rows),
            "usable_5d_rows": len(usable),
            "entry_allowed_rows": sum(1 for row in usable if row.get("status") == "ENTRY_ALLOWED"),
        },
        "entry_allowed_event_study": entry_allowed_event_study(usable),
        "flow_bucket_rows": bucket_rows,
        "flow_bucket_summary": bucket_summary,
        "topn_portfolio_rows": portfolio_rows,
        "topn_portfolio_summary": portfolio_summary,
        "state_rows": state_rows,
        "state_analysis": state_summary,
    }


def _price_rows(price_service: Any, ticker: str, start: date, end: date) -> list[dict[str, Any]]:
    try:
        rows = price_service.get_price_range(ticker, start.isoformat(), end.isoformat())
    except Exception:
        return []
    clean = [row for row in rows if row.get("date") and row.get("close")]
    clean.sort(key=lambda row: str(row.get("date")))
    return clean


def _future_return(rows: list[dict[str, Any]], signal_day: date, horizon: int) -> float | None:
    idx = None
    for i, row in enumerate(rows):
        if _parse_day(str(row["date"])) <= signal_day:
            idx = i
    if idx is None or idx + horizon >= len(rows):
        return None
    start = _safe_float(rows[idx].get("close"))
    future = _safe_float(rows[idx + horizon].get("close"))
    if start in (None, 0) or future is None:
        return None
    return round(future / start - 1.0, 6)


def enrich_forward_labels(rows: list[dict[str, Any]], *, price_service: Any, end_date: date | None = None) -> list[dict[str, Any]]:
    if not rows:
        return []
    end = end_date or datetime.now(timezone.utc).date()
    start = min(_parse_day(str(row["as_of"])) for row in rows) - timedelta(days=5)
    symbols = {str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")}
    symbols.update({"SPY", "QQQ"})
    cache = {symbol: _price_rows(price_service, symbol, start, end) for symbol in sorted(symbols)}
    enriched: list[dict[str, Any]] = []
    for row in rows:
        out = dict(row)
        signal_day = _parse_day(str(row["as_of"]))
        ticker = str(row.get("ticker") or "").upper()
        for horizon in HORIZONS:
            ticker_return = _future_return(cache.get(ticker, []), signal_day, horizon)
            spy_return = _future_return(cache.get("SPY", []), signal_day, horizon)
            qqq_return = _future_return(cache.get("QQQ", []), signal_day, horizon)
            out[f"future_{horizon}d_return"] = ticker_return
            out[f"future_{horizon}d_alpha_vs_spy"] = (
                round(ticker_return - spy_return, 6)
                if ticker_return is not None and spy_return is not None
                else None
            )
            out[f"future_{horizon}d_alpha_vs_qqq"] = (
                round(ticker_return - qqq_return, 6)
                if ticker_return is not None and qqq_return is not None
                else None
            )
        enriched.append(out)
    return enriched


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open() as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_report(
    *,
    replay_rows: list[dict[str, Any]],
    fidelity: dict[str, Any],
    evaluation: dict[str, Any],
    coverage_note: str,
    phase_report_diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fidelity_pass = bool(fidelity.get("passed"))
    sufficient_rows = int(evaluation.get("coverage", {}).get("usable_5d_rows") or 0) >= 30
    final = (
        "FIE_HISTORICAL_REPLAY_AUDIT_READY_FOR_REVIEW"
        if fidelity_pass and sufficient_rows
        else "FIE_HISTORICAL_REPLAY_NOT_ACTIONABLE"
    )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "engine_under_test": "Flow Intelligence Engine V1 / actual scoring pipeline",
        "historical_capital_flow_score_used": False,
        "proxy_signals_used": False,
        "production_logic_modified": False,
        "coverage_note": coverage_note,
        "replay_signal_rows": len(replay_rows),
        "replay_audit_rows": [
            {
                "replay_timestamp": row.get("replay_timestamp"),
                "ticker": row.get("ticker"),
                "daily_context_as_of": row.get("daily_context_as_of"),
                "max_intraday_bar_timestamp_used": row.get("max_intraday_bar_timestamp_used"),
                "number_of_intraday_bars_used": row.get("number_of_intraday_bars_used"),
                "future_intraday_bars_detected": row.get("future_intraday_bars_detected"),
                "daily_bar_is_completed": row.get("daily_bar_is_completed"),
                "calendar_session_type": row.get("calendar_session_type"),
            }
            for row in replay_rows
        ],
        "fidelity": fidelity,
        "evaluation": evaluation,
        "verdict": {
            "final_verdict": final,
            "fidelity_gate_passed": fidelity_pass,
            "sufficient_sample_size": sufficient_rows,
            "proceed_to_recovery_level2_orderflow": False,
            "production_ranking_integration_allowed": False,
        },
    }
    if phase_report_diff is not None:
        report["phase_report_diff"] = phase_report_diff
    return report


def build_markdown(report: dict[str, Any]) -> str:
    verdict = report["verdict"]
    eval_cov = report["evaluation"]["coverage"]
    entry = report["evaluation"]["entry_allowed_event_study"]
    lines = [
        "# Flow Intelligence Historical Replay Audit",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Fidelity gate passed: `{verdict['fidelity_gate_passed']}`",
        f"- Sufficient sample size: `{verdict['sufficient_sample_size']}`",
        f"- Recovery/Level2/Order Flow allowed: `{verdict['proceed_to_recovery_level2_orderflow']}`",
        f"- Production ranking integration allowed: `{verdict['production_ranking_integration_allowed']}`",
        "",
        "## Data Boundary",
        "- Uses reconstructed historical 1min OHLCV and actual `FlowIntelligenceEngine` scoring.",
        "- Does not use historical replay `capital_flow.score`.",
        "- Does not modify production ranking.",
        f"- Coverage note: {report['coverage_note']}",
        "",
        "## Coverage",
        f"- Replay signal rows: `{report['replay_signal_rows']}`",
        f"- Usable 5D rows: `{eval_cov.get('usable_5d_rows')}`",
        f"- ENTRY_ALLOWED rows: `{eval_cov.get('entry_allowed_rows')}`",
        "",
        "## Fidelity",
        f"- Overlap rows: `{report['fidelity'].get('overlap_count')}`",
        f"- Max score diff: `{report['fidelity'].get('max_score_abs_diff')}`",
        f"- Status mismatches: `{report['fidelity'].get('status_mismatch_count')}`",
        "",
        "## ENTRY_ALLOWED Event Study",
    ]
    for horizon in HORIZONS:
        qqq = entry.get(f"t_plus_{horizon}_alpha_vs_qqq", {})
        spy = entry.get(f"t_plus_{horizon}_alpha_vs_spy", {})
        lines.append(
            f"- T+{horizon}: QQQ alpha mean `{qqq.get('mean')}`, hit `{qqq.get('hit_rate')}`, t `{qqq.get('t_stat')}`; "
            f"SPY alpha mean `{spy.get('mean')}`, hit `{spy.get('hit_rate')}`, t `{spy.get('t_stat')}`"
        )
    return "\n".join(lines) + "\n"


def _default_replay_times(provider: HistoricalIntradayReplayProvider, tickers: list[str], *, max_times: int) -> list[str]:
    times: set[str] = set()
    for ticker in tickers:
        for row in provider.bars_by_ticker.get(ticker.upper(), []):
            raw = row.get("bar_time") or row.get("datetime") or row.get("date")
            if not raw:
                continue
            parsed = _parse_dt(str(raw))
            local_minute = parsed.minute
            if parsed.hour in {14, 15, 16, 17, 18, 19} and local_minute in {0, 30}:
                times.add(parsed.isoformat())
    return sorted(times)[:max_times]


def run_cli(args: argparse.Namespace) -> dict[str, Any]:
    tickers = [ticker.strip().upper() for ticker in args.tickers.split(",") if ticker.strip()]
    today = datetime.now(timezone.utc).date()
    start = today - timedelta(days=int(args.lookback_calendar_days))
    symbols = sorted(set(tickers + _sector_etfs_for_symbols(tickers)))
    intraday_provider = YFinanceHistorical1MinProvider(
        symbols=symbols,
        start=start,
        end=today,
        cache_path=args.intraday_cache,
    )
    price_service = PointInTimePriceService(PriceService(cache_ttl_seconds=300, history_timeout_seconds=12))
    engine = FlowIntelligenceEngine(price_service, intraday_provider=intraday_provider)
    replay_times = args.replay_times.split(",") if args.replay_times else _default_replay_times(
        intraday_provider,
        tickers,
        max_times=int(args.max_replay_times),
    )
    realtime = _load_jsonl(args.forward_ledger)
    realtime_times = [
        str(row.get("timestamp"))
        for row in realtime
        if row.get("timestamp") and str(row.get("ticker") or "").upper() in set(tickers)
    ]
    replay_times = sorted(set(replay_times + realtime_times))
    replay_rows = run_historical_fie_replay(engine=engine, tickers=tickers, replay_times=replay_times)
    enriched = enrich_forward_labels(replay_rows, price_service=price_service, end_date=today)
    fidelity = compare_realtime_replay_fidelity(realtime, replay_rows, score_tolerance=float(args.score_tolerance))
    evaluation = evaluate_reconstructed_signals(enriched)
    phase_report_diff = None
    if args.baseline_phase_dir or args.pit_phase_dir:
        if not args.baseline_phase_dir or not args.pit_phase_dir:
            raise ValueError("Both --baseline-phase-dir and --pit-phase-dir are required together.")
        phase_report_diff = build_pit_phase_report_diff(
            baseline_dir=args.baseline_phase_dir,
            pit_dir=args.pit_phase_dir,
        )
        if args.phase_diff_out:
            write_pit_phase_report_diff(
                baseline_dir=args.baseline_phase_dir,
                pit_dir=args.pit_phase_dir,
                out_json=args.phase_diff_out,
            )
    coverage_note = (
        "Historical 1m source is yfinance and may be limited to recent calendar days; "
        "audit reports actual rows instead of assuming full 90 trading-day coverage."
    )
    report = build_report(
        replay_rows=enriched,
        fidelity=fidelity,
        evaluation=evaluation,
        coverage_note=coverage_note,
        phase_report_diff=phase_report_diff,
    )
    args.out_json.write_text(json.dumps(report, indent=2) + "\n")
    args.out_md.write_text(build_markdown(report))
    _write_csv(args.replay_csv, enriched)
    _write_csv(args.bucket_csv, evaluation["flow_bucket_rows"])
    _write_csv(args.portfolio_csv, evaluation["topn_portfolio_rows"])
    _write_csv(args.state_csv, evaluation["state_rows"])
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run historical Flow Intelligence V1 replay audit.")
    parser.add_argument("--tickers", default=",".join(DEFAULT_TICKERS))
    parser.add_argument("--lookback-calendar-days", default="35")
    parser.add_argument("--max-replay-times", default="120")
    parser.add_argument("--replay-times", default="")
    parser.add_argument("--score-tolerance", default="1.0")
    parser.add_argument("--intraday-cache", type=Path, default=DEFAULT_INTRADAY_CACHE)
    parser.add_argument("--forward-ledger", type=Path, default=DEFAULT_FORWARD_LEDGER)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--replay-csv", type=Path, default=DEFAULT_REPLAY_CSV)
    parser.add_argument("--bucket-csv", type=Path, default=DEFAULT_BUCKET_CSV)
    parser.add_argument("--portfolio-csv", type=Path, default=DEFAULT_PORTFOLIO_CSV)
    parser.add_argument("--state-csv", type=Path, default=DEFAULT_STATE_CSV)
    parser.add_argument("--baseline-phase-dir", type=Path, default=None)
    parser.add_argument("--pit-phase-dir", type=Path, default=None)
    parser.add_argument("--phase-diff-out", type=Path, default=None)
    args = parser.parse_args()
    report = run_cli(args)
    print(
        json.dumps(
            {
                "final_verdict": report["verdict"]["final_verdict"],
                "fidelity_gate_passed": report["verdict"]["fidelity_gate_passed"],
                "replay_signal_rows": report["replay_signal_rows"],
                "usable_5d_rows": report["evaluation"]["coverage"]["usable_5d_rows"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
