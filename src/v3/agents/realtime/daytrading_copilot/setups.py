"""Engine 2 -- 09:30+ long setup detection, scoring and position sizing (spec §21).

The scanner watches only the premarket favorites once the bell rings, and a
gap alone is never a signal: the trader waits for one of exactly two long
structures (a pullback that holds a moving average, or a tight base that
breaks) and only then asks whether the trade has room to work.

Both structures are *continuation*, and neither is a boolean. A retrace of 34%
into a rising 9 EMA on shrinking volume is a better setup than a textbook 45%
retrace on expanding volume, and a chain of `if` thresholds cannot say so. So
the module is built the way gap_scanner.py (Engine 1) already is:

    must-have   -- structural facts without which there is no setup at all.
                   These are not deductions a strong trend could offset.
    score       -- each remaining question answered 0-100, weighted to 100.
    veto        -- the money tests: positive risk/share, and >= min_r of room.
    status      -- READY | PASS | WATCH | FORMING, from trigger + veto + score.

    favorite -> PULLBACK | TIGHT_BASE_BREAKOUT -> entry + technical stop
             -> shares = risk_dollars / risk-per-share
             -> >= min_r_multiple of room to the next resistance?  -> signal

The one deliberate asymmetry: THE SCORE NEVER SUPPRESSES A TRIGGERED TRADE.
A triggered structure with 2R of room is READY at any score, exactly as it was
before scoring existed. The score's only job today is to rank, and to decide
which not-yet-triggered structures are worth showing as WATCH or FORMING --
which is the whole point of scoring, to see a setup while it forms rather than
one bar after it fires. `setups.ready_score` is a display threshold, not a
gate; promoting it to a gate needs live evidence that it separates winners.

A SETUP IS AN EVENT, NOT A CONDITION. One impulse gets one first pullback:

    ARMED -> PULLBACK -> TRIGGERED -> CONSUMED
    CONSUMED -> (a thrust built entirely from bars after that trigger) -> ARMED

Without that, "is there an impulse behind us, did price touch an average, is
this bar above the last one" stays true for most of a trending session, and the
same advance is re-sold every few bars. It is the difference between what a
trader does -- wait for THE first pullback off THAT thrust -- and what a
condition check does.

The lifecycle is DERIVED, never stored. `_lifecycle` replays the session
forward from its first bar on every call and reports where the state machine
stands at the newest one. That keeps the module pure -- it is called fresh
every 20 seconds, and a stored state would be a second source of truth that
disagrees with the tape after one dropped poll -- while still giving the
machine the memory it needs. Same bars in, same answer out, always.

Pure by design, like scan_engine.py and trend.py: bars, ATR, the resistance
level and every threshold arrive as arguments, so a plan is reproducible from
a fixture instead of a live session. No clock, no I/O, no vendor call.

`config` is the WHOLE parsed YAML; parameters are read from `config["setups"]`,
`config["risk"]` and `config["trend"]`. That matches the sibling modules --
passing one convention's dict to the other's function is a KeyError that only
fires on the live path.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import floor

from . import trend as trend_mod

OHLC_FIELDS = ("open", "high", "low", "close")
# "Mostly bullish": 2 of 3 bars is the loosest run this admits, which is what
# an impulse with one inside bar looks like. A hard "every bar green" would
# reject most real thrusts; a bare majority would admit chop.
IMPULSE_MIN_BULLISH_FRACTION = 0.6
# floor() on a binary quotient: $35 / $0.07 is 499.999999999998, and flooring
# that hands the trader 499 shares for a hand-computed 500. The epsilon is far
# below one share of real sizing error and far above the representation error.
SHARE_FLOOR_EPSILON = 1e-9
# A question the tape cannot answer scores neither the 100 of a measured pass
# nor the 0 of a measured failure. Same convention as gap_scanner.NEUTRAL_ABSENT:
# a 19-bar tape with no 20 SMA yet must not be told apart from a downtrend.
NEUTRAL_ABSENT = 50.0
# The 9 EMA and the 20 SMA are not peers. In a strong intraday trend price
# rides the 9 EMA and never reaches the 20 SMA, so demanding the 20 SMA would
# skip the whole move; in a weak one a 9 EMA touch is noise and the 20 SMA is
# the level that means something. The weights swap rather than one being
# dropped, so a name is never scored against a level it was never going to hit.
STRONG_MOMENTUM_MA_WEIGHTS = {"fast": 1.0, "slow": 0.7}
WEAK_MOMENTUM_MA_WEIGHTS = {"fast": 0.5, "slow": 1.0}
# Volume contraction, both setups: half the reference volume is as quiet as a
# retrace/base needs to be, and matching it is no contraction at all.
VOLUME_FULL_CONTRACTION = 0.5
VOLUME_NO_CONTRACTION = 1.0

STATUS_READY = "READY"        # triggered, sized, and >= min_r of room -- takeable now
STATUS_PASS = "PASS"          # triggered, but a money test failed. Shown with the reason.
STATUS_WATCH = "WATCH"        # structure complete, trigger has not fired
STATUS_FORMING = "FORMING"    # structure present, weaker -- context, not a call


@dataclass(frozen=True)
class Setup:
    kind: str                  # PULLBACK | TIGHT_BASE_BREAKOUT
    trigger_index: int         # index into the ORIGINAL bars list, not a filtered one
    structure_low: float       # the swing/base low the stop hangs off
    reference_ma: str          # "fast" | "slow" -- which MA the pullback held ("" otherwise)
    # Defaults keep a hand-built Setup (tests, one-off audits) behaving exactly
    # as it did before scoring existed: triggered, unscored, silent.
    triggered: bool = True     # False = the structure is there, the trigger is not
    score: float = 0.0         # 0-100 structure quality
    notes: tuple[str, ...] = ()  # per-component lines, folded into the plan's reasons


@dataclass(frozen=True)
class TradePlan:
    symbol: str
    setup: str
    entry: float
    stop: float
    risk_per_share: float
    shares: int
    target_2r: float
    target_3r: float
    next_resistance: float | None
    room_r: float | None       # (next_resistance - entry) / risk_per_share
    tradeable: bool
    status: str                # READY | PASS | WATCH | FORMING
    score: float               # 0-100, carried from the setup
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class _MAContext:
    """The two moving averages aligned to bar position, plus their slopes.

    Built once per evaluation and passed around: every component that mentions
    a moving average must mean the same series, and recomputing an EMA per
    component is both slower and a place for them to drift apart.
    """
    fast: list[float | None]
    slow: list[float | None]
    fast_rising: bool | None
    slow_rising: bool | None
    strong_momentum: bool


@dataclass(frozen=True)
class _PullbackParts:
    """The pieces a pullback is made of, in `clean` positions.

    Shared by the detector and the scorer so the two can never disagree about
    which bars were the impulse and which were the retrace.
    """
    run: tuple[int, int]           # impulse start/end
    leg: list[tuple[int, dict]]    # retrace bars, plus the trigger bar when triggered
    structure_low: float
    reference_ma: str
    touch_position: int
    triggered: bool
    entry_position: int            # the bar whose high price must clear


# --------------------------------------------------------------------------
# scoring primitives
# --------------------------------------------------------------------------


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def _ramp(value: float, *, full_at: float, zero_at: float) -> float:
    """0-100 linear between two anchors, in either direction.

    `full_at` may sit below `zero_at` (tighter is better: base range) or above
    it (bigger is better: impulse size). Writing both as one function keeps
    every component reading the same way instead of some inverting by hand.
    """
    if full_at == zero_at:
        return 100.0 if value == full_at else 0.0
    return _clamp(100.0 * (value - zero_at) / (full_at - zero_at))


def _band(value: float, *, ideal: list[float], zero: list[float]) -> float:
    """Trapezoid: full marks inside `ideal`, decaying to 0 at the `zero` edges.

    This is the shape a hard `0.40 <= depth <= 0.60` should have been. A 34%
    retrace is not a non-setup, it is a slightly shallow one, and a cliff at
    0.40 throws away the difference between "shallow" and "did not pull back".
    """
    low_ideal, high_ideal = ideal
    low_zero, high_zero = zero
    if low_ideal <= value <= high_ideal:
        return 100.0
    if value < low_ideal:
        return _ramp(value, full_at=low_ideal, zero_at=low_zero)
    return _ramp(value, full_at=high_ideal, zero_at=high_zero)


def _score_bool(passed: bool | None) -> float:
    return NEUTRAL_ABSENT if passed is None else (100.0 if passed else 0.0)


def _weighted(components: dict[str, float], weights: dict[str, float]) -> float:
    """The status thresholds stop meaning what they say the moment the weights
    do not sum to 100, and that failure is silent -- so it is checked rather
    than assumed. ValueError, not `assert`, because `python -O` strips asserts.
    Same guard as gap_scanner._weighted_score, for the same reason."""
    total = sum(weights.values())
    if round(total, 6) != 100:
        raise ValueError(f"setup weights must sum to 100, got {total}")
    return sum(value * weights[name] for name, value in components.items()) / 100.0


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def mean_field(bars: list[dict], key: str) -> float | None:
    """Mean of `key` across bars, or None when ANY bar is missing it.

    A volume average over 3 of 7 bars is not the average the comparison it
    feeds is written against, and `bar.get("volume") or 0.0` is worse still --
    it turns a missing print into a zero and manufactures perfect volume
    contraction out of a data hole. Public and shared with setup_features so
    the two cannot drift into different missing-value semantics, which is
    exactly what happened between v1 and v2 of the feature set.
    """
    values = [bar.get(key) for bar in bars]
    if not values or any(value is None for value in values):
        return None
    return sum(values) / len(values)


# Retained name for the call sites inside this module.
_mean_of = mean_field


# --------------------------------------------------------------------------
# bar plumbing
# --------------------------------------------------------------------------


def _clean_bars(bars: list[dict]) -> list[tuple[int, dict]]:
    """Bars with a complete OHLC, paired with their index in the ORIGINAL list.

    A thin minute with a missing print is normal and must not crash the setup
    pass (trend.intraday_trend drops the same bars). The original index rides
    along because `Setup.trigger_index` is later used to look the trigger bar
    up in the caller's own list -- an index into a filtered copy would silently
    read some other bar's high as the entry price.
    """
    return [
        (index, bar)
        for index, bar in enumerate(bars)
        if all(bar.get(field) is not None for field in OHLC_FIELDS)
    ]


def _aligned_ma(closes: list[float], period: int, ma_type: str) -> list[float | None]:
    """The MA indexed by bar, None where its window is not full yet.

    trend.moving_average_series returns only the completed windows, so it is
    shorter than `closes` and cannot be indexed by bar position. Front-padding
    with None keeps "no 20 SMA exists in the first 20 minutes of the session"
    legible instead of off-by-period.
    """
    series = trend_mod.moving_average_series(closes, period, ma_type)
    return [None] * (len(closes) - len(series)) + list(series)


def _rising(series: list[float | None], lookback: int) -> bool | None:
    """None -- not False -- when the series cannot reach back `lookback` bars.
    Same rule as trend._rising: "slope unknown" and "falling" are different
    answers, and only one of them is a reason to stay out."""
    if len(series) <= lookback:
        return None
    now, before = series[-1], series[-1 - lookback]
    if now is None or before is None:
        return None
    return now > before


def _ma_context(clean: list[tuple[int, dict]], config: dict) -> _MAContext:
    closes = [bar["close"] for _, bar in clean]
    trend_config = config["trend"]
    fast = _aligned_ma(closes, trend_config["fast_period"], trend_config["fast_type"])
    slow = _aligned_ma(closes, trend_config["slow_period"], trend_config["slow_type"])
    lookback = trend_config["slope_lookback"]
    fast_rising = _rising(fast, lookback)
    slow_rising = _rising(slow, lookback)
    # A missing 20 SMA does not disqualify strong momentum: in the first twenty
    # minutes it cannot exist, and that window is exactly where the 9 EMA is
    # the only support a trending name gives.
    strong_momentum = bool(
        fast_rising
        and fast[-1] is not None
        and (slow[-1] is None or fast[-1] > slow[-1])
    )
    return _MAContext(fast, slow, fast_rising, slow_rising, strong_momentum)


# --------------------------------------------------------------------------
# impulse
# --------------------------------------------------------------------------


def _impulse_run(
    clean: list[tuple[int, dict]], atr14: float | None, config: dict
) -> tuple[int, int] | None:
    """The impulse as positions within `clean` -- the form the pullback needs.

    Scanning ends oldest-first and lengths shortest-first means the last write
    wins twice over: the most recent end, and at that end the longest run. The
    longest run is the right one because its start bar is the low the whole
    move began from, which is the level the pullback must not lose.
    """
    if atr14 is None or atr14 <= 0:
        return None
    setups = config["setups"]
    threshold = setups["impulse_min_atr"] * atr14
    best: tuple[int, int] | None = None
    for end in range(len(clean)):
        for length in range(setups["impulse_min_bars"], setups["impulse_max_bars"] + 1):
            start = end - length + 1
            if start < 0:
                continue
            run = [bar for _, bar in clean[start : end + 1]]
            bullish = sum(1 for bar in run if bar["close"] > bar["open"])
            if bullish / len(run) < IMPULSE_MIN_BULLISH_FRACTION:
                continue
            if run[-1]["close"] - run[0]["open"] <= threshold:
                continue
            best = (start, end)
    return best


def _impulse_ending_at(
    clean: list[tuple[int, dict]], end: int, atr14: float, config: dict,
    *, min_start: int = 0,
) -> tuple[int, int] | None:
    """The longest qualifying thrust ENDING at `end` and beginning no earlier
    than `min_start` -- _impulse_run's predicate at one end position.

    The lifecycle needs "did a thrust complete on THIS bar", which is a question
    about one bar; _impulse_run answers "where is the most recent thrust", which
    is a question about the whole tape and cannot see an impulse being armed and
    later consumed. Same test, so the two can never disagree about what an
    impulse is.

    `min_start` is a bound on the SEARCH, not a filter on its answer, and the
    difference is the whole re-arm path: after a trigger the longest run at any
    later bar still reaches back across it, so rejecting that answer afterwards
    rejects every thrust forever. Constraining the search instead finds the
    longest one that is genuinely new.
    """
    setups = config["setups"]
    threshold = setups["impulse_min_atr"] * atr14
    best: tuple[int, int] | None = None
    for length in range(setups["impulse_min_bars"], setups["impulse_max_bars"] + 1):
        start = end - length + 1
        if start < 0 or start < min_start:
            continue
        run = [bar for _, bar in clean[start : end + 1]]
        bullish = sum(1 for bar in run if bar["close"] > bar["open"])
        if bullish / len(run) < IMPULSE_MIN_BULLISH_FRACTION:
            continue
        if run[-1]["close"] - run[0]["open"] <= threshold:
            continue
        best = (start, end)
    return best


def detect_impulse(
    bars: list[dict], atr14: float | None, config: dict
) -> tuple[int, int] | None:
    """(start, end) indices of the most recent qualifying thrust, else None."""
    clean = _clean_bars(bars)
    run = _impulse_run(clean, atr14, config)
    if run is None:
        return None
    return clean[run[0]][0], clean[run[1]][0]


# --------------------------------------------------------------------------
# setup 1 -- pullback to a moving average
# --------------------------------------------------------------------------


def _touches(bar: dict, ma: float | None, tolerance: float) -> bool:
    """The bar's range, widened by the tolerance, contains the MA.

    Stated as containment rather than |low - ma| so a bar that trades straight
    through the MA and closes back above it still counts -- that is the same
    event as a wick to it, and the distance form would miss it.
    """
    return ma is not None and bar["low"] - tolerance <= ma <= bar["high"] + tolerance


def _distance_to(bar: dict, ma: float | None) -> float | None:
    """Dollars from the bar's range to the MA; 0.0 when the range contains it."""
    if ma is None:
        return None
    if bar["low"] <= ma <= bar["high"]:
        return 0.0
    return min(abs(bar["low"] - ma), abs(bar["high"] - ma))


def _pullback_parts(
    clean: list[tuple[int, dict]], atr14: float | None, config: dict
) -> _PullbackParts | None:
    """Where the pullback lifecycle stands at the newest bar, or None.

    A forward replay of the session, not a look at the last bar. At each bar,
    in this order:

      1. if an impulse is ARMED and this bar resumes it -> TRIGGERED, and that
         impulse is CONSUMED. Trigger is tested BEFORE arming because the bar
         that ends a first pullback is usually a green expansion bar that also
         looks like the start of a fresh thrust; reading it as a new impulse
         would swallow the very trigger it is.
      2. otherwise, if a qualifying thrust ends here, ARM it -- but only if
         every bar of it postdates the last consuming trigger. That clause is
         the whole fix: without it the same advance is re-sold every few bars.
      3. if the retrace gives back the thrust's own low, the structure is void
         and the impulse is disarmed. Price that hands back the whole move is
         not pulling back within it.

    The MUST-HAVES are still exactly three -- a thrust, a retrace that held its
    origin, and a touch of one of the two averages -- and they still live only
    here. What changed is that they are now evaluated as a sequence in time
    rather than re-asserted against whatever the tape happens to still satisfy.
    """
    setups = config["setups"]
    if atr14 is None or atr14 <= 0 or len(clean) < 2:
        return None
    tolerance = setups["pullback_ma_tolerance_atr"] * atr14
    ma = _ma_context(clean, config)
    newest = len(clean) - 1

    armed: tuple[int, int] | None = None
    leg_low: float | None = None
    touch_position: int | None = None
    reference_ma = ""
    consumed_at: int | None = None
    # The snapshot of the setup consumed by the newest bar, if that is what
    # just happened. Kept separately because `armed` is cleared on consumption.
    fired: tuple[tuple[int, int], float, int, str] | None = None

    for index in range(len(clean)):
        bar = clean[index][1]
        if armed is not None and index > armed[1]:
            leg_low = bar["low"] if leg_low is None else min(leg_low, bar["low"])
            if leg_low < clean[armed[0]][1]["low"]:
                armed, leg_low, touch_position, reference_ma = None, None, None, ""
                continue
            if touch_position is None:
                for name, series in (("fast", ma.fast), ("slow", ma.slow)):
                    if _touches(bar, series[index], tolerance):
                        touch_position, reference_ma = index, name
                        break
            # A retrace bar plus the trigger, a touch strictly before the
            # trigger, and the trigger itself. A trigger bar that reaches down
            # to the average is not evidence the pullback ended, it IS the
            # pullback, which is why the touch may not land on this bar.
            if (
                index - armed[1] >= 2
                and touch_position is not None
                and touch_position < index
                and bar["close"] > clean[index - 1][1]["high"]
            ):
                if index == newest:
                    fired = (armed, leg_low, touch_position, reference_ma)
                consumed_at = index
                armed, leg_low, touch_position, reference_ma = None, None, None, ""
                continue

        # LOCK-AFTER-TOUCH, off by default. 73.9% of pullbacks that have already
        # touched their moving average are discarded here, because a later
        # overlapping impulse completes and re-arms the state machine -- and
        # 98.8% of those happen within ONE bar of the touch, on a bar that
        # 77% of the time has not even closed above the old impulse's high. The
        # impulse search is re-describing the same advance and the touch state
        # is collateral damage. Whether that loses tradeable setups is the
        # question this flag exists to answer; it removes EXACTLY this one reset
        # path and leaves every other invalidation untouched, so the comparison
        # is single-variable.
        if setups.get("lock_after_touch") and touch_position is not None:
            continue
        run = _impulse_ending_at(
            clean, index, atr14, config,
            min_start=0 if consumed_at is None else consumed_at + 1,
        )
        if run is not None:
            armed, leg_low, touch_position, reference_ma = run, None, None, ""

    if fired is not None:
        run, structure_low, touch, name = fired
        return _PullbackParts(
            run=run,
            leg=clean[run[1] + 1 : newest + 1],
            structure_low=structure_low,
            reference_ma=name,
            touch_position=touch,
            triggered=True,
            entry_position=newest,
        )
    # Still ARMED and already interacting with an average: a real structure the
    # board should show, with the level it has to clear. An impulse that has
    # not pulled back yet has no swing low, so it has no stop and no plan.
    if armed is not None and touch_position is not None and leg_low is not None:
        return _PullbackParts(
            run=armed,
            leg=clean[armed[1] + 1 : newest + 1],
            structure_low=leg_low,
            reference_ma=reference_ma,
            touch_position=touch_position,
            triggered=False,
            entry_position=newest,
        )
    return None


def detect_pullback(
    bars: list[dict], atr14: float | None, config: dict
) -> Setup | None:
    """Impulse -> retrace that holds a moving average -> a bar that takes out
    the prior bar's high on the close.

    All three legs are required. The trigger is what separates a setup from a
    stock that is merely resting on its 9 EMA: without it there is no evidence
    the pullback is over, and buying the touch is buying a falling knife.

    Unchanged contract: None unless the trigger has actually fired. The
    not-yet-triggered structure is a different answer with a different status,
    and `evaluate` is where the two are weighed against each other.
    """
    clean = _clean_bars(bars)
    parts = _pullback_parts(clean, atr14, config)
    if parts is None or not parts.triggered:
        return None
    return _pullback_setup(clean, parts, atr14, config)


def _pullback_setup(
    clean: list[tuple[int, dict]],
    parts: _PullbackParts,
    atr14: float,
    config: dict,
) -> Setup:
    score, notes = _score_pullback(clean, parts, atr14, config)
    return Setup(
        kind="PULLBACK",
        trigger_index=clean[parts.entry_position][0],
        structure_low=parts.structure_low,
        reference_ma=parts.reference_ma,
        triggered=parts.triggered,
        score=score,
        notes=notes,
    )


# --------------------------------------------------------------------------
# pullback quality (0-100 per component, weighted to 100)
# --------------------------------------------------------------------------


def _score_trend(ma: _MAContext) -> tuple[float, str]:
    """Three questions, none of which alone is an uptrend. Price above the 20
    SMA is not one either, which is why price is not among them: what matters
    for a continuation is that both averages are still going the right way and
    are stacked in the right order."""
    stacked = (
        None
        if ma.fast[-1] is None or ma.slow[-1] is None
        else ma.fast[-1] > ma.slow[-1]
    )
    checks = {
        "9EMA rising": ma.fast_rising,
        "20SMA rising": ma.slow_rising,
        "9EMA over 20SMA": stacked,
    }
    score = sum(_score_bool(value) for value in checks.values()) / len(checks)
    stated = ", ".join(
        f"{name}={'yes' if value else 'no' if value is not None else '?'}"
        for name, value in checks.items()
    )
    return score, f"trend {score:.0f}: {stated}"


def _score_impulse(
    clean: list[tuple[int, dict]], run: tuple[int, int], atr14: float, config: dict
) -> tuple[float, str]:
    setups = config["setups"]
    net = clean[run[1]][1]["close"] - clean[run[0]][1]["open"]
    size_atr = net / atr14
    score = _ramp(
        size_atr, full_at=setups["impulse_full_atr"], zero_at=setups["impulse_min_atr"]
    )
    return score, f"impulse {score:.0f}: {size_atr:.2f} ATR over {run[1] - run[0] + 1} bars"


def _score_depth(
    clean: list[tuple[int, dict]],
    parts: _PullbackParts,
    config: dict,
) -> tuple[float, str]:
    """How far back into the thrust the retrace came, as a fraction of it.

    Measured high-to-low across the impulse rather than close-to-open: the
    retrace is being compared against the range price actually covered, and a
    trader reading the same chart measures the same two extremes.
    """
    setups = config["setups"]
    impulse = [bar for _, bar in clean[_run_slice(parts.run)]]
    high = max(bar["high"] for bar in impulse)
    low = min(bar["low"] for bar in impulse)
    if high <= low:
        return NEUTRAL_ABSENT, "depth unmeasurable: impulse has no range"
    depth = (high - parts.structure_low) / (high - low)
    score = _band(
        depth, ideal=setups["pullback_ideal_depth"], zero=setups["pullback_zero_depth"]
    )
    return score, f"depth {score:.0f}: retraced {depth:.0%} of the impulse"


def _run_slice(run: tuple[int, int]) -> slice:
    return slice(run[0], run[1] + 1)


def _score_ma_confluence(
    clean: list[tuple[int, dict]],
    parts: _PullbackParts,
    ma: _MAContext,
    atr14: float,
    config: dict,
) -> tuple[float, str]:
    """How cleanly the retrace landed on a moving average, weighted by which
    average deserves the credit in this momentum regime.

    The best of the two weighted proximities wins rather than their average: a
    pullback holds ONE level, and a name that sat perfectly on the 9 EMA is not
    a worse setup for having stayed far above the 20 SMA.
    """
    tolerance = config["setups"]["pullback_ma_tolerance_atr"] * atr14
    weights = (
        STRONG_MOMENTUM_MA_WEIGHTS if ma.strong_momentum else WEAK_MOMENTUM_MA_WEIGHTS
    )
    bar = clean[parts.touch_position][1]
    best_score, best_note = 0.0, "no moving average within reach"
    for name, series in (("fast", ma.fast), ("slow", ma.slow)):
        distance = _distance_to(bar, series[parts.touch_position])
        if distance is None:
            continue
        # Zero at twice the touch tolerance: inside the tolerance the detector
        # already called it a touch, and the score is what separates a wick
        # that grazed the average from a bar that closed on it.
        proximity = _ramp(distance, full_at=0.0, zero_at=2.0 * tolerance)
        score = weights[name] * proximity
        if score > best_score:
            label = "9EMA" if name == "fast" else "20SMA"
            best_score = score
            best_note = (
                f"{label} held to {distance / atr14:.2f} ATR "
                f"(weight {weights[name]:.1f}, "
                f"{'strong' if ma.strong_momentum else 'weak'} momentum)"
            )
    return best_score, f"MA confluence {best_score:.0f}: {best_note}"


def _score_softness(
    clean: list[tuple[int, dict]],
    parts: _PullbackParts,
    atr14: float,
    config: dict,
) -> tuple[float, str]:
    """"Up hard, back soft" -- the part a human reads at a glance and a
    threshold chain cannot say at all. Three measurements, averaged: bodies
    shrank, volume dried up, and no single bar expanded into a breakdown.
    A missing volume field costs that one question, not the component."""
    setups = config["setups"]
    impulse = [bar for _, bar in clean[_run_slice(parts.run)]]
    # The trigger bar is excluded when present: it is supposed to be a big
    # green expansion bar, and scoring it as part of a soft retrace would
    # penalise exactly the bar that makes the setup work.
    retrace = [bar for _, bar in (parts.leg[:-1] if parts.triggered else parts.leg)]
    if not retrace:
        return NEUTRAL_ABSENT, "pullback quality unmeasurable: no retrace bar"

    checks: list[float] = []
    stated: list[str] = []

    impulse_body = _mean([abs(bar["close"] - bar["open"]) for bar in impulse])
    retrace_body = _mean([abs(bar["close"] - bar["open"]) for bar in retrace])
    if impulse_body:
        ratio = retrace_body / impulse_body
        checks.append(100.0 if ratio <= setups["soft_body_ratio"] else 0.0)
        stated.append(f"bodies {ratio:.0%} of the impulse's")
    else:
        checks.append(NEUTRAL_ABSENT)

    impulse_volume = _mean_of(impulse, "volume")
    retrace_volume = _mean_of(retrace, "volume")
    if impulse_volume and retrace_volume is not None:
        ratio = retrace_volume / impulse_volume
        checks.append(
            _ramp(ratio, full_at=VOLUME_FULL_CONTRACTION, zero_at=VOLUME_NO_CONTRACTION)
        )
        stated.append(f"volume {ratio:.0%} of the impulse's")
    else:
        checks.append(NEUTRAL_ABSENT)
        stated.append("volume unavailable")

    widest = max(bar["high"] - bar["low"] for bar in retrace) / atr14
    checks.append(100.0 if widest <= setups["max_bear_bar_atr"] else 0.0)
    stated.append(f"widest bar {widest:.2f} ATR")

    score = sum(checks) / len(checks)
    return score, f"pullback quality {score:.0f}: " + ", ".join(stated)


def _score_pullback(
    clean: list[tuple[int, dict]],
    parts: _PullbackParts,
    atr14: float,
    config: dict,
) -> tuple[float, tuple[str, ...]]:
    ma = _ma_context(clean, config)
    trend, trend_note = _score_trend(ma)
    impulse, impulse_note = _score_impulse(clean, parts.run, atr14, config)
    depth, depth_note = _score_depth(clean, parts, config)
    confluence, confluence_note = _score_ma_confluence(clean, parts, ma, atr14, config)
    softness, softness_note = _score_softness(clean, parts, atr14, config)
    components = {
        "trend": trend,
        "impulse": impulse,
        "depth": depth,
        "ma_confluence": confluence,
        "softness": softness,
    }
    score = _weighted(components, config["setups"]["weights"]["pullback"])
    return score, (trend_note, impulse_note, depth_note, confluence_note, softness_note)


# --------------------------------------------------------------------------
# setup 2 -- tight base breakout
# --------------------------------------------------------------------------


def detect_tight_base(
    bars: list[dict], atr14: float | None, config: dict
) -> Setup | None:
    """The `base_bars` bars BEFORE the newest one hold a range no taller than
    base_max_range_atr x ATR14, and the newest bar closes above that range.

    The base deliberately excludes the breakout bar: were it included, its own
    high would be the base high and "closes above the base high" could never be
    true, since a close never exceeds its own bar's high.
    """
    setups = config["setups"]
    clean = _clean_bars(bars)
    base_bars = setups["base_bars"]
    if atr14 is None or atr14 <= 0 or len(clean) < base_bars + 1:
        return None

    base = clean[-base_bars - 1 : -1]
    base_high = max(bar["high"] for _, bar in base)
    base_low = min(bar["low"] for _, bar in base)
    if base_high - base_low > setups["base_max_range_atr"] * atr14:
        return None
    trigger_index, trigger = clean[-1]
    if trigger["close"] <= base_high:
        return None
    score, notes = _score_base(clean, base, clean[: -base_bars - 1], atr14, config)
    return Setup(
        kind="TIGHT_BASE_BREAKOUT",
        trigger_index=trigger_index,
        structure_low=base_low,
        reference_ma="",
        triggered=True,
        score=score,
        notes=notes,
    )


def _forming_base(
    clean: list[tuple[int, dict]], atr14: float | None, config: dict
) -> Setup | None:
    """The same compression, one bar earlier: the newest `base_bars` bars are
    tight and nothing has broken out of them yet.

    The must-have is that the 9 EMA EXISTS -- not that it is rising. A tape too
    short to carry the fast average is a tape on which "is this a continuation"
    has no answer, and a flat six-bar range on such a tape is chop, not a base.
    Whether the average is rising is a scored question, because a base whose
    9 EMA has gone flat is a weaker base, not a different chart.
    """
    setups = config["setups"]
    base_bars = setups["base_bars"]
    if atr14 is None or atr14 <= 0 or len(clean) < base_bars:
        return None
    ma = _ma_context(clean, config)
    if ma.fast[-1] is None:
        return None

    base = clean[-base_bars:]
    base_high = max(bar["high"] for _, bar in base)
    base_low = min(bar["low"] for _, bar in base)
    if base_high - base_low > setups["base_max_range_atr"] * atr14:
        return None
    score, notes = _score_base(clean, base, clean[:-base_bars], atr14, config)
    # The entry is the base high, so trigger_index points at the bar that owns
    # it -- `entry = bars[trigger_index]["high"]` then reads the level to clear
    # rather than whatever the newest bar happened to print.
    highest = max(base, key=lambda item: item[1]["high"])
    return Setup(
        kind="TIGHT_BASE_BREAKOUT",
        trigger_index=highest[0],
        structure_low=base_low,
        reference_ma="",
        triggered=False,
        score=score,
        notes=notes,
    )


def _score_base(
    clean: list[tuple[int, dict]],
    base: list[tuple[int, dict]],
    prior: list[tuple[int, dict]],
    atr14: float,
    config: dict,
) -> tuple[float, tuple[str, ...]]:
    """Compression is necessary but nowhere near sufficient. A six-bar range is
    a base only where a move went to rest; the same six bars after nothing are
    a dead patch of tape, which is what `prior_advance` separates."""
    setups = config["setups"]
    ma = _ma_context(clean, config)
    trend, trend_note = _score_trend(ma)

    base_bar_list = [bar for _, bar in base]
    high = max(bar["high"] for bar in base_bar_list)
    low = min(bar["low"] for bar in base_bar_list)
    range_atr = (high - low) / atr14
    compression = _ramp(
        range_atr,
        full_at=setups["base_full_compression_atr"],
        zero_at=setups["base_max_range_atr"],
    )
    compression_note = f"compression {compression:.0f}: base spans {range_atr:.2f} ATR"

    prior_bars = [bar for _, bar in prior]
    if prior_bars:
        advance = (high - min(bar["low"] for bar in prior_bars)) / atr14
        prior_advance = _ramp(
            advance, full_at=setups["base_prior_advance_atr"], zero_at=0.0
        )
        advance_note = f"prior advance {prior_advance:.0f}: {advance:.2f} ATR into the base"
    else:
        prior_advance = NEUTRAL_ABSENT
        advance_note = "prior advance unknown: no bars before the base"

    base_volume = _mean_of(base_bar_list, "volume")
    prior_volume = _mean_of(prior_bars, "volume")
    if base_volume is not None and prior_volume:
        ratio = base_volume / prior_volume
        volume = _ramp(
            ratio, full_at=VOLUME_FULL_CONTRACTION, zero_at=VOLUME_NO_CONTRACTION
        )
        volume_note = f"volume {volume:.0f}: base at {ratio:.0%} of prior volume"
    else:
        volume = NEUTRAL_ABSENT
        volume_note = "volume contraction unmeasurable"

    if high > low:
        location = 100.0 * (base_bar_list[-1]["close"] - low) / (high - low)
        location_note = (
            f"close location {location:.0f}: last base close {location:.0f}% up the range"
        )
    else:
        location = NEUTRAL_ABSENT
        location_note = "close location unmeasurable: base has no range"

    components = {
        "trend": trend,
        "prior_advance": prior_advance,
        "compression": compression,
        "volume_contraction": volume,
        "close_location": location,
    }
    score = _weighted(components, setups["weights"]["tight_base"])
    return score, (trend_note, advance_note, compression_note, volume_note, location_note)


# --------------------------------------------------------------------------
# sizing and the room test
# --------------------------------------------------------------------------


def build_trade_plan(
    symbol: str,
    setup: Setup,
    bars: list[dict],
    atr14: float | None,
    next_resistance: float | None,
    config: dict,
) -> TradePlan:
    """Entry, technical stop, size, and the room-to-resistance verdict.

    The stop hangs off the structure the setup just built, never off a fixed
    percentage: the point of waiting for the structure is that it tells you
    where the idea is wrong. Everything else follows from the resulting
    risk-per-share -- size, targets, and whether the next resistance leaves
    enough room to be worth taking. A valid structure with 1.2R of headroom is
    a PASS, and that verdict is the whole reason this function exists.

    An untriggered setup gets the SAME arithmetic: the plan a WATCH row shows
    is the plan the trader would take if the trigger fires, and computing it
    only after the fact is how a setup gets chased. It is never `tradeable` --
    nothing has happened yet -- and its entry is stated as the level to clear.

    `reasons` is never empty: a plan the board displays without a stated
    numeric verdict is a plan the trader has to re-derive by eye.
    """
    risk = config["risk"]
    setups = config["setups"]
    budget = risk["risk_dollars"]
    min_r = risk["min_r_multiple"]

    entry = bars[setup.trigger_index]["high"]
    # A missing ATR costs the buffer, not the plan: the stop then sits exactly
    # on the structure low, which is tighter rather than looser.
    stop = setup.structure_low - setups["stop_buffer_atr"] * (atr14 or 0.0)
    risk_per_share = entry - stop
    target_2r = entry + 2.0 * risk_per_share
    target_3r = entry + 3.0 * risk_per_share

    if risk_per_share <= 0:
        shares = 0
        room_r = None
        tradeable = False
        reasons = (
            f"risk_per_share {risk_per_share:.4f} is not positive "
            f"(entry {entry:.2f}, stop {stop:.2f}); no size computable",
        )
    else:
        shares = floor(budget / risk_per_share + SHARE_FLOOR_EPSILON)
        room_r = (
            None if next_resistance is None else (next_resistance - entry) / risk_per_share
        )
        stated: list[str] = []
        if shares == 0:
            stated.append(
                f"stop is {risk_per_share:.4f}/share, wider than the whole "
                f"${budget:.2f} risk budget -> 0 shares"
            )
        if room_r is None:
            stated.append(
                "no next resistance known: room treated as unbounded, NOT verified"
            )
        elif room_r < min_r:
            stated.append(
                f"room to resistance {next_resistance:.2f} is {room_r:.2f}R, "
                f"below the {min_r:.1f}R minimum"
            )
        else:
            stated.append(
                f"room to resistance {next_resistance:.2f} is {room_r:.2f}R, "
                f"clears the {min_r:.1f}R minimum"
            )
        # BUG C -- unknown room used to PASS the 2R gate as "unbounded", which
        # inverted the rule it was supposed to enforce: the strategy requires
        # PROVEN room of at least min_r, and "we could not find a level" is not
        # proof of open sky. 11.7% of the 2025 population reached READY this
        # way. Unknown room is now a PASS with its reason stated.
        room_known = room_r is not None
        # BUG B -- a technical stop is a setup invalidation. When invalidation
        # lands inside the noise the entry timeframe prints every bar, the
        # setup should be passed on, NOT given an invented wider stop: $35 over
        # a $0.004 risk is 8,750 shares and a routine wiggle becomes hundreds of
        # R. 2.4% of the 2025 population sat under this floor, and 26 events
        # exceeded +20R purely from the divided-by-nothing arithmetic.
        stop_atr = risk_per_share / atr14 if atr14 else None
        stop_too_tight = stop_atr is not None and stop_atr < risk["min_stop_atr"]
        if not room_known:
            stated.append(
                "room to the next resistance is UNKNOWN -- not treated as "
                "unbounded; the 2R rule requires a measured level"
            )
        if stop_too_tight:
            stated.append(
                f"stop is {stop_atr:.2f} x ATR, inside the {risk['min_stop_atr']} ATR "
                f"noise floor -- invalidation this tight is not a stop"
            )
        tradeable = (
            setup.triggered
            and shares > 0
            and room_known
            and room_r >= min_r
            and not stop_too_tight
        )
        if tradeable:
            stated.append(
                f"{shares} shares x {risk_per_share:.4f}/share risk "
                f"= ${shares * risk_per_share:.2f} at risk"
            )
        reasons = tuple(stated)

    if setup.triggered:
        status = STATUS_READY if tradeable else STATUS_PASS
        headline = ()
    else:
        status = (
            STATUS_WATCH if setup.score >= setups["watch_score"] else STATUS_FORMING
        )
        headline = (
            f"{status}: structure only, no trigger yet -- "
            f"needs a close above {entry:.2f}",
        )

    return TradePlan(
        symbol=symbol,
        setup=setup.kind,
        entry=entry,
        stop=stop,
        risk_per_share=risk_per_share,
        shares=shares,
        target_2r=target_2r,
        target_3r=target_3r,
        next_resistance=next_resistance,
        room_r=room_r,
        tradeable=tradeable,
        status=status,
        score=setup.score,
        reasons=headline + reasons + setup.notes,
    )


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------


def _candidates(
    bars: list[dict], atr14: float | None, config: dict
) -> list[Setup]:
    """Every structure the tape currently holds, triggered ones first.

    Order within each half is pullback before base, which is the tiebreak on
    equal scores: a pullback into a rising average is the primary structure and
    the base breakout is the secondary one.
    """
    clean = _clean_bars(bars)
    parts = _pullback_parts(clean, atr14, config)
    pullback = (
        _pullback_setup(clean, parts, atr14, config)
        if parts is not None and atr14
        else None
    )
    base = detect_tight_base(bars, atr14, config) or _forming_base(clean, atr14, config)
    found = [setup for setup in (pullback, base) if setup is not None]
    return [s for s in found if s.triggered] + [s for s in found if not s.triggered]


def evaluate(
    symbol: str,
    bars: list[dict],
    atr14: float | None,
    next_resistance: float | None,
    config: dict,
) -> TradePlan | None:
    """One plan, or None when the tape holds nothing worth a row.

    A triggered structure is ALWAYS returned, at any score -- that is today's
    behaviour and the score is not yet evidenced enough to suppress a trade.
    An untriggered one is returned only above `forming_score`, because those
    rows are new and a board that lists every flat six bars is a board nobody
    reads.

    None is the normal answer for most symbols on most minutes, and a plan with
    tradeable=False is a real answer the board shows with its reason. Neither
    is a failure -- inventing a setup to have something to return is.
    """
    candidates = _candidates(bars, atr14, config)
    if not candidates:
        return None
    triggered = [setup for setup in candidates if setup.triggered]
    pool = triggered or [
        setup
        for setup in candidates
        if setup.score >= config["setups"]["forming_score"]
    ]
    if not pool:
        return None
    setup = max(pool, key=lambda candidate: candidate.score)
    return build_trade_plan(symbol, setup, bars, atr14, next_resistance, config)


# ==========================================================================
# VIDEO_FIRST_PULLBACK -- an independent arm. Everything above is CONTROL.
# ==========================================================================
#
# This is not a retune of `detect_pullback`. It is a second reading of the same
# chart, written from the course text rather than from this module's history,
# so the two can be run side by side and the difference attributed to SEMANTICS
# instead of to a threshold. Nothing above this line calls anything below it.
#
# What the course actually asks for (§11.2, "Long buy setup"):
#
#     已有 clear move up
#     回调 40-60% 较理想，不能 100% 深回调
#     Pullback 到 rising 20 MA 或 minor support
#     出现 narrow bar / doji / bottoming tail
#     Entry 在 entry bar high 上方
#     Stop 在 pullback low 下方
#
# Six clauses. CURRENT implements roughly two of them. The six differences, in
# the order the course states them:
#
#   1. TREND IS STRUCTURAL, NOT SCORED. CURRENT lets `_score_trend` price a
#      falling 20 SMA at 0 and carry on; §11.1 makes "Established uptrend" the
#      thing that separates buying a dip from catching a knife. Here it is a
#      must-have. §5.1's invalid cases are honoured too: a FLAT average is not
#      an uptrend. "Slow MA does not exist yet" stays a third answer -- in the
#      first twenty minutes it cannot exist (§5.3: strong names ride the 9 EMA
#      there), and refusing those is not the same rule as refusing a downtrend.
#
#   2. THE IMPULSE MUST HAVE GONE ONE WAY. CURRENT's test is 60% green bars and
#      +0.5 ATR net, which chop with an up-bias satisfies. "Clear move up" adds
#      the free structural half: the run's lowest low is its FIRST bar's and its
#      highest close is its LAST bar's. A thrust starts at the bottom and ends
#      at the top; a wander does not.
#
#   3. FIRST MEANS FIRST. CURRENT re-arms after the MA touch -- a later
#      overlapping impulse redescribes the same advance and erases the pullback
#      that already happened (73.9% of touched pullbacks, per the comment on
#      `_pullback_parts`, 98.8% within one bar). Here the structure LOCKS at the
#      touch and only invalidation or consumption releases it, and a new impulse
#      must be built entirely from bars after the consuming one.
#
#   4. DEPTH IS PART OF THE STRUCTURE. CURRENT invalidates only below the
#      impulse origin -- a 95% retrace is a valid setup with a low depth score.
#      §11.2 says 40-60%, and its 深入解读 says past ~80% the buyer has lost
#      control. So the band is a gate: too deep INVALIDATES, too shallow is
#      simply not yet the setup.
#
#   5. A TOUCH IS NOT A HOLD. §5.1 lists 单靠触碰 20 MA 入场 -- entering on an
#      MA touch alone -- as an INVALID use of the average, which is exactly what
#      CURRENT's `_touches` is. Here contact must be followed by the pullback
#      holding above the average and closing back over it.
#
#   6. THE ENTRY BAR IS THE ENTRY. CURRENT waits for `close > prior high` and
#      then buys above THAT bar's high -- the breakout of a breakout, two bars
#      and often multiple ATR above the structure it hangs off. §11.2/§6.5 put
#      the buy stop directly above the small bar at the bottom of the pullback,
#      and §11.3 says why: that is the entire source of the tight stop the R:R
#      is built on. `entry_extension_atr` is kept so the gap between the two
#      readings is measurable rather than argued about.
#
# NOT IMPLEMENTED, deliberately: §12.5's "do not take the first continuation
# pullback after a climactic move". It is a real course rule and it bears
# directly on A+ quality, but every way to say "climactic" needs an extension
# or acceleration threshold the course does not give a number for, and inventing
# one here would be the fitting this arm exists to avoid. Upgrade path: register
# it separately with its own frozen constant.
#
# FORBIDDEN here, and absent: room_r, next resistance, rps, predicted R, the
# 0-100 score, q80, DV20, liquidity, capacity, any historical outcome. This
# function answers "is this a first pullback" and nothing else. Sizing, room and
# execution feasibility are other layers and stay there.

VIDEO_KIND = "VIDEO_FIRST_PULLBACK"


@dataclass(frozen=True)
class VideoSetup:
    """One first pullback, with every measurement it was judged on.

    Diagnostics are carried rather than recomputed by the caller: a depth or a
    body ratio derived a second time downstream is a second definition, and the
    whole point of the arm is that its verdict can be audited against the
    numbers it actually used.
    """
    impulse_start_index: int   # indices into the ORIGINAL bars list throughout
    impulse_end_index: int
    pullback_start_index: int
    touch_index: int
    entry_bar_index: int
    trigger_price: float       # entry bar's high -- where the BUY STOP rests
    structure_low: float       # the pullback low; the stop hangs below it
    # §11.2 "Stop 在 pullback low 下方", plus this module's existing buffer.
    # A FIELD, not a helper a caller may or may not call: entry and stop come
    # from the same structure in the course, so a setup that hands out an entry
    # without the stop it was defined against is an invitation to pair it with
    # some other level. Nothing here consults a support scan, room, rps or the
    # D gate -- a stop chosen by "which nearby level gives the tightest risk"
    # answers a different question from "where is this pullback wrong", and on
    # this geometry it routinely lands INSIDE the pullback it is meant to sit
    # under. Execution may still refuse the trade for being too tight; it may
    # not move this number.
    structural_stop: float
    reference_ma: str          # "fast" (9 EMA) | "slow" (20 SMA)
    trend_valid: bool
    fast_ma_rising: bool | None
    slow_ma_rising: bool | None
    ma_stacked: bool | None
    impulse_atr: float
    pullback_depth: float
    impulse_body_mean: float
    pullback_body_mean: float
    body_ratio: float
    impulse_volume_mean: float | None
    pullback_volume_mean: float | None
    volume_ratio: float | None
    largest_bear_bar_atr: float
    entry_bar_type: str
    entry_extension_atr: float  # (trigger_price - structure_low) / ATR
    setup_ordinal: int          # 1 = this tape's first VIDEO setup
    impulse_id: int             # 1 = this tape's first qualifying thrust
    pullback_id: int            # always 1 -- see the lock. Kept explicit so a
                                # future arm that admits #2 is a visible change.
    reasons: tuple[str, ...]
    kind: str = VIDEO_KIND


def _video_bars(bars: list[dict]) -> list[tuple[int, dict]]:
    """Completed bars with a full OHLC, paired with their original index.

    `complete: False` is dropped, not merely deprioritised. A forming bar's high
    is not its high, and a buy stop placed above it is placed above a number
    that has not finished happening -- which is the one way this detector could
    manufacture a fill that the tape never offered.
    """
    return [
        (index, bar)
        for index, bar in enumerate(bars)
        if bar.get("complete") is not False
        and all(bar.get(field) is not None for field in OHLC_FIELDS)
    ]


def _rising_at(series: list[float | None], index: int, lookback: int) -> bool | None:
    """`_rising`, but at an arbitrary bar instead of the newest one.

    The state machine judges the trend where the setup happens, not where the
    tape currently ends -- otherwise a pullback that formed under a rising
    average is retroactively rejected by what the average did afterwards, which
    is a look-ahead wearing a filter's clothes.
    """
    before = index - lookback
    if before < 0 or index >= len(series):
        return None
    now, then = series[index], series[before]
    if now is None or then is None:
        return None
    return now > then


def _video_trend_ok(ma: _MAContext, index: int, lookback: int) -> tuple[bool, dict]:
    """§5.1 / §11.1: is there an established uptrend AT this bar.

    Three questions, and the answer to a missing 20 SMA is not `False`. The
    first twenty minutes of a session cannot carry it, and §5.3 is explicit that
    that window is where a strong name rides the 9 EMA alone. What is refused is
    a slow average that is measurably going the wrong way -- and a FLAT one,
    since §5.1 lists 20 MA 扁平 among the invalid cases and `> ` makes flat and
    falling the same answer.
    """
    fast_rising = _rising_at(ma.fast, index, lookback)
    slow_rising = _rising_at(ma.slow, index, lookback)
    fast, slow = ma.fast[index], ma.slow[index]
    stacked = None if fast is None or slow is None else fast > slow
    ok = bool(
        fast_rising                              # never optional: no 9 EMA, no read
        and slow_rising is not False             # unknown is allowed, falling is not
        and stacked is not False
    )
    return ok, {
        "fast_ma_rising": fast_rising,
        "slow_ma_rising": slow_rising,
        "ma_stacked": stacked,
    }


def _video_impulse_at(
    clean: list[tuple[int, dict]], end: int, atr14: float, config: dict,
    *, min_start: int,
) -> tuple[int, int] | None:
    """The SHORTEST "clear move up" ending at `end`, starting no earlier than
    `min_start`, or None.

    Same scale as CURRENT -- same bar counts, same ATR threshold, same bullish
    fraction -- plus two structural clauses that separate a thrust from an
    up-drifting wander, and neither needs a new number:

        the run's lowest low is its FIRST bar's
        the run's highest close is its LAST bar's

    A move that went one way begins at its own bottom and ends at its own top.
    Chop that happens to net positive almost never does both.

    SHORTEST, where CURRENT takes the longest, and this is a semantic change
    rather than a preference. CURRENT's comment argues the longest run's start
    is "the low the whole move began from" -- but the longest run is also free
    to reach back across the quiet drift BEFORE the thrust and swallow it. A
    window of six sleepy bars plus one expansion bar passes every test above,
    and then the "impulse" the retrace is measured against is six sevenths
    not-the-impulse: its mean body and mean range collapse toward the drift, so
    "back soft" is judged against bars that were never hard. The shortest
    qualifying run is the minimal set of bars that actually produced the
    displacement, which is what 已有 clear move up names.

    This costs nothing at the far end, because the advance's high is tracked
    forward by the caller: a thrust that keeps going still has its whole extent
    measured, it just no longer gets its origin dragged backwards into the calm.
    """
    setups = config["setups"]
    threshold = setups["impulse_min_atr"] * atr14
    for length in range(setups["impulse_min_bars"], setups["impulse_max_bars"] + 1):
        start = end - length + 1
        if start < 0 or start < min_start:
            continue
        run = [bar for _, bar in clean[start : end + 1]]
        bullish = sum(1 for bar in run if bar["close"] > bar["open"])
        if bullish / len(run) < IMPULSE_MIN_BULLISH_FRACTION:
            continue
        if run[-1]["close"] - run[0]["open"] <= threshold:
            continue
        if run[0]["low"] > min(bar["low"] for bar in run):
            continue
        if run[-1]["close"] < max(bar["close"] for bar in run):
            continue
        return (start, end)
    return None


def _video_entry_bar_type(
    bar: dict, prior: dict | None, impulse_mean_range: float, video: dict
) -> str | None:
    """Which §3.4 entry bar this is, or None when it is not one.

    Order is by how much the bar tells you, not by convenience. A bottoming tail
    outranks a doji because it is 经过实战检验 -- sellers actually pushed price
    down and buyers took it back, where a doji only says nobody won. A plain
    green bar that merely closed up is last, and only counts when it closed in
    the top half of its own range off the prior bar's close: otherwise "price
    went up a bit" would be an entry bar, and then every bar is.
    """
    span = bar["high"] - bar["low"]
    if span <= 0:
        return "DOJI"                      # no range at all is the deepest rest
    body = abs(bar["close"] - bar["open"])
    lower = min(bar["open"], bar["close"]) - bar["low"]
    upper = bar["high"] - max(bar["open"], bar["close"])
    if lower > 0 and lower >= body and lower >= upper:
        return "BOTTOMING_TAIL"
    if body <= video["doji_body_fraction"] * span:
        return "DOJI"
    if body <= video["resting_body_fraction"] * span:
        return "RESTING_BAR"
    if span <= video["narrow_range_fraction"] * impulse_mean_range:
        return "NARROW_BAR"
    if (
        bar["close"] > bar["open"]
        and prior is not None
        and bar["close"] > prior["close"]
        and bar["close"] - bar["low"] >= 0.5 * span
    ):
        return "BULLISH_REVERSAL_BAR"
    return None


def _video_measure(
    clean: list[tuple[int, dict]],
    advance: tuple[int, int],
    retrace: list[dict],
    atr14: float,
) -> dict:
    """The "up hard, back soft" numbers (§8), measured once and carried.

    `advance` is the impulse's ORIGIN bar through the advance's HIGH bar, not
    the run that happened to arm the state machine. A thrust qualifies the
    moment it clears +0.5 ATR and then frequently keeps going for several more
    bars; comparing the retrace against only the bars up to the arming bar
    compares it against the first, weakest half of the move it is retracing.

    The entry bar is INSIDE `retrace` on purpose: it is a small resting bar by
    construction, so including it can only make the softness reading more
    conservative, and excluding it would mean the ratio described a different
    set of bars than the one the setup is made of.
    """
    impulse = [bar for _, bar in clean[_run_slice(advance)]]
    impulse_body = _mean([abs(bar["close"] - bar["open"]) for bar in impulse]) or 0.0
    retrace_body = _mean([abs(bar["close"] - bar["open"]) for bar in retrace]) or 0.0
    impulse_volume = mean_field(impulse, "volume")
    retrace_volume = mean_field(retrace, "volume")
    return {
        "impulse_body_mean": impulse_body,
        "pullback_body_mean": retrace_body,
        # An impulse with no bodies at all is not one -- the caller has already
        # required +0.5 ATR of net displacement -- so the guard is arithmetic
        # hygiene, not a case that reaches here.
        "body_ratio": retrace_body / impulse_body if impulse_body else float("inf"),
        "impulse_volume_mean": impulse_volume,
        "pullback_volume_mean": retrace_volume,
        "volume_ratio": (
            retrace_volume / impulse_volume
            if impulse_volume and retrace_volume is not None
            else None
        ),
        "largest_bear_bar_atr": max(
            (bar["high"] - bar["low"]) / atr14 for bar in retrace
        ),
    }


def detect_video_first_pullbacks(
    bars: list[dict], atr14: float | None, config: dict
) -> list[VideoSetup]:
    """Every VIDEO first pullback this tape produced, oldest first.

    A forward replay, like `_pullback_parts`, but the state machine is the point
    rather than a repair to it:

        SEEKING  -- a "clear move up" ending here, built only from bars after
                    the last consumed setup, ARMS a new impulse.
        ARMED    -- the retrace, measured off the advance's running HIGH. A new
                    high before any average is touched is just the move still
                    going, so the peak moves up with it. Contact with a RISING
                    average LOCKS the structure.
        LOCKED   -- no impulse may re-arm and the peak may no longer move. The
                    only three exits are invalidation, an entry bar, and a new
                    high -- which means this first pullback ended by continuing
                    instead of by offering an entry. That is a MISS, and what
                    follows it is pullback #2 (§9), so the machine disarms and
                    demands a genuinely new thrust rather than quietly selling
                    the same advance again.
        CONSUMED -- the setup is emitted. The next impulse must be built
                    entirely from bars after this one.

    The LOCKED state is the clause CURRENT is missing. There, an overlapping
    thrust re-describes the advance and erases a pullback that had already
    touched its average -- 73.9% of touched pullbacks, 98.8% of them within one
    bar, and 77% on a bar that had not even closed above the old impulse's high.
    Here nothing between the touch and the exit can reach the impulse search.

    Returns a list because a session has several of these and the ordinal is
    load-bearing (§9): #1 off a fresh advance and #3 off a tiring one are not
    the same trade, and a caller that wants only the first can take [:1].
    """
    setups = config["setups"]
    video = setups["video"]
    clean = _video_bars(bars)
    if atr14 is None or atr14 <= 0 or len(clean) < 2:
        return []
    tolerance = setups["pullback_ma_tolerance_atr"] * atr14
    depth_min, depth_max = video["depth_band"]
    lookback = config["trend"]["slope_lookback"]
    ma = _ma_context(clean, config)

    found: list[VideoSetup] = []
    armed: tuple[int, int] | None = None
    peak: float = 0.0
    peak_index: int = 0
    leg_low: float | None = None
    touch: int | None = None
    reference = ""
    resume_from = 0
    impulses = 0

    for index in range(len(clean)):
        bar = clean[index][1]

        if armed is not None and index > armed[1]:
            if bar["high"] > peak:
                if touch is not None:
                    # The pullback held its average and then simply carried on
                    # up without ever printing an entry bar. The trade was
                    # missed; the next dip is #2 off this advance and §9 says
                    # that is not the same setup. Disarm and demand a new one.
                    armed, leg_low, touch, reference = None, None, None, ""
                    resume_from = index + 1
                    continue
                # Still ARMED and unpulled-back: the thrust is extending, so the
                # high the retrace will be measured from moves with it. Anything
                # measured off the stale impulse high would call a shallow dip
                # off a much higher price a deep retracement.
                peak, peak_index, leg_low = bar["high"], index, None
                continue

            leg_low = bar["low"] if leg_low is None else min(leg_low, bar["low"])
            origin = clean[armed[0]][1]["low"]
            span = peak - origin
            depth = (peak - leg_low) / span if span > 0 else 1.0
            # §11.2: 不能 100% 深回调. Past the band's far edge the move is not
            # resting, and the 深入解读 says why -- the buyer has stopped being
            # in charge. That is a dead structure, not a low-scoring one.
            if span <= 0 or leg_low < origin or depth > depth_max:
                armed, leg_low, touch, reference = None, None, None, ""
                continue

            if touch is None:
                # §5.3: in a strong trend price rides the 9 EMA and never
                # reaches the 20 SMA, so the fast average is tried first. The
                # average must itself be RISING -- §5.1 rules out a flat one,
                # and a falling average is support for nobody.
                for name, series in (("fast", ma.fast), ("slow", ma.slow)):
                    if _rising_at(series, index, lookback) and _touches(
                        bar, series[index], tolerance
                    ):
                        touch, reference = index, name
                        break

            if touch is None:
                continue
            # LOCKED from here to the bottom of the loop: no `continue` below
            # reaches the impulse search, which is what stops an overlapping
            # thrust from redescribing this advance and erasing the pullback.
            series = ma.fast if reference == "fast" else ma.slow
            level = series[index]
            trend_ok, slopes = _video_trend_ok(ma, index, lookback)
            # The retrace runs from the bar after the advance's high, not from
            # the bar after the impulse -- when the thrust extended, the bars in
            # between are more of the move up, and counting them as "back soft"
            # would score the impulse's own expansion as a quiet pullback.
            retrace = [b for _, b in clean[peak_index + 1 : index + 1]]
            # The advance is origin -> high, which is the leg a trader draws the
            # 40-60% off and the leg §11.3 means by "the move's own bars".
            advance = (armed[0], peak_index)
            measured = _video_measure(clean, advance, retrace, atr14)
            mean_range = _mean(
                [b["high"] - b["low"] for _, b in clean[_run_slice(advance)]]
            ) or 0.0
            kind = _video_entry_bar_type(
                bar, clean[index - 1][1] if index else None, mean_range, video
            )
            entry_ok = (
                trend_ok
                and level is not None
                # §5.1: 单靠触碰 20 MA 入场 is invalid. The pullback must have
                # HELD -- stayed above the average within tolerance rather than
                # slicing through it -- and this bar must close back over it.
                # "Came near the average" and "the average stopped it" are
                # different events and only the second is support.
                and leg_low >= level - tolerance
                and bar["close"] >= level
                and depth >= depth_min
                and kind is not None
                and bar["high"] - bar["low"] <= mean_range
                and measured["body_ratio"] < video["max_body_ratio"]
                and measured["largest_bear_bar_atr"] <= setups["max_bear_bar_atr"]
            )
            if not entry_ok:
                continue

            # The advance's own extent, which is the denominator `depth` is a
            # fraction of -- stating it as anything else would let the two
            # numbers describe different moves.
            net = span
            found.append(VideoSetup(
                impulse_start_index=clean[armed[0]][0],
                impulse_end_index=clean[peak_index][0],
                pullback_start_index=clean[peak_index + 1][0],
                touch_index=clean[touch][0],
                entry_bar_index=clean[index][0],
                trigger_price=bar["high"],
                structure_low=leg_low,
                structural_stop=leg_low - setups["stop_buffer_atr"] * atr14,
                reference_ma=reference,
                trend_valid=trend_ok,
                impulse_atr=net / atr14,
                pullback_depth=depth,
                entry_bar_type=kind,
                entry_extension_atr=(bar["high"] - leg_low) / atr14,
                setup_ordinal=len(found) + 1,
                impulse_id=impulses,
                pullback_id=1,
                reasons=(
                    f"trend: 9EMA rising={slopes['fast_ma_rising']}, "
                    f"20SMA rising={slopes['slow_ma_rising']}, "
                    f"stacked={slopes['ma_stacked']}",
                    f"impulse: {net / atr14:.2f} ATR over "
                    f"{peak_index - armed[0] + 1} bars, one-way",
                    f"pullback: retraced {depth:.0%} of the thrust, "
                    f"held the {'9EMA' if reference == 'fast' else '20SMA'} "
                    f"and closed back above it",
                    f"softness: bodies {measured['body_ratio']:.0%} of the "
                    f"impulse's, widest retrace bar "
                    f"{measured['largest_bear_bar_atr']:.2f} ATR",
                    f"entry bar: {kind}, buy stop {bar['high']:.2f} "
                    f"({(bar['high'] - leg_low) / atr14:.2f} ATR above the "
                    f"pullback low {leg_low:.2f})",
                ),
                **slopes,
                **measured,
            ))
            armed, leg_low, touch, reference = None, None, None, ""
            resume_from = index + 1
            continue

        run = _video_impulse_at(
            clean, index, atr14, config, min_start=resume_from
        )
        if run is not None:
            impulses += 1
            armed, leg_low, touch, reference = run, None, None, ""
            peak = max(b["high"] for _, b in clean[_run_slice(run)])
            peak_index = max(
                range(run[0], run[1] + 1), key=lambda i: clean[i][1]["high"]
            )

    return found


def detect_video_pullback(
    bars: list[dict], atr14: float | None, config: dict
) -> VideoSetup | None:
    """The setup whose ENTRY BAR is the newest completed bar, or None.

    The live-board question, and the mirror of `detect_pullback`'s contract --
    except that what it returns is a resting order to place above a bar that has
    just closed, not a breakout that already happened. Note the asymmetry that
    follows from §6: this can be non-None on a bar where CURRENT is None, and
    vice versa, because the two are pointing at different bars.
    """
    clean = _video_bars(bars)
    if not clean:
        return None
    newest = clean[-1][0]
    found = detect_video_first_pullbacks(bars, atr14, config)
    return next((s for s in found if s.entry_bar_index == newest), None)


# ===========================================================================
# VIDEO_TIGHT_BASE / VIDEO_ABC_123 -- §10 "Mastering the Breakout"
# ===========================================================================
# The direct sibling of the arm above, and the same kind of arm: purely
# additive, beside `detect_tight_base` rather than instead of it, so CURRENT
# stays as the control every existing base number was measured on.
#
# What the chapter actually asks for, with its own line numbers in
# DT/day_trading_2026_complete_lesson_plan.md:
#
#     §10.1 (996)   在 established trend 中，价格横盘休息
#     §10.2 (1003)  Entry：base high 上方
#     §10.2 (1004)  Stop：base low 下方
#     §10.2 (1015)  若突破后跌回 base low 下方，setup invalidated
#     §10.6 (1073)  Rising 20 MA
#     §10.6 (1074)  20 MA under price
#     §10.6 (1075)  Base into rising 20 MA
#     §10.6 (1085)  不做：20 MA flat
#     §10.6 (1086)  不做：价格横盘穿越 20 MA
#     §10.6 (1087)  不做：Base 很乱、tail 很多
#     §10.7 (1096)  Low volume in base
#     §10.7 (1097)  Volume spike on breakout
#     §10.8 (1103)  第 1 根：igniting bar
#     §10.8 (1104)  第 2 根：resting bar（doji、narrow range 等）
#     §10.8 (1107)  Entry 放在 resting bar 高点上方，stop 放在另一侧
#
# CURRENT has exactly two must-haves -- six bars holding <= 0.8 ATR, and a
# newest bar closing above them. The differences, clause by clause:
#
#   1. THE BASE IS A REST, AND SOMETHING MUST HAVE RUN FIRST. §10.1's metaphor
#      is 跑完马拉松后需要休息 -- consolidation is one of the two ways a trend
#      corrects (990-992), not a shape that can appear out of nothing. CURRENT
#      scores `prior_advance` and trades regardless of it; the module's own
#      docstring says the score never suppresses a triggered trade. Here the
#      rest must follow a rally, and the rally is `_video_impulse_at` -- the
#      same "clear move up" the pullback arm is built on, reused rather than
#      redefined.
#
#   2. ENTRY IS THE BASE HIGH, NOT THE BREAKOUT BAR'S HIGH. §10.2 (1003/1013):
#      the base high IS the resistance, and the buy stop sits above it. CURRENT
#      requires a close above the base high and its caller then enters at THAT
#      bar's high -- which is above the base high by construction, the same
#      breakout-of-a-breakout the pullback arm was found to have. Here the
#      order rests above the base high from the moment the base qualifies, so
#      the risk is exactly the base's own range (§10.3/§10.4: that is the whole
#      reason a tight base is worth finding).
#
#   3. THE BASE LOW IS AN INVALIDATION LEVEL, NOT ONLY A STOP. §10.2 (1015).
#      `structure_low` is both: below it the resting order is CANCELLED, and
#      after a fill the stop hangs one buffer beneath it. CURRENT carries no
#      invalidation at all -- nothing withdraws the setup.
#
#   4. THE 20 MA IS A REQUIREMENT. §10.6 states three, and CURRENT has NO
#      moving-average condition on the trigger path whatsoever (`_forming_base`
#      asks only that the 9 EMA exist, and it is the untriggered variant). Note
#      the average is the SLOW one here, not the fast: §10.6 says 20 MA, where
#      §11/§5.3 let a pullback ride the 9 EMA. The three 不做 fall out of the
#      same three clauses -- FLAT is refused because `>` makes flat and falling
#      the same answer, and 价格横盘穿越 20 MA is refused because every bar of
#      the rest must close above the average, which chop across it cannot do.
#
#   5. THE BASE MUST BE QUIET. §10.7 (1096) and §9.5 (929-930): low volume in
#      the base, low relative to the rally it is resting after. CURRENT uses no
#      volume in any must-have.
#
#   6. LENGTH IS NOT A CONSTANT. §10 never names a bar count; §10.1 (992) says
#      consolidation corrects 通过时间横盘 and §10.2 (1013-1014) defines the
#      base by its high and low. So the base here runs from the end of the
#      rally to the bar that qualifies it, for as long as the range cap holds,
#      with a floor of 2 from §10.8's 多根 K 线 and no ceiling. CURRENT's 6 is
#      not in the chapter.
#
#   7. §10.8 IS THE SAME ARM AT ONE-BAR SCALE, and is implemented as a labelled
#      `kind` rather than a second detector -- which is what its own 深入解读
#      (1111) says it is: the resting bar is 一个只有 1 根 K 线长度的迷你 base.
#      It needs no threshold the chapter does not give: the igniting bar is a
#      one-bar "clear move up" on the module's existing ATR scale, and the
#      resting bar is one of §3.4's entry bars, which `_video_entry_bar_type`
#      already classifies for the pullback arm.
#
# NOT IMPLEMENTED, deliberately, and each for a stated reason:
#
#   * §10.7 (1097) VOLUME SPIKE ON BREAKOUT. Not a gate, because it cannot be
#     one: the order rests above the base high, so the breakout bar does not
#     exist when the order is placed, and a rule you can only check once you
#     are already filled is not an entry condition. The chapter agrees about
#     where it belongs -- §9.7 (949-954) files "igniting volume but no
#     continuation" under 处理：快速 exit / tight trail, which is management,
#     and this detector does not own management. Measurable downstream on the
#     fill bar; deliberately not smuggled in here by emitting on the breakout
#     bar instead, since entering at a base high the tape has already left is
#     a worse violation of §10.2 than the one it would fix.
#
#   * §10.6 (1087) BASE 很乱、TAIL 很多. "Many tails" needs a fraction the
#     chapter never gives, and inventing one is the fitting this arm exists to
#     avoid -- the same ruling the pullback arm made on §12.5. What IS enforced
#     is the reused range cap, which bounds every tail in the base along with
#     everything else; the residual (a base tight overall yet visually messy)
#     is left unencoded rather than guessed at.
#
#   * §10.7 (1093-1094) DAILY GAP UP and GAP CLEARING RESISTANCE. Engine 1's
#     job, already upstream of this module: the scanner only watches premarket
#     favourites. Reaching for a resistance scan from inside a detector is the
#     thing the D ruling forbids.
#
# FORBIDDEN here, and absent: room_r, next resistance, rps, predicted R, the
# 0-100 score, q80, DV20, liquidity, capacity, any historical outcome. The
# isolation test passes a config with no `risk` block at all.

VIDEO_BASE_KIND = "VIDEO_TIGHT_BASE"
VIDEO_ABC_KIND = "VIDEO_ABC_123"
# §10.8 (1104): "resting bar：小实体整理/entry bar（doji、narrow range 等）".
# The chapter names doji and narrow range and qualifies the whole class as
# 小实体, so the one §3.4 role `_video_entry_bar_type` knows that is NOT
# small-bodied -- BULLISH_REVERSAL_BAR, which its own docstring calls "a plain
# green bar that merely closed up" -- is not a resting bar. Excluded by name,
# not by inventing a body fraction the chapter never gives.
VIDEO_RESTING_BAR_TYPES = ("DOJI", "RESTING_BAR", "NARROW_BAR", "BOTTOMING_TAIL")


@dataclass(frozen=True)
class VideoBase:
    """One tight-base breakout order, with every measurement it was judged on.

    Carried rather than recomputed downstream, for the same reason `VideoSetup`
    carries its diagnostics: a ratio derived a second time is a second
    definition, and the arm's whole claim is that its verdict can be audited
    against the numbers it actually used.
    """
    advance_start_index: int   # indices into the ORIGINAL bars list throughout
    advance_end_index: int
    base_start_index: int
    base_end_index: int        # the qualifying bar; the order rests from its close
    # §10.2 (1003) "Entry：base high 上方" -- where the BUY STOP rests, and by
    # §10.2 (1013) the resistance itself. NOT the breakout bar's high.
    trigger_price: float
    # §10.2 (1004/1014/1015): support, stop level and invalidation, all one
    # number. Below it before a fill the order is cancelled, not merely scored
    # down; below it after a fill the trade is wrong.
    structure_low: float
    # A FIELD, not a helper a caller may or may not call -- §10.2 states entry
    # and stop as one pair off one structure. Nothing here consults a support
    # scan, room, rps or the D gate. Execution may still refuse the trade for
    # being too tight; it may not move this number.
    structural_stop: float
    base_bars: int
    # (base high - base low) / ATR. This IS the risk per share in ATR, because
    # the entry is one end of the base and the stop hangs off the other --
    # §10.3/§10.4's entire point, and the reason the number is worth carrying.
    base_range_atr: float
    advance_atr: float
    slow_ma_rising: bool | None
    slow_ma_under_price: bool
    base_into_slow_ma: bool
    # §5.1 (534)'s 衡量 extension, in ATR: how far the base low sits above
    # the 20 MA, against how far the rally's high did. The clause is
    # `base < rally`, so the pair IS the test rather than a note about it.
    base_extension_atr: float | None
    rally_extension_atr: float | None
    base_volume_mean: float | None
    advance_volume_mean: float | None
    base_volume_ratio: float | None
    entry_bar_type: str        # §3.4 role of the resting bar; "" for a real base
    setup_ordinal: int         # 1 = this tape's first VIDEO base
    reasons: tuple[str, ...]
    kind: str = VIDEO_BASE_KIND


def detect_video_base_breakouts(
    bars: list[dict], atr14: float | None, config: dict
) -> list[VideoBase]:
    """Every VIDEO base breakout this tape produced, oldest first.

    A forward replay with the same shape as `detect_video_first_pullbacks`:

        SEEKING  -- a rally ending here (§10.1) starts a rest at the next bar.
        RESTING  -- the base is EVERY bar since the rally ended. It grows one
                    bar at a time and must keep holding the range cap; when it
                    stops, the rest was not a consolidation and the machine
                    disarms on the spot -- that same bar may end a new rally.
        placed   -- the first bar at which every clause holds emits ONE order,
                    resting above the base high.
        PENDING  -- §10.2's two endings, and there are no others: a bar trading
                    at or above the base high fills it, a bar below the base low
                    invalidates it. Nothing re-arms until one happens.

    The PENDING lock is what stops the same rest being sold every bar, and it
    costs nothing in fidelity: while an order rests above the base high the base
    CANNOT print a higher high without filling it, so the level the order was
    placed at is the level it stays at. A base that drifts lower does move its
    low -- and §10.2 (1015) says that ends the setup rather than widening it.

    Returns a list because a session has several and the ordinal is worth
    keeping; a caller that wants only the first can take [:1].
    """
    setups = config["setups"]
    base_config = setups["base"]
    video = setups["video"]
    clean = _video_bars(bars)
    if atr14 is None or atr14 <= 0 or len(clean) < 2:
        return []
    cap = setups["base_max_range_atr"] * atr14
    igniting_min = setups["impulse_min_atr"] * atr14
    lookback = config["trend"]["slope_lookback"]
    ma = _ma_context(clean, config)
    # §10.8 (1103): the igniting bar is a ONE-bar version of the same clear move
    # up, so its search is `_video_impulse_at` verbatim with the bar count
    # pinned to one. Reused rather than copied -- a second impulse definition is
    # a second place for the two arms to drift apart.
    abc_config = {
        **config,
        "setups": {**setups, "impulse_min_bars": 1, "impulse_max_bars": 1},
    }

    found: list[VideoBase] = []
    advance: tuple[int, int] | None = None
    rally = False              # a §10.1 multi-bar rally, not a lone igniting bar
    base_start = 0
    pending: tuple[float, float] | None = None
    resume_from = 0

    for index in range(len(clean)):
        bar = clean[index][1]

        if pending is not None:
            if bar["high"] >= pending[0] or bar["low"] < pending[1]:
                pending, resume_from = None, index + 1
            continue

        if advance is not None:
            base = [b for _, b in clean[base_start : index + 1]]
            high = max(b["high"] for b in base)
            low = min(b["low"] for b in base)
            if high - low > cap:
                # §10.1: not a 横盘休息. The rest either never happened or ended
                # by moving, so it is not a base -- and this bar is free to end
                # a new rally below.
                advance = None
            else:
                count = index - base_start + 1
                abc = count == 1
                # A lone igniting bar can support §10.8's one-bar mini-base and
                # nothing longer: §10.1's rest needs a run behind it.
                if not rally and not abc:
                    advance = None
                elif abc or count >= base_config["min_bars"]:
                    setup = _video_base_clauses(
                        clean, ma, advance, base_start, index, high, low,
                        atr14, igniting_min, lookback, config,
                    )
                    if setup is not None:
                        found.append(_video_base_setup(
                            clean, advance, base_start, index, high, low,
                            atr14, setups, len(found) + 1, setup,
                        ))
                        advance, pending = None, (high, low)
                    continue
                else:
                    continue
            if advance is not None:
                continue

        run = _video_impulse_at(
            clean, index, atr14, config, min_start=resume_from
        )
        rally = run is not None
        if run is None:
            run = _video_impulse_at(
                clean, index, atr14, abc_config, min_start=resume_from
            )
        if run is not None:
            advance, base_start = run, index + 1

    return found


def _video_base_clauses(
    clean: list[tuple[int, dict]],
    ma: _MAContext,
    advance: tuple[int, int],
    base_start: int,
    index: int,
    high: float,
    low: float,
    atr14: float,
    igniting_min: float,
    lookback: int,
    config: dict,
) -> dict | None:
    """§10.6 + §10.7 (+ §10.8 when the base is one bar), or None.

    Every clause is stated as a requirement in the chapter, so every one of them
    is a must-have here rather than a score. The returned dict is the evidence
    the setup carries, so the verdict and the numbers behind it cannot disagree.
    """
    setups = config["setups"]
    base_config = setups["base"]
    abc = index == base_start

    # §10.6 (1073) Rising 20 MA -- and (1085) 不做 20 MA flat, which `>` already
    # says: flat and falling are the same answer to "is it rising". Unknown is
    # refused too, unlike the pullback arm's slow average: §5.3's carve-out is
    # about a name riding the 9 EMA, and §10.6 names the 20 MA with no such
    # exception.
    rising = _rising_at(ma.slow, index, lookback)
    level = ma.slow[index]
    # §10.6 (1074) 20 MA under price, on EVERY bar of the rest -- which is also
    # (1086) 不做 价格横盘穿越 20 MA read as a refusal: a base whose closes
    # straddle the average is chopping across it, not resting above it.
    under = level is not None and all(
        ma.slow[i] is not None and ma.slow[i] <= clean[i][1]["close"]
        for i in range(base_start, index + 1)
    )
    # §10.6 (1075) Base INTO the rising 20 MA -- NEAR the average, not touching
    # it. The chapter's two verbs are different and the difference is the whole
    # clause: §11.2 (1146) says "Pullback 到 rising 20 MA" -- 到, reaches, which
    # is why the pullback arm demands contact -- while §10.6 (1075) and §5.1
    # (540) say "base INTO rising 20 MA", a direction rather than a reach. A
    # base resting just above a rising 20 MA is the shape; the average closing
    # the distance underneath it is the point, not a tag on it.
    #
    # Encoded DIRECTIONALLY, with no distance constant, because §5.1 (534)
    # gives the clause a chapter-native quantity -- 衡量 extension, the gap
    # between price and the 20 MA -- and gives no number for it anywhere. The
    # rest is "into" the average when it leaves price LESS extended than the
    # rally left it: §10.1 (989-992) says a trend corrects either by retracing
    # or by consolidating, and consolidation corrects 通过时间横盘 -- the
    # extension shrinks because the average comes up while price stands still.
    # The alternative -- a band of `pullback_ma_tolerance_atr` above the
    # average -- was rejected twice over: it repurposes a contact tolerance as
    # a proximity ceiling, and being NARROWER than the contact test it replaces
    # it would shrink this arm rather than correct it.
    #
    # It follows that the ABC variant needs no exemption from this clause any
    # more, and the special case that used to carry it is gone: a one-bar rest
    # under a rising average is less extended than the bar that ignited it, so
    # §10.8's mini-base satisfies §10.6 on the same terms as a real base.
    #
    # The honest cost of refusing to invent a distance: a rising average and a
    # flat rest satisfy this most of the time, so the clause binds rarely. It
    # is a direction, like video.max_body_ratio, and both extensions are
    # carried as fields so how often it binds is measurable rather than argued.
    base_bars = [b for _, b in clean[base_start : index + 1]]
    advance_bars = [b for _, b in clean[_run_slice(advance)]]
    peak_level = ma.slow[advance[1]]
    base_extension = None if level is None else low - level
    rally_extension = (
        None if peak_level is None
        else max(b["high"] for b in advance_bars) - peak_level
    )
    into = (
        base_extension is not None
        and rally_extension is not None
        and base_extension < rally_extension
    )

    # §10.7 (1096) low volume in base, and §9.5 (929-930) says relative to what:
    # "Rally 后形成 tight base / Base 期间 volume 要低".
    base_volume = mean_field(base_bars, "volume")
    advance_volume = mean_field(advance_bars, "volume")
    ratio = (
        base_volume / advance_volume
        if advance_volume and base_volume is not None
        else None
    )
    quiet = ratio is not None and ratio < base_config["max_base_volume_ratio"]

    kind = ""
    if abc:
        # §10.8 (1103): the bar before the rest must be the igniting bar. When
        # the machine armed on a lone igniting bar this is that bar; when it
        # armed on a full rally it is the rally's last bar, and the same test
        # decides whether the 1-2-3 is really there.
        ignite = clean[advance[1]][1]
        if ignite["close"] - ignite["open"] <= igniting_min:
            return None
        # §10.8 (1104): the resting bar is one of §3.4's entry bars.
        mean_range = _mean([b["high"] - b["low"] for b in advance_bars]) or 0.0
        kind = _video_entry_bar_type(
            clean[index][1], clean[index - 1][1] if index else None,
            mean_range, setups["video"],
        ) or ""
        if kind not in VIDEO_RESTING_BAR_TYPES:
            return None

    if not (rising and under and quiet and into):
        return None
    return {
        "slow_ma_rising": rising,
        "slow_ma_under_price": under,
        "base_into_slow_ma": into,
        "base_extension_atr": (
            None if base_extension is None else base_extension / atr14),
        "rally_extension_atr": (
            None if rally_extension is None else rally_extension / atr14),
        "base_volume_mean": base_volume,
        "advance_volume_mean": advance_volume,
        "base_volume_ratio": ratio,
        "entry_bar_type": kind,
    }


def _video_base_setup(
    clean: list[tuple[int, dict]],
    advance: tuple[int, int],
    base_start: int,
    index: int,
    high: float,
    low: float,
    atr14: float,
    setups: dict,
    ordinal: int,
    measured: dict,
) -> VideoBase:
    origin, peak = clean[advance[0]][1], clean[advance[1]][1]
    advance_atr = (peak["close"] - origin["open"]) / atr14
    count = index - base_start + 1
    abc = count == 1
    ratio = measured["base_volume_ratio"]
    return VideoBase(
        advance_start_index=clean[advance[0]][0],
        advance_end_index=clean[advance[1]][0],
        base_start_index=clean[base_start][0],
        base_end_index=clean[index][0],
        trigger_price=high,
        structure_low=low,
        structural_stop=low - setups["stop_buffer_atr"] * atr14,
        base_bars=count,
        base_range_atr=(high - low) / atr14,
        advance_atr=advance_atr,
        setup_ordinal=ordinal,
        kind=VIDEO_ABC_KIND if abc else VIDEO_BASE_KIND,
        reasons=(
            f"rally: {advance_atr:.2f} ATR over "
            f"{advance[1] - advance[0] + 1} bars, one-way",
            f"base: {count} bars spanning "
            f"{(high - low) / atr14:.2f} ATR"
            + (f", resting bar is a {measured['entry_bar_type']}" if abc else ""),
            f"20MA: rising={measured['slow_ma_rising']}, under every base "
            f"close={measured['slow_ma_under_price']}; extension "
            f"{measured['base_extension_atr']:.2f} ATR at the base vs "
            f"{measured['rally_extension_atr']:.2f} at the rally high",
            f"volume: base at {ratio:.0%} of the rally's"
            if ratio is not None else "volume: unmeasurable",
            f"buy stop {high:.2f} above the base high, stop below the base "
            f"low {low:.2f} ({(high - low) / atr14:.2f} ATR of risk)",
        ),
        **measured,
    )


def detect_video_base(
    bars: list[dict], atr14: float | None, config: dict
) -> VideoBase | None:
    """The base whose QUALIFYING bar is the newest completed bar, or None.

    The live-board question, and the mirror of `detect_video_pullback`: what it
    returns is a resting buy stop to place above a base that has just qualified,
    not a breakout that already happened.
    """
    clean = _video_bars(bars)
    if not clean:
        return None
    newest = clean[-1][0]
    found = detect_video_base_breakouts(bars, atr14, config)
    return next((s for s in found if s.base_end_index == newest), None)
