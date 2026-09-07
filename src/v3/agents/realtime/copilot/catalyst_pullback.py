"""Catalyst (earnings-beat) + first-pullback (VWAP reclaim), LONG.
Registration 2026-07-21-catalyst-pullback-registration.md. Selection-first:
only trades on beat-reaction days; intraday timing = VWAP-reclaim after an
impulse+pullback. VWAP/RVOL computed inline (no sector dependency).
Observation-only; no broker, no orders.
"""
from __future__ import annotations

from datetime import date, timedelta

from .feed import BarEvent
from .ledger import AuditLedger
from .runner import TickerDay, FORCED_EXIT_TOD

OR_END = "09:44:00"
SURPRISE_MIN = 2.0
RVOL_TAU = 1.5
IRB_MULT = 1.0


def reaction_days(earnings_records: list[dict], sessions: list[str],
                  surprise_min: float = SURPRISE_MIN) -> set[str]:
    """Beat-reaction sessions: post-market beat -> next session; pre-market/
    blank -> session on/after reportedDate. `sessions` = sorted trading days."""
    sset = sessions
    out: set[str] = set()
    for e in earnings_records:
        try:
            sp = float(e.get("surprisePercentage"))
        except (TypeError, ValueError):
            continue
        if sp < surprise_min:
            continue
        rd = e.get("reportedDate")
        if not rd:
            continue
        post = str(e.get("reportTime", "")).lower() == "post-market"
        # first session strictly after rd (post) or on/after rd (pre)
        cand = [s for s in sset if (s > rd if post else s >= rd)]
        if cand:
            out.add(cand[0])
    return out


def _vwap(bars: list[BarEvent]) -> float:
    num = sum(((b.high + b.low + b.close) / 3.0) * b.volume for b in bars)
    den = sum(b.volume for b in bars)
    return num / den if den else bars[-1].close


def run_catalyst_pullback_replay(ticker_days: list[TickerDay],
                                 catalyst_days_by_ticker: dict[str, set[str]],
                                 risk_dollars: float = 200.0) -> AuditLedger:
    led = AuditLedger()
    for td in ticker_days:
        if td.day not in catalyst_days_by_ticker.get(td.ticker, set()):
            continue  # not a beat-reaction day -> no trades
        if td.bars[0].open <= td.prior_close:
            led.log(ts=td.day, ticker=td.ticker, stage="reject", reject_reason="no_gap_up")
            continue
        impulse = False
        pulled_back = False
        pb_low: float | None = None
        for i, b in enumerate(td.bars):
            if b.ts[11:] <= OR_END:
                continue
            baseline = td.cum_vol_baseline_by_ts.get(b.ts)
            irb = td.tr_cum_baseline_by_ts.get(b.ts)
            if baseline is None or irb is None:
                continue
            bars_so_far = td.bars[: i + 1]
            vwap = _vwap(bars_so_far)
            if b.close > vwap and not pulled_back:
                impulse = True
            if impulse and not pulled_back and b.close < vwap:
                pulled_back = True
                pb_low = b.low
                continue
            if pulled_back and b.close < vwap:
                pb_low = min(pb_low, b.low)
                continue
            if impulse and pulled_back and b.close > vwap:  # reclaim -> trigger
                rvol = sum(x.volume for x in bars_so_far) / baseline if baseline else 0.0
                entry = b.close
                risk = entry - pb_low
                shares = int(risk_dollars / risk) if risk > 0 else 0
                reason = None
                if rvol <= RVOL_TAU:
                    reason = "rvol_low"
                elif risk <= 0:
                    reason = "degenerate_stop"
                elif risk > IRB_MULT * irb:
                    reason = "risk_too_wide"
                elif shares <= 0:
                    reason = "no_size"
                accept = reason is None
                led.log(ts=b.ts, ticker=td.ticker, stage="signal" if accept else "reject",
                        side="LONG", entry=entry, invalidation=pb_low, risk=risk,
                        shares=shares, rvol=rvol, vwap=vwap, irb=irb, reject_reason=reason)
                if accept:
                    exit_bars = [x for x in td.bars[i + 1:] if x.ts[11:] < FORCED_EXIT_TOD]
                    out = _long_outcome(exit_bars, entry, pb_low)
                    led.log(ts=b.ts, ticker=td.ticker, stage="outcome", result=out[0],
                            fill=out[1], exit=out[2], r_multiple=out[3])
                break  # first-pullback reclaim only, one eval/ticker-day
    return led


def _long_outcome(bars_after, entry, stop):
    if not bars_after:
        return ("no_fill", entry, entry, 0.0)
    fill = bars_after[0].open
    risk = fill - stop
    def r(x): return (x - fill) / risk if risk else 0.0
    if fill <= stop:
        return ("stop", fill, fill, r(fill))
    for b in bars_after:
        if b.low <= stop:
            adverse = min(stop, b.open)
            return ("stop", fill, adverse, r(adverse))
    last = bars_after[-1].close
    return ("eod", fill, last, r(last))
