from __future__ import annotations

from dataclasses import dataclass, field

from .feed import BarEvent, as_of_views
from .features import compute_features
from .detector import detect_orb
from .risk import DayState, evaluate_risk
from .card import build_card
from .fill import simulate_outcome
from .ledger import AuditLedger


@dataclass
class TickerDay:
    ticker: str
    day: str
    bars: list[BarEvent]
    sector_bars: list[BarEvent]
    prior_atr: float
    prior_close: float
    cum_vol_baseline_by_ts: dict[str, float]
    has_scheduled_event: bool
    earnings_soon: bool
    # v3 registration: same-time intraday-range baselines (cumulative-TR median
    # and single-bar-TR median at each minute over the prior 20 days)
    tr_cum_baseline_by_ts: dict[str, float] = field(default_factory=dict)
    bar_tr_median_by_ts: dict[str, float] = field(default_factory=dict)


FORCED_EXIT_TOD = "15:55:00"  # v3: outcome sees only bars strictly before this


def run_replay(ticker_days: list[TickerDay], risk_dollars: float = 200.0) -> AuditLedger:
    led = AuditLedger()
    for td in ticker_days:
        day = DayState(realized_loss=0.0, consecutive_losses=0,
                       has_scheduled_event=td.has_scheduled_event)
        for i, bars_so_far in as_of_views(td.bars):
            ts = bars_so_far[-1].ts
            baseline = td.cum_vol_baseline_by_ts.get(ts)
            if baseline is None:
                continue  # only evaluate minutes with a same-time baseline
            sec_upto = [b for b in td.sector_bars if b.ts <= ts]
            if not sec_upto:
                continue  # no sector state at ts yet -> cannot evaluate without look-ahead
            irb = td.tr_cum_baseline_by_ts.get(ts)
            if irb is None:
                continue  # no same-time TR baseline at this minute
            f = compute_features(bars_so_far, sec_upto,
                                 td.prior_atr, td.prior_close, baseline)
            if not detect_orb(f):
                continue
            rd = evaluate_risk(f, day, risk_dollars, irb=irb)
            card = build_card(td.ticker, f, rd, risk_dollars, td.earnings_soon)
            led.log(ts=ts, ticker=td.ticker, stage="signal" if rd.accept else "reject",
                    status=card.status, shares=card.shares, entry=card.entry,
                    invalidation=card.invalidation, target=card.target,
                    reject_reason=card.reject_reason,
                    rvol=f.rvol, vwap=f.vwap, orh=f.orh, orl=f.orl,
                    sector_return=f.sector_return, gap_points=f.gap_points, atr=f.atr,
                    irb=irb,
                    setup=card.setup, sector_confirmation=card.sector_confirmation,
                    earnings_proximity=card.earnings_proximity)
            if not rd.accept:
                continue
            exit_bars = [b for b in td.bars[i + 1:] if b.ts[11:] < FORCED_EXIT_TOD]
            out = simulate_outcome(exit_bars, rd.entry, rd.invalidation, rd.target)
            led.log(ts=ts, ticker=td.ticker, stage="outcome", result=out.result,
                    fill=out.fill, exit=out.exit, r_multiple=out.r_multiple)
            break  # one entry per ticker-day (no averaging)
    return led
