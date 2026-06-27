from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol

from mypeice.agents.investment.prices import PriceService
from mypeice.satellite.insider.models import InsiderPurchase, UniverseSnapshot


@dataclass(frozen=True)
class AdapterConfig:
    min_market_cap: float = 300_000_000.0
    min_adv_dollar: float = 1_000_000.0


class QuoteSource(Protocol):
    def get_price_range(
        self, ticker: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]: ...


class RangePriceProvider:
    def __init__(self, source: QuoteSource, *, lookahead_days: int = 98) -> None:
        self._source = source
        self._lookahead_days = lookahead_days
        self._cache: dict[tuple[str, date], list[dict[str, Any]]] = {}

    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        rows = self._rows(ticker, day)
        for row in rows:
            row_day = date.fromisoformat(str(row["date"]))
            if row_day >= day and row.get("open") is not None:
                return row_day, float(row["open"])
        return None

    def close_after_trading_days(
        self,
        ticker: str,
        start_day: date,
        trading_days: int,
    ) -> tuple[date, float] | None:
        rows = [
            row
            for row in self._rows(ticker, start_day)
            if date.fromisoformat(str(row["date"])) >= start_day
        ]
        if trading_days >= len(rows):
            return None
        row = rows[trading_days]
        if row.get("close") is None:
            return None
        return date.fromisoformat(str(row["date"])), float(row["close"])

    def _rows(self, ticker: str, start_day: date) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        key = (symbol, start_day)
        if key not in self._cache:
            end_day = start_day + timedelta(days=self._lookahead_days)
            self._cache[key] = self._source.get_price_range(
                symbol,
                start_day.isoformat(),
                end_day.isoformat(),
            )
        return self._cache[key]


def build_price_provider() -> RangePriceProvider:
    return RangePriceProvider(PriceService())


def build_universe_metadata(
    purchases: list[InsiderPurchase],
    *,
    config: AdapterConfig,
    quote_provider: Any | None = None,
    profile_provider: Any | None = None,
) -> dict[str, UniverseSnapshot]:
    quote_provider = quote_provider or _default_quote_provider
    profile_provider = profile_provider or _default_profile_provider
    result: dict[str, UniverseSnapshot] = {}
    tickers = sorted(
        {
            purchase.ticker.upper()
            for purchase in purchases
            if purchase.transaction_code == "P"
            and purchase.is_officer_or_director
            and not purchase.is_ten_percent_owner
        }
    )
    for ticker in tickers:
        quote = _safe_call(quote_provider, ticker)
        profile = _safe_call(profile_provider, ticker)
        if not quote or not profile:
            continue
        market_cap = _first_float(profile, "market_cap", "marketCap")
        price = _first_float(quote, "price", "regularMarketPrice")
        avg_volume = _first_float(quote, "avg_volume_20d", "averageVolume", "volume")
        if market_cap is None or price is None or avg_volume is None:
            continue
        adv_dollar = price * avg_volume
        if market_cap < config.min_market_cap or adv_dollar < config.min_adv_dollar:
            continue
        sector_etf, sector_source, sector_unknown = sector_to_spdr(str(profile.get("sector") or ""))
        result[ticker] = UniverseSnapshot(
            ticker=ticker,
            market_cap=market_cap,
            adv_dollar=adv_dollar,
            sector_etf=sector_etf,
            sector_source=sector_source,
            sector_unknown=sector_unknown,
        )
    return result


def sector_to_spdr(sector: str) -> tuple[str, str, bool]:
    normalized = " ".join(str(sector or "").strip().lower().split())
    mapping = {
        "communication services": "XLC",
        "consumer discretionary": "XLY",
        "consumer staples": "XLP",
        "energy": "XLE",
        "financials": "XLF",
        "health care": "XLV",
        "healthcare": "XLV",
        "industrials": "XLI",
        "information technology": "XLK",
        "materials": "XLB",
        "real estate": "XLRE",
        "utilities": "XLU",
    }
    etf = mapping.get(normalized)
    if etf is None:
        return "SPY", "fallback_spy", True
    return etf, "gics", False


def _default_quote_provider(ticker: str) -> dict[str, Any] | None:
    try:
        return PriceService().get_current_price(ticker)
    except Exception:
        return None


def _default_profile_provider(ticker: str) -> dict[str, Any] | None:
    try:
        import yfinance as yf  # type: ignore[import-untyped]

        symbol = ticker.upper()
        handle = yf.Ticker(symbol)
        fast_info = getattr(handle, "fast_info", {}) or {}
        info = getattr(handle, "info", {}) or {}
        market_cap = _get_attr_or_item(fast_info, "market_cap")
        return {
            "market_cap": market_cap,
            "sector": info.get("sector") if isinstance(info, dict) else None,
        }
    except Exception:
        return None


def _safe_call(func: Any, ticker: str) -> dict[str, Any] | None:
    try:
        value = func(ticker)
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def _first_float(payload: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _get_attr_or_item(payload: Any, key: str) -> Any:
    if isinstance(payload, dict):
        return payload.get(key)
    return getattr(payload, key, None)
