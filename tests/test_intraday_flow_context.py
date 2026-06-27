from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from mypeice.agents.investment.intraday_flow_context import (
    build_intraday_flow_context,
    select_intraday_frequency,
)

ET = ZoneInfo("America/New_York")


class StubIntradayProvider:
    def __init__(self, rows_by_ticker: dict[str, list[dict]]) -> None:
        self.rows_by_ticker = rows_by_ticker
        self.calls: list[tuple[str, int]] = []

    def intraday_bars(self, ticker: str, *, frequency: int = 5, as_of: str | None = None) -> list[dict]:
        symbol = ticker.upper()
        self.calls.append((symbol, frequency))
        return self.rows_by_ticker.get(symbol, [])


def _et_iso(hour: int, minute: int) -> str:
    return datetime(2026, 6, 3, hour, minute, tzinfo=ET).astimezone(timezone.utc).isoformat()


def _bar(hour: int, minute: int, open_: float, high: float, low: float, close: float, volume: int) -> dict:
    return {
        "bar_time": _et_iso(hour, minute),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "previous_close": 100,
        "provider": "test",
    }


def _bar_with_expected(
    hour: int,
    minute: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: int,
    expected_volume_for_time: int,
    previous_close: float = 100,
) -> dict:
    row = _bar(hour, minute, open_, high, low, close, volume)
    row["expected_volume_for_time"] = expected_volume_for_time
    row["previous_close"] = previous_close
    return row


def test_select_intraday_frequency_uses_1min_for_60min_before_open() -> None:
    assert select_intraday_frequency(datetime(2026, 6, 3, 8, 45, tzinfo=ET)) == 1
    assert select_intraday_frequency(datetime(2026, 6, 3, 9, 29, tzinfo=ET)) == 1
    assert select_intraday_frequency(datetime(2026, 6, 3, 9, 30, tzinfo=ET)) == 5
    assert select_intraday_frequency(datetime(2026, 6, 3, 10, 30, tzinfo=ET)) == 5


def test_build_intraday_flow_context_confirms_above_vwap_opening_break_and_rs() -> None:
    provider = StubIntradayProvider({
        "ALAB": [
            _bar(9, 30, 101, 102, 100.5, 101.5, 1_000),
            _bar(9, 35, 101.5, 103, 101, 102.5, 1_200),
            _bar(10, 0, 102.5, 105, 102, 104.5, 1_800),
        ],
        "QQQ": [
            _bar(9, 30, 100, 100.5, 99.8, 100.1, 10_000),
            _bar(10, 0, 100.1, 100.4, 99.9, 100.2, 12_000),
        ],
    })

    ctx = build_intraday_flow_context(
        "ALAB",
        provider,
        now=datetime(2026, 6, 3, 10, 5, tzinfo=ET),
    )

    assert provider.calls == [("ALAB", 5), ("QQQ", 5)]
    assert ctx["frequency_min"] == 5
    assert ctx["gap_pct"] == 0.01
    assert ctx["price_vs_vwap_pct"] > 0
    assert ctx["opening_range_high"] == 103
    assert ctx["opening_range_break"] is True
    assert ctx["intraday_rs_vs_benchmark"] > 0
    assert ctx["entry_quality"]["state"] in {"confirmed", "strong"}
    assert ctx["entry_score"] >= 70


def test_build_intraday_flow_context_marks_below_vwap_wait() -> None:
    provider = StubIntradayProvider({
        "ALAB": [
            _bar(9, 30, 101, 103, 100.5, 102.5, 1_000),
            _bar(10, 0, 102.5, 103, 98, 98.5, 3_000),
        ],
        "QQQ": [_bar(9, 30, 100, 101, 99, 100.5, 10_000)],
    })

    ctx = build_intraday_flow_context(
        "ALAB",
        provider,
        now=datetime(2026, 6, 3, 10, 5, tzinfo=ET),
    )

    assert ctx["entry_quality"]["state"] == "invalid"
    assert ctx["verdict"] == "below_vwap_wait"


def test_entry_quality_uses_recovery_from_open_not_previous_close_return() -> None:
    provider = StubIntradayProvider({
        "ALAB": [
            _bar_with_expected(9, 30, 348, 350, 338, 340, 200_000, 250_000, previous_close=363),
            _bar_with_expected(10, 0, 340, 350, 338, 349, 400_000, 350_000, previous_close=363),
        ],
        "QQQ": [
            _bar_with_expected(9, 30, 100, 100.2, 99, 99.5, 1_000_000, 1_100_000),
            _bar_with_expected(10, 0, 99.5, 100, 98.5, 99, 1_200_000, 1_300_000),
        ],
    })

    ctx = build_intraday_flow_context(
        "ALAB",
        provider,
        now=datetime(2026, 6, 3, 10, 5, tzinfo=ET),
    )

    assert ctx["gap_pct"] < -0.03
    assert ctx["recovery_from_low"] >= 0.7
    assert ctx["intraday_rs_vs_benchmark"] > 0
    assert ctx["entry_quality"]["state"] in {"confirmed", "strong"}
    assert ctx["entry_score"] >= 70
