from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from mypeice.agents.investment.macro_event_engine import (
    REACTION_HORIZONS,
    TRACKED_TICKERS,
    MacroEventEngine,
)


@dataclass(frozen=True)
class MacroBackfillRelease:
    event_type: str
    released_at: str
    actual_value: float
    consensus_value: float
    previous_value: float
    source: str = ""


class ReactionProvider(Protocol):
    def reactions_for_release(
        self,
        *,
        released_at: str,
        tickers: list[str],
    ) -> dict[str, dict[str, float]]:
        ...


class MacroBackfillTrainer:
    def __init__(
        self,
        *,
        engine: MacroEventEngine,
        reaction_provider: ReactionProvider,
    ) -> None:
        self.engine = engine
        self.reaction_provider = reaction_provider

    def train(self, releases: list[MacroBackfillRelease]) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        reaction_rows_saved = 0
        for release in releases:
            try:
                event = self.engine.interpret_release(
                    event_type=release.event_type,
                    actual_value=release.actual_value,
                    consensus_value=release.consensus_value,
                    previous_value=release.previous_value,
                    released_at=release.released_at,
                )
                reactions = self.reaction_provider.reactions_for_release(
                    released_at=release.released_at,
                    tickers=list(TRACKED_TICKERS),
                )
                saved = self.engine.record_market_reactions(
                    event_id=event["event_id"],
                    reactions=reactions,
                )
                event["backfill_source"] = release.source
                event["reaction_rows_saved"] = saved["saved"]
                events.append(event)
                reaction_rows_saved += int(saved["saved"])
            except Exception as exc:
                errors.append(
                    {
                        "event_type": release.event_type,
                        "released_at": release.released_at,
                        "error": str(exc),
                    }
                )
        return {
            "events_seen": len(releases),
            "events_trained": len(events),
            "reaction_rows_saved": reaction_rows_saved,
            "errors": errors,
            "events": events,
        }


class YFinanceReactionProvider:
    def __init__(self) -> None:
        try:
            import yfinance as yf  # type: ignore[import-untyped]
        except ImportError as exc:
            raise RuntimeError("macro backfill requires yfinance") from exc
        self.yf = yf

    def reactions_for_release(
        self,
        *,
        released_at: str,
        tickers: list[str],
    ) -> dict[str, dict[str, float]]:
        released = datetime.fromisoformat(released_at)
        results: dict[str, dict[str, float]] = {}
        for ticker in tickers:
            results[ticker] = self._ticker_reactions(ticker=ticker, released=released)
        return results

    def _ticker_reactions(self, *, ticker: str, released: datetime) -> dict[str, float]:
        minute_rows = self._minute_rows(ticker=ticker, released=released)
        baseline = _nearest_price_at_or_after(minute_rows, released)
        if baseline is None:
            raise ValueError(f"no baseline minute price for {ticker} at {released.isoformat()}")
        baseline_time, baseline_price = baseline
        reactions: dict[str, float] = {}
        for horizon, delta in (("5m", timedelta(minutes=5)), ("30m", timedelta(minutes=30))):
            target = _nearest_price_at_or_after(minute_rows, released + delta)
            if target is not None:
                reactions[horizon] = _pct_return(baseline_price, target[1])
        daily_rows = self._daily_rows(ticker=ticker, released=released)
        for horizon, delta in (("1d", timedelta(days=1)), ("5d", timedelta(days=5))):
            target = _nearest_daily_close_at_or_after(daily_rows, baseline_time + delta)
            if target is not None:
                reactions[horizon] = _pct_return(baseline_price, target[1])
        if not reactions:
            raise ValueError(f"no matured reaction horizons for {ticker}")
        return reactions

    def _minute_rows(self, *, ticker: str, released: datetime) -> list[tuple[datetime, float]]:
        start = (released - timedelta(hours=2)).date().isoformat()
        end = (released + timedelta(days=1)).date().isoformat()
        hist = self.yf.Ticker(ticker).history(
            start=start,
            end=end,
            interval="1m",
            prepost=True,
            auto_adjust=True,
            timeout=10,
        )
        return _frame_to_rows(hist)

    def _daily_rows(self, *, ticker: str, released: datetime) -> list[tuple[datetime, float]]:
        start = (released - timedelta(days=1)).date().isoformat()
        end = (released + timedelta(days=12)).date().isoformat()
        hist = self.yf.Ticker(ticker).history(
            start=start,
            end=end,
            interval="1d",
            auto_adjust=True,
            timeout=10,
        )
        return _frame_to_rows(hist)


def load_macro_backfill_csv(path: str | Path) -> list[MacroBackfillRelease]:
    releases: list[MacroBackfillRelease] = []
    with Path(path).open(newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            releases.append(
                MacroBackfillRelease(
                    event_type=str(row["event_type"]).strip(),
                    released_at=str(row["released_at"]).strip(),
                    actual_value=float(row["actual_value"]),
                    consensus_value=float(row["consensus_value"]),
                    previous_value=float(row["previous_value"]),
                    source=str(row.get("source") or "").strip(),
                )
            )
    return releases


def _frame_to_rows(frame: Any) -> list[tuple[datetime, float]]:
    if frame is None or getattr(frame, "empty", True):
        return []
    rows: list[tuple[datetime, float]] = []
    for idx, row in frame.iterrows():
        close = row.get("Close")
        if close is None:
            continue
        timestamp = idx.to_pydatetime()
        if timestamp.tzinfo is None:
            timestamp = timestamp.astimezone()
        rows.append((timestamp, float(close)))
    return rows


def _nearest_price_at_or_after(
    rows: list[tuple[datetime, float]],
    target: datetime,
) -> tuple[datetime, float] | None:
    candidates = [(ts, price) for ts, price in rows if ts >= target]
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])


def _nearest_daily_close_at_or_after(
    rows: list[tuple[datetime, float]],
    target: datetime,
) -> tuple[datetime, float] | None:
    candidates = [(ts, price) for ts, price in rows if ts.date() >= target.date()]
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])


def _pct_return(start_price: float, end_price: float) -> float:
    if start_price <= 0:
        raise ValueError("start_price must be positive")
    return round((float(end_price) - float(start_price)) / float(start_price) * 100.0, 6)


def required_horizons() -> list[str]:
    return list(REACTION_HORIZONS)
