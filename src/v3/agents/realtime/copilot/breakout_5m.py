"""Tight base breakout (5-minute bars). Registration
docs/superpowers/specs/2026-08-26-breakout-5m-registration.md — every
numeric constant below is that registration's own frozen proxy for the
course's visual judgment ("rising 20MA", "tight base", "volume spike on
breakout"), not a number the course itself gives. Frozen before any replay
runs; not to be retuned based on results.
"""
from __future__ import annotations

from dataclasses import dataclass

from .feed import BarEvent, as_of_views
from .fill import simulate_outcome
from .ledger import AuditLedger
from .runner import FORCED_EXIT_TOD

SMA_PERIOD = 20
SMA_SLOPE_LOOKBACK = 12       # bars (~1h on 5m) — trend-gate slope lookback
ATR_PERIOD = 14
BASE_BARS = 8                  # ~40 min base window
TIGHTNESS_MULT = 1.5           # base range <= TIGHTNESS_MULT x ATR14
VOLUME_MULT = 1.5              # breakout-bar volume >= VOLUME_MULT x base avg volume
ADMISSIBILITY_MULT = 1.5       # stop distance <= ADMISSIBILITY_MULT x ATR14

MIN_BARS = SMA_PERIOD + SMA_SLOPE_LOOKBACK  # 32 — the binding minimum-history requirement


@dataclass
class Features:
    price: float
    sma20: float | None
    sma20_prior: float | None
    atr14: float | None
    base_high: float
    base_low: float
    base_avg_volume: float
    bar_volume: float


def _sma(closes: list[float], period: int) -> float | None:
    if len(closes) < period:
        return None
    return sum(closes[-period:]) / period


def _atr(bars: list[BarEvent], period: int) -> float | None:
    if len(bars) < period + 1:
        return None
    trs = []
    for i in range(len(bars) - period, len(bars)):
        prev_close = bars[i - 1].close
        b = bars[i]
        trs.append(max(b.high - b.low, abs(b.high - prev_close), abs(b.low - prev_close)))
    return sum(trs) / period


def compute_features(bars_so_far: list[BarEvent]) -> Features | None:
    """bars_so_far's LAST element is the current (potential trigger) bar.
    The base window is the BASE_BARS bars strictly before it — no lookahead
    into the current bar anywhere in this function."""
    if len(bars_so_far) < MIN_BARS:
        return None
    current = bars_so_far[-1]
    base = bars_so_far[-1 - BASE_BARS:-1]
    closes_all = [b.close for b in bars_so_far]
    sma20 = _sma(closes_all, SMA_PERIOD)
    sma20_prior = _sma(closes_all[:-SMA_SLOPE_LOOKBACK], SMA_PERIOD)
    atr14 = _atr(bars_so_far[:-1], ATR_PERIOD)
    return Features(
        price=current.close,
        sma20=sma20,
        sma20_prior=sma20_prior,
        atr14=atr14,
        base_high=max(b.high for b in base),
        base_low=min(b.low for b in base),
        base_avg_volume=sum(b.volume for b in base) / len(base),
        bar_volume=current.volume,
    )


def detect_breakout_long(f: Features) -> bool:
    if f.sma20 is None or f.sma20_prior is None or f.atr14 is None or f.atr14 <= 0:
        return False
    if not (f.sma20 > f.sma20_prior and f.price > f.sma20):
        return False
    if (f.base_high - f.base_low) > TIGHTNESS_MULT * f.atr14:
        return False
    if f.price <= f.base_high:
        return False
    if f.bar_volume < VOLUME_MULT * f.base_avg_volume:
        return False
    return True


def detect_breakout_short(f: Features) -> bool:
    if f.sma20 is None or f.sma20_prior is None or f.atr14 is None or f.atr14 <= 0:
        return False
    if not (f.sma20 < f.sma20_prior and f.price < f.sma20):
        return False
    if (f.base_high - f.base_low) > TIGHTNESS_MULT * f.atr14:
        return False
    if f.price >= f.base_low:
        return False
    if f.bar_volume < VOLUME_MULT * f.base_avg_volume:
        return False
    return True


@dataclass
class RiskDecision:
    accept: bool
    reason: str
    entry: float
    invalidation: float
    target: float | None  # always None — no profit target, see registration §5


def evaluate_risk_long(f: Features) -> RiskDecision:
    entry, invalidation = f.price, f.base_low
    dist = entry - invalidation
    if dist <= 0:
        return RiskDecision(False, "degenerate_stop", entry, invalidation, None)
    if f.atr14 is None or f.atr14 <= 0:
        return RiskDecision(False, "no_atr", entry, invalidation, None)
    if dist > ADMISSIBILITY_MULT * f.atr14:
        return RiskDecision(False, "stop_too_wide", entry, invalidation, None)
    return RiskDecision(True, "ok", entry, invalidation, None)


def evaluate_risk_short(f: Features) -> RiskDecision:
    entry, invalidation = f.price, f.base_high
    dist = invalidation - entry
    if dist <= 0:
        return RiskDecision(False, "degenerate_stop", entry, invalidation, None)
    if f.atr14 is None or f.atr14 <= 0:
        return RiskDecision(False, "no_atr", entry, invalidation, None)
    if dist > ADMISSIBILITY_MULT * f.atr14:
        return RiskDecision(False, "stop_too_wide", entry, invalidation, None)
    return RiskDecision(True, "ok", entry, invalidation, None)


@dataclass
class ShortOutcome:
    result: str  # stop | eod | no_fill
    fill: float
    exit: float
    r_multiple: float  # (fill - exit) / (stop - entry): POSITIVE when price falls


def simulate_short_outcome(bars_after_entry: list[BarEvent], entry: float,
                           stop: float) -> ShortOutcome:
    """Mirrors fill.py's simulate_outcome but for the short side (that
    function's stop/target-touch logic assumes long semantics and is not
    reusable here as-is) — same shape as the existing failed_breakout.py
    short-fill helper: next-bar-open fill, most-adverse resolution, no
    target (stop or forced-EOD only, per registration §5)."""
    if not bars_after_entry:
        return ShortOutcome("no_fill", entry, entry, 0.0)
    fill = bars_after_entry[0].open
    risk = stop - entry  # planned entry, not realized fill — matches fill.py's long-side convention

    def r(exit_px: float) -> float:
        return (fill - exit_px) / risk if risk else 0.0

    if fill >= stop:
        return ShortOutcome("stop", fill, fill, r(fill))
    for b in bars_after_entry:
        if b.high >= stop:
            adverse = max(stop, b.open)
            return ShortOutcome("stop", fill, adverse, r(adverse))
    last = bars_after_entry[-1].close
    return ShortOutcome("eod", fill, last, r(last))


@dataclass
class TickerDay:
    ticker: str
    day: str
    bars: list[BarEvent]


def run_breakout_replay(ticker_days: list[TickerDay]) -> AuditLedger:
    led = AuditLedger()
    for td in ticker_days:
        for i, bars_so_far in as_of_views(td.bars):
            f = compute_features(bars_so_far)
            if f is None:
                continue
            ts = bars_so_far[-1].ts
            is_long = detect_breakout_long(f)
            is_short = detect_breakout_short(f)
            if not is_long and not is_short:
                continue
            side = "LONG" if is_long else "SHORT"
            rd = evaluate_risk_long(f) if is_long else evaluate_risk_short(f)
            led.log(ts=ts, ticker=td.ticker,
                    stage="signal" if rd.accept else "reject", side=side,
                    entry=rd.entry, invalidation=rd.invalidation,
                    risk=abs(rd.entry - rd.invalidation),
                    reject_reason=None if rd.accept else rd.reason)
            if not rd.accept:
                continue
            exit_bars = [b for b in td.bars[i + 1:] if b.ts[11:] < FORCED_EXIT_TOD]
            if is_long:
                out = simulate_outcome(exit_bars, rd.entry, rd.invalidation, rd.target)
            else:
                out = simulate_short_outcome(exit_bars, rd.entry, rd.invalidation)
            led.log(ts=ts, ticker=td.ticker, stage="outcome", result=out.result,
                    fill=out.fill, exit=out.exit, r_multiple=out.r_multiple)
            break  # one accepted entry per ticker-day
    return led
