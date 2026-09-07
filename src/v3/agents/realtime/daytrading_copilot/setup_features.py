"""Entry-time snapshot of one Pullback setup, for the selection study.

The bottleneck is not what happens after 1R. Half of every entry population so
far dies before management has a branch to take: 49.9% of trades reach 1R, and
the other half return an identical -0.96R under every exit policy. So the
question this module serves is one question only --

    P(hit +1R before the initial stop)

-- and its job is to describe each setup with everything a trader could have
known AT THE TRIGGER, so that question can be asked of the description.

THE ONLY RULE THAT MATTERS HERE. Every field must be computable from bars that
had already printed when the entry fired. Not the pivot confirmed two bars
later, not the 5-minute bar still forming, not the session high, not the
post-entry excursion. A feature that peeks produces a model that looks
brilliant and does not exist live, and it fails silently -- there is no error,
just an impossible backtest. The guarantee here is structural rather than
checked: this function receives series already truncated by multiframe.walk at
the trigger bar, and it never reads an index beyond their ends.

Nothing in here decides anything. It describes. Filters get written only after
a feature earns it on out-of-sample data.
"""
from __future__ import annotations

from typing import Any

from . import trend as trend_mod
from .setups import mean_field
from .universe_builder import atr14 as wilder_atr14

# v1 measured the retracement with the trigger bar inside it and called the
# widest bar of any colour "largest_bear". v2 changes ONLY what is measured --
# the same setups, entries, stops and events, described correctly. Stamped on
# every row so the two datasets can never be silently pooled.
FEATURE_VERSION = "pullback_v2"


def _safe(numerator: float | None, denominator: float | None) -> float | None:
    """None rather than a divide-by-zero or a fake 0.0: "unmeasurable" and
    "measured as zero" are different rows in a contingency table."""
    if numerator is None or not denominator:
        return None
    return numerator / denominator


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _body(bar: dict) -> float:
    return abs(bar["close"] - bar["open"])


def _range(bar: dict) -> float:
    return bar["high"] - bar["low"]


def _slope_atr(series: list[float], lookback: int, atr: float | None) -> float | None:
    if len(series) <= lookback or not atr:
        return None
    return (series[-1] - series[-1 - lookback]) / atr


def snapshot(
    *,
    entry_bars: list[dict[str, Any]],
    setup_bars: list[dict[str, Any]],
    context_bars: list[dict[str, Any]],
    market_bars: list[dict[str, Any]],
    session_open: float | None,
    parts: Any,
    entry: float,
    stop: float,
    entry_atr: float,
    minute: int,
    setup_ordinal: int,
    impulses_so_far: int,
    first_impulse_minute: int | None,
    stop_source: str,
    room_r: float | None,
    config: dict,
) -> dict[str, Any]:
    """One flat row. Keys are stable; values may be None where unmeasurable."""
    trend_cfg = config["trend"]
    lookback = trend_cfg["slope_lookback"]
    setup_atr = wilder_atr14(setup_bars)
    context_atr = wilder_atr14(context_bars)
    price = entry_bars[-1]["close"]

    row: dict[str, Any] = {}

    # ---------------------------------------------------------------- context
    ctx_closes = [bar["close"] for bar in context_bars]
    ctx_fast = trend_mod.moving_average_series(ctx_closes, trend_cfg["fast_period"], trend_cfg["fast_type"])
    ctx_slow = trend_mod.moving_average_series(ctx_closes, trend_cfg["slow_period"], trend_cfg["slow_type"])
    row["ctx_fast_slope_atr"] = _slope_atr(ctx_fast, lookback, context_atr)
    row["ctx_slow_slope_atr"] = _slope_atr(ctx_slow, lookback, context_atr)
    row["ctx_price_over_slow_atr"] = (
        _safe(price - ctx_slow[-1], context_atr) if ctx_slow else None
    )

    # market and relative strength, both open-to-now so neither can see the close
    market_ret = (
        _safe(market_bars[-1]["close"] - market_bars[0]["open"], market_bars[0]["open"])
        if market_bars else None
    )
    session_ret = _safe(price - session_open, session_open) if session_open else None
    row["market_ret"] = market_ret
    row["session_ret"] = session_ret
    row["rel_strength"] = (
        session_ret - market_ret if session_ret is not None and market_ret is not None else None
    )

    # ------------------------------------------------------ the 5m pullback
    clean = [(i, bar) for i, bar in enumerate(setup_bars)]
    start, end = parts.run
    impulse = [bar for _, bar in clean[start : end + 1]]
    leg = [bar for _, bar in parts.leg]
    row["impulse_atr"] = _safe(impulse[-1]["close"] - impulse[0]["open"], setup_atr)
    row["impulse_bars"] = len(impulse)
    # Efficiency: how much of the distance travelled ended up as net progress.
    # A thrust of four clean bars and a thrust that covered the same ground by
    # thrashing are not the same evidence.
    row["impulse_efficiency"] = _safe(
        impulse[-1]["close"] - impulse[0]["open"], sum(_range(bar) for bar in impulse)
    )
    high = max(bar["high"] for bar in impulse)
    low = min(bar["low"] for bar in impulse)
    row["pullback_depth"] = _safe(high - parts.structure_low, high - low)

    # THE RETRACEMENT EXCLUDES THE TRIGGER BAR. The trigger is supposed to be a
    # large green expansion bar on rising volume -- that is what makes it a
    # trigger -- so counting it as part of the pullback measures the setup's
    # best feature as if it were a flaw. setups._score_softness already
    # excluded it; v1 of this snapshot did not, which is why body_contraction
    # and volume_contraction described something other than the retracement.
    # `parts.structure_low` deliberately still spans the whole leg: it is the
    # stop anchor and feeds the frozen H1 geometry.
    retrace_leg = [bar for _, bar in (parts.leg[:-1] if parts.triggered else parts.leg)]
    row["pullback_bars"] = len(retrace_leg)
    row["pullback_impulse_bar_ratio"] = _safe(len(retrace_leg), len(impulse))
    row["body_contraction"] = _safe(
        _mean([_body(b) for b in retrace_leg]), _mean([_body(b) for b in impulse])
    )
    # None, not a fabricated ratio, when any bar on either side lacks volume.
    row["volume_contraction"] = _safe(
        mean_field(retrace_leg, "volume"), mean_field(impulse, "volume")
    )
    # Largest BEARISH bar, which is what the name says and what "no large
    # bearish expansion" means. v1 took the widest bar of any colour, so a big
    # green bar inside the retracement was reported as bearish pressure. None
    # when the retracement contains no down bar at all -- that is a real and
    # meaningful state (a pure sideways pause), not a zero-sized down bar.
    bearish = [bar for bar in retrace_leg if bar["close"] < bar["open"]]
    row["largest_bear_atr"] = (
        _safe(max(_range(bar) for bar in bearish), setup_atr) if bearish else None
    )
    # The old measurement kept, under a name that matches it.
    row["largest_retrace_bar_atr"] = (
        _safe(max(_range(bar) for bar in retrace_leg), setup_atr) if retrace_leg else None
    )
    row["setup_age_bars"] = len(setup_bars) - 1 - end

    # ------------------------------------------------- 9EMA vs 20SMA, at last
    closes = [bar["close"] for bar in setup_bars]
    fast = trend_mod.moving_average_series(closes, trend_cfg["fast_period"], trend_cfg["fast_type"])
    slow = trend_mod.moving_average_series(closes, trend_cfg["slow_period"], trend_cfg["slow_type"])
    fast_now = fast[-1] if fast else None
    slow_now = slow[-1] if slow else None
    row["dist_to_fast_atr"] = _safe(price - fast_now, setup_atr) if fast_now else None
    row["dist_to_slow_atr"] = _safe(price - slow_now, setup_atr) if slow_now else None
    row["fast_slope_atr"] = _slope_atr(fast, lookback, setup_atr)
    row["slow_slope_atr"] = _slope_atr(slow, lookback, setup_atr)
    row["reference_ma"] = parts.reference_ma
    row["strong_momentum"] = bool(
        row["fast_slope_atr"] and row["fast_slope_atr"] > 0
        and fast_now and slow_now and fast_now > slow_now
    )
    # Touched / held / broke, per average, over the retrace leg only. "Wick to
    # it and close back above" and "closed through it" are the two cases the
    # course separates and the detector currently does not.
    padded_fast = [None] * (len(closes) - len(fast)) + list(fast)
    padded_slow = [None] * (len(closes) - len(slow)) + list(slow)
    for name, padded in (("fast", padded_fast), ("slow", padded_slow)):
        touched = held = broke = False
        for position, bar in parts.leg:
            value = padded[position]
            if value is None:
                continue
            if bar["low"] <= value <= bar["high"]:
                touched = True
                if bar["close"] >= value:
                    held = True
            if bar["close"] < value:
                broke = True
        row[f"touched_{name}"] = touched
        row[f"held_{name}"] = held
        row[f"broke_{name}"] = broke

    # ------------------------------------------------------- the 1m trigger
    trigger = entry_bars[-1]
    row["trig_body_frac"] = _safe(_body(trigger), _range(trigger))
    row["trig_close_loc"] = _safe(trigger["close"] - trigger["low"], _range(trigger))
    recent = entry_bars[-21:-1]
    row["trig_vol_ratio"] = _safe(trigger.get("volume"), mean_field(recent, "volume"))
    row["micro_higher_low"] = stop_source == "micro_pivot"
    row["stop_atr"] = _safe(entry - stop, entry_atr)
    row["entry_over_pullback_low_atr"] = _safe(entry - parts.structure_low, entry_atr)
    row["entry_over_fast_atr"] = _safe(entry - fast_now, entry_atr) if fast_now else None
    row["room_r"] = room_r

    # --------------------------------------------------- time and maturity
    # The hypothesis these serve: a textbook pullback late in an extended run
    # looks identical to one early in a fresh trend, and may not be the same
    # trade at all.
    row["minutes_from_open"] = minute
    row["setup_ordinal"] = setup_ordinal
    row["impulses_so_far"] = impulses_so_far
    row["dist_from_open_atr"] = _safe(price - session_open, setup_atr) if session_open else None
    row["trend_age_min"] = None if first_impulse_minute is None else minute - first_impulse_minute
    row["feature_version"] = FEATURE_VERSION
    return row
