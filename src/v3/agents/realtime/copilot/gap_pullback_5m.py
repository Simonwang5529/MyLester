"""Gap-up trend pullback (5-minute bars, long only). Registration
docs/superpowers/specs/2026-08-26-gap-pullback-5m-registration.md — every
numeric constant below is that registration's own frozen proxy for the
course's visual judgment (gap-and-go, MA support, doji exhaustion), not a
number the course itself gives. Frozen before any replay runs; not to be
retuned based on results.
"""
from __future__ import annotations

from dataclasses import dataclass

from .feed import BarEvent
from .fill import simulate_outcome
from .ledger import AuditLedger
from .runner import FORCED_EXIT_TOD

GAP_MIN = 0.03                 # today's open vs prior close
EMA_PERIOD = 9
SMA_PERIOD = 20
SLOPE_LOOKBACK = 6             # bars (~30min on 5m)
ATR_PERIOD = 14
IMPULSE_MIN_ATR_MULT = 2.0     # session_high - day_open >= this x ATR14 confirms impulse
MA_TOLERANCE = 0.003           # 0.3% distance-to-MA counts as "near support"
DOJI_THRESHOLD = 0.20          # body/range <= this counts as a trigger candle
TARGET_R_MULT = 2.0            # fixed +2R target
DOLLAR_RISK = 10.0             # logged for realism only — does not gate the R-multiple verdict
ADMISSIBILITY_MULT = 1.5       # entry-invalidation distance <= this x ATR14, else reject

MIN_BARS = SMA_PERIOD + SLOPE_LOOKBACK  # 26 — binding minimum same-day history


def _sma(closes: list[float], period: int) -> float | None:
    if len(closes) < period:
        return None
    return sum(closes[-period:]) / period


def _ema(closes: list[float], period: int) -> float | None:
    if len(closes) < period:
        return None
    seed = sum(closes[:period]) / period
    k = 2.0 / (period + 1)
    e = seed
    for c in closes[period:]:
        e = c * k + e * (1 - k)
    return e


def _atr(bars: list[BarEvent], period: int) -> float | None:
    if len(bars) < period + 1:
        return None
    trs = []
    for i in range(len(bars) - period, len(bars)):
        prev_close = bars[i - 1].close
        b = bars[i]
        trs.append(max(b.high - b.low, abs(b.high - prev_close), abs(b.low - prev_close)))
    return sum(trs) / period


@dataclass
class Features:
    price: float
    ema9: float | None
    ema9_prior: float | None
    sma20: float | None
    sma20_prior: float | None
    atr14: float | None
    day_open: float
    session_high: float


def compute_features(bars_so_far: list[BarEvent], day_open: float) -> Features | None:
    """bars_so_far's LAST element is the current bar. bars_so_far must be
    scoped to ONE trading session only (today's bars from the day's first
    RTH bar) — the caller (Task 2/3) is responsible for that scoping, this
    function does no date filtering itself."""
    if len(bars_so_far) < MIN_BARS:
        return None
    closes_all = [b.close for b in bars_so_far]
    current = bars_so_far[-1]
    return Features(
        price=current.close,
        ema9=_ema(closes_all, EMA_PERIOD),
        ema9_prior=_ema(closes_all[:-SLOPE_LOOKBACK], EMA_PERIOD),
        sma20=_sma(closes_all, SMA_PERIOD),
        sma20_prior=_sma(closes_all[:-SLOPE_LOOKBACK], SMA_PERIOD),
        atr14=_atr(bars_so_far[:-1], ATR_PERIOD),
        day_open=day_open,
        session_high=max(b.high for b in bars_so_far),
    )


@dataclass
class Signal:
    ts: str             # confirmation bar's timestamp — the trade's signal ts
    index: int           # confirmation bar's index within the day's bars
    trigger_high: float
    trigger_low: float


def scan_ticker_day(bars: list[BarEvent], prior_close: float | None) -> Signal | None:
    """bars must be one trading day's RTH bars only, in order. Returns the
    first qualifying signal, or None. One entry per ticker-day (registration
    §5 point 10) is enforced by this function returning at most one Signal."""
    if not bars or not prior_close or prior_close <= 0:
        return None
    day_open = bars[0].open
    gap_pct = (day_open - prior_close) / prior_close
    if gap_pct < GAP_MIN:
        return None

    impulse_confirmed = False
    trigger: tuple[float, float] | None = None

    for i in range(MIN_BARS - 1, len(bars)):
        f = compute_features(bars[: i + 1], day_open)
        if f is None or f.ema9 is None or f.sma20 is None \
                or f.ema9_prior is None or f.sma20_prior is None:
            continue
        current = bars[i]

        if impulse_confirmed and current.close < f.sma20:
            return None  # structure broken — dead for the day, no re-arming

        impulse_context = (f.price > f.ema9 > f.sma20
                            and f.ema9 > f.ema9_prior and f.sma20 > f.sma20_prior)
        ma_rising = (f.ema9 > f.sma20
                     and f.ema9 > f.ema9_prior and f.sma20 > f.sma20_prior)

        if not impulse_confirmed:
            if impulse_context and f.atr14 and f.atr14 > 0 \
                    and f.session_high - f.day_open >= IMPULSE_MIN_ATR_MULT * f.atr14:
                impulse_confirmed = True
            continue

        if trigger is None:
            if ma_rising:
                dist_ema9 = abs(current.close - f.ema9) / current.close
                dist_sma20 = abs(current.close - f.sma20) / current.close
                near_support = dist_ema9 <= MA_TOLERANCE or dist_sma20 <= MA_TOLERANCE
                if near_support:
                    rng = current.high - current.low
                    body_ratio = abs(current.close - current.open) / rng if rng else 1.0
                    if body_ratio <= DOJI_THRESHOLD:
                        trigger = (current.high, current.low)
            continue

        if current.close > trigger[0]:
            entry_risk = current.close - trigger[1]
            if f.atr14 and f.atr14 > 0 and entry_risk <= ADMISSIBILITY_MULT * f.atr14:
                return Signal(ts=current.ts, index=i,
                              trigger_high=trigger[0], trigger_low=trigger[1])
            return None  # inadmissibly wide stop relative to ATR14 -- reject, no re-arming

    return None


@dataclass
class TickerDay:
    ticker: str
    day: str
    bars: list[BarEvent]
    prior_close: float | None


def run_gap_pullback_replay(ticker_days: list[TickerDay]) -> AuditLedger:
    led = AuditLedger()
    for td in ticker_days:
        sig = scan_ticker_day(td.bars, td.prior_close)
        if sig is None:
            continue
        entry, invalidation = td.bars[sig.index].close, sig.trigger_low
        risk = entry - invalidation
        target = entry + TARGET_R_MULT * risk
        led.log(ts=sig.ts, ticker=td.ticker, stage="signal", side="LONG",
                entry=entry, invalidation=invalidation, risk=risk,
                shares=DOLLAR_RISK / risk)
        exit_bars = [b for b in td.bars[sig.index + 1:] if b.ts[11:] < FORCED_EXIT_TOD]
        out = simulate_outcome(exit_bars, entry, invalidation, target)
        result = out.result
        if result == "target" and out.exit == out.fill:
            result = "target_gap_through"  # fill already past target on the first exit bar
        led.log(ts=sig.ts, ticker=td.ticker, stage="outcome", result=result,
                fill=out.fill, exit=out.exit, r_multiple=out.r_multiple, target=target)
    return led
