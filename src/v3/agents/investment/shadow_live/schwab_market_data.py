from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class MarketDataQuote:
    ticker: str
    bid: float | None
    ask: float | None
    last: float | None
    mark: float | None
    quote_time: datetime | None
    freshness_seconds: float | None
    market_session: str
    spread_bps: float | None = None
    source: str = "schwab_market_data"
    last_quote_update: datetime | None = None
    open_price: float | None = None

    @classmethod
    def from_mapping(
        cls,
        payload: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> "MarketDataQuote":
        quote_time = _parse_datetime(payload.get("quote_time") or payload.get("timestamp"))
        current = now or datetime.now(timezone.utc)
        freshness = payload.get("freshness_seconds")
        if quote_time is not None and now is not None:
            freshness = max(0.0, (current - quote_time).total_seconds())
        elif freshness is None and quote_time is not None:
            freshness = max(0.0, (current - quote_time).total_seconds())
        return cls(
            ticker=str(payload.get("ticker") or "").upper(),
            bid=_float_or_none(payload.get("bid")),
            ask=_float_or_none(payload.get("ask")),
            last=_float_or_none(payload.get("last")),
            mark=_float_or_none(payload.get("mark")),
            quote_time=quote_time,
            freshness_seconds=_float_or_none(freshness),
            market_session=str(payload.get("market_session") or payload.get("session") or "unknown").lower(),
            spread_bps=_float_or_none(payload.get("spread_bps")),
            source=str(payload.get("source") or "schwab_market_data"),
            last_quote_update=_parse_datetime(payload.get("last_quote_update")) or current,
            open_price=_float_or_none(payload.get("open_price") or payload.get("openPrice")),
        )

    def computed_spread_bps(self) -> float | None:
        if self.spread_bps is not None:
            return self.spread_bps
        if self.bid is None or self.ask is None or self.bid <= 0 or self.ask <= 0:
            return None
        mid = (self.bid + self.ask) / 2.0
        if mid <= 0:
            return None
        return (self.ask - self.bid) / mid * 10000.0

    def quote_time_iso(self) -> str | None:
        if self.quote_time is None:
            return None
        dt = self.quote_time
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()

    def last_quote_update_iso(self) -> str | None:
        value = self.last_quote_update or self.quote_time
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()


class MarketDataOnlyClient(Protocol):
    """Market-data-only protocol for Phase 13.

    Implementations may fetch quotes and history, but this interface does not
    include order placement, replacement, cancellation, or account mutation.
    """

    def get_quotes(self, tickers: list[str]) -> dict[str, MarketDataQuote | dict[str, Any]]:
        ...


class SchwabMarketDataAdapter:
    """Market-data-only adapter around Schwab `/quotes`.

    The wrapped client only needs `market_data_request`; order-capable clients
    are rejected by the runner before this adapter is used.
    """

    def __init__(
        self,
        schwab_client: Any,
        *,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = schwab_client
        self._now_provider = now_provider or (lambda: datetime.now(timezone.utc))

    def get_quotes(self, tickers: list[str]) -> dict[str, MarketDataQuote]:
        symbols = [str(ticker or "").upper().strip() for ticker in tickers if str(ticker or "").strip()]
        symbols = list(dict.fromkeys(symbols))
        if not symbols:
            return {}
        rows = self._client.market_data_request(
            "GET",
            "/quotes",
            params={"symbols": ",".join(symbols), "fields": "quote,reference,regular"},
        )
        if not isinstance(rows, dict):
            return {}
        now = _ensure_utc(self._now_provider())
        parsed: dict[str, MarketDataQuote] = {}
        for symbol in symbols:
            payload = rows.get(symbol) or rows.get(symbol.upper())
            quote = self._parse_quote(symbol, payload, now)
            if quote is not None:
                parsed[symbol] = quote
        return parsed

    def get_intraday_bars(self, ticker: str, *, frequency: int = 5) -> list[dict[str, Any]]:
        now_et = _ensure_utc(self._now_provider()).astimezone(ZoneInfo("America/New_York"))
        session_start_et = now_et.replace(hour=0, minute=0, second=0, microsecond=0)
        return self._minute_bars(ticker, session_start_et, now_et, frequency)

    def get_day_bars(
        self, ticker: str, day: str, *, frequency: int = 5
    ) -> list[dict[str, Any]]:
        """Regular-hours minute bars for one past ET date (Schwab keeps ~48 days).

        The packet builder's event-day VWAP source: the event day is usually
        one or more sessions before the premarket build, which is why
        get_intraday_bars (today-only) cannot serve it.
        """
        try:
            day_start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("America/New_York"))
        except (TypeError, ValueError):
            return []
        return self._minute_bars(
            ticker, day_start, day_start.replace(hour=23, minute=59), frequency
        )

    def _minute_bars(
        self, ticker: str, start_et: datetime, end_et: datetime, frequency: int
    ) -> list[dict[str, Any]]:
        symbol = str(ticker or "").upper().strip()
        if not symbol:
            return []
        payload = self._client.market_data_request(
            "GET",
            "/pricehistory",
            params={
                "symbol": symbol,
                "periodType": "day",
                "frequencyType": "minute",
                "frequency": frequency,
                "startDate": _epoch_ms(start_et),
                "endDate": _epoch_ms(end_et),
                "needExtendedHoursData": "false",
            },
        )
        candles = payload.get("candles") if isinstance(payload, dict) else None
        if not isinstance(candles, list):
            return []
        rows: list[dict[str, Any]] = []
        for candle in candles:
            if not isinstance(candle, dict):
                continue
            dt = _epoch_ms_to_datetime(_float_or_none(candle.get("datetime")))
            rows.append(
                {
                    "datetime": dt.isoformat() if dt is not None else None,
                    "open": _float_or_none(candle.get("open")),
                    "high": _float_or_none(candle.get("high")),
                    "low": _float_or_none(candle.get("low")),
                    "close": _float_or_none(candle.get("close")),
                    "volume": _float_or_none(candle.get("volume")) or 0.0,
                }
            )
        return rows

    def _parse_quote(
        self,
        ticker: str,
        payload: Any,
        now: datetime,
    ) -> MarketDataQuote | None:
        if not isinstance(payload, dict):
            return None
        quote = payload.get("quote") or {}
        regular = payload.get("regular") or {}
        if not isinstance(quote, dict):
            return None
        quote_time = _epoch_ms_to_datetime(_float_or_none(quote.get("quoteTime")))
        freshness = None
        if quote_time is not None:
            freshness = max(0.0, (now - quote_time).total_seconds())
        return MarketDataQuote(
            ticker=ticker.upper().strip(),
            bid=_float_or_none(quote.get("bidPrice")),
            ask=_float_or_none(quote.get("askPrice")),
            last=_float_or_none(quote.get("lastPrice")),
            mark=_float_or_none(quote.get("mark")),
            quote_time=quote_time,
            freshness_seconds=freshness,
            market_session=_market_session(quote, regular),
            source="schwab_market_data",
            last_quote_update=now,
            open_price=_float_or_none(quote.get("openPrice")),
        )


def ensure_market_data_only(client: object) -> None:
    forbidden = [
        "place_order",
        "replace_order",
        "cancel_order",
        "submit_order",
        "create_order",
        "mutate_account",
    ]
    present = [name for name in forbidden if hasattr(client, name)]
    if present:
        raise RuntimeError(f"Phase 13 received order-capable client: {', '.join(present)}")


def normalize_quotes(
    raw_quotes: dict[str, MarketDataQuote | dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, MarketDataQuote]:
    normalized: dict[str, MarketDataQuote] = {}
    for ticker, payload in raw_quotes.items():
        if isinstance(payload, MarketDataQuote):
            quote = payload
        else:
            quote = MarketDataQuote.from_mapping({**payload, "ticker": payload.get("ticker") or ticker}, now=now)
        if quote.ticker:
            normalized[quote.ticker] = quote
    return normalized


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _epoch_ms_to_datetime(value: float | None) -> datetime | None:
    if value is None or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)


def _epoch_ms(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1000)


def _market_session(quote: dict[str, Any], regular: dict[str, Any]) -> str:
    status = str(quote.get("securityStatus") or "").lower()
    if status in {"normal", "open", "regular"}:
        return "regular"
    if regular and regular.get("regularMarketLastPrice") is not None:
        return "regular"
    if status:
        return status
    return "unknown"


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
