"""The one place raw intraday bars become RTH trading sessions.

WHY THIS IS A MODULE AND NOT A LINE IN EACH CALLER. The live path and the
replay path had drifted into different definitions of the same indicator state:
live warmed its 9 EMA and 20 SMA from the same day's premarket prints with no
prior session, while the replay used two prior regular sessions and no
premarket. Measured on AAPL 2025-03, the 5-minute 20 SMA at 09:30 differed
between them by a median 2.3x the 5-minute ATR and by more than one ATR on 13
of 19 sessions -- enough for the two to disagree about whether price was above
the 20 SMA at all, which is the gate the whole Pullback rests on.

So the canonical definition is fixed here, once, and both paths call it:

    signal session   09:30:00 <= t < 16:00:00 ET
    trend state      9 EMA / 20 SMA computed from RTH bars only
    warm-up          whole prior RTH sessions, never premarket
    premarket        still available, for gap / PM levels / volume context --
                     it just does not enter the RTH moving-average recursion

Premarket is not discarded; it is a different question. Overnight repricing
belongs to the gap layer, and letting it into the trend layer means the same
name can be in an uptrend on one screen and not on the other.

The two vendors disagree about time, which is precisely why the conversion is
in one function: Schwab emits UTC (`bar_time`), Alpha Vantage emits naive
Eastern (`ts`). Getting that wrong shifts every bar by an hour twice a year and
would look like a strategy result.
"""
from __future__ import annotations

from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
RTH_OPEN = time(9, 30)
RTH_CLOSE = time(16, 0)


def bar_time_et(bar: dict[str, Any]) -> datetime | None:
    """Eastern-time datetime for a bar from either vendor, or None.

    `bar_time` is Schwab's UTC ISO string; `ts` is Alpha Vantage's naive
    Eastern. Both are converted through the ET zone rather than by an offset,
    so the two DST transitions each year are handled instead of silently
    shifting an hour of bars into or out of the session.
    """
    raw = bar.get("bar_time")
    if raw:
        try:
            parsed = datetime.fromisoformat(str(raw))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None            # an aware field that is not aware is a bug, not a default
        return parsed.astimezone(ET)
    raw = bar.get("ts")
    if raw:
        try:
            return datetime.fromisoformat(str(raw)).replace(tzinfo=ET)
        except ValueError:
            return None
    return None


def is_regular_hours(bar: dict[str, Any]) -> bool:
    moment = bar_time_et(bar)
    return moment is not None and RTH_OPEN <= moment.time() < RTH_CLOSE


def to_rth_sessions(bars: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Regular-session bars grouped by Eastern trading day, oldest first.

    Bars without a usable timestamp are dropped rather than guessed at: a bar
    whose session cannot be determined cannot be placed in one, and inventing a
    placement is how premarket prints get into a trend average.
    """
    by_day: dict[str, list[dict[str, Any]]] = {}
    for bar in bars:
        moment = bar_time_et(bar)
        if moment is None or not (RTH_OPEN <= moment.time() < RTH_CLOSE):
            continue
        by_day.setdefault(moment.date().isoformat(), []).append(bar)
    return [by_day[day] for day in sorted(by_day)]


def premarket_bars(bars: list[dict[str, Any]], day: str) -> list[dict[str, Any]]:
    """The gap layer's half of the same tape: everything before 09:30 ET on
    `day`. Kept here so the two halves are defined side by side and neither can
    quietly start meaning the other."""
    out = []
    for bar in bars:
        moment = bar_time_et(bar)
        if moment is None or moment.date().isoformat() != day:
            continue
        if moment.time() < RTH_OPEN:
            out.append(bar)
    return out
