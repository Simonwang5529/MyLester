"""Phase 13F: market-session-aware gate phase detection.

Reuses the canonical ET session classifier in session_context; this module
only collapses the six session modes into the two phases the shadow-live
quote gate cares about.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ..session_context import (
    OPENING_WINDOW,
    POWER_HOUR,
    REGULAR_INTRADAY,
    get_market_session,
)

REGULAR_HOURS = "REGULAR_HOURS"
SESSION_CLOSED = "SESSION_CLOSED"
_ET = ZoneInfo("America/New_York")

# Exchange-open test, NOT an execution-quality gate: opening
# window and power hour count as open even though the session decision layer
# treats them as VALIDATE_ONLY for execution.
_REGULAR_MODES = frozenset({OPENING_WINDOW, REGULAR_INTRADAY, POWER_HOUR})


def detect_market_session_phase(now: datetime) -> str:
    """REGULAR_HOURS iff `now` falls in an open NYSE regular session."""
    # Naive datetimes are assumed UTC, matching paper_execution_simulator._utc().
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(_ET)
    session_type = _nyse_session_type(local.date())
    if session_type in {"weekend", "holiday"}:
        return SESSION_CLOSED
    close_time = time(13, 0) if session_type == "half_day" else time(16, 0)
    if time(9, 30) <= local.time() < close_time and get_market_session(now) in _REGULAR_MODES:
        return REGULAR_HOURS
    return SESSION_CLOSED


def _month_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (occurrence - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    first_next = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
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
        _month_weekday(year, 1, 0, 3),
        _month_weekday(year, 2, 0, 3),
        _easter_sunday(year) - timedelta(days=2),
        _last_weekday(year, 5, 0),
        _observed_holiday(date(year, 7, 4)),
        _month_weekday(year, 9, 0, 1),
        _month_weekday(year, 11, 3, 4),
        _observed_holiday(date(year, 12, 25)),
    }
    if year >= 2022:
        holidays.add(_observed_holiday(date(year, 6, 19)))
    return holidays


def _is_nyse_holiday(day: date) -> bool:
    return day in (
        _nyse_holidays_for_year(day.year - 1)
        | _nyse_holidays_for_year(day.year)
        | _nyse_holidays_for_year(day.year + 1)
    )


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
