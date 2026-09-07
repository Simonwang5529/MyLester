from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from time import time
from typing import Any

from v3.agents.investment.models import HistoricalPrice, PriceQuote

CACHE_TTL_SECONDS = 60.0


class PriceService:
    """Market data wrapper around yfinance.

    The import is lazy so tests and local portfolio operations can run without
    yfinance installed. Live price methods raise a clear setup error if missing.
    """

    def __init__(
        self,
        cache_ttl_seconds: float = CACHE_TTL_SECONDS,
        history_timeout_seconds: float = 6.0,
        live_quote_provider: Callable[[str], dict[str, Any] | None] | None = None,
        live_quotes_provider: Callable[[list[str]], dict[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds
        self.history_timeout_seconds = history_timeout_seconds
        self.live_quote_provider = live_quote_provider
        self.live_quotes_provider = live_quotes_provider
        self._current_price_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _load_yfinance(self) -> Any:
        try:
            import yfinance as yf  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError(
                "Live market data requires yfinance. Install with `pip install -e .`."
            ) from exc
        return yf

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        symbol = _normalize_ticker(ticker)
        cached = self._current_price_cache.get(symbol)
        now = time()
        if cached is not None and now - cached[0] < self.cache_ttl_seconds:
            return dict(cached[1])

        if self.live_quote_provider is not None:
            try:
                live_quote = self.live_quote_provider(symbol)
            except Exception:
                live_quote = None
            if live_quote:
                result = dict(live_quote)
                result.setdefault("ticker", symbol)
                self._current_price_cache[symbol] = (now, dict(result))
                return result

        yf = self._load_yfinance()
        hist = self._history_with_sanity_check(
            yf,
            symbol,
            period="6mo",
            auto_adjust=True,
        )
        if hist.empty:
            raise ValueError(f"No recent market data found for {symbol}.")

        closes = hist["Close"].dropna()
        if closes.empty:
            raise ValueError(f"No closing prices found for {symbol}.")

        price = float(closes.iloc[-1])
        change_pct = None
        if len(closes) >= 2:
            previous = float(closes.iloc[-2])
            if previous:
                change_pct = round((price - previous) / previous * 100, 2)

        volume = None
        if "Volume" in hist and not hist["Volume"].dropna().empty:
            volume = int(hist["Volume"].dropna().iloc[-1])

        high = None
        if "High" in hist and not hist["High"].dropna().empty:
            high = round(float(hist["High"].dropna().iloc[-1]), 4)

        low = None
        if "Low" in hist and not hist["Low"].dropna().empty:
            low = round(float(hist["Low"].dropna().iloc[-1]), 4)

        open_price = None
        if "Open" in hist and not hist["Open"].dropna().empty:
            open_price = round(float(hist["Open"].dropna().iloc[-1]), 4)

        avg_volume_20d = None
        if "Volume" in hist:
            vol_series = hist["Volume"].dropna()
            if len(vol_series) >= 20:
                avg_volume_20d = int(vol_series.iloc[-20:].mean())
            elif not vol_series.empty:
                avg_volume_20d = int(vol_series.mean())

        timestamp = hist.index[-1].isoformat()
        quote = PriceQuote(
            ticker=symbol,
            price=round(price, 4),
            change_pct=change_pct,
            volume=volume,
            timestamp=timestamp,
            high=high,
            low=low,
            open_price=open_price,
            avg_volume_20d=avg_volume_20d,
        )
        result = quote.__dict__
        self._current_price_cache[symbol] = (now, dict(result))
        return result

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        symbols = list(dict.fromkeys(_normalize_ticker(t) for t in tickers if t))
        now = time()
        results: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        for symbol in symbols:
            cached = self._current_price_cache.get(symbol)
            if cached is not None and now - cached[0] < self.cache_ttl_seconds:
                results[symbol] = dict(cached[1])
            else:
                missing.append(symbol)

        if missing and self.live_quotes_provider is not None:
            try:
                live_rows = self.live_quotes_provider(missing)
            except Exception:
                live_rows = {}
            for symbol, row in (live_rows or {}).items():
                normalized = _normalize_ticker(symbol)
                result = dict(row)
                result.setdefault("ticker", normalized)
                self._current_price_cache[normalized] = (now, dict(result))
                results[normalized] = result
            missing = [symbol for symbol in missing if symbol not in results]

        for symbol in missing:
            try:
                results[symbol] = self.get_current_price(symbol)
            except Exception:
                continue
        return results

    def get_historical_price(self, ticker: str, requested_date: str) -> dict[str, Any]:
        symbol = _normalize_ticker(ticker)
        start = _parse_date(requested_date)
        yf = self._load_yfinance()

        for offset in range(6):
            target = start + timedelta(days=offset)
            hist = yf.Ticker(symbol).history(
                start=target.isoformat(),
                end=(target + timedelta(days=2)).isoformat(),
                auto_adjust=True,
                timeout=self.history_timeout_seconds,
            )
            if hist.empty:
                continue
            closes = hist["Close"].dropna()
            if closes.empty:
                continue
            actual = hist.index[0].date().isoformat()
            result = HistoricalPrice(
                ticker=symbol,
                requested_date=requested_date,
                price=round(float(closes.iloc[0]), 4),
                actual_trading_date=actual,
            )
            return result.__dict__

        raise ValueError(
            f"No trading data found for {symbol} from {requested_date} through +5 days."
        )

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        symbol = _normalize_ticker(ticker)
        start = _parse_date(start_date)
        end = _parse_date(end_date)
        if end < start:
            raise ValueError("end_date must be on or after start_date.")

        yf = self._load_yfinance()
        hist = self._history_with_sanity_check(
            yf,
            symbol,
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            auto_adjust=True,
        )
        rows: list[dict[str, Any]] = []
        for idx, row in hist.iterrows():
            rows.append(
                {
                    "ticker": symbol,
                    "date": idx.date().isoformat(),
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "volume": int(row["Volume"]),
                }
            )
        return rows

    def _history_with_sanity_check(self, yf: Any, symbol: str, **history_kwargs: Any) -> Any:
        history_kwargs.setdefault("timeout", self.history_timeout_seconds)
        ticker = yf.Ticker(symbol)
        hist = ticker.history(**history_kwargs)
        if self._history_is_sane(hist):
            return hist
        retry_kwargs = dict(history_kwargs)
        retry_kwargs["auto_adjust"] = True
        retry = ticker.history(**retry_kwargs)
        if self._history_is_sane(retry):
            return retry
        raise ValueError(f"Price sanity check failed for {symbol}.")

    @staticmethod
    def _history_is_sane(hist: Any) -> bool:
        if hist is None or getattr(hist, "empty", True):
            return False
        closes = hist["Close"].dropna()
        if closes.empty:
            return False
        values = [float(v) for v in closes.tolist()]
        if any(v <= 0 for v in values):
            return False
        # A genuine market move never triples or falls below a third within a
        # single session; such a single-bar jump signals corrupt data (bad tick,
        # misplaced decimal, unadjusted split). Sustained multi-day trends — even
        # large ones — do not trip this, unlike a full-window latest/median ratio,
        # which false-flagged strong winners (e.g. a stock that tripled over ~14
        # months) as bad data.
        for prev, cur in zip(values, values[1:]):
            ratio = cur / prev
            if ratio > 3.0 or ratio < (1.0 / 3.0):
                return False
        return True


def _normalize_ticker(ticker: str) -> str:
    symbol = str(ticker or "").strip().upper()
    if not symbol:
        raise ValueError("ticker is required.")
    if not symbol.replace(".", "").replace("-", "").isalnum():
        raise ValueError(f"Invalid ticker: {ticker!r}.")
    return symbol


def _parse_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("date must use YYYY-MM-DD format.") from exc
    if parsed > datetime.now(timezone.utc).date():
        raise ValueError("date cannot be in the future.")
    return parsed
