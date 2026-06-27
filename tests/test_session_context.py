from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from mypeice.agents.investment.session_context import (
    build_session_context,
    get_market_session,
)

ET = ZoneInfo("America/New_York")


def _et(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    """Construct an ET datetime, return as UTC (caller-side convention)."""
    return datetime(year, month, day, hour, minute, tzinfo=ET).astimezone(timezone.utc)


# A Wednesday in June 2026 — regular trading day.
TRADING_DAY = (2026, 6, 3)
# A Saturday.
WEEKEND_DAY = (2026, 6, 6)


class TestGetMarketSession:
    def test_pre_market_at_4am(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 4, 0)) == "pre_market"

    def test_pre_market_at_9_29(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 9, 29)) == "pre_market"

    def test_opening_window_at_9_30(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 9, 30)) == "opening_window"

    def test_opening_window_at_9_59(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 9, 59)) == "opening_window"

    def test_regular_intraday_at_10am(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 10, 0)) == "regular_intraday"

    def test_regular_intraday_at_15_29(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 15, 29)) == "regular_intraday"

    def test_power_hour_at_15_30(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 15, 30)) == "power_hour"

    def test_power_hour_at_15_59(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 15, 59)) == "power_hour"

    def test_after_hours_at_16(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 16, 0)) == "after_hours"

    def test_after_hours_at_19_59(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 19, 59)) == "after_hours"

    def test_overnight_at_20(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 20, 0)) == "overnight"

    def test_overnight_at_3_59(self) -> None:
        assert get_market_session(_et(*TRADING_DAY, 3, 59)) == "overnight"

    def test_weekend_is_overnight_regardless_of_clock(self) -> None:
        # Saturday 11:00 ET — markets closed.
        assert get_market_session(_et(*WEEKEND_DAY, 11, 0)) == "overnight"

    def test_utc_input_is_converted_to_et(self) -> None:
        # 13:30 UTC on 2026-06-03 == 09:30 ET (EDT, summer) → opening_window.
        utc_dt = datetime(2026, 6, 3, 13, 30, tzinfo=timezone.utc)
        assert get_market_session(utc_dt) == "opening_window"

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError):
            get_market_session(datetime(2026, 6, 3, 10, 0))


class TestBuildSessionContext:
    def test_returns_session_mode_and_timestamp(self) -> None:
        now = _et(*TRADING_DAY, 10, 30)
        ctx = build_session_context(now)
        assert ctx["session_mode"] == "regular_intraday"
        assert ctx["now_utc"] == now.isoformat()
        # ET-formatted clock for human display.
        assert "et_clock" in ctx
        assert ctx["et_clock"].startswith("2026-06-03")

    def test_quote_payload_passes_through_when_provided(self) -> None:
        now = _et(*TRADING_DAY, 10, 30)
        quote = {"lastPrice": 101.5, "closePrice": 100.0}
        ctx = build_session_context(now, quote=quote)
        assert ctx["quote"] == quote
