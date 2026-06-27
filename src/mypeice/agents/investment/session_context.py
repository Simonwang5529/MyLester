"""Session-aware context for the active-profit decision layer.

v0 is purely time-based — it answers "is now a sensible moment to execute?"
without any intraday confirmation signals (VWAP, opening range, volume).
Those land in v1 once `/pricehistory` is wired through Schwab market data.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

_ET = ZoneInfo("America/New_York")

SessionMode = str  # one of the literals below

PRE_MARKET = "pre_market"
OPENING_WINDOW = "opening_window"
REGULAR_INTRADAY = "regular_intraday"
POWER_HOUR = "power_hour"
AFTER_HOURS = "after_hours"
OVERNIGHT = "overnight"


def get_market_session(now: datetime) -> SessionMode:
    """Return the US-equity session mode for `now`.

    `now` must be timezone-aware; it is converted to America/New_York
    before classification. Weekends collapse to OVERNIGHT.
    """
    if now.tzinfo is None:
        raise ValueError("get_market_session requires a timezone-aware datetime")
    local = now.astimezone(_ET)
    if local.weekday() >= 5:
        return OVERNIGHT
    clock = local.time()
    if time(4, 0) <= clock < time(9, 30):
        return PRE_MARKET
    if time(9, 30) <= clock < time(10, 0):
        return OPENING_WINDOW
    if time(10, 0) <= clock < time(15, 30):
        return REGULAR_INTRADAY
    if time(15, 30) <= clock < time(16, 0):
        return POWER_HOUR
    if time(16, 0) <= clock < time(20, 0):
        return AFTER_HOURS
    return OVERNIGHT


def build_session_context(
    now: datetime,
    *,
    quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Bundle session mode + display clock + optional snapshot quote."""
    local = now.astimezone(_ET)
    return {
        "session_mode": get_market_session(now),
        "now_utc": now.isoformat(),
        "et_clock": local.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "quote": quote,
    }
