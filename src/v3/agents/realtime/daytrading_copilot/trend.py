"""Daily direction filter and intraday 9/20 timing view (spec §12).

Pure by design, like scan_engine.py: closes, bars and every period arrive as
arguments, so a trend verdict is reproducible from a fixture instead of a live
session. There is no clock, no I/O and no vendor call in this module.

`config` here is the WHOLE parsed YAML and the parameters are read from
`config["trend"]`. That matches scan_engine.py; a sibling module in this package
takes only its own sub-block, and passing one convention's dict to the other's
function is a KeyError that only fires on the live path.
"""
from __future__ import annotations

from dataclasses import dataclass

EMA_SMOOTHING = 2.0     # numerator of the standard 2/(period+1) multiplier


# --------------------------------------------------------------------------
# moving averages
# --------------------------------------------------------------------------


def sma_series(values: list[float], period: int) -> list[float]:
    """Rolling means, oldest first. [] below `period` values -- a partial window
    is a shorter average, not an early reading of this one."""
    if period <= 0 or len(values) < period:
        return []
    return [
        sum(values[i : i + period]) / period
        for i in range(len(values) - period + 1)
    ]


def ema_series(values: list[float], period: int) -> list[float]:
    """Seeded with the SMA of the first `period` values, then the recursive
    2/(period+1) form. Seeding with values[0] alone pulls the early series
    toward one print, which is exactly where a short history lives -- the slope
    test would then read that seeding artifact as a rising MA.

    The whole series is returned, not just the last value, because slope
    compares the EMA now against the EMA `slope_lookback` bars ago.
    """
    if period <= 0 or len(values) < period:
        return []
    multiplier = EMA_SMOOTHING / (period + 1)
    out = [sum(values[:period]) / period]
    for value in values[period:]:
        out.append((value - out[-1]) * multiplier + out[-1])
    return out


def ema(values: list[float], period: int) -> float | None:
    series = ema_series(values, period)
    return series[-1] if series else None


def sma(values: list[float], period: int) -> float | None:
    series = sma_series(values, period)
    return series[-1] if series else None


def moving_average_series(
    values: list[float], period: int, ma_type: str
) -> list[float]:
    """Raises on an unknown type rather than defaulting to one of them: the
    config's slow_type has already changed once (EMA -> SMA), and a typo that
    silently kept the old indicator would be invisible on the board."""
    if ma_type == "ema":
        return ema_series(values, period)
    if ma_type == "sma":
        return sma_series(values, period)
    raise ValueError(f"unknown ma_type {ma_type!r}; expected 'ema' or 'sma'")


def _rising(series: list[float], lookback: int) -> bool | None:
    """None -- not False -- when the series cannot reach back `lookback` bars.
    "Slope unknown" and "falling" are different answers for the uptrend gate: a
    False here would report a name that merely has no history yet as one that
    was filtered for a real downtrend."""
    if len(series) < lookback + 1:
        return None
    return series[-1] > series[-1 - lookback]


def _last(series: list[float]) -> float | None:
    return series[-1] if series else None


# --------------------------------------------------------------------------
# daily direction filter
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class DailyTrend:
    fast: float | None
    slow: float | None
    fast_rising: bool | None
    slow_rising: bool | None
    is_uptrend: bool


def daily_trend(closes: list[float], config: dict) -> DailyTrend:
    """Pool direction filter: price above a rising fast MA above a rising slow
    MA. All four conditions are required -- price over both MAs with a flat or
    falling slow MA is a name that already ran, not a trend to join.

    Too few bars resolves to is_uptrend False and never raises: this runs across
    the whole universe, and one freshly listed symbol must not take the scan
    down. The MA and slope fields stay None so "no history" is still legible
    downstream as something other than a measured downtrend.
    """
    trend = config["trend"]
    fast_series = moving_average_series(
        closes, trend["fast_period"], trend["fast_type"]
    )
    slow_series = moving_average_series(
        closes, trend["slow_period"], trend["slow_type"]
    )
    fast = _last(fast_series)
    slow = _last(slow_series)
    fast_rising = _rising(fast_series, trend["slope_lookback"])
    slow_rising = _rising(slow_series, trend["slope_lookback"])
    is_uptrend = bool(
        closes
        and fast is not None
        and slow is not None
        and closes[-1] > fast > slow
        and fast_rising
        and slow_rising
    )
    return DailyTrend(
        fast=fast,
        slow=slow,
        fast_rising=fast_rising,
        slow_rising=slow_rising,
        is_uptrend=is_uptrend,
    )


# --------------------------------------------------------------------------
# intraday timing view
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class IntradayTrend:
    fast: float | None
    slow: float | None
    state: str                          # LONG | SHORT | NEUTRAL | INSUFFICIENT_DATA
    distance_to_fast: float | None      # signed dollars: price - fast
    distance_to_fast_atr: float | None  # the same distance in ATR14 units
    distance_to_fast_pct: float | None  # the same distance as a fraction of price


def intraday_trend(
    bars: list[dict], atr14: float | None, config: dict
) -> IntradayTrend:
    """Timing picture for the handful of names already on the board, from
    1-minute OHLCV dicts, oldest first.

    The distance to the fast MA is reported three ways because "$0.08 away" only
    means something next to the stop and the volatility that has to fit inside
    it. Both denominators can be missing or zero, so each derived form is None
    rather than a division blow-up.

    A bar with a None close is dropped rather than crashing the enrich pass: a
    thin minute with no print is normal, and one of them must not blank the
    whole board row.
    """
    trend = config["trend"]
    closes = [
        close
        for close in (bar.get("close") for bar in bars)
        if close is not None
    ]
    fast = _last(moving_average_series(closes, trend["fast_period"], trend["fast_type"]))
    slow = _last(moving_average_series(closes, trend["slow_period"], trend["slow_type"]))
    price = _last(closes)
    if fast is None or slow is None or price is None:
        return IntradayTrend(fast, slow, "INSUFFICIENT_DATA", None, None, None)

    if price > fast > slow:
        state = "LONG"
    elif price < fast < slow:
        state = "SHORT"
    else:
        state = "NEUTRAL"
    distance = price - fast
    return IntradayTrend(
        fast=fast,
        slow=slow,
        state=state,
        distance_to_fast=distance,
        distance_to_fast_atr=(
            distance / atr14 if atr14 is not None and atr14 > 0 else None
        ),
        distance_to_fast_pct=distance / price if price > 0 else None,
    )
