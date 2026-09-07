"""Hard filters, derived features, 0-100 tradability score, ranking (spec §5.3).

Pure by design: `now` and every threshold arrive as arguments, so a rank is
reproducible from a fixture instead of a live session, and stream.py /
universe_builder.py can be built in parallel with this. Quotes and universe
entries are read by attribute rather than imported, for the same reason.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from math import log10
from typing import Any
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
MARKET_OPEN = time(9, 30)
RVOL_BUCKET_MINUTES = 5
LIQUIDITY_FULL_MARKS_MULTIPLE = 10.0   # ADV at 10x the floor scores 100
ATR_BAR_DIVISOR = 78                   # 5-minute bars in a 6.5h session (spec §11)


@dataclass(frozen=True)
class ScanRow:
    symbol: str
    price: float
    bid: float
    ask: float
    spread: float
    spread_pct: float
    volume: float
    adv_20d: float
    rvol: float | None
    gap_pct: float
    change_pct: float
    atr: float
    atr_pct: float
    float_shares: float
    market_cap: float
    score: float          # 0-100
    status: str           # "A+" | "WATCH" | "SECONDARY"


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


# --------------------------------------------------------------------------
# derived features
# --------------------------------------------------------------------------


def spread_band_cap(price: float, config: dict) -> float | None:
    """Absolute cent cap for this price's band; None above the top band.
    Spec §5 is explicit that the one-cent figure is a band, never a constant."""
    for band in config["filters"]["spread_bands"]:
        if price <= band["max_price"]:
            return float(band["max_spread"])
    return None


def spread_ok(price: float, spread: float, spread_pct: float, config: dict) -> bool:
    """Two-part test (spec §5): the spread must clear BOTH its band's cent cap
    AND max_spread_pct. Either half alone lets a bad fill through -- 4c on a $50
    name is only 8bp but eats a third of a $0.12 stop, and 1c on a $5 name is
    inside the cent cap while already costing 20bp."""
    cap = spread_band_cap(price, config)
    if cap is None:
        return False
    return spread <= cap and spread_pct <= config["filters"]["max_spread_pct"]


def compute_gap_pct(
    last: float | None,
    open_price: float | None,
    prev_close: float | None,
    now: datetime,
) -> float | None:
    """Session decides which formula applies, not data availability (spec §8):
    before 09:30 ET there is no regular open so premarket uses `last`; from
    09:30 the regular open is the only admissible numerator, because letting an
    extended-hours print stand in would quietly become the gap. None when the
    session's own input is absent -- the caller rejects rather than substitutes."""
    if prev_close is None or prev_close <= 0:
        return None
    premarket = now.astimezone(EASTERN).time() < MARKET_OPEN
    numerator = last if premarket else open_price
    if numerator is None:
        return None
    return (numerator - prev_close) / prev_close


def rvol_bucket(now: datetime) -> int | None:
    """Minutes since 09:30 ET floored to the 5-minute mark. None before the open
    and inside the first bucket, where no cumulative baseline exists yet."""
    eastern = now.astimezone(EASTERN)
    minutes = (eastern.hour * 60 + eastern.minute) - (
        MARKET_OPEN.hour * 60 + MARKET_OPEN.minute
    )
    if minutes < RVOL_BUCKET_MINUTES:
        return None
    return (minutes // RVOL_BUCKET_MINUTES) * RVOL_BUCKET_MINUTES


def compute_rvol(
    volume: float | None, baseline: dict[int, float] | None, now: datetime
) -> float | None:
    """Time-of-day RVOL (spec §7): today's cumulative volume against the median
    cumulative volume at this same minute of past sessions. The naive
    current/daily-average form reads ~0.2x for every symbol at 10:00, which is
    exactly when this scanner runs. None on a missing or non-positive baseline
    rather than a division blow-up."""
    bucket = rvol_bucket(now)
    if bucket is None or volume is None:
        return None
    median_volume = (baseline or {}).get(bucket)
    if median_volume is None or median_volume <= 0:
        return None
    return volume / median_volume


# --------------------------------------------------------------------------
# hard rejects (spec §18)
# --------------------------------------------------------------------------


def hard_rejects(quote: Any, entry: Any, now: datetime, config: dict) -> list[str]:
    """Spec §18 failures are rejects, never score deductions: a symbol that
    fails one of these is untradeable for this strategy, and a merely lower
    score would still float it to the top of a quiet day."""
    if entry is None:
        return ["not_in_universe"]
    filters = config["filters"]
    bid = getattr(quote, "bid", None)
    ask = getattr(quote, "ask", None)
    last = getattr(quote, "last", None)
    ts = getattr(quote, "ts", None)

    blocking: list[str] = []
    if None in (bid, ask, last) or bid <= 0 or ask <= 0 or last <= 0:
        blocking.append("missing_quote")
    if ts is None or (now - ts).total_seconds() > config["stream"]["max_quote_age_seconds"]:
        blocking.append("stale_quote")
    if blocking:
        return blocking     # nothing below is meaningful without a usable quote

    reasons: list[str] = []
    if last < filters["min_price"]:
        reasons.append("price_below_min")
    if last > filters["max_price"]:
        reasons.append("price_above_max")
    spread = ask - bid
    if not spread_ok(last, spread, spread / ((bid + ask) / 2.0), config):
        reasons.append("spread_too_wide")
    if (getattr(entry, "adv_20d", 0.0) or 0.0) < filters["min_adv"]:
        reasons.append("adv_too_thin")
    if (getattr(entry, "market_cap", 0.0) or 0.0) < filters["min_market_cap"]:
        reasons.append("market_cap_too_small")
    if (getattr(entry, "float_shares", 0.0) or 0.0) < filters["min_float"]:
        reasons.append("float_too_small")
    if (getattr(entry, "atr14", 0.0) or 0.0) / last > filters["max_atr_pct"]:
        reasons.append("atr_pct_too_hot")
    # An unmeasurable RVOL (premarket, or no baseline for this bucket) is not a
    # cold RVOL; it scores zero further down instead of being rejected here.
    rvol = compute_rvol(
        getattr(quote, "volume", None), getattr(entry, "rvol_baseline", None), now
    )
    if rvol is not None and rvol < filters["min_rvol"]:
        reasons.append("rvol_too_cold")
    prev_close = getattr(quote, "prev_close", None) or getattr(entry, "prev_close", None)
    if compute_gap_pct(last, getattr(quote, "open_price", None), prev_close, now) is None:
        reasons.append("no_gap_reference")
    return reasons


# --------------------------------------------------------------------------
# score components (each 0-100, weighted in compute_score)
# --------------------------------------------------------------------------


def score_liquidity(adv_20d: float, config: dict) -> float:
    """Log-scaled against the ADV floor so 10x the floor is full marks: a
    50M-share name is not ten times more tradeable than a 5M-share one on a
    dimension where both are simply liquid enough."""
    floor = config["filters"]["min_adv"]
    if adv_20d <= floor or floor <= 0:
        return 0.0
    return _clamp(
        100.0 * log10(adv_20d / floor) / log10(LIQUIDITY_FULL_MARKS_MULTIPLE)
    )


def score_spread(price: float, spread: float, config: dict) -> float:
    """Linear inside the band: at the band's cent cap this scores ~0, since a
    spread at the cap is the worst fill the filter still admits."""
    cap = spread_band_cap(price, config)
    if cap is None or cap <= 0:
        return 0.0
    return _clamp(100.0 * (1.0 - spread / cap))


def score_rvol(rvol: float | None, config: dict) -> float:
    """Interpolated along the spec §7 ladder; at or above the top rung is full
    marks. An unmeasured RVOL earns nothing rather than a default -- it must not
    outrank a symbol whose participation was actually observed."""
    ladder = config["scoring"]["rvol_ladder"]
    if rvol is None or rvol <= ladder[0]:
        return 0.0
    if rvol >= ladder[-1]:
        return 100.0
    step = 100.0 / (len(ladder) - 1)
    for i in range(1, len(ladder)):
        if rvol < ladder[i]:
            within = (rvol - ladder[i - 1]) / (ladder[i] - ladder[i - 1])
            return (i - 1 + within) * step
    return 100.0


def score_stop_quality(spread: float, atr14: float, config: dict) -> float:
    """Expected noise against the $0.15 stop ceiling (spec §11). A name whose
    routine wiggle is as large as the stop cannot be traded on this strategy at
    all, so it scores 0 rather than slightly less.

    ponytail: atr14/78 is a per-bar ATR proxy standing in for spec §11's real
    median_1m_range; swap it for the true median once V2's 1-minute aggregator
    lands, the ceiling here is that a proxy cannot see intrabar jumpiness.
    """
    ceiling = config["scoring"]["max_stop_noise"]
    noise = max(spread * 2.0, (atr14 / ATR_BAR_DIVISOR) * 0.25)
    return _clamp(100.0 * (1.0 - noise / ceiling))


def score_gap(gap_pct: float, config: dict) -> float:
    """Peak credit inside the 2-8% band and DECAYING above it (spec §8): a 15%
    gap is not better than a 5% one, it is a wider spread and worse slippage."""
    scoring = config["scoring"]
    low = scoring["gap_ideal_low"]
    high = scoring["gap_ideal_high"]
    ceiling = scoring["gap_decay_ceiling"]
    gap = abs(gap_pct)
    if gap <= 0:
        return 0.0
    if gap < low:
        return _clamp(100.0 * gap / low)
    if gap <= high:
        return 100.0
    if gap >= ceiling:
        return 0.0
    return _clamp(100.0 * (ceiling - gap) / (ceiling - high))


def compute_score(
    *,
    price: float,
    spread: float,
    adv_20d: float,
    rvol: float | None,
    atr14: float,
    gap_pct: float,
    config: dict,
) -> float:
    """Weighted sum of the five components V1 can genuinely compute. The weights
    must sum to 100 or the §19 buckets (85/75/65) stop meaning what they say --
    which is silent, so it is checked rather than assumed."""
    weights = config["scoring"]["weights"]
    total = sum(weights.values())
    if round(total, 6) != 100:
        raise ValueError(f"scoring weights must sum to 100, got {total}")
    components = {
        "liquidity": score_liquidity(adv_20d, config),
        "spread": score_spread(price, spread, config),
        "rvol": score_rvol(rvol, config),
        "stop_quality": score_stop_quality(spread, atr14, config),
        "gap": score_gap(gap_pct, config),
    }
    return sum(value * weights[name] for name, value in components.items()) / 100.0


def status_for(score: float, config: dict) -> str | None:
    """None means "below the display floor" -- excluded from the output
    entirely (spec §19), not shown with a fourth label."""
    display = config["display"]
    if score >= display["strong_candidate_score"]:
        return "A+"
    if score >= display["watch_score"]:
        return "WATCH"
    if score >= display["min_display_score"]:
        return "SECONDARY"
    return None


# --------------------------------------------------------------------------
# ranking
# --------------------------------------------------------------------------


def rank(
    quotes: dict[str, Any], universe: dict[str, Any], now: datetime, config: dict
) -> list[ScanRow]:
    """Filter, score, bucket, sort. Symbol is the tiebreak so an unchanged
    market produces an unchanged table instead of a shuffling one."""
    rows: list[ScanRow] = []
    for symbol, quote in quotes.items():
        entry = universe.get(symbol)
        if hard_rejects(quote, entry, now, config):
            continue
        bid, ask, last = quote.bid, quote.ask, quote.last
        spread = ask - bid
        spread_pct = spread / ((bid + ask) / 2.0)
        volume = getattr(quote, "volume", None) or 0.0
        prev_close = getattr(quote, "prev_close", None) or entry.prev_close
        gap_pct = compute_gap_pct(last, getattr(quote, "open_price", None), prev_close, now)
        rvol = compute_rvol(volume, getattr(entry, "rvol_baseline", None), now)
        score = compute_score(
            price=last,
            spread=spread,
            adv_20d=entry.adv_20d,
            rvol=rvol,
            atr14=entry.atr14,
            gap_pct=gap_pct,
            config=config,
        )
        status = status_for(score, config)
        if status is None:
            continue
        rows.append(
            ScanRow(
                symbol=symbol,
                price=last,
                bid=bid,
                ask=ask,
                spread=spread,
                spread_pct=spread_pct,
                volume=volume,
                adv_20d=entry.adv_20d,
                rvol=rvol,
                gap_pct=gap_pct,
                change_pct=(last - prev_close) / prev_close,
                atr=entry.atr14,
                atr_pct=entry.atr14 / last,
                float_shares=entry.float_shares,
                market_cap=entry.market_cap,
                score=score,
                status=status,
            )
        )
    rows.sort(key=lambda row: (-row.score, row.symbol))
    return rows
