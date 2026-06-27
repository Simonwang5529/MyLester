from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.event_interpreter import EventInterpreter
from mypeice.agents.investment.watchlist import GEM_WATCHLIST, SOURCE_EVENT_TICKERS
from mypeice.agents.investment.world_model_store import WorldModelStore

MACRO_ETFS: list[str] = ["QQQ", "SPY", "XLK", "XLV", "XLE", "XLF", "XLI"]

_30M_YFINANCE_LOOKBACK_DAYS = 58  # yfinance hard limit is ~60 days for 30m


class WorldModelCollector:
    """Owns the ticker universe and orchestrates data collection."""

    def __init__(
        self,
        wm_store: WorldModelStore,
        portfolio_service: Any,
        event_collector: Any,
        extra_tickers: list[str] | None = None,
    ) -> None:
        self.wm_store = wm_store
        self._portfolio = portfolio_service
        self._event_collector = event_collector
        self._extra = [t.upper() for t in (extra_tickers or [])]

    def get_universe(self) -> list[str]:
        portfolio_tickers = [
            str(p["ticker"]).upper()
            for p in self._portfolio.get_positions()
            if p.get("ticker")
        ]
        gem = [t.upper() for t in GEM_WATCHLIST]
        source_events = [t.upper() for t in SOURCE_EVENT_TICKERS]
        seen: set[str] = set()
        result: list[str] = []
        for t in portfolio_tickers + MACRO_ETFS + gem + source_events + self._extra:
            if t not in seen:
                seen.add(t)
                result.append(t)
        return result

    def backfill_bars(
        self,
        from_date: str,
        tickers: list[str] | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        targets = [t.upper() for t in (tickers or self.get_universe())]
        bars_saved: dict[str, int] = {}
        errors: dict[str, str] = {}
        for ticker in targets:
            rows, err = self._fetch_30m_bars(ticker, from_date=from_date, to_date=to_date)
            if err:
                errors[ticker] = err
            if rows:
                self.wm_store.upsert_bars(ticker, rows)
            bars_saved[ticker] = len(rows)
        return {"tickers": targets, "bars_saved": bars_saved,
                "total_bars": sum(bars_saved.values()), "errors": errors}

    def refresh_bars(self, tickers: list[str] | None = None) -> dict[str, Any]:
        targets = [t.upper() for t in (tickers or self.get_universe())]
        now_utc = datetime.now(timezone.utc).date()
        today = now_utc.isoformat()
        oldest_allowed = (now_utc - timedelta(days=_30M_YFINANCE_LOOKBACK_DAYS)).isoformat()
        bars_saved: dict[str, int] = {}
        errors: dict[str, str] = {}
        for ticker in targets:
            latest = self.wm_store.latest_bar_time(ticker)
            if latest:
                since_date = latest[:10]
                from_date = max(since_date, oldest_allowed)
            else:
                from_date = oldest_allowed
            rows, err = self._fetch_30m_bars(ticker, from_date=from_date, to_date=today)
            if err:
                errors[ticker] = err
            if rows:
                self.wm_store.upsert_bars(ticker, rows)
            bars_saved[ticker] = len(rows)
        return {"tickers": targets, "bars_saved": bars_saved,
                "total_bars": sum(bars_saved.values()), "errors": errors}

    def collect_news(self, tickers: list[str] | None = None) -> dict[str, Any]:
        targets = {t.upper() for t in (tickers or self.get_universe())}
        all_events = self._event_collector.collect_all()
        relevant = [
            ev for ev in all_events
            if str(ev.get("ticker") or "").upper() in targets
            or any(
                str(t).upper() in targets
                for t in (ev.get("affected_tickers") or [])
            )
        ]
        saved = self.wm_store.save_news(relevant)
        return {"tickers": list(targets), "events_found": len(relevant),
                "events_saved": saved}

    def collect_all(self, tickers: list[str] | None = None) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        targets = tickers or self.get_universe()
        bars_result = self.refresh_bars(targets)
        interp = EventInterpreter(
            wm_store=self.wm_store,
            event_collector=self._event_collector,
        )
        news_result = interp.collect_and_interpret(as_of=today, tickers=targets)
        return {
            "tickers": targets,
            "bars_saved": bars_result["bars_saved"],
            "total_bars": bars_result["total_bars"],
            "events_saved": news_result["events_saved"],
            "event_ids": news_result["event_ids"],
        }

    def _fetch_30m_bars(
        self,
        ticker: str,
        *,
        from_date: str,
        to_date: str | None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        try:
            import yfinance as yf  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("yfinance required for bar collection") from exc

        end_str = to_date or datetime.now(timezone.utc).date().isoformat()
        end_date = (date.fromisoformat(end_str) + timedelta(days=1)).isoformat()
        try:
            obj = yf.Ticker(ticker)
            hist = obj.history(
                start=from_date,
                end=end_date,
                interval="30m",
                auto_adjust=True,
            )
        except Exception as exc:
            return [], str(exc)

        if hist is None or hist.empty:
            return [], None

        rows: list[dict[str, Any]] = []
        for idx, row in hist.iterrows():
            try:
                bar_time = idx.isoformat()[:16] + ":00"
                rows.append({
                    "bar_time": bar_time,
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "volume": int(row["Volume"]) if not math.isnan(float(row["Volume"])) else 0,
                })
            except Exception:
                continue
        return rows, None
