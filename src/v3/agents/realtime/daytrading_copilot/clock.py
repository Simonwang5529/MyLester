"""The one clock: 1-minute bars in, completed higher-timeframe bars out.

Replay and live must aggregate timeframes with the SAME component, or parity
is a promise instead of a property. This is that component. One input stream
(1m bars, in session order), and for each input bar a list of ClosedBar
events in ascending-timeframe order:

    1m closes -> [1m]
    5m boundary -> [1m, 5m]
    15m boundary -> [1m, 5m, 15m]

THE RULE THE CLASS EXISTS TO ENFORCE: a forming higher-timeframe bar does not
exist. There is no accessor for one. A strategy fed from this clock cannot see
a 15-minute bar three minutes early, because the object holding those three
minutes is private state that has no read path.

Boundaries are positional from the session open -- bar counts, not wall-clock
arithmetic -- exactly like the batch `multiframe.resample` this replaces, so
the two agree bar-for-bar on any session either can process. Daily bars are
not this clock's job: the daily gate is frozen before the open from prior
completed sessions, and re-deriving it intraday is the drift this module is
meant to end, not enable.

`known_at_minute` is the audit hook: a bar spanning minutes [10, 14] is
knowable at minute 15, and every entry against it must satisfy
`fill_minute >= known_at_minute` -- the assertion form of "the trigger is only
known at the close".
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TIMEFRAMES = (1, 5, 15)


@dataclass(frozen=True)
class ClosedBar:
    timeframe: int            # minutes
    bar: dict[str, Any]       # OHLCV, aggregated
    index: int                # 0-based ordinal of this bar within its session series
    start_minute: int         # minutes-from-open of the bar's first 1m constituent
    known_at_minute: int      # first minute at which this bar may inform a decision


def _merge(bars: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "open": bars[0]["open"],
        "high": max(b["high"] for b in bars),
        "low": min(b["low"] for b in bars),
        "close": bars[-1]["close"],
        "volume": sum(b.get("volume") or 0.0 for b in bars),
    }


class MultiTimeframeClock:
    """One session's aggregator. Make a fresh one per session -- a bucket that
    straddled the bell would merge 15:59 with tomorrow's 09:30."""

    def __init__(self, timeframes: tuple[int, ...] = TIMEFRAMES) -> None:
        if list(timeframes) != sorted(timeframes) or timeframes[0] != 1:
            raise ValueError("timeframes must be ascending and start at 1")
        self.timeframes = timeframes
        self._pending: dict[int, list[dict]] = {tf: [] for tf in timeframes if tf != 1}
        self._counts: dict[int, int] = {tf: 0 for tf in timeframes}
        self._minute = 0

    def on_1m_bar(self, bar: dict[str, Any]) -> list[ClosedBar]:
        minute = self._minute
        self._minute += 1
        events = [ClosedBar(1, bar, self._counts[1], minute, minute + 1)]
        self._counts[1] += 1
        for tf in self.timeframes[1:]:
            self._pending[tf].append(bar)
            if len(self._pending[tf]) == tf:
                events.append(ClosedBar(
                    timeframe=tf,
                    bar=_merge(self._pending[tf]),
                    index=self._counts[tf],
                    start_minute=minute - tf + 1,
                    known_at_minute=minute + 1,
                ))
                self._counts[tf] += 1
                self._pending[tf] = []
        return events
