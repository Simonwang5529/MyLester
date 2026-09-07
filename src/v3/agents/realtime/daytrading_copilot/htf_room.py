"""H3 -- dynamic higher-timeframe room. TELEMETRY; changes no trade.

The frozen path picks ONE daily resistance from the day's OPEN and carries it
all session. When price takes that level out at 10:15, every later setup is
measured against a level that no longer exists: 10.4% of canonical events
carry a negative room for exactly this reason, and they perform like the rest
of the population (+0.286 vs +0.298). The gate that would reject them live is
rejecting a measurement artifact, not a bad trade.

So this rebuilds the map at each setup's known_at, from three timeframes at
once, and drops the levels price has already closed through.

Three rules, all frozen in docs/daytrading_h3_freeze_20260829.md:

  * 5m is NOT a room source. It is the setup timeframe, and the local 5m high
    a continuation is supposed to break IS the structure -- counting it as a
    ceiling rejects the trade for being the trade.
  * "Cleared" means a COMPLETED close of that timeframe above the zone's high
    edge. An intrabar wick through a zone is not a break; the course is
    explicit that support and resistance are areas.
  * Room is measured to the zone's LOW EDGE, because the question is where
    price starts meeting resistance, not where the zone's median sits.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import levels as levels_mod

TIMEFRAMES = ("15m", "60m", "daily")


@dataclass(frozen=True)
class RoomView:
    zone_low_edge: float | None = None
    zone_high_edge: float | None = None
    zone_price: float | None = None
    source_timeframe: str | None = None
    source_kind: str | None = None        # "pivot" | "recent"
    room: float | None = None             # dollars from entry to the low edge
    room_r: float | None = None
    zones_considered: int = 0
    zones_cleared: int = 0


def _cleared(zone: levels_mod.Zone, bars: list[dict]) -> bool:
    """Has a completed close taken this zone out since its last touch?"""
    edge = zone.high_edge if zone.high_edge is not None else zone.price
    formed = len(bars) - 1 - zone.last_touch_bars_ago
    return any(bar["close"] > edge for bar in bars[formed + 1:]
               if bar.get("close") is not None)


def _zones_for(bars: list[dict], atr: float | None, config: dict,
               *, recent_days: int) -> list[tuple[levels_mod.Zone, str]]:
    """Confirmed pivot-high clusters, plus the recent raw highs that are real
    levels before any pivot can confirm them (yesterday's high on the morning
    it matters). Returns (zone, kind)."""
    if not bars or atr is None or atr <= 0:
        return []
    cfg = levels_mod.EXTENDED
    lookback = config["levels"]["pivot_lookback"]
    indices = levels_mod.pivot_highs(bars, lookback)
    out = [(zone, "pivot") for zone in
           levels_mod.cluster_zones(bars, indices, atr, config, cfg)]
    if recent_days:
        last = len(bars) - 1
        points = [(last - i, price)
                  for i in range(max(0, len(bars) - recent_days), len(bars))
                  for price in (bars[i].get("high"), bars[i].get("low"),
                                bars[i].get("close"))
                  if price is not None]
        out += [(zone, "recent") for zone in
                levels_mod._cluster_points(points, atr, config, levels_mod.PRIMARY)]
    return out


def dynamic_room(entry: float, risk: float, config: dict, *,
                 bars_15m: list[dict], atr_15m: float | None,
                 bars_60m: list[dict], atr_60m: float | None,
                 bars_daily: list[dict], atr_daily: float | None) -> RoomView:
    """Nearest ACTIVE resistance above `entry`, across the three timeframes.

    Every bar list must already be truncated to what had CLOSED at the setup's
    known_at. Nothing here slices; the caller owns point-in-time, and the
    tests hold the caller to it.
    """
    candidates: list[tuple[levels_mod.Zone, str, str]] = []
    cleared = considered = 0
    for name, bars, atr, recent in (
            ("15m", bars_15m, atr_15m, 0),
            ("60m", bars_60m, atr_60m, 0),
            # the daily scope keeps the recent raw levels: previous day's high
            # is a level every participant sees and no pivot rule confirms in
            # time
            ("daily", bars_daily, atr_daily, config["levels"]["primary_lookback_days"])):
        for zone, kind in _zones_for(bars, atr, config, recent_days=recent):
            considered += 1
            edge = zone.low_edge if zone.low_edge is not None else zone.price
            if edge <= entry:
                continue                    # already behind us, not a ceiling
            if _cleared(zone, bars):
                cleared += 1
                continue
            candidates.append((zone, name, kind))
    if not candidates:
        return RoomView(zones_considered=considered, zones_cleared=cleared)
    # nearest by PRICE, not by timeframe seniority
    zone, timeframe, kind = min(
        candidates,
        key=lambda triple: (triple[0].low_edge
                            if triple[0].low_edge is not None else triple[0].price))
    edge = zone.low_edge if zone.low_edge is not None else zone.price
    return RoomView(
        zone_low_edge=edge, zone_high_edge=zone.high_edge, zone_price=zone.price,
        source_timeframe=timeframe, source_kind=kind,
        room=edge - entry,
        room_r=(edge - entry) / risk if risk > 0 else None,
        zones_considered=considered, zones_cleared=cleared,
    )
