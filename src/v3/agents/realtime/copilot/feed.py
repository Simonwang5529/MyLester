from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

SESSION_OPEN = "09:30:00"
SESSION_CLOSE = "16:00:00"


@dataclass(frozen=True)
class BarEvent:
    ticker: str
    ts: str  # "YYYY-MM-DD HH:MM:SS"
    open: float
    high: float
    low: float
    close: float
    volume: float


def session_bars(raw: list[dict], ticker: str, day: str) -> list[BarEvent]:
    out = []
    for r in raw:
        ts = r["ts"]
        if ts[:10] != day:
            continue
        if not (SESSION_OPEN <= ts[11:] < SESSION_CLOSE):
            continue
        out.append(BarEvent(ticker, ts, r["open"], r["high"], r["low"], r["close"], r["volume"]))
    out.sort(key=lambda b: b.ts)
    return out


def as_of_views(bars: list[BarEvent]) -> Iterator[tuple[int, list[BarEvent]]]:
    for i in range(len(bars)):
        yield i, bars[: i + 1]
