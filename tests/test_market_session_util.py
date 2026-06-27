# tests/test_market_session_util.py
from __future__ import annotations

from datetime import datetime, timezone

from mypeice.agents.investment.shadow_live.market_session_util import (
    REGULAR_HOURS,
    SESSION_CLOSED,
    detect_market_session_phase,
)

# 2026-06-10 is a Wednesday; ET is UTC-4 (EDT) in June.

def test_regular_intraday_is_regular_hours():
    dt = datetime(2026, 6, 10, 14, 0, tzinfo=timezone.utc)  # 10:00 ET
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_opening_window_is_regular_hours():
    dt = datetime(2026, 6, 10, 13, 30, tzinfo=timezone.utc)  # 9:30 ET exactly
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_power_hour_is_regular_hours():
    dt = datetime(2026, 6, 10, 19, 45, tzinfo=timezone.utc)  # 15:45 ET
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_premarket_is_closed():
    dt = datetime(2026, 6, 10, 11, 0, tzinfo=timezone.utc)  # 7:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_market_close_boundary_is_closed():
    dt = datetime(2026, 6, 10, 20, 0, tzinfo=timezone.utc)  # 16:00 ET exactly
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_after_hours_is_closed():
    dt = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_weekend_is_closed():
    dt = datetime(2026, 6, 13, 14, 0, tzinfo=timezone.utc)  # Saturday 10:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_juneteenth_holiday_is_closed():
    dt = datetime(2026, 6, 19, 14, 0, tzinfo=timezone.utc)  # Juneteenth 10:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_observed_independence_day_holiday_is_closed():
    dt = datetime(2026, 7, 3, 14, 0, tzinfo=timezone.utc)  # July 4 observed, 10:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_christmas_holiday_is_closed():
    dt = datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc)  # Christmas 10:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_black_friday_half_day_open_before_one_pm_et():
    dt = datetime(2026, 11, 27, 17, 30, tzinfo=timezone.utc)  # 12:30 ET
    assert detect_market_session_phase(dt) == REGULAR_HOURS

def test_black_friday_half_day_closed_at_one_pm_et():
    dt = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)  # 13:00 ET
    assert detect_market_session_phase(dt) == SESSION_CLOSED

def test_naive_datetime_treated_as_utc():
    dt = datetime(2026, 6, 10, 14, 0)  # naive, == 10:00 ET if UTC
    assert detect_market_session_phase(dt) == REGULAR_HOURS
