"""Earnings calendar service.

Fetches next earnings dates and key events for portfolio tickers
using yfinance (no API key required).

Also surfaces economic calendar events that affect tech stocks:
- Fed meeting dates
- CPI release dates
(these are hardcoded for 2026 since they follow a predictable schedule)
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

# 2026 Fed meeting dates (FOMC schedule is public)
FED_MEETING_DATES_2026 = [
    "2026-01-28", "2026-03-18", "2026-05-06",
    "2026-06-17", "2026-07-29", "2026-09-16",
    "2026-10-28", "2026-12-09",
]

# 2026 US CPI release dates (BLS schedule, typically 2nd or 3rd week of month)
CPI_RELEASE_DATES_2026 = [
    "2026-01-15", "2026-02-12", "2026-03-12",
    "2026-04-10", "2026-05-13", "2026-06-11",
    "2026-07-15", "2026-08-13", "2026-09-10",
    "2026-10-14", "2026-11-12", "2026-12-10",
]

_EARNINGS_EXEMPT_TYPES = {"etf", "index", "mutualfund"}
_KNOWN_EARNINGS_EXEMPT_TICKERS = {"QQQ", "SOXX", "ARKK", "SPY", "DIA", "IWM"}


class EarningsService:
    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._asset_type_cache: dict[str, str] = {}

    def get_earnings_date(self, ticker: str) -> dict[str, Any]:
        """Return next earnings date for a ticker using yfinance."""
        symbol = ticker.strip().upper()
        today = datetime.now(timezone.utc).date()
        asset_type = self.get_asset_type(symbol)
        if asset_type in _EARNINGS_EXEMPT_TYPES:
            return {
                "ticker": symbol,
                "asset_type": asset_type,
                "next_earnings": None,
                "days_until": None,
                "warning": f"{symbol} is an {asset_type}; earnings lookup skipped.",
                "skip_earnings": True,
            }
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            stock = yf.Ticker(symbol)
            last_reported = _last_earnings_date_from_history(getattr(stock, "earnings_dates", None), today)

            # Try calendar first (most reliable)
            cal = getattr(stock, "calendar", None)
            if isinstance(cal, dict):
                earnings_date = cal.get("Earnings Date")
                next_date = _next_earnings_date(earnings_date, today)
                if next_date is not None:
                    return self._format_earnings(
                        symbol,
                        next_date.isoformat(),
                        today=today,
                        asset_type=asset_type,
                        days_since_last_earnings=(
                            None if last_reported is None else (today - last_reported).days
                        ),
                    )

            # Fallback: earnings_dates DataFrame
            ed = getattr(stock, "earnings_dates", None)
            if ed is not None and not ed.empty:
                future = ed[ed.index.date >= today]  # type: ignore[attr-defined]
                if not future.empty:
                    next_date = future.index[0].date().isoformat()
                    return self._format_earnings(
                        symbol,
                        next_date,
                        today=today,
                        asset_type=asset_type,
                        days_since_last_earnings=(
                            None if last_reported is None else (today - last_reported).days
                        ),
                    )

        except Exception as exc:
            return {"ticker": symbol, "next_earnings": None,
                    "warning": str(exc), "days_until": None, "asset_type": asset_type}

        return {"ticker": symbol, "next_earnings": None,
                "warning": "No upcoming earnings date found.", "days_until": None, "asset_type": asset_type,
                # A SUCCESSFUL lookup that found no upcoming date still knows the
                # last reported one; carrying it lets callers (SIP catalyst
                # capture) distinguish "no earnings" from the exception path.
                "days_since_last_earnings": (
                    None if last_reported is None else (today - last_reported).days
                )}

    def get_asset_type(self, ticker: str) -> str:
        symbol = ticker.strip().upper()
        if symbol in self._asset_type_cache:
            return self._asset_type_cache[symbol]
        if symbol in _KNOWN_EARNINGS_EXEMPT_TICKERS:
            self._asset_type_cache[symbol] = "etf"
            return "etf"
        asset_type = "stock"
        try:
            import yfinance as yf  # type: ignore[import-untyped]

            info = yf.Ticker(symbol).fast_info
            raw = _info_value(info, "quoteType") or _info_value(info, "quote_type")
            text = str(raw or "").strip().lower()
            if text in _EARNINGS_EXEMPT_TYPES:
                asset_type = text
        except Exception:
            pass
        self._asset_type_cache[symbol] = asset_type
        return asset_type

    def get_portfolio_earnings_calendar(
        self, tickers: list[str]
    ) -> list[dict[str, Any]]:
        """Return earnings dates for all portfolio tickers, sorted by date."""
        results = [self.get_earnings_date(t) for t in tickers]
        with_dates = [r for r in results if r.get("next_earnings")]
        without = [r for r in results if not r.get("next_earnings")]
        with_dates.sort(key=lambda r: r["next_earnings"])  # type: ignore[arg-type]
        return with_dates + without

    def upcoming_macro_events(self, days_ahead: int = 30) -> list[dict[str, Any]]:
        """Return Fed and CPI events in the next N days."""
        today = datetime.now(timezone.utc).date()
        cutoff = today + timedelta(days=days_ahead)
        events: list[dict[str, Any]] = []

        for date_str in FED_MEETING_DATES_2026:
            d = _parse_date(date_str)
            if today <= d <= cutoff:
                events.append({
                    "date": date_str,
                    "event": "FOMC Meeting",
                    "impact": "High — rate decision affects all stocks, especially tech",
                    "days_until": (d - today).days,
                })

        for date_str in CPI_RELEASE_DATES_2026:
            d = _parse_date(date_str)
            if today <= d <= cutoff:
                events.append({
                    "date": date_str,
                    "event": "US CPI Release",
                    "impact": (
                        "High — inflation data influences Fed policy and "
                        "growth-stock valuation"
                    ),
                    "days_until": (d - today).days,
                })

        events.sort(key=lambda e: e["date"])
        return events

    def full_calendar(
        self, portfolio_tickers: list[str], days_ahead: int = 60
    ) -> dict[str, Any]:
        """Combined earnings + macro calendar."""
        earnings = self.get_portfolio_earnings_calendar(portfolio_tickers)
        macro = self.upcoming_macro_events(days_ahead=days_ahead)
        upcoming_earnings = [e for e in earnings
                             if e.get("days_until") is not None
                             and 0 <= e["days_until"] <= days_ahead]
        return {
            "portfolio_earnings": upcoming_earnings,
            "macro_events": macro,
            "warning_window_days": 3,
            "note": (
                "Earnings weeks are high-volatility periods. "
                "Consider reducing position size before earnings if you cannot "
                "tolerate a 10-20% move."
            ),
        }

    @staticmethod
    def _format_earnings(
        ticker: str,
        date_str: str,
        today: date | None = None,
        asset_type: str = "stock",
        days_since_last_earnings: int | None = None,
    ) -> dict[str, Any]:
        today = today or datetime.now(timezone.utc).date()
        d = _parse_date(date_str)
        days_until = (d - today).days
        urgency = "imminent" if days_until <= 7 else "soon" if days_until <= 21 else "upcoming"
        return {
            "ticker": ticker,
            "asset_type": asset_type,
            "next_earnings": date_str,
            "days_until": days_until,
            "urgency": urgency,
            "days_since_last_earnings": days_since_last_earnings,
        }


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def _next_earnings_date(value: Any, today: date) -> date | None:
    """Normalize yfinance calendar shapes into the next usable date."""
    if value is None:
        return None
    values = value if isinstance(value, (list, tuple, set)) else [value]
    parsed = [_coerce_date(item) for item in values]
    future = sorted(day for day in parsed if day is not None and day >= today)
    if future:
        return future[0]
    past = sorted((day for day in parsed if day is not None), reverse=True)
    return past[0] if past else None


def _coerce_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "date"):
        try:
            maybe = value.date()
            if isinstance(maybe, date):
                return maybe
        except Exception:
            pass
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _info_value(info: object, key: str) -> object | None:
    if isinstance(info, dict):
        return info.get(key)
    return getattr(info, key, None)


def _last_earnings_date_from_history(value: Any, today: date) -> date | None:
    if value is None or getattr(value, "empty", True):
        return None
    try:
        dates = sorted(day for day in value.index.date if day < today)  # type: ignore[attr-defined]
    except Exception:
        return None
    return dates[-1] if dates else None
