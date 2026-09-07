"""Course Top-Down context -- TELEMETRY ONLY. Changes no trade, ever.

The audit (docs/topdown_course_gap_audit.md) found the validated Pullback
population carries no Daily context at all, no Hourly timeframe, no 200-period
average anywhere on its path, and a support/resistance map that only ever
looked UP. This module restores that missing higher-timeframe map as an
OBSERVATION, so we can ask whether bad trades cluster near higher-timeframe
obstacles before anyone proposes a rule.

Three disciplines are structural here, not conventions:

  1. NOTHING RETURNED HERE IS A GATE. The context object has no boolean that
     answers "may I trade". `htf_obstacle_direction` labels; it never blocks.
  2. UNAVAILABLE IS A VALUE. A 200-period average needs 200 completed bars.
     With 199 it is None -- never a shorter window wearing the same name,
     because coverage bought that way is a lie about what was measured.
  3. known_at ON EVERY SNAPSHOT. Daily fields come from sessions strictly
     before today; hourly fields from bars the MultiTimeframeClock has already
     closed. A forming bar has no read path into this module.

The 9 EMA stays exactly where it is and is reported beside the course fields
under `implementation_extension`, because "the course does not do this" is a
statement about provenance, not about value -- and the ablation that would
settle its value has not been run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import levels as levels_mod
from . import trend as trend_mod

MA200 = 200
MA20 = 20
SLOPE_LOOKBACK = 3


@dataclass(frozen=True)
class ObstacleView:
    """One timeframe's map, measured FROM THE LIVE INTRADAY PRICE.

    v2 fixes what v1 got wrong about the course's actual claim. The moving
    averages are not a location report on yesterday's close -- they are LEVELS
    on the chart, and the trader watching them after the open asks one
    question: what is the nearest thing above me, and is it a pivot zone or a
    200MA? So the averages now compete with the pivot zones for "nearest",
    the winner's identity is recorded, and every distance is measured from the
    price the setup actually fired at.
    """
    ma200: float | None = None
    distance_to_ma200: float | None = None
    distance_to_ma200_atr: float | None = None
    side_of_ma200: str | None = None            # "above" | "below"
    ma20: float | None = None
    ma20_slope: float | None = None
    distance_to_ma20_atr: float | None = None
    nearest_support: float | None = None
    nearest_resistance: float | None = None
    room_up_atr: float | None = None
    room_down_atr: float | None = None
    # WHICH level won. "pivot" | "ma20" | "ma200" -- the whole point of v2:
    # a room number that never says what the ceiling was made of cannot test
    # the course's claim about moving averages as support and resistance.
    resistance_source: str | None = None
    support_source: str | None = None
    bars_available: int = 0


@dataclass(frozen=True)
class CourseTopDownContext:
    symbol: str
    known_at: str                                # ISO or "<day>T<minute>"
    engine_population: str                       # provenance, see PROVENANCE
    daily_gate_applied: bool
    daily: ObstacleView = field(default_factory=ObstacleView)
    hourly: ObstacleView = field(default_factory=ObstacleView)
    # long-side obstacle summary, LABEL ONLY
    htf_ma200_support_nearby: bool = False
    htf_ma200_resistance_nearby: bool = False
    htf_obstacle_direction: str | None = None    # "above" | "below" | None
    distance_to_htf_obstacle_atr: float | None = None
    implementation_extension: dict = field(default_factory=dict)


PROVENANCE = ("canonical_backtest", "shadow_live", "8130_prefiltered")
NEARBY_ATR = 1.0     # descriptive band for the *_nearby labels; NOT a threshold
                     # anyone may trade on -- see the anti-snooping rule in the
                     # spec: distributions first, gates only after a freeze.


def _ma(closes: list[float], period: int) -> float | None:
    """Simple average of the last `period` closes, or None when short.
    None is the honest answer; a 60-bar stand-in for a 200-bar average is not
    the same object and must not carry its name."""
    return sum(closes[-period:]) / period if len(closes) >= period else None


def _slope(closes: list[float], period: int, lookback: int) -> float | None:
    now = _ma(closes, period)
    then = _ma(closes[:-lookback], period) if len(closes) > period + lookback else None
    return None if now is None or then is None else now - then


def _view(bars: list[dict[str, Any]], atr: float | None, config: dict,
          *, with_levels: bool, price: float | None = None) -> ObstacleView:
    """One timeframe's map from COMPLETED bars only, measured from `price`.

    `price` is the live intraday price the setup fired at. It defaults to the
    last completed close only so the function stays usable without a setup;
    every caller in the telemetry path passes the entry.
    """
    closes = [bar["close"] for bar in bars if bar.get("close") is not None]
    if not closes:
        return ObstacleView()
    price = closes[-1] if price is None else price
    ma200 = _ma(closes, MA200)
    ma20 = _ma(closes, MA20)
    support = resistance = None
    resistance_source = support_source = None
    if with_levels and atr:
        level_map = levels_mod.build_levels(bars, atr, config, with_support=True)
        up = levels_mod.next_resistance(level_map, price, atr, config)
        down = levels_mod.next_support(level_map, price, atr, config)
        # the averages enter the map as DYNAMIC LEVELS and compete on distance
        above = [(up.price, "pivot")] if up else []
        below = [(down.price, "pivot")] if down else []
        for value, name in ((ma200, "ma200"), (ma20, "ma20")):
            if value is None:
                continue
            (above if value > price else below).append((value, name))
        if above:
            resistance, resistance_source = min(above, key=lambda pair: pair[0])
        if below:
            support, support_source = max(below, key=lambda pair: pair[0])
    return ObstacleView(
        ma200=ma200,
        distance_to_ma200=None if ma200 is None else price - ma200,
        distance_to_ma200_atr=(None if ma200 is None or not atr
                               else (price - ma200) / atr),
        side_of_ma200=None if ma200 is None else ("above" if price >= ma200 else "below"),
        ma20=ma20,
        ma20_slope=_slope(closes, MA20, SLOPE_LOOKBACK),
        distance_to_ma20_atr=(None if ma20 is None or not atr else (price - ma20) / atr),
        nearest_support=support,
        nearest_resistance=resistance,
        resistance_source=resistance_source,
        support_source=support_source,
        room_up_atr=(None if resistance is None or not atr else (resistance - price) / atr),
        room_down_atr=(None if support is None or not atr else (price - support) / atr),
        bars_available=len(closes),
    )


def build(symbol: str, known_at: str, *, daily_bars: list[dict],
          daily_atr: float | None, hourly_bars: list[dict],
          hourly_atr: float | None, config: dict,
          engine_population: str, daily_gate_applied: bool,
          intraday: dict | None = None,
          price: float | None = None) -> CourseTopDownContext:
    """`daily_bars` must already be sliced to sessions BEFORE today, and
    `hourly_bars` to bars the clock has closed. This function does not slice;
    passing it a forming bar is a caller bug, and the tests hold the callers
    to it rather than trusting a guard here."""
    if engine_population not in PROVENANCE:
        raise ValueError(f"unknown engine_population {engine_population!r}")
    daily = _view(daily_bars, daily_atr, config, with_levels=True, price=price)
    hourly = _view(hourly_bars, hourly_atr, config, with_levels=True, price=price)

    # The long-side reading, as labels. A LONG entry cares about what is
    # ABOVE it (a ceiling the runner has to clear) and takes comfort from
    # what is BELOW it (a floor under the stop) -- the two are not symmetric
    # and are reported separately rather than collapsed into a score.
    above = [d for d in (daily.distance_to_ma200_atr, hourly.distance_to_ma200_atr)
             if d is not None and d < 0]         # price under the average
    below = [d for d in (daily.distance_to_ma200_atr, hourly.distance_to_ma200_atr)
             if d is not None and d >= 0]
    resistance_nearby = any(abs(d) <= NEARBY_ATR for d in above)
    support_nearby = any(abs(d) <= NEARBY_ATR for d in below)

    candidates = []
    if daily.room_up_atr is not None:
        candidates.append(("above", daily.room_up_atr))
    for d in above:
        candidates.append(("above", abs(d)))
    nearest = min(candidates, key=lambda pair: pair[1]) if candidates else None

    return CourseTopDownContext(
        symbol=symbol, known_at=known_at,
        engine_population=engine_population,
        daily_gate_applied=daily_gate_applied,
        daily=daily, hourly=hourly,
        htf_ma200_support_nearby=support_nearby,
        htf_ma200_resistance_nearby=resistance_nearby,
        htf_obstacle_direction=nearest[0] if nearest else None,
        distance_to_htf_obstacle_atr=nearest[1] if nearest else None,
        implementation_extension=dict(intraday or {}),
    )
