from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from mypeice.agents.investment.entry_state_machine import (
    EntryStateInputs,
    EntryStateResult,
    evaluate_entry_state,
)

_ET = ZoneInfo("America/New_York")


def select_intraday_frequency(now: datetime) -> int:
    """Use 1min bars for the 60 minutes before the open; otherwise 5min."""
    if now.tzinfo is None:
        raise ValueError("select_intraday_frequency requires a timezone-aware datetime")
    local = now.astimezone(_ET)
    if local.weekday() < 5 and time(8, 30) <= local.time() < time(9, 30):
        return 1
    return 5


def _minutes_above_vwap(
    session_bars: list[dict[str, Any]],
    vwap: float | None,
    frequency_min: int,
) -> float:
    """Count consecutive bars from most recent where close > VWAP, × frequency_min."""
    if vwap is None or not session_bars:
        return 0.0
    count = 0
    for bar in reversed(session_bars):
        close = _float_or_none(bar.get("close"))
        if close is None or close <= vwap:
            break
        count += 1
    return float(count * frequency_min)


def build_intraday_flow_context(
    ticker: str,
    provider: Any,
    *,
    benchmark: str = "QQQ",
    now: datetime | None = None,
    flow_score: float | None = None,
    sector_rotation_score: float | None = None,
    portfolio_value: float = 100_000.0,
) -> dict[str, Any]:
    """Build VWAP/opening-range/intraday-RS context from minute bars."""
    current = now or datetime.now(timezone.utc)
    frequency = select_intraday_frequency(current)
    symbol = ticker.upper().strip()
    if not symbol:
        return _unavailable(frequency, "missing_ticker")
    try:
        bars = provider.intraday_bars(symbol, frequency=frequency)
    except Exception:
        bars = []
    if not bars:
        return _unavailable(frequency, "intraday_bars_unavailable")
    try:
        benchmark_bars = provider.intraday_bars(benchmark.upper(), frequency=frequency)
    except Exception:
        benchmark_bars = []

    session_bars = _regular_session_bars(bars) or bars
    latest = session_bars[-1]
    previous_close = _first_number(bars, "previous_close")
    first_open = _float_or_none(session_bars[0].get("open"))
    latest_close = _float_or_none(latest.get("close"))
    vwap = _vwap(session_bars)
    opening = _opening_range(bars)
    ticker_return = _intraday_return(session_bars)
    benchmark_return = _intraday_return(_regular_session_bars(benchmark_bars) or benchmark_bars)
    rs = (
        ticker_return - benchmark_return
        if ticker_return is not None and benchmark_return is not None
        else None
    )
    price_vs_vwap = (
        (latest_close - vwap) / vwap
        if latest_close is not None and vwap
        else None
    )
    gap_pct = (
        (first_open - previous_close) / previous_close
        if first_open is not None and previous_close
        else None
    )
    opening_break = (
        latest_close is not None
        and opening.get("high") is not None
        and latest_close > float(opening["high"])
    )
    day_high = _day_extreme(session_bars, "high", max)
    day_low = _day_extreme(session_bars, "low", min)
    recovery = _recovery_strength(latest_close, day_high, day_low)
    total_volume = sum(float(row.get("volume") or 0.0) for row in session_bars)
    missing = []
    if previous_close is None:
        missing.append("previous_close")
    if vwap is None:
        missing.append("vwap")
    if not opening:
        missing.append("opening_range")
    if benchmark_return is None:
        missing.append("benchmark_intraday_bars")
    volume_ratio = _volume_ratio_for_current_time(session_bars, total_volume)
    if volume_ratio is None:
        missing.append("historical_intraday_volume_pace")
    entry_quality = _entry_quality(
        price_vs_vwap=price_vs_vwap,
        recovery=recovery,
        intraday_rs=rs,
        volume_ratio=volume_ratio,
        missing=missing,
    )
    mins_above_vwap = _minutes_above_vwap(session_bars, vwap, frequency)
    rs_score_intraday = _intraday_rs_score(rs)
    volume_score_intraday = _volume_confirmation_score(volume_ratio)
    recovery_score_scaled = (recovery or 0.0) * 100.0
    esm_result: EntryStateResult = evaluate_entry_state(
        EntryStateInputs(
            flow_score=flow_score,
            relative_strength_score=rs_score_intraday,
            relative_volume_score=volume_score_intraday,
            recovery_score=recovery_score_scaled,
            price_above_vwap=(price_vs_vwap is not None and price_vs_vwap > 0),
            vwap_distance_pct=price_vs_vwap,
            orb_breakout=opening_break,
            minutes_above_vwap=mins_above_vwap,
            sector_rotation_score=sector_rotation_score,
            portfolio_value=portfolio_value,
        )
    )
    verdict = _intraday_verdict(
        price_vs_vwap=price_vs_vwap,
        opening_break=opening_break,
        intraday_rs=rs,
        entry_state=str(entry_quality["state"]),
    )
    return {
        "ticker": symbol,
        "provider": _provider_name(bars),
        "frequency_min": frequency,
        "bar_count": len(bars),
        "latest_bar_time": latest.get("bar_time"),
        "latest_price": _round_or_none(latest_close),
        "previous_close": _round_or_none(previous_close),
        "gap_pct": _round_or_none(gap_pct),
        "vwap": _round_or_none(vwap),
        "price_vs_vwap_pct": _round_or_none(price_vs_vwap),
        "opening_range_high": _round_or_none(opening.get("high")),
        "opening_range_low": _round_or_none(opening.get("low")),
        "opening_range_break": opening_break,
        "day_high": _round_or_none(day_high),
        "day_low": _round_or_none(day_low),
        "recovery_from_low": _round_or_none(recovery),
        "intraday_return": _round_or_none(ticker_return),
        "benchmark": benchmark.upper(),
        "benchmark_intraday_return": _round_or_none(benchmark_return),
        "intraday_rs_vs_benchmark": _round_or_none(rs),
        "intraday_volume": round(total_volume, 0),
        "volume_pace": _round_or_none(volume_ratio),
        "entry_quality": entry_quality,
        "entry_score": entry_quality["score"],
        "entry_state": entry_quality["state"],
        "entry_state_machine": {
            "state": esm_result.state,
            "deployment_limit": esm_result.deployment_limit,
            "action": esm_result.action,
            "entry_score": esm_result.entry_score,
            "downgrade_reason": esm_result.downgrade_reason,
            "minutes_above_vwap": mins_above_vwap,
        },
        "verdict": verdict,
        "missing": missing,
        "reasoning": _reasoning(price_vs_vwap, opening_break, recovery, rs, entry_quality, verdict),
    }


def _regular_session_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row for row in bars
        if (local := _local_time(row.get("bar_time"))) is not None
        and time(9, 30) <= local.time() < time(16, 0)
    ]


def _opening_range(bars: list[dict[str, Any]]) -> dict[str, float]:
    rows = [
        row for row in bars
        if (local := _local_time(row.get("bar_time"))) is not None
        and time(9, 30) <= local.time() < time(10, 0)
    ]
    highs = [_float_or_none(row.get("high")) for row in rows]
    lows = [_float_or_none(row.get("low")) for row in rows]
    highs = [x for x in highs if x is not None]
    lows = [x for x in lows if x is not None]
    if not highs or not lows:
        return {}
    return {"high": max(highs), "low": min(lows)}


def _vwap(rows: list[dict[str, Any]]) -> float | None:
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        high = _float_or_none(row.get("high"))
        low = _float_or_none(row.get("low"))
        close = _float_or_none(row.get("close"))
        volume = _float_or_none(row.get("volume")) or 0.0
        if high is None or low is None or close is None or volume <= 0:
            continue
        typical = (high + low + close) / 3.0
        numerator += typical * volume
        denominator += volume
    return numerator / denominator if denominator else None


def _intraday_return(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    open_ = _float_or_none(rows[0].get("open"))
    close = _float_or_none(rows[-1].get("close"))
    if open_ is None or not open_ or close is None:
        return None
    return (close - open_) / open_


def _intraday_verdict(
    *,
    price_vs_vwap: float | None,
    opening_break: bool,
    intraday_rs: float | None,
    entry_state: str | None = None,
) -> str:
    if entry_state in {"strong", "confirmed"}:
        return "accumulation_confirmed"
    if entry_state == "constructive":
        return "constructive_above_vwap" if price_vs_vwap and price_vs_vwap > 0 else "constructive_recovery"
    if price_vs_vwap is None:
        return "intraday_unavailable"
    if price_vs_vwap < -0.01:
        return "below_vwap_wait"
    if opening_break and intraday_rs is not None and intraday_rs >= 0.005:
        return "accumulation_confirmed"
    if price_vs_vwap > 0 and intraday_rs is not None and intraday_rs >= 0:
        return "constructive_above_vwap"
    if price_vs_vwap > 0:
        return "above_vwap_unconfirmed"
    return "mixed_no_edge"


def _reasoning(
    price_vs_vwap: float | None,
    opening_break: bool,
    recovery: float | None,
    intraday_rs: float | None,
    entry_quality: dict[str, Any],
    verdict: str,
) -> list[str]:
    parts = [f"entry={entry_quality.get('state')} score={entry_quality.get('score')}"]
    if price_vs_vwap is not None:
        parts.append(f"price vs VWAP {price_vs_vwap:+.1%}")
    if recovery is not None:
        parts.append(f"recovery from low {recovery:.0%}")
    if intraday_rs is not None:
        parts.append(f"intraday RS vs benchmark {intraday_rs:+.1%}")
    if len(parts) < 4:
        parts.append("opening range break" if opening_break else "no opening range break")
    return parts[:4]


def _entry_quality(
    *,
    price_vs_vwap: float | None,
    recovery: float | None,
    intraday_rs: float | None,
    volume_ratio: float | None,
    missing: list[str],
) -> dict[str, Any]:
    vwap_score = _vwap_score(price_vs_vwap)
    recovery_score = 50.0 if recovery is None else max(0.0, min(100.0, recovery * 100.0))
    rs_score = _intraday_rs_score(intraday_rs)
    volume_score = _volume_confirmation_score(volume_ratio)
    score = (
        0.30 * vwap_score
        + 0.30 * recovery_score
        + 0.25 * rs_score
        + 0.15 * volume_score
    )
    state = _entry_state(score)
    return {
        "score": round(score, 1),
        "state": state,
        "allowed_action": _entry_allowed_action(state),
        "factors": {
            "vwap_control": {
                "score": round(vwap_score, 1),
                "price_vs_vwap_pct": _round_or_none(price_vs_vwap),
                "weight": 0.30,
            },
            "recovery_strength": {
                "score": round(recovery_score, 1),
                "recovery_from_low": _round_or_none(recovery),
                "weight": 0.30,
            },
            "intraday_relative_strength": {
                "score": round(rs_score, 1),
                "intraday_rs_vs_benchmark": _round_or_none(intraday_rs),
                "weight": 0.25,
            },
            "volume_confirmation": {
                "score": round(volume_score, 1),
                "volume_ratio_at_time": _round_or_none(volume_ratio),
                "weight": 0.15,
            },
        },
        "missing": [
            item for item in missing
            if item in {"vwap", "benchmark_intraday_bars", "historical_intraday_volume_pace"}
        ],
        "principle": "Entry uses intraday behavior from the open; gap vs previous close is context, not a primary entry signal.",
    }


def _vwap_score(price_vs_vwap: float | None) -> float:
    if price_vs_vwap is None:
        return 50.0
    return max(0.0, min(100.0, 50.0 + price_vs_vwap * 1000.0))


def _intraday_rs_score(intraday_rs: float | None) -> float:
    if intraday_rs is None:
        return 50.0
    return max(0.0, min(100.0, 50.0 + intraday_rs * 1000.0))


def _volume_confirmation_score(volume_ratio: float | None) -> float:
    if volume_ratio is None:
        return 50.0
    return max(0.0, min(100.0, 50.0 + (volume_ratio - 1.0) * 35.0))


def _entry_state(score: float) -> str:
    if score >= 85:
        return "strong"
    if score >= 70:
        return "confirmed"
    if score >= 55:
        return "constructive"
    return "invalid"


def _entry_allowed_action(state: str) -> str:
    return {
        "strong": "scale",
        "confirmed": "probe",
        "constructive": "small_probe",
        "invalid": "wait",
    }.get(state, "wait")


def _day_extreme(
    rows: list[dict[str, Any]],
    key: str,
    reducer: Any,
) -> float | None:
    values = [_float_or_none(row.get(key)) for row in rows]
    values = [value for value in values if value is not None]
    return reducer(values) if values else None


def _recovery_strength(
    latest_close: float | None,
    day_high: float | None,
    day_low: float | None,
) -> float | None:
    if latest_close is None or day_high is None or day_low is None:
        return None
    span = day_high - day_low
    if span <= 0:
        return 0.5
    return max(0.0, min(1.0, (latest_close - day_low) / span))


def _volume_ratio_for_current_time(
    rows: list[dict[str, Any]],
    total_volume: float,
) -> float | None:
    latest = rows[-1] if rows else {}
    for key in (
        "volume_ratio_at_time",
        "expected_volume_ratio",
        "volume_pace",
        "relative_volume_at_time",
    ):
        value = _float_or_none(latest.get(key))
        if value is not None:
            return value
    expected = _float_or_none(latest.get("expected_volume_for_time"))
    if expected and expected > 0:
        return total_volume / expected
    return None


def _first_number(rows: list[dict[str, Any]], key: str) -> float | None:
    for row in rows:
        value = _float_or_none(row.get(key))
        if value is not None:
            return value
    return None


def _provider_name(rows: list[dict[str, Any]]) -> str:
    for row in rows:
        provider = str(row.get("provider") or "").strip()
        if provider:
            return provider
    return "unknown"


def _local_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ET)


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round_or_none(value: Any, ndigits: int = 4) -> float | None:
    number = _float_or_none(value)
    return None if number is None else round(number, ndigits)


def _unavailable(frequency: int, reason: str) -> dict[str, Any]:
    return {
        "frequency_min": frequency,
        "verdict": "intraday_unavailable",
        "missing": [reason],
        "reasoning": ["intraday flow unavailable"],
    }
