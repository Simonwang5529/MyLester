"""Failed-breakout continuation (SHORT). Registration 9769ab5ad.

Breakout above ORH fails and re-enters the range (two consecutive closes back
below ORH after a prior close above) -> short the trapped longs. Stop above at
ORH + 0.1*IRB, no target, cover at stop or 15:55. Reuses feed/features/ledger;
short-side risk + fill are local. Observation-only; no broker, no orders.
"""
from __future__ import annotations

from dataclasses import dataclass

from .feed import BarEvent
from .features import compute_features
from .risk import DayState
from .ledger import AuditLedger
from .runner import TickerDay, FORCED_EXIT_TOD

OR_END = "09:44:00"
BUFFER_MULT = 0.1   # stop = ORH + 0.1*IRB
IRB_MULT = 1.0      # max admissible risk = 1.0*IRB
RVOL_TAU = 1.5
GAP_ATR_MAX = 1.5


@dataclass
class ShortOutcome:
    result: str  # stop | eod | no_fill
    fill: float
    exit: float
    r_multiple: float   # (fill - exit)/(stop - fill): POSITIVE when price falls


def simulate_short_outcome(bars_after_entry: list[BarEvent], entry: float,
                           stop: float) -> ShortOutcome:
    """Short fill = first bar open. Stopped when a bar's high reaches the stop
    (most-adverse fill = max(stop, that bar's open)); else cover at the last
    bar's close (15:55 handled by the caller trimming bars). No target."""
    if not bars_after_entry:
        return ShortOutcome("no_fill", entry, entry, 0.0)
    fill = bars_after_entry[0].open
    risk = stop - fill

    def r(exit_px: float) -> float:
        return (fill - exit_px) / risk if risk else 0.0

    if fill >= stop:  # gapped up to/above the stop already -> immediate cover
        return ShortOutcome("stop", fill, fill, r(fill))
    for b in bars_after_entry:
        if b.high >= stop:
            adverse = max(stop, b.open)  # a gap-up open above stop is worse
            return ShortOutcome("stop", fill, adverse, r(adverse))
    last = bars_after_entry[-1].close
    return ShortOutcome("eod", fill, last, r(last))


def run_fb_short_replay(ticker_days: list[TickerDay], risk_dollars: float = 200.0) -> AuditLedger:
    led = AuditLedger()
    for td in ticker_days:
        day = DayState(0.0, 0, td.has_scheduled_event)
        or_bars = [b for b in td.bars if b.ts[11:] <= OR_END]
        if not or_bars:
            continue
        orh = max(b.high for b in or_bars)
        broke_out = False
        prev_close_below = None
        for i, b in enumerate(td.bars):
            tod = b.ts[11:]
            if tod <= OR_END:
                prev_close_below = None
                continue
            if b.close > orh:
                broke_out = True
            close_below = b.close < orh
            if broke_out and prev_close_below is True and close_below:
                baseline = td.cum_vol_baseline_by_ts.get(b.ts)
                irb = td.tr_cum_baseline_by_ts.get(b.ts)
                sec_upto = [x for x in td.sector_bars if x.ts <= b.ts]
                if baseline is not None and irb is not None and sec_upto:
                    f = compute_features(td.bars[: i + 1], sec_upto,
                                         td.prior_atr, td.prior_close, baseline)
                    entry = b.close
                    stop = orh + BUFFER_MULT * irb
                    risk = stop - entry
                    shares = int(risk_dollars / risk) if risk > 0 else 0
                    reason = None
                    if day.has_scheduled_event:
                        reason = "scheduled_event"
                    elif f.rvol <= RVOL_TAU:
                        reason = "rvol_low"
                    elif abs(f.gap_points) >= GAP_ATR_MAX * f.atr:
                        reason = "gap_too_wide"
                    elif risk <= 0:
                        reason = "degenerate_stop"
                    elif risk > IRB_MULT * irb:
                        reason = "risk_too_wide"
                    elif shares <= 0:
                        reason = "no_size"
                    accept = reason is None
                    led.log(ts=b.ts, ticker=td.ticker,
                            stage="signal" if accept else "reject", side="SHORT",
                            entry=entry, invalidation=stop, risk=risk, shares=shares,
                            rvol=f.rvol, orh=orh, gap_points=f.gap_points, atr=f.atr,
                            irb=irb, reject_reason=reason)
                    if accept:
                        exit_bars = [x for x in td.bars[i + 1:] if x.ts[11:] < FORCED_EXIT_TOD]
                        out = simulate_short_outcome(exit_bars, entry, stop)
                        led.log(ts=b.ts, ticker=td.ticker, stage="outcome",
                                result=out.result, fill=out.fill, exit=out.exit,
                                r_multiple=out.r_multiple)
                    break  # registration: FIRST failed-breakout occurrence only, one eval/ticker-day
            prev_close_below = close_below
    return led
