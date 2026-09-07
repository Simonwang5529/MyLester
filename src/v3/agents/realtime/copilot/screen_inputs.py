"""PIT inputs for the ORB screen: rolling same-time volume baselines,
prior-day ATR-14, split guard, earnings flags. Replaces the Plan-A smoke
placeholders. All values use only data at or before the screen day."""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median

from .feed import BarEvent
from .runner import TickerDay


def atr14(daily_bars: list[dict], prior_day: str) -> float | None:
    upto = [b for b in daily_bars if b["date"] <= prior_day]
    if len(upto) < 15:
        return None
    window = upto[-15:]
    trs = []
    for prev, cur in zip(window, window[1:]):
        trs.append(max(cur["high"] - cur["low"],
                       abs(cur["high"] - prev["close"]),
                       abs(cur["low"] - prev["close"])))
    return sum(trs) / len(trs)


def prior_close(daily_bars: list[dict], prior_day: str) -> float | None:
    upto = [b for b in daily_bars if b["date"] <= prior_day]
    return upto[-1]["close"] if upto else None


def split_flag_days(daily_bars: list[dict], lo: str, hi: str) -> set[str]:
    flagged: set[str] = set()
    for prev, cur in zip(daily_bars, daily_bars[1:]):
        if not (lo <= cur["date"] <= hi):
            continue
        r_prev = prev["close"] / prev["adj_close"] if prev["adj_close"] else 1.0
        r_cur = cur["close"] / cur["adj_close"] if cur["adj_close"] else 1.0
        if r_prev and abs(r_cur / r_prev - 1.0) > 0.01:
            flagged.add(cur["date"])
    return flagged


def same_time_baselines(day_session_bars: dict[str, list[BarEvent]], day: str,
                        lookback: int = 20, min_days: int = 10) -> dict[str, float]:
    prior_days = sorted(d for d in day_session_bars if d < day)[-lookback:]
    if len(prior_days) < min_days:
        return {}
    cum_at_minute: dict[str, list[float]] = {}
    for d in prior_days:
        cum = 0.0
        for b in day_session_bars[d]:
            cum += b.volume
            cum_at_minute.setdefault(b.ts[11:], []).append(cum)
    out: dict[str, float] = {}
    for b in day_session_bars.get(day, []):
        obs = cum_at_minute.get(b.ts[11:], [])
        if len(obs) >= min_days:
            out[b.ts] = sum(obs) / len(obs)
    return out


def _session_trs(bars: list[BarEvent]) -> list[tuple[str, float]]:
    """[(time-of-day, 1-min true range)] for one session; first bar TR = high-low."""
    out: list[tuple[str, float]] = []
    prev_close: float | None = None
    for b in bars:
        if prev_close is None:
            tr = b.high - b.low
        else:
            tr = max(b.high - b.low, abs(b.high - prev_close), abs(b.low - prev_close))
        out.append((b.ts[11:], tr))
        prev_close = b.close
    return out


def same_time_tr_baselines(day_session_bars: dict[str, list[BarEvent]], day: str,
                           lookback: int = 20, min_days: int = 10,
                           start: str = "09:45:00") -> tuple[dict[str, float], dict[str, float]]:
    """v3 registration: (IRB_by_ts, bar_TR_median_by_ts) for `day`.
    IRB = median over prior `lookback` days of cumulative 1-min TR from
    `start` to the same minute-of-day; bar_TR_median = median single-bar TR
    at that minute. Minutes with < min_days observations are omitted."""
    prior_days = sorted(d for d in day_session_bars if d < day)[-lookback:]
    if len(prior_days) < min_days:
        return {}, {}
    cum_obs: dict[str, list[float]] = {}
    bar_obs: dict[str, list[float]] = {}
    for d in prior_days:
        cum = 0.0
        for tod, tr in _session_trs(day_session_bars[d]):
            bar_obs.setdefault(tod, []).append(tr)
            if tod >= start:
                cum += tr
                cum_obs.setdefault(tod, []).append(cum)
    irb: dict[str, float] = {}
    btr: dict[str, float] = {}
    for b in day_session_bars.get(day, []):
        tod = b.ts[11:]
        co, bo = cum_obs.get(tod, []), bar_obs.get(tod, [])
        if len(co) >= min_days and len(bo) >= min_days:
            irb[b.ts] = median(co)
            btr[b.ts] = median(bo)
    return irb, btr


def earnings_flag(reported_dates: list[str], day: str) -> bool:
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    return day in reported_dates or nxt in reported_dates


def build_ticker_days(*, ticker: str, bars_by_day: dict[str, list[BarEvent]],
                      sector_by_day: dict[str, list[BarEvent]],
                      daily_bars: list[dict], reported_dates: list[str],
                      screen_start: str, screen_end: str) -> list[TickerDay]:
    flagged = split_flag_days(daily_bars, screen_start, screen_end)
    out: list[TickerDay] = []
    for d in sorted(bars_by_day):
        if not (screen_start <= d <= screen_end) or d in flagged:
            continue
        bars = bars_by_day[d]
        sbars = sector_by_day.get(d, [])
        if not bars or not sbars:
            continue
        prior_day = max((x for x in (b["date"] for b in daily_bars) if x < d), default=None)
        if prior_day is None:
            continue
        atr = atr14(daily_bars, prior_day)
        pc = prior_close(daily_bars, prior_day)
        if atr is None or pc is None:
            continue
        baselines = same_time_baselines(bars_by_day, d)
        if not baselines:
            continue
        irb, btr = same_time_tr_baselines(bars_by_day, d)
        if not irb:
            continue
        flag = earnings_flag(reported_dates, d)
        out.append(TickerDay(
            ticker=ticker, day=d, bars=bars, sector_bars=sbars,
            prior_atr=atr, prior_close=pc, cum_vol_baseline_by_ts=baselines,
            has_scheduled_event=flag, earnings_soon=flag,
            tr_cum_baseline_by_ts=irb, bar_tr_median_by_ts=btr))
    return out
