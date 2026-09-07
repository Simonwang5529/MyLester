from __future__ import annotations

from dataclasses import dataclass

from .feed import BarEvent


@dataclass
class Outcome:
    result: str  # target | stop | ambiguous_stop | eod | no_fill
    fill: float
    exit: float
    r_multiple: float


def simulate_outcome(bars_after_entry: list[BarEvent], entry: float,
                     invalidation: float, target: float | None = None) -> Outcome:
    """target=None (v3 registration): no profit target — stop or eod only."""
    if not bars_after_entry:
        return Outcome("no_fill", entry, entry, 0.0)
    fill = bars_after_entry[0].open
    risk = entry - invalidation

    def r(exit_px):
        return (exit_px - fill) / risk if risk else 0.0

    if fill <= invalidation:  # entry already at/below stop: no profit possible, exit at once
        return Outcome("stop", fill, fill, r(fill))
    if target is not None and fill >= target:  # symmetric: fill already at/beyond target
        return Outcome("target", fill, fill, r(fill))

    for b in bars_after_entry:  # fill bar included in scan: same-minute stop touch is real, and counting it errs adverse
        hit_stop = b.low <= invalidation
        hit_tgt = target is not None and b.high >= target
        if hit_stop and hit_tgt:
            adverse = min(invalidation, b.open)
            return Outcome("ambiguous_stop", fill, adverse, r(adverse))
        if hit_stop:
            adverse = min(invalidation, b.open)
            return Outcome("stop", fill, adverse, r(adverse))
        if hit_tgt:
            return Outcome("target", fill, target, r(target))
    last = bars_after_entry[-1].close
    return Outcome("eod", fill, last, r(last))
