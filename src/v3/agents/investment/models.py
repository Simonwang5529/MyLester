from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Position:
    ticker: str
    shares: float
    avg_cost: float
    buy_date: str
    sector: str = "Tech"
    position_type: str = "stock"
    notes: str = ""


@dataclass(frozen=True)
class PriceQuote:
    ticker: str
    price: float
    change_pct: float | None
    volume: int | None
    timestamp: str
    high: float | None = None
    low: float | None = None
    open_price: float | None = None
    avg_volume_20d: int | None = None


@dataclass(frozen=True)
class HistoricalPrice:
    ticker: str
    requested_date: str
    price: float
    actual_trading_date: str
