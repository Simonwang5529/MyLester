from __future__ import annotations

from dataclasses import dataclass

from .feed import BarEvent

# ponytail: VWAP/RVOL inlined (3 lines) rather than coupling to sip_universe's
# exact signatures; sip_universe has equivalents if a reviewer prefers reuse.


@dataclass(frozen=True)
class Features:
    price: float
    orh: float
    orl: float
    vwap: float
    rvol: float
    atr: float
    sector_return: float
    gap_points: float
    after_or: bool
    or_valid: bool = True  # False when the day has no bars inside the opening range (fabricated orh/orl)


def compute_features(bars_so_far, sector_bars_so_far, prior_atr, prior_close,
                     cum_vol_baseline, or_end="09:44:00") -> Features:
    or_bars = [b for b in bars_so_far if b.ts[11:] <= or_end]
    orh = max((b.high for b in or_bars), default=bars_so_far[0].high)
    orl = min((b.low for b in or_bars), default=bars_so_far[0].low)

    num = sum(((b.high + b.low + b.close) / 3.0) * b.volume for b in bars_so_far)
    den = sum(b.volume for b in bars_so_far)
    vwap = num / den if den else bars_so_far[-1].close

    cum_vol = sum(b.volume for b in bars_so_far)
    rvol = cum_vol / cum_vol_baseline if cum_vol_baseline else 0.0

    sec_open = sector_bars_so_far[0].open
    sector_return = (sector_bars_so_far[-1].close - sec_open) / sec_open if sec_open else 0.0

    return Features(
        price=bars_so_far[-1].close,
        orh=orh, orl=orl, vwap=vwap, rvol=rvol, atr=prior_atr,
        sector_return=sector_return,
        gap_points=bars_so_far[0].open - prior_close,
        after_or=bars_so_far[-1].ts[11:] > or_end,
        or_valid=bool(or_bars),
    )
