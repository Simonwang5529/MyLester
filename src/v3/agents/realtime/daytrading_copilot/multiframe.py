"""The timeframe hierarchy: context decides bias, setup decides opportunity,
entry decides where the risk goes (spec §21, 2026-08-28).

setups.py answers "is there a setup on THIS series of bars". It is deliberately
single-timeframe, and running the whole of it at 5 minutes -- which the replay
did -- moves six things at once: the trend scale, the impulse scale, the
pullback scale, the trigger scale, the STOP WIDTH, and therefore the dollar
value of 1R and the time a 2R move needs. That is why the 5m arm took 48
minutes to reach a target the 1m arm reached in 11: not a slower setup, a wider
stop. The two questions have to be separated before either can be answered.

    context (15m)  -- is the day's structure behind a long at all
         |
    setup   (5m)   -- is there a real impulse and a healthy first pullback
         |
    entry   (1m)   -- where does the risk go, on the tightest structure that
                      is still consistent with the 5m thesis

So the 5m decides WHETHER, and the 1m decides WHERE. A 5m pullback $1.20 deep
does not oblige a $1.20 stop: if the 1m tape has printed a higher low at 99.90
under a 100.20 trigger, the trade risks $0.30 and needs $0.60 to make 2R.

WHAT THIS DELIBERATELY DOES NOT DO: manufacture R. A stop is only moved up to a
CONFIRMED micro swing low (levels.pivot_lows, which refuses to confirm a pivot
until price has traded away from it), it must sit above the 5m thesis low, and
it must clear `min_stop_atr` of the entry timeframe's own ATR. Fail any of
those and the stop falls back to the 5m structure low -- a worse R, honestly
stated, rather than a better one invented.

Exit management is UNCHANGED on purpose. The MFE data says many trades reach 1R
and miss 2R, and a partial-at-1R policy is worth testing -- but changing entry
architecture and exit policy together produces a number that cannot be
attributed to either. Management is the control in this experiment.

Pure, like its siblings: bars, levels and every threshold arrive as arguments.
The lifecycle is derived by forward replay on every call, never stored.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import levels as levels_mod
from . import sessions as sessions_mod
from . import setup_features as features_mod
from . import setups as setups_mod
from . import trend as trend_mod
from .clock import MultiTimeframeClock
from .universe_builder import atr14 as wilder_atr14


@dataclass(frozen=True)
class MtfEvent:
    """One trade plan plus where in the hierarchy it came from."""
    minute: int                  # minutes since the session open, at the trigger
    plan: setups_mod.TradePlan
    setup_ordinal: int           # 1 = this session's first traded 5m impulse
    setup_low: float             # the 5m thesis invalidation
    stop_source: str             # "micro_pivot" | "setup_structure"
    entry_atr: float             # ATR14 of the ENTRY timeframe, which is the one
                                 # the stop was measured against -- the setup
                                 # timeframe's ATR would describe a different bar
    features: dict               # entry-time snapshot; {} unless walk was given
                                 # market bars to describe against
    # The stop-definition arms, raw levels at the trigger (no buffer applied):
    # micro = the plan's own stop source, structural_1m = the low of the whole
    # 1m retracement window (where the micro higher-low structure is actually
    # broken), setup_5m = the 5m thesis low. Additive; None on old callers.
    alt_stops: dict | None = None


def resample(bars: list[dict[str, Any]], minutes: int) -> list[dict[str, Any]]:
    """N-minute bars from one session's 1-minute bars, aligned to the open.

    Per session, never across the cache: a bucket straddling the closing bell
    would merge 15:59 with the next day's 09:30 into a bar that never traded.
    """
    if minutes <= 1:
        return list(bars)
    out = []
    for start in range(0, len(bars), minutes):
        chunk = bars[start : start + minutes]
        out.append({
            "open": chunk[0]["open"],
            "high": max(bar["high"] for bar in chunk),
            "low": min(bar["low"] for bar in chunk),
            "close": chunk[-1]["close"],
            "volume": sum(bar.get("volume") or 0.0 for bar in chunk),
        })
    return out


def resample_by_timestamp(
    bars: list[dict[str, Any]], minutes: int
) -> list[dict[str, Any]]:
    """N-minute bars bucketed by each bar's OWN clock time. VIDEO arm only.

    A SEPARATE function from `resample`, deliberately, and the separation is
    load-bearing: `resample` slices positionally, and changing it would silently
    move every CURRENT_PULLBACK result ever measured, destroying the control
    this arm is supposed to be compared against. Both are correct for their own
    purpose; only one of them is honest about what a 5-minute bar is.

    The difference is not academic. Alpha Vantage omits minutes in which nothing
    printed, so an RTH session spans 390 minutes but carries 349-388 bars.
    Measured on this cache, only 24.2% of positionally-sliced 5-minute bars and
    15.9% of 15-minute ones fall inside a single real clock bucket -- the rest
    straddle two, and their "09:35 bar" is not the one a trader saw.

    Two things the positional path cannot carry, and this one does:
      * `ts`, from the bucket's first bar. `clock._merge` emits OHLCV with no
        timestamp at all, so an aggregated bar has had nowhere to put one.
      * `complete`. A bucket is complete only once a bar has printed in a LATER
        one. The final bucket of any tape is therefore marked incomplete, which
        costs at most one bar at the end of a session and is the direction an
        error should point: a forming bar's high is not its high.
    """
    if minutes <= 1:
        return [dict(bar) for bar in bars]
    buckets: dict[int, list[dict[str, Any]]] = {}
    for bar in bars:
        moment = sessions_mod.bar_time_et(bar)
        if moment is None:
            continue           # same rule as to_rth_sessions: never guess a slot
        offset = (moment.hour * 60 + moment.minute) - (
            sessions_mod.RTH_OPEN.hour * 60 + sessions_mod.RTH_OPEN.minute
        )
        buckets.setdefault(offset // minutes, []).append(bar)
    out = []
    for key in sorted(buckets):
        chunk = buckets[key]
        out.append({
            "open": chunk[0]["open"],
            "high": max(bar["high"] for bar in chunk),
            "low": min(bar["low"] for bar in chunk),
            "close": chunk[-1]["close"],
            "volume": sum(bar.get("volume") or 0.0 for bar in chunk),
            "ts": chunk[0].get("ts"),
            "bar_time": chunk[0].get("bar_time"),
            "complete": key != max(buckets),
        })
    return out


def _series(sessions: list[list[dict[str, Any]]], minutes: int) -> list[dict[str, Any]]:
    """Every session resampled separately, then concatenated -- prior sessions
    first. A 15-minute chart's 20 SMA is five hours of tape, which does not
    exist inside one session, so the higher timeframes need the history."""
    return [bar for session in sessions for bar in resample(session, minutes)]


def _context_is_long(sessions: list[list[dict[str, Any]]], upto: int, config: dict) -> bool:
    """The higher timeframe's own uptrend test, on bars completed by `upto`.

    Reuses trend.daily_trend rather than restating it: "price above a rising
    fast MA above a rising slow MA" is the same question at every scale, and two
    implementations of an uptrend is two answers to argue with.
    """
    minutes = config["multiframe"]["context_minutes"]
    prior = sessions[:-1]
    today = sessions[-1][:upto]
    bars = _series(prior + [today], minutes) if today else _series(prior, minutes)
    closes = [bar["close"] for bar in bars]
    return trend_mod.daily_trend(closes, config).is_uptrend


def _micro_stop(
    entry_bars: list[dict[str, Any]],
    trigger_index: int,
    window_start: int,
    entry_atr: float,
    setup_low: float,
    config: dict,
) -> tuple[float, str]:
    """The tightest CONFIRMED entry-timeframe swing low that is still an honest
    stop for this trade, or the 5m structure low when there is none.

    Three tests, all of which exist to stop a good-looking R being invented:
      * the pivot must be confirmed -- pivot_lows will not call the last few
        bars a swing low, because price has not traded away from them yet
      * it must sit at or above the 5m thesis low (below it is not a tighter
        stop, it is a different trade) and below the entry itself

    It may sit ABOVE the trigger bar's own low, and that is not a bug: the
    trigger bar is a thrust that often opens near the bottom of the micro range
    and closes at the top, so its low is frequently under a perfectly good
    higher low printed three bars earlier. The entry fills on a LATER bar taking
    out the trigger's high, by which time that low is history. Requiring the
    pivot to be under it rejected exactly the stops this function exists to
    find -- 37 of 53 candidates, measured, before this was fixed.
      * the resulting risk must clear `min_stop_atr` of the entry timeframe's
        ATR, or it is inside the noise the entry timeframe prints every minute

    Walking older pivots when the newest is too tight is deliberate: the next
    structure down is still structure. Running out of them is a fallback, not a
    failure -- the trade simply carries the setup timeframe's own risk.
    """
    mtf = config["multiframe"]
    floor = mtf["min_stop_atr"] * entry_atr
    entry = entry_bars[trigger_index]["high"]
    window = entry_bars[window_start : trigger_index + 1]
    pivots = levels_mod.pivot_lows(window, mtf["micro_pivot_lookback"])
    for offset in reversed(pivots):
        low = window[offset]["low"]
        if not (setup_low <= low < entry):
            continue
        if entry - low >= floor:
            return low, "micro_pivot"
    return setup_low, "setup_structure"


def _micro_trigger(
    entry_bars: list[dict[str, Any]], index: int, window_start: int, config: dict
) -> bool:
    """"A micro low printed, then price took out the high above it."

    `close > the previous bar's high` is the cheapest possible trigger, and
    inside a 5-minute pullback it fires on the first green minute -- which is
    both an early entry and, measured, the reason the entry timeframe can never
    tighten the stop: 9 bars from the impulse to the trigger leaves no room for
    a higher low to form, so the only confirmed pivot available IS the pullback
    low, and the "tighter" stop equals the one it was supposed to improve on.

    This is the structural half of the trader's own trigger list -- higher low,
    then break the micro high. It is NOT a quality score; there is no grading
    of the candle here, only the requirement that a micro structure exists to
    break. Off by config, so the cheap trigger stays measurable beside it.
    """
    mtf = config["multiframe"]
    window = entry_bars[window_start : index + 1]
    if len(window) < 2:
        return False
    if not mtf.get("require_micro_higher_low", True):
        return window[-1]["close"] > window[-2]["high"]
    pivots = levels_mod.pivot_lows(window, mtf["micro_pivot_lookback"])
    if not pivots:
        return False
    # The most recent confirmed low, and the highest high printed since it.
    # Nothing between that low and now has cleared this level, which is what
    # makes clearing it now the resumption rather than just an up minute.
    after = window[pivots[-1] + 1 : -1]
    if not after:
        return False
    return window[-1]["close"] > max(bar["high"] for bar in after)


def walk(
    symbol: str,
    sessions: list[list[dict[str, Any]]],
    next_resistance: float | None,
    config: dict,
    market_sessions: list[list[dict[str, Any]]] | None = None,
    completed_context: bool = False,
) -> list[MtfEvent]:
    """Every entry the hierarchy produces during the LAST session, in order.

    One forward pass over the session's 1-minute bars. The setup timeframe is
    re-read only when one of its bars actually CLOSES -- a forming higher-
    timeframe bar is not a fact yet, and reading its close every minute would
    let the setup flicker in and out between the prints a trader would see.

    One 5m impulse gets one entry. The impulse is identified by its ORIGIN bar,
    so a thrust that merely extends is still the same move, and only a thrust
    that starts later is a new opportunity -- the same rule setups.py applies
    within a timeframe, applied here across them.
    """
    mtf = config["multiframe"]
    setup_minutes, entry_minutes = mtf["setup_minutes"], mtf["entry_minutes"]
    step = setup_minutes // entry_minutes
    if step < 1:
        raise ValueError("setup_minutes must be a multiple of entry_minutes")

    today = sessions[-1]
    prior = sessions[:-1]
    entry_prior = _series(prior, entry_minutes)
    setup_prior = _series(prior, setup_minutes)
    entry_today = resample(today, entry_minutes)
    if completed_context:
        # The series come from the clock, so a forming bar cannot exist in
        # them by construction. Bar-for-bar identical to resample's completed
        # prefix (test_daytrading_clock proves it); the difference is that the
        # partial tail resample would also emit is never born.
        aggregator = MultiTimeframeClock((1, setup_minutes, mtf["context_minutes"]))
        setup_today, context_today = [], []
        for minute_bar in today:
            for event in aggregator.on_1m_bar(minute_bar):
                if event.timeframe == setup_minutes:
                    setup_today.append(event.bar)
                elif event.timeframe == mtf["context_minutes"]:
                    context_today.append(event.bar)
    else:
        setup_today = resample(today, setup_minutes)
        context_today = resample(today, mtf["context_minutes"])
    context_prior = _series(prior, mtf["context_minutes"])
    market_today = market_sessions[-1] if market_sessions else []

    events: list[MtfEvent] = []
    traded_origins: set[int] = set()
    armed_origins: set[int] = set()
    first_impulse_minute: int | None = None
    parts = None
    # Two context cadences. The frozen one re-reads at every 5m close with
    # `today[:upto]`, whose resample ends in a FORMING 15m bar -- real-time
    # information, but not a completed bar, and live cannot reproduce it from
    # closed candles. The clock cadence re-reads only when a 15m bar actually
    # completes (session start uses prior sessions only), which is the
    # completed-bars-only discipline the clock enforces everywhere else.
    context_ok = (
        (_context_is_long(sessions, 0, config)
         if mtf["require_context_uptrend"] else True)
        if completed_context else False
    )

    for index in range(len(entry_today)):
        entry_bars = entry_prior + entry_today[: index + 1]
        # Ordering within one minute, locked: 15m context first, then the 5m
        # setup read, then the 1m entry logic below.
        if (completed_context and mtf["require_context_uptrend"]
                and (index + 1) % mtf["context_minutes"] == 0):
            context_ok = _context_is_long(sessions, index + 1, config)
        # The setup timeframe is re-read only on its own closes.
        completed = (index + 1) // step
        if (index + 1) % step == 0:
            setup_bars = setup_prior + setup_today[:completed]
            setup_atr = wilder_atr14(setup_bars)
            parts = (
                setups_mod._pullback_parts(
                    setups_mod._clean_bars(setup_bars), setup_atr, config
                )
                if setup_atr
                else None
            )
            if not completed_context:
                context_ok = (
                    _context_is_long(sessions, completed * setup_minutes, config)
                    if mtf["require_context_uptrend"]
                    else True
                )
        if parts is None or not context_ok:
            continue
        # Identity of the opportunity: the impulse's ORIGIN bar. A thrust that
        # merely extends keeps its origin and stays consumed; only one that
        # starts later is a new move.
        origin = parts.run[0]
        if origin not in armed_origins:
            armed_origins.add(origin)
            if first_impulse_minute is None:
                first_impulse_minute = index * entry_minutes
        if origin in traded_origins:
            continue

        # The pullback can only be entered after the thrust that made it closed.
        window_start = max(0, (parts.run[1] + 1 - len(setup_prior)) * step + len(entry_prior))
        if index + len(entry_prior) <= window_start:
            continue
        if not _micro_trigger(entry_bars, len(entry_bars) - 1, window_start, config):
            continue

        entry_atr = wilder_atr14(entry_bars)
        if not entry_atr:
            continue
        trigger_index = len(entry_bars) - 1
        stop_low, source = _micro_stop(
            entry_bars, trigger_index, window_start, entry_atr,
            parts.structure_low, config,
        )
        window_lows = [b["low"] for b in entry_bars[window_start: trigger_index + 1]]
        alt_stops = {
            "micro": stop_low,
            "structural_1m": max(min(window_lows), parts.structure_low)
            if window_lows else parts.structure_low,
            "setup_5m": parts.structure_low,
            "entry_atr": entry_atr,
        }
        setup = setups_mod.Setup(
            kind="PULLBACK",
            trigger_index=trigger_index,
            structure_low=stop_low,
            reference_ma=parts.reference_ma,
            triggered=True,
            score=0.0,
            notes=(),
        )
        plan = setups_mod.build_trade_plan(
            symbol, setup, entry_bars, entry_atr, next_resistance, config
        )
        if plan.risk_per_share <= 0:
            continue
        traded_origins.add(origin)
        # Everything handed to the snapshot is already truncated at this bar --
        # that is what makes the features point-in-time by construction rather
        # than by a check somebody has to remember to run.
        minute = index * entry_minutes
        snapshot = features_mod.snapshot(
            entry_bars=entry_bars,
            setup_bars=setup_prior + setup_today[:completed],
            context_bars=context_prior + context_today[: (minute // mtf["context_minutes"])],
            market_bars=market_today[: index + 1],
            session_open=today[0]["open"] if today else None,
            parts=parts,
            entry=plan.entry,
            stop=plan.stop,
            entry_atr=entry_atr,
            minute=minute,
            setup_ordinal=len(traded_origins),
            impulses_so_far=len(armed_origins),
            first_impulse_minute=first_impulse_minute,
            stop_source=source,
            room_r=plan.room_r,
            config=config,
        ) if market_sessions is not None else {}
        events.append(MtfEvent(
            minute=index * entry_minutes,
            plan=plan,
            setup_ordinal=len(traded_origins),
            setup_low=parts.structure_low,
            stop_source=source,
            entry_atr=entry_atr,
            features=snapshot,
            alt_stops=alt_stops,
        ))
    return events


def evaluate(
    symbol: str,
    sessions: list[list[dict[str, Any]]],
    next_resistance: float | None,
    config: dict,
) -> setups_mod.TradePlan | None:
    """The plan triggered by the newest bar, or None. The live-board entry
    point; `walk` is the one a replay wants."""
    entry_minutes = config["multiframe"]["entry_minutes"]
    newest = (len(resample(sessions[-1], entry_minutes)) - 1) * entry_minutes
    events = walk(symbol, sessions, next_resistance, config)
    return next((e.plan for e in events if e.minute == newest), None)
