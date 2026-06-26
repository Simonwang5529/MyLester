from __future__ import annotations

from copy import deepcopy
from datetime import date

from mypeice.satellite.insider.models import PriceProvider

WINDOWS = (1, 5, 21, 63)


def backfill_forward(
    rows: list[dict[str, object]],
    price_provider: PriceProvider,
    asof: date,
) -> list[dict[str, object]]:
    updated = deepcopy(rows)
    for row in updated:
        ticker = str(row["ticker"])
        sector = str(row.get("sector_etf") or "SPY")
        event_day = date.fromisoformat(str(row["cluster_asof_date"]))
        entry = price_provider.open_on_or_after(ticker, event_day)
        if entry is None:
            continue
        entry_day, entry_price = entry
        row["entry_ref_price"] = entry_price
        sector_entry = price_provider.open_on_or_after(sector, event_day)
        spy_entry = price_provider.open_on_or_after("SPY", event_day)
        for window in WINDOWS:
            suffix = f"{window}d"
            if row.get(f"fwd_{suffix}") is not None:
                continue
            close = price_provider.close_after_trading_days(ticker, entry_day, window)
            if close is None or close[0] > asof:
                row.setdefault(f"fwd_{suffix}", None)
                row.setdefault(f"excess_vs_sector_{suffix}", None)
                row.setdefault(f"excess_vs_spy_{suffix}", None)
                continue
            fwd = close[1] / entry_price - 1.0
            row[f"fwd_{suffix}"] = fwd
            sector_close = (
                price_provider.close_after_trading_days(sector, entry_day, window)
                if sector_entry
                else None
            )
            spy_close = (
                price_provider.close_after_trading_days("SPY", entry_day, window)
                if spy_entry
                else None
            )
            row[f"excess_vs_sector_{suffix}"] = (
                fwd - (sector_close[1] / sector_entry[1] - 1.0)
                if sector_entry and sector_close
                else None
            )
            row[f"excess_vs_spy_{suffix}"] = (
                fwd - (spy_close[1] / spy_entry[1] - 1.0) if spy_entry and spy_close else None
            )
    return updated
