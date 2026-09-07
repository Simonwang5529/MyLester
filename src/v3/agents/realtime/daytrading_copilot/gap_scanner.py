"""09:00 ET premarket gap grader -- Engine 1 of the day-trading scanner.

This replaces the trader's manual top-down pass, and the funnel order is the
whole point. "Gap > 5% + top 20 gainers" returns garbage; the questions that
actually separate a trade from a trap run:

    gap up -> daily uptrend -> did it CLEAR resistance (not gap INTO it)
    -> where is the next resistance / how much ROOM -> is the gap itself a
    daily breakout (bonus) -> is it over-extended (penalty) -> rank -> favorites

Pure by design, like scan_engine.py and trend.py: bars, quotes and every
threshold arrive as arguments, so a grade is reproducible from a fixture
instead of a live premarket session. No clock, no I/O, no vendor call.

`config` is the WHOLE parsed YAML -- the convention scan_engine.py and trend.py
already use. Parameters are read from `config["premarket"]`, `config["levels"]`
and `config["grading"]`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import levels as levels_mod
from . import trend as trend_mod
from .levels import Zone
from .universe_builder import atr14 as wilder_atr14

# Trend is four questions, not one. The user was explicit that price over the
# 20 SMA is NOT an uptrend, so no single component can carry a majority.
TREND_COMPONENT_WEIGHTS = {
    "above_20sma": 30.0,
    "20sma_rising": 30.0,
    "higher_highs_and_lows": 25.0,
    "above_200sma": 15.0,
}
LONG_TERM_SMA_PERIOD = 200      # no config knob: 200 is the definition, not a taste
SWING_HALF_BARS = 10            # each half of the higher-high/higher-low comparison
NEUTRAL_ABSENT = 50.0           # a component the history cannot answer -- not a pass
ROOM_FULL_MARKS_MULTIPLE = 3.0  # room at 3x the floor is as good as room gets
# The course says a gap INTO resistance is a downgrade, "possibly a filter".
# Halving is heavy enough to sink a name out of the favorites while leaving it
# on the board with its reason, which a hard drop would not.
GAP_INTO_RESISTANCE_MULTIPLIER = 0.5

GRADE_REJECT = "REJECT"


@dataclass(frozen=True)
class GapCandidate:
    symbol: str
    pm_price: float
    prev_close: float
    gap_pct: float
    gap_atr: float                 # gap in ATR units -- the mega-gap measure
    atr14: float
    trend_score: float             # 0-100
    cleared: Zone | None
    overhead: Zone | None          # non-None => gapping INTO resistance
    next_resistance: Zone | None
    room_pct: float | None
    htf_breakout: bool
    score: float                   # 0-100
    grade: str                     # "A" | "A-" | "B+" | "B" | "REJECT"
    reasons: tuple[str, ...]       # human-readable, ALWAYS populated


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


# --------------------------------------------------------------------------
# gap
# --------------------------------------------------------------------------


def gap_pct(pm_price: float | None, prev_close: float | None) -> float | None:
    """Premarket print against the prior regular close. None -- never 0.0 --
    when either side is missing or non-positive, because 0.0 would read as
    "flat, measured" and flat is a legitimate answer this cannot give."""
    if pm_price is None or prev_close is None:
        return None
    if pm_price <= 0 or prev_close <= 0:
        return None
    return (pm_price - prev_close) / prev_close


# --------------------------------------------------------------------------
# trend (0-100, not a boolean)
# --------------------------------------------------------------------------


def _component(passed: bool | None) -> float:
    """None means the history cannot answer this question. It scores neutral,
    which is deliberately neither the 100 of a measured pass nor the 0 of a
    measured failure -- a 300-bar name and a 40-bar name must not be told
    apart by a silently-invented 200 SMA."""
    if passed is None:
        return NEUTRAL_ABSENT
    return 100.0 if passed else 0.0


def _higher_highs_and_lows(closes: list[float]) -> bool | None:
    """Both halves of the recent window compared: the most recent
    SWING_HALF_BARS must top AND bottom the SWING_HALF_BARS before them.

    ponytail: two fixed halves stand in for real swing-pivot detection, which
    levels.py already does properly for price zones. The ceiling is that a
    single spike bar can carry the max; swap in levels.py's pivots if the
    grade starts disagreeing with the chart.
    """
    if len(closes) < 2 * SWING_HALF_BARS:
        return None
    older = closes[-2 * SWING_HALF_BARS : -SWING_HALF_BARS]
    recent = closes[-SWING_HALF_BARS:]
    return max(recent) > max(older) and min(recent) > min(older)


def _trend_components(daily_bars: list[dict[str, Any]], config: dict) -> dict[str, float]:
    """Each of the four questions scored 0 / neutral / 100, keyed by name so the
    reasons line can name exactly which ones passed."""
    closes = [
        close
        for close in (bar.get("close") for bar in daily_bars)
        if close is not None
    ]
    if not closes:
        return {name: NEUTRAL_ABSENT for name in TREND_COMPONENT_WEIGHTS}

    price = closes[-1]
    slow_period = config["trend"]["slow_period"]
    # SMA, not the configured slow_type: the grading vocabulary here is the
    # user's own "20 SMA", and trend.py's type knob serves the intraday board.
    slow_series = trend_mod.sma_series(closes, slow_period)
    lookback = config["trend"]["slope_lookback"]
    long_term = trend_mod.sma(closes, LONG_TERM_SMA_PERIOD)

    return {
        "above_20sma": _component(price > slow_series[-1] if slow_series else None),
        "20sma_rising": _component(
            slow_series[-1] > slow_series[-1 - lookback]
            if len(slow_series) > lookback
            else None
        ),
        "higher_highs_and_lows": _component(_higher_highs_and_lows(closes)),
        "above_200sma": _component(price > long_term if long_term is not None else None),
    }


def _weighted_trend(components: dict[str, float]) -> float:
    return sum(
        value * TREND_COMPONENT_WEIGHTS[name] for name, value in components.items()
    ) / 100.0


def trend_score(daily_bars: list[dict[str, Any]], config: dict) -> float:
    """0-100, never a boolean: "above a rising 20 SMA making higher highs" and
    "above a flat 20 SMA" are both technically uptrends and only one is worth
    gapping into."""
    return _weighted_trend(_trend_components(daily_bars, config))


# --------------------------------------------------------------------------
# score components (each 0-100, weighted in _weighted_score)
# --------------------------------------------------------------------------


def _score_cleared(cleared: Zone | None) -> float:
    """Binary by nature: the gap either opened above the zone with the config's
    buffer or it did not. levels.py owns the buffer, so there is no partial
    credit to hand out here."""
    return 100.0 if cleared is not None else 0.0


def _score_room(room: float | None, config: dict) -> float:
    """Room to the next resistance is what decides whether the trade has
    anywhere to go. Under the floor the name is nearly worthless for a long --
    the first target is already overhead -- so it scores 0, not "a bit less".

    None means levels.py found nothing above within the extended lookback:
    open sky, which is the best case, not a missing measurement.
    """
    if room is None:
        return 100.0
    floor = config["grading"]["min_room_pct"]
    if room <= floor:
        return 0.0
    full_marks = floor * ROOM_FULL_MARKS_MULTIPLE
    if full_marks <= floor:
        return 100.0
    return _clamp(100.0 * (room - floor) / (full_marks - floor))


def _score_extension(gap_atr: float, config: dict) -> float:
    """Extension judged in ATR, never in percent: a hard "gap > 20% = reject"
    treats an $8 name and an $80 name as the same trade, and they are not.
    Full marks to extension_ideal_atr, decaying to 0 at extension_zero_atr --
    a 5-ATR gap has already made the move someone else is now selling."""
    grading = config["grading"]
    ideal = grading["extension_ideal_atr"]
    zero = grading["extension_zero_atr"]
    if gap_atr <= ideal:
        return 100.0
    if gap_atr >= zero or zero <= ideal:
        return 0.0
    return _clamp(100.0 * (zero - gap_atr) / (zero - ideal))


def _weighted_score(components: dict[str, float], config: dict) -> float:
    """The grade bands (85/75/65/55) stop meaning what they say the moment the
    weights do not sum to 100, and that failure is silent -- so it is checked
    rather than assumed. ValueError, not `assert`, because `python -O` strips
    asserts and this is the arithmetic the whole board rests on."""
    weights = config["grading"]["weights"]
    total = sum(weights.values())
    if round(total, 6) != 100:
        raise ValueError(f"grading weights must sum to 100, got {total}")
    return sum(value * weights[name] for name, value in components.items()) / 100.0


def grade_for(score: float, config: dict) -> str:
    """Highest band the score clears; below the lowest band is REJECT.
    Bands are read descending so the YAML's key order cannot change a grade."""
    bands = config["grading"]["grade_bands"]
    for name, floor in sorted(bands.items(), key=lambda item: -item[1]):
        if score >= floor:
            return name
    return GRADE_REJECT


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------


def _reasons(
    *,
    daily_bars: list[dict[str, Any]],
    gate_failures: list[str],
    gap: float,
    gap_atr: float,
    trend_components: dict[str, float],
    cleared: Zone | None,
    overhead: Zone | None,
    next_resistance: Zone | None,
    room: float | None,
    htf_breakout: bool,
    config: dict,
) -> tuple[str, ...]:
    """What makes a grade auditable against the chart. Every line carries the
    concrete number the trader can look at, not the verdict it produced."""
    reasons = [f"gap +{gap:.1%} ({gap_atr:.2f} ATR)"]
    reasons.extend(f"GATE FAILED: {failure}" for failure in gate_failures)
    prior = prior_day_context(daily_bars)
    if prior["gain"] is not None:
        line = f"prior day closed {prior['gain']:+.1%}"
        if prior["close_position"] is not None:
            line += f", {prior['close_position']:.0%} up its own range"
        reasons.append(line)
    if gap_atr >= config["grading"]["extension_zero_atr"]:
        reasons.append(
            f"MEGA GAP: {gap_atr:.1f} ATR is past the "
            f"{config['grading']['extension_zero_atr']} ATR extension ceiling"
        )

    passed = [
        name for name, value in trend_components.items() if value >= 100.0
    ]
    unknown = [
        name for name, value in trend_components.items() if value == NEUTRAL_ABSENT
    ]
    reasons.append(
        "trend: " + (", ".join(passed) if passed else "no trend component passed")
    )
    if unknown:
        reasons.append("trend unknown (short history): " + ", ".join(unknown))

    if cleared is not None:
        reasons.append(
            f"cleared resistance {cleared.price:.2f} "
            f"({cleared.touches} touches, {cleared.scope})"
        )
    else:
        reasons.append("no resistance cleared by the gap")

    if overhead is not None:
        reasons.append(
            f"GAPPING INTO resistance {overhead.price:.2f} "
            f"({overhead.touches} touches, {overhead.scope})"
        )
        if config["levels"]["reject_gap_into_resistance"]:
            reasons.append("rejected: reject_gap_into_resistance is on")
        else:
            reasons.append("heavy penalty: the first target is already overhead")

    if next_resistance is None:
        # "open sky" is only true when nothing is overhead at all. When the
        # name is pinned under a level, next_resistance is None because that
        # level was skipped -- calling that open sky contradicts the line above.
        reasons.append(
            "nothing above the overhead level within the lookback"
            if overhead is not None
            else "no resistance above within the extended lookback (open sky)"
        )
    elif room is None:
        reasons.append(f"next resistance {next_resistance.price:.2f}, room unmeasurable")
    else:
        floor = config["grading"]["min_room_pct"]
        room_line = f"room {room:.1%} to {next_resistance.price:.2f}"
        if room <= floor:
            room_line += f" -- under the {floor:.1%} floor"
        reasons.append(room_line)

    if htf_breakout:
        reasons.append("daily tight-range breakout")
    return tuple(reasons)



def prior_day_context(daily_bars: list[dict[str, Any]]) -> dict[str, float | None]:
    """The prior session's own behaviour, which the gap has to be judged against.

    `gain` is its close-to-close move; `close_position` is where it finished in
    its own range (1.0 = on the high). A session that already ran hard and shut
    on its high has spent the move the gap is being asked to continue.
    """
    if len(daily_bars) < 2:
        return {"gain": None, "close_position": None}
    prior, before = daily_bars[-1], daily_bars[-2]
    close, prev_close = prior.get("close"), before.get("close")
    high, low = prior.get("high"), prior.get("low")
    gain = None
    if close is not None and prev_close:
        gain = (close - prev_close) / prev_close
    position = None
    if None not in (close, high, low) and high > low:
        position = (close - low) / (high - low)
    return {"gain": gain, "close_position": position}


def core_gates(
    pm_price: float, prev_close: float, daily_bars: list[dict[str, Any]], config: dict
) -> list[str]:
    """The user's four core criteria. Empty list = eligible.

    These are gates, not score components: a name that opens below yesterday's
    high has not broken anything, and no amount of trend quality changes that.
    Gap SIZE is deliberately absent -- clearing resistance is the test.
    """
    pm_cfg = config["premarket"]
    failures: list[str] = []
    if not daily_bars:
        return ["no prior session"]

    prior_high = daily_bars[-1].get("high")
    if pm_cfg.get("require_break_of_prior_day_high", True):
        if prior_high is None:
            failures.append("prior day high unknown")
        elif pm_price <= prior_high:
            failures.append(
                f"opened {pm_price:.2f}, at or below the prior day high {prior_high:.2f} "
                "-- nothing was broken"
            )

    context = prior_day_context(daily_bars)
    ceiling = pm_cfg.get("max_prior_day_gain")
    gain = context["gain"]
    if ceiling is not None and gain is not None and gain > ceiling:
        failures.append(
            f"prior day already closed {gain:+.1%} (ceiling {ceiling:.0%}) -- "
            "the move is being chased, not caught"
        )
    return failures


def evaluate(
    symbol: str,
    pm_price: float | None,
    prev_close: float | None,
    daily_bars: list[dict[str, Any]],
    config: dict,
) -> GapCandidate | None:
    """None means "not a candidate at all" -- below the gap floor, gapping DOWN
    (v1 is long only), or an input the grade cannot be built from. A REJECT
    grade is a different answer: it was gradeable and it graded badly, and the
    trader can still read why."""
    gap = gap_pct(pm_price, prev_close)
    # The gap-down guard is separate from the floor on purpose: min_gap_pct is
    # positive today, but a 0.0 there would otherwise open the board to shorts.
    if gap is None or gap <= 0 or gap < config["premarket"]["min_gap_pct"]:
        return None
    if not daily_bars:
        return None
    gate_failures = core_gates(pm_price, prev_close, daily_bars, config)
    atr = wilder_atr14(daily_bars)
    if atr is None or atr <= 0:
        return None

    level_map = levels_mod.build_levels(daily_bars, atr, config)
    cleared = levels_mod.cleared_zone(level_map, prev_close, pm_price, atr, config)
    overhead = levels_mod.overhead_zone(level_map, pm_price, atr, config)
    next_resistance = levels_mod.next_resistance(level_map, pm_price, atr, config)
    room = levels_mod.room_pct(pm_price, next_resistance)
    htf_breakout = levels_mod.is_tight_range_breakout(daily_bars, pm_price, atr, config)

    gap_atr = (pm_price - prev_close) / atr
    trend_components = _trend_components(daily_bars, config)
    components = {
        "trend": _weighted_trend(trend_components),
        "cleared_resistance": _score_cleared(cleared),
        "room": _score_room(room, config),
        "extension": _score_extension(gap_atr, config),
        "htf_breakout": 100.0 if htf_breakout else 0.0,
    }
    score = _weighted_score(components, config)

    reject_into_resistance = config["levels"]["reject_gap_into_resistance"]
    if overhead is not None and not reject_into_resistance:
        score *= GAP_INTO_RESISTANCE_MULTIPLIER
    grade = grade_for(score, config)
    if overhead is not None and reject_into_resistance:
        grade = GRADE_REJECT
    # A gap past extension_zero_atr is the course's "mega gap": the move has
    # already happened and what is left is someone else's exit. Zeroing the
    # extension component alone does not keep it off the list -- such a name
    # also has nothing overhead, so it collects full marks for room and can
    # still grade B. This is a REJECT in ATR, never in percent, so an $8 and an
    # $80 mover are held to the same standard.
    if gap_atr >= config["grading"]["extension_zero_atr"]:
        grade = GRADE_REJECT
    # The core gates outrank every score: failing one is a disqualification,
    # not a deduction a strong trend could offset.
    if gate_failures:
        grade = GRADE_REJECT

    return GapCandidate(
        symbol=symbol,
        pm_price=pm_price,
        prev_close=prev_close,
        gap_pct=gap,
        gap_atr=gap_atr,
        atr14=atr,
        trend_score=components["trend"],
        cleared=cleared,
        overhead=overhead,
        next_resistance=next_resistance,
        room_pct=room,
        htf_breakout=htf_breakout,
        score=score,
        grade=grade,
        reasons=_reasons(
            daily_bars=daily_bars,
            gate_failures=gate_failures,
            gap=gap,
            gap_atr=gap_atr,
            trend_components=trend_components,
            cleared=cleared,
            overhead=overhead,
            next_resistance=next_resistance,
            room=room,
            htf_breakout=htf_breakout,
            config=config,
        ),
    )


def scan(
    quotes: dict[str, Any],
    daily_bars_by_symbol: dict[str, list[dict[str, Any]]],
    config: dict,
) -> list[GapCandidate]:
    """The 2-5 favorites, best first. Symbol is the tiebreak so an unchanged
    premarket produces an unchanged list rather than a shuffling one.

    REJECT is excluded rather than shown greyed out: the point of this pass is
    a list short enough to actually watch. The rejected names keep their
    reasons for whoever wants to audit a single symbol through `evaluate`.

    ponytail: premarket.max_candidates is not applied here -- it caps the pool
    whose bars get pulled, and by this point the caller has already pulled
    them. Move the cap in if `scan` ever grows its own fetch.
    """
    candidates: list[GapCandidate] = []
    for symbol, quote in quotes.items():
        candidate = evaluate(
            symbol,
            getattr(quote, "last", None),
            getattr(quote, "prev_close", None),
            daily_bars_by_symbol.get(symbol, []),
            config,
        )
        if candidate is not None and candidate.grade != GRADE_REJECT:
            candidates.append(candidate)
    candidates.sort(key=lambda candidate: (-candidate.score, candidate.symbol))
    return candidates[: config["premarket"]["favorites_count"]]
