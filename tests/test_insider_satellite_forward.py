from __future__ import annotations

from datetime import date

from mypeice.satellite.insider.forward import backfill_forward


class FakePriceProvider:
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        return (day, {"ABCD": 100.0, "XLK": 200.0, "SPY": 500.0}[ticker])

    def close_after_trading_days(
        self, ticker: str, start_day: date, trading_days: int
    ) -> tuple[date, float] | None:
        prices = {
            ("ABCD", 1): 110.0,
            ("XLK", 1): 204.0,
            ("SPY", 1): 505.0,
        }
        value = prices.get((ticker, trading_days))
        return None if value is None else (date(2026, 6, 15), value)


def test_backfill_forward_sets_matured_1d_excess_returns() -> None:
    rows = [
        {
            "event_id": "ABCD|2026-06-12|abc",
            "ticker": "ABCD",
            "cluster_asof_date": "2026-06-12",
            "sector_etf": "XLK",
            "entry_ref_price": None,
            "fwd_1d": None,
            "excess_vs_sector_1d": None,
            "excess_vs_spy_1d": None,
        }
    ]

    updated = backfill_forward(rows, FakePriceProvider(), asof=date(2026, 6, 15))

    assert updated[0]["entry_ref_price"] == 100.0
    assert round(updated[0]["fwd_1d"], 6) == 0.1
    assert round(updated[0]["excess_vs_sector_1d"], 6) == 0.08
    assert round(updated[0]["excess_vs_spy_1d"], 6) == 0.09
    assert updated[0]["fwd_5d"] is None
