"""External data adapters for Layer 2 market interpretation."""
from __future__ import annotations

import csv
import os
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from typing import Any, Protocol

import httpx


class Layer2DataProvider(Protocol):
    def consensus(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None: ...
    def options(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None: ...
    def flow(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None: ...
    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]: ...


class CompositeLayer2DataProvider:
    def __init__(self, providers: list[Layer2DataProvider]) -> None:
        self.providers = providers

    def consensus(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        return _first("consensus", self.providers, ticker, as_of=as_of)

    def options(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        return _first("options", self.providers, ticker, as_of=as_of)

    def flow(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        return _first("flow", self.providers, ticker, as_of=as_of)

    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        for provider in self.providers:
            try:
                method = getattr(provider, "intraday_bars")
            except AttributeError:
                continue
            try:
                value = method(ticker, frequency=frequency, as_of=as_of)
                if value:
                    return value
            except Exception:
                continue
        return []


class AlphaVantageLayer2Provider:
    """Consensus/earnings estimate data from Alpha Vantage."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        timeout_seconds: float = 8.0,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("ALPHA_VANTAGE_API_KEY", "")
        self.timeout_seconds = timeout_seconds

    def consensus(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        if not self.api_key:
            return None
        symbol = ticker.upper().strip()
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        calendar = self._earnings_calendar(symbol)
        history = self._earnings_history(symbol)
        upcoming = _nearest_calendar_row(calendar, today)
        latest_history = (history.get("quarterlyEarnings") or [{}])[0] if isinstance(history, dict) else {}
        estimate = _float_or_none((upcoming or {}).get("estimate"))
        historical_estimate = _float_or_none(latest_history.get("estimatedEPS"))
        reported_eps = _float_or_none(latest_history.get("reportedEPS"))
        surprise_pct = _float_or_none(latest_history.get("surprisePercentage"))
        eps_estimate = estimate if estimate is not None else historical_estimate
        if not upcoming and not latest_history:
            return None
        return {
            "provider": "alpha_vantage",
            "symbol": symbol,
            "earnings_date": (upcoming or {}).get("reportDate"),
            "fiscal_date_ending": (upcoming or {}).get("fiscalDateEnding") or latest_history.get("fiscalDateEnding"),
            "eps_estimate": eps_estimate,
            "latest_reported_eps": reported_eps,
            "latest_surprise_pct": surprise_pct,
            "currency": (upcoming or {}).get("currency"),
            "expectation_level": _expectation_from_estimate(eps_estimate, surprise_pct),
            "source_note": "Alpha Vantage EARNINGS_CALENDAR/EARNINGS; revenue consensus not included in this provider.",
        }

    def options(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        return None

    def flow(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        return None

    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        return []

    def _earnings_calendar(self, symbol: str) -> list[dict[str, str]]:
        url = "https://www.alphavantage.co/query"
        params = {
            "function": "EARNINGS_CALENDAR",
            "symbol": symbol,
            "horizon": "3month",
            "apikey": self.api_key,
        }
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
        text = resp.text.strip()
        if not text or text.startswith("{"):
            return []
        return list(csv.DictReader(StringIO(text)))

    def _earnings_history(self, symbol: str) -> dict[str, Any]:
        url = "https://www.alphavantage.co/query"
        params = {"function": "EARNINGS", "symbol": symbol, "apikey": self.api_key}
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        return data if isinstance(data, dict) else {}


class SchwabLayer2Provider:
    """Expected move and basic option positioning from Schwab Market Data API."""

    def __init__(self, schwab_client: Any, *, timeout_seconds: float = 8.0) -> None:
        self.schwab_client = schwab_client
        self.timeout_seconds = timeout_seconds

    def consensus(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        return None

    def options(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        if not getattr(self.schwab_client, "is_connected", lambda: False)():
            return None
        symbol = ticker.upper().strip()
        quote = self._quote(symbol)
        underlying = _float_or_none(
            quote.get("lastPrice")
            or quote.get("mark")
            or quote.get("regularMarketLastPrice")
            or quote.get("closePrice")
        )
        if not underlying or underlying <= 0:
            return None
        chain = self._chain(symbol)
        expiration, call, put = _nearest_atm_straddle(chain, underlying)
        if not call or not put:
            return None
        call_mid = _option_mid(call)
        put_mid = _option_mid(put)
        if call_mid is None or put_mid is None:
            return None
        expected_move = call_mid + put_mid
        call_volume = _float_or_none(call.get("totalVolume") or call.get("volume"))
        put_volume = _float_or_none(put.get("totalVolume") or put.get("volume"))
        put_call_ratio = (
            round(put_volume / call_volume, 3)
            if call_volume and put_volume is not None
            else None
        )
        return {
            "provider": "schwab",
            "symbol": symbol,
            "underlying_price": round(underlying, 4),
            "expiration": expiration,
            "call_symbol": call.get("symbol"),
            "put_symbol": put.get("symbol"),
            "atm_strike": _float_or_none(call.get("strikePrice") or put.get("strikePrice")),
            "call_mid": round(call_mid, 4),
            "put_mid": round(put_mid, 4),
            "expected_move": round(expected_move, 4),
            "expected_move_pct": round(expected_move / underlying * 100, 2),
            "put_call_ratio": put_call_ratio,
            "call_volume": call_volume,
            "put_volume": put_volume,
            "source_note": "Computed from Schwab nearest-expiration ATM call+put mids.",
        }

    def flow(self, ticker: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        options = self.options(ticker, as_of=as_of)
        if not options:
            return None
        return {
            "provider": "schwab",
            "put_call_ratio": options.get("put_call_ratio"),
            "call_volume": options.get("call_volume"),
            "put_volume": options.get("put_volume"),
            "basis": "nearest ATM option volumes from Schwab option chain",
        }

    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        if not getattr(self.schwab_client, "is_connected", lambda: False)():
            return []
        symbol = ticker.upper().strip()
        safe_frequency = 1 if int(frequency) == 1 else 5
        if hasattr(self.schwab_client, "price_history"):
            data = self.schwab_client.price_history(
                symbol,
                period_type="day",
                period=1,
                frequency_type="minute",
                frequency=safe_frequency,
                need_extended_hours_data=True,
                need_previous_close=True,
            )
        else:
            data = self.schwab_client.market_data_request(
                "GET",
                "/pricehistory",
                params={
                    "symbol": symbol,
                    "periodType": "day",
                    "period": "1",
                    "frequencyType": "minute",
                    "frequency": str(safe_frequency),
                    "needExtendedHoursData": "true",
                    "needPreviousClose": "true",
                },
            )
        return _normalize_schwab_candles(symbol, data, frequency=safe_frequency)

    def intraday_bars_multi_day(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        days: int = 3,
    ) -> list[dict[str, Any]]:
        """Raw intraday bars across the last `days` sessions, extended hours
        included, newest last.

        Deliberately NOT a change to intraday_bars, which six other consumers
        rely on for its current one-day, extended-hours meaning. This exists
        because the day-trading trend layer needs whole PRIOR regular sessions
        to warm a 9 EMA / 20 SMA, and warming them from the same day's
        premarket instead produced a 5-minute 20 SMA differing from the replay
        by a median 2.3x the 5-minute ATR -- enough to disagree about whether a
        name was in an uptrend at the open.

        This returns the tape unfiltered. Splitting it into the regular session
        (which feeds the averages) and premarket (which feeds gap context) is
        daytrading_copilot.sessions' job, so that one definition serves the live
        path and the replay path alike and a parity test can hold them to it.
        """
        if not getattr(self.schwab_client, "is_connected", lambda: False)():
            return []
        symbol = ticker.upper().strip()
        safe_frequency = 1 if int(frequency) == 1 else 5
        params = {
            "symbol": symbol, "periodType": "day", "period": str(int(days)),
            "frequencyType": "minute", "frequency": str(safe_frequency),
            "needExtendedHoursData": "true", "needPreviousClose": "true",
        }
        # Explicit endDate = NOW, or Schwab ends the window at the previous
        # close and an intraday caller never sees the session it is trading
        # (found live, 2026-08-31, 79 blind minutes).
        import time as _time
        end_ms = int(_time.time() * 1000)
        params["endDate"] = str(end_ms)
        if hasattr(self.schwab_client, "price_history"):
            data = self.schwab_client.price_history(
                symbol, period_type="day", period=int(days),
                frequency_type="minute", frequency=safe_frequency,
                need_extended_hours_data=True, need_previous_close=True,
                end_date_ms=end_ms,
            )
        else:
            data = self.schwab_client.market_data_request(
                "GET", "/pricehistory", params=params
            )
        return _normalize_schwab_candles(symbol, data, frequency=safe_frequency)

    def _quote(self, symbol: str) -> dict[str, Any]:
        data = self.schwab_client.market_data_request(
            "GET",
            "/quotes",
            params={"symbols": symbol},
        )
        if isinstance(data, dict) and symbol in data:
            row = data[symbol]
        else:
            row = data
        if isinstance(row, dict):
            return row.get("quote") or row
        return {}

    def _chain(self, symbol: str) -> dict[str, Any]:
        today = date.today()
        to_date = (today + timedelta(days=45)).isoformat()
        data = self.schwab_client.market_data_request(
            "GET",
            "/chains",
            params={
                "symbol": symbol,
                "contractType": "ALL",
                "strikeCount": "24",
                "fromDate": today.isoformat(),
                "toDate": to_date,
                "includeQuotes": "true",
                "strategy": "SINGLE",
            },
        )
        return data if isinstance(data, dict) else {}


def _first(
    method: str,
    providers: list[Layer2DataProvider],
    ticker: str,
    *,
    as_of: str | None,
) -> dict[str, Any] | None:
    for provider in providers:
        try:
            value = getattr(provider, method)(ticker, as_of=as_of)
            if value:
                return value
        except Exception:
            continue
    return None


def _nearest_atm_straddle(
    chain: dict[str, Any],
    underlying: float,
) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]:
    calls = _flatten_option_map(chain.get("callExpDateMap") or {})
    puts = _flatten_option_map(chain.get("putExpDateMap") or {})
    if not calls or not puts:
        return None, None, None
    expirations = sorted({row["expiration"] for row in calls} & {row["expiration"] for row in puts})
    for expiration in expirations:
        exp_calls = [row for row in calls if row["expiration"] == expiration]
        exp_puts = [row for row in puts if row["expiration"] == expiration]
        pairs = []
        puts_by_strike = {row["strike"]: row["option"] for row in exp_puts}
        for call_row in exp_calls:
            strike = call_row["strike"]
            put = puts_by_strike.get(strike)
            if put:
                pairs.append((abs(strike - underlying), call_row["option"], put))
        if pairs:
            _, call, put = min(pairs, key=lambda row: row[0])
            return expiration, call, put
    return None, None, None


def _flatten_option_map(option_map: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for exp_key, strikes in option_map.items():
        expiration = str(exp_key).split(":", 1)[0]
        if not isinstance(strikes, dict):
            continue
        for strike_key, contracts in strikes.items():
            strike = _float_or_none(strike_key)
            if strike is None:
                continue
            for contract in contracts if isinstance(contracts, list) else []:
                if isinstance(contract, dict):
                    rows.append({"expiration": expiration, "strike": strike, "option": contract})
    return rows


def _normalize_schwab_candles(
    symbol: str,
    data: Any,
    *,
    frequency: int,
) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    candles = data.get("candles") or []
    if not isinstance(candles, list):
        return []
    previous_close = _float_or_none(data.get("previousClose"))
    rows: list[dict[str, Any]] = []
    for candle in candles:
        if not isinstance(candle, dict):
            continue
        timestamp = candle.get("datetime")
        rows.append({
            "ticker": symbol,
            "bar_time": _schwab_epoch_ms_to_iso(timestamp),
            "open": _float_or_none(candle.get("open")),
            "high": _float_or_none(candle.get("high")),
            "low": _float_or_none(candle.get("low")),
            "close": _float_or_none(candle.get("close")),
            "volume": _float_or_none(candle.get("volume")),
            "frequency_min": frequency,
            "previous_close": previous_close,
            "provider": "schwab",
        })
    return [
        row for row in rows
        if row["bar_time"] and row["open"] is not None and row["close"] is not None
    ]


def _schwab_epoch_ms_to_iso(value: Any) -> str | None:
    try:
        raw = int(value)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(raw / 1000.0, tz=timezone.utc).isoformat()


def _option_mid(contract: dict[str, Any]) -> float | None:
    mark = _float_or_none(contract.get("mark"))
    if mark is not None and mark > 0:
        return mark
    bid = _float_or_none(contract.get("bid"))
    ask = _float_or_none(contract.get("ask"))
    if bid is not None and ask is not None and bid >= 0 and ask > 0:
        return (bid + ask) / 2
    last = _float_or_none(contract.get("last"))
    return last if last and last > 0 else None


def _nearest_calendar_row(rows: list[dict[str, str]], today: str) -> dict[str, str] | None:
    today_date = date.fromisoformat(today)
    parsed = []
    for row in rows:
        try:
            parsed.append((abs((date.fromisoformat(row.get("reportDate", "")) - today_date).days), row))
        except ValueError:
            continue
    if not parsed:
        return None
    return min(parsed, key=lambda item: item[0])[1]


def _expectation_from_estimate(eps_estimate: float | None, surprise_pct: float | None) -> str:
    if surprise_pct is not None and abs(surprise_pct) >= 15:
        return "high"
    if eps_estimate is not None:
        return "normal"
    return "unknown"


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
