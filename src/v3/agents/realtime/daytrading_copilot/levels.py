"""Daily-chart resistance map for the 09:00 ET premarket gap checklist.

The checklist asks four things of the daily chart -- did the gap CLEAR a level,
is it gapping INTO one, where is the NEXT level above, and how much ROOM is
there -- and all four are the same question: where is resistance. This module
answers it and nothing else.

Pure by design, like trend.py and scan_engine.py: bars, ATR and every threshold
arrive as arguments, so a level map is reproducible from a fixture instead of a
live session. There is no clock, no I/O and no vendor call here.

`config` is the WHOLE parsed YAML and the parameters are read from
`config["levels"]`. That matches trend.py and scan_engine.py; a sibling module
in this package takes only its own sub-block, and passing one convention's dict
to the other's function is a KeyError that only fires on the live path.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median

PRIMARY = "primary"
EXTENDED = "extended"
RECENCY_DECAY_BASE = 0.5    # one halving per recency_halflife_bars


@dataclass(frozen=True)
class Zone:
    price: float                 # representative level (median of member pivots)
    touches: int
    last_touch_bars_ago: int
    strength: float              # touches weighted by recency
    scope: str                   # PRIMARY | EXTENDED
    # Course doctrine treats support/resistance as an AREA. The edges are the
    # cluster's own extremes -- the tolerance was always the zone's width, it
    # simply was not reported. Defaults keep every existing caller identical.
    low_edge: float | None = None
    high_edge: float | None = None


@dataclass(frozen=True)
class LevelMap:
    primary: tuple[Zone, ...]    # ascending by price
    extended: tuple[Zone, ...]   # ascending by price
    # SUPPORT side, added for the course Top-Down overlay. Empty by default so
    # nothing that predates the overlay can see or be changed by it.
    support: tuple[Zone, ...] = ()


EMPTY_MAP = LevelMap((), ())


# --------------------------------------------------------------------------
# pivots and zones
# --------------------------------------------------------------------------


def pivot_highs(daily_bars: list[dict], lookback: int) -> list[int]:
    """Indices whose high tops the `lookback` bars on BOTH sides.

    The final `lookback` bars can never qualify, today's included: a swing high
    is only a swing high once price has traded away from it, and an unconfirmed
    one would place resistance exactly where the stock already is -- the gap
    scanner would then report every leader as gapping into its own high.

    A None high is skipped rather than crashing the scan; one vendor hole in a
    year of daily bars must not blank a symbol's whole level map.
    """
    highs = [bar.get("high") for bar in daily_bars]
    pivots = []
    for i in range(lookback, len(highs) - lookback):
        high = highs[i]
        if high is None:
            continue
        window = [h for h in highs[i - lookback : i + lookback + 1] if h is not None]
        if high >= max(window):
            pivots.append(i)
    return pivots


def pivot_lows(bars: list[dict], lookback: int) -> list[int]:
    """Indices whose low bottoms the `lookback` bars on BOTH sides.

    The mirror of pivot_highs, and it carries the same refusal to confirm a
    pivot early: the final `lookback` bars can never qualify. That matters more
    here than for resistance, because this is what a technical stop hangs off --
    an unconfirmed low is just the last bar's low, and hanging a stop on it is
    hanging it on noise that has not finished printing.
    """
    lows = [bar.get("low") for bar in bars]
    pivots = []
    for i in range(lookback, len(lows) - lookback):
        low = lows[i]
        if low is None:
            continue
        window = [value for value in lows[i - lookback : i + lookback + 1] if value is not None]
        if low <= min(window):
            pivots.append(i)
    return pivots


def _zone(members: list[tuple[int, float]], halflife: float, scope: str) -> Zone:
    """Members are (bars_ago, price). The median, not the mean, is the zone's
    price: one outlier tick inside the tolerance should not drag the level the
    trader actually watches."""
    prices = [price for _, price in members]
    return Zone(
        price=median(prices),
        low_edge=min(prices),
        high_edge=max(prices),
        touches=len(members),
        last_touch_bars_ago=min(bars_ago for bars_ago, _ in members),
        strength=sum(
            RECENCY_DECAY_BASE ** (bars_ago / halflife) if halflife > 0 else 1.0
            for bars_ago, _ in members
        ),
        scope=scope,
    )


def _cluster_points(
    points: list[tuple[int, float]], atr14: float | None, config: dict, scope: str
) -> list[Zone]:
    """(bars_ago, price) -> zones ascending by price.

    Prices merge while they are within the tolerance of the cluster's LOWEST
    member, not of the previous member: chaining off the previous price lets a
    ladder of pivots drift a whole zone wide one tolerance at a time, and a
    "zone" wider than its own tolerance is a range, not a level.

    min_touches applies to the extended scope only. Yesterday's high is a real
    level at one touch -- that is the entire point of the primary scope.
    """
    if atr14 is None or atr14 <= 0:
        return []
    levels = config["levels"]
    tolerance = levels["zone_tolerance_atr"] * atr14
    halflife = levels["recency_halflife_bars"]
    min_touches = levels["min_touches"] if scope == EXTENDED else 1

    zones: list[Zone] = []
    cluster: list[tuple[int, float]] = []
    for point in sorted(points, key=lambda point: point[1]):
        if cluster and point[1] - cluster[0][1] > tolerance:
            zones.append(_zone(cluster, halflife, scope))
            cluster = []
        cluster.append(point)
    if cluster:
        zones.append(_zone(cluster, halflife, scope))
    return [zone for zone in zones if zone.touches >= min_touches]


def cluster_zones(
    daily_bars: list[dict],
    indices: list[int],
    atr14: float | None,
    config: dict,
    scope: str,
) -> list[Zone]:
    """Pivot indices -> zones, priced off each pivot's high.

    `indices` index into `daily_bars` itself, so recency is measured against the
    real bar position; a caller that detected pivots on a slice must offset them
    before calling, or every zone reads as more recent than it is.
    """
    last = len(daily_bars) - 1
    points = [
        (last - i, daily_bars[i]["high"])
        for i in indices
        if daily_bars[i].get("high") is not None
    ]
    return _cluster_points(points, atr14, config, scope)


def build_levels(daily_bars: list[dict], atr14: float | None, config: dict,
                 *, with_support: bool = False) -> LevelMap:
    """Both scopes in one pass, oldest-first bars.

    The primary scope is the last few bars' plain highs, lows and closes -- NOT
    pivots. Three bars cannot confirm a pivot (a pivot needs `pivot_lookback`
    bars on each side), and for a gap-up continuation the level that decides
    everything is yesterday's high, which is never a confirmed pivot on the
    morning it matters.

    Extended pivots are detected over the FULL history and then trimmed to the
    lookback window, rather than detected on the slice: a pivot sitting near the
    window's edge is still confirmable from bars we already hold, and slicing
    first would silently drop it.
    """
    if not daily_bars or atr14 is None or atr14 <= 0:
        return EMPTY_MAP
    levels = config["levels"]
    last = len(daily_bars) - 1

    primary_start = max(0, len(daily_bars) - levels["primary_lookback_days"])
    primary_points = [
        (last - i, price)
        for i in range(primary_start, len(daily_bars))
        for price in (
            daily_bars[i].get("high"),
            daily_bars[i].get("low"),
            daily_bars[i].get("close"),
        )
        if price is not None
    ]

    extended_start = max(0, len(daily_bars) - levels["extended_lookback_days"])
    extended_indices = [
        i
        for i in pivot_highs(daily_bars, levels["pivot_lookback"])
        if i >= extended_start
    ]

    support: tuple[Zone, ...] = ()
    if with_support:
        # The mirror of the extended resistance scope: confirmed pivot LOWS,
        # priced off each pivot's low. Opt-in so the frozen resistance path is
        # bit-for-bit unchanged when the overlay is off.
        low_indices = [
            i for i in pivot_lows(daily_bars, levels["pivot_lookback"])
            if i >= extended_start
        ]
        points = [(last - i, daily_bars[i]["low"]) for i in low_indices
                  if daily_bars[i].get("low") is not None]
        support = tuple(_cluster_points(points, atr14, config, EXTENDED))

    return LevelMap(
        primary=tuple(_cluster_points(primary_points, atr14, config, PRIMARY)),
        extended=tuple(
            cluster_zones(daily_bars, extended_indices, atr14, config, EXTENDED)
        ),
        support=support,
    )


# --------------------------------------------------------------------------
# the four checklist questions
# --------------------------------------------------------------------------


def _scopes(level_map: LevelMap) -> tuple[tuple[Zone, ...], ...]:
    """Primary is searched first and extended is only a fallback: a two-month-old
    pivot must not outvote yesterday's high on the two questions the recent
    levels own -- CLEARED and GAPPING-INTO."""
    return (level_map.primary, level_map.extended)


def cleared_zone(
    level_map: LevelMap,
    prev_close: float | None,
    pm_price: float | None,
    atr14: float | None,
    config: dict,
) -> Zone | None:
    """Highest zone the gap jumped from below to decisively above.

    The buffer is what separates a clear from a tag. A print one cent over
    yesterday's high is still trading INTO that level and will be sold there;
    calling it cleared is the checklist's most expensive false positive.
    """
    if atr14 is None or atr14 <= 0 or prev_close is None or pm_price is None:
        return None
    buffer = config["levels"]["clear_buffer_atr"] * atr14
    for zones in _scopes(level_map):
        cleared = [
            zone
            for zone in zones
            if prev_close < zone.price and pm_price > zone.price + buffer
        ]
        if cleared:
            return max(cleared, key=lambda zone: zone.price)
    return None


def overhead_zone(
    level_map: LevelMap,
    pm_price: float | None,
    atr14: float | None,
    config: dict,
) -> Zone | None:
    """Nearest zone close enough overhead that the open is pinned under it.

    Strictly above: a zone at the gap price is one price already cleared or
    already failing, and either way it is not the wall the next tick has to go
    through.
    """
    if atr14 is None or atr14 <= 0 or pm_price is None:
        return None
    band = config["levels"]["into_resistance_atr"] * atr14
    for zones in _scopes(level_map):
        near = [zone for zone in zones if 0 < zone.price - pm_price <= band]
        if near:
            return min(near, key=lambda zone: zone.price)
    return None


def next_resistance(
    level_map: LevelMap,
    pm_price: float | None,
    atr14: float | None,
    config: dict,
) -> Zone | None:
    """Nearest zone above the gap that is BEYOND the into-resistance band -- the
    room-to-run target, deliberately skipping the zone you are pinned under.

    Unlike the other two lookups this searches both scopes together and takes
    the nearest. A name gapping over its 3-day high has nothing primary left
    above it, so room-to-run would be unanswerable from primary alone; and
    reporting a distant primary level while a closer extended pivot sits in
    between would overstate the room the trade actually has, which is the one
    error that turns a NO_TRADE into a taken trade.
    """
    if atr14 is None or atr14 <= 0 or pm_price is None:
        return None
    band = config["levels"]["into_resistance_atr"] * atr14
    above = [
        zone
        for zones in _scopes(level_map)
        for zone in zones
        if zone.price - pm_price > band
    ]
    return min(above, key=lambda zone: zone.price) if above else None


def next_support(level_map: LevelMap, price: float, atr14: float,
                 config: dict) -> Zone | None:
    """Nearest support zone BELOW `price`, or None. The mirror of
    next_resistance: highest zone whose edge sits under the price."""
    below = [zone for scope in (level_map.support, level_map.primary)
             for zone in scope
             if (zone.high_edge if zone.high_edge is not None else zone.price) < price]
    return max(below, key=lambda zone: zone.price) if below else None


def room_pct(pm_price: float, zone: Zone | None) -> float | None:
    """None -- not 0.0 -- when there is no zone. "No resistance found" is
    unbounded room, and a zero would grade it as no room at all."""
    if zone is None or not pm_price or pm_price <= 0:
        return None
    return (zone.price - pm_price) / pm_price


def is_tight_range_breakout(
    daily_bars: list[dict],
    pm_price: float | None,
    atr14: float | None,
    config: dict,
) -> bool:
    """True when the gap itself breaks a tight daily base, which is a
    higher-timeframe breakout the intraday chart cannot see.

    A short history is False, not True: three bars are narrow for reasons that
    have nothing to do with a base, and a fresh listing would otherwise be
    graded as a coiled breakout every morning.
    """
    if atr14 is None or atr14 <= 0 or pm_price is None:
        return False
    levels = config["levels"]
    bars_needed = levels["tight_range_bars"]
    window = daily_bars[-bars_needed:]
    highs = [bar["high"] for bar in window if bar.get("high") is not None]
    lows = [bar["low"] for bar in window if bar.get("low") is not None]
    if len(highs) < bars_needed or len(lows) < bars_needed:
        return False
    top = max(highs)
    return (top - min(lows)) <= levels["tight_range_max_atr"] * atr14 and pm_price > top
