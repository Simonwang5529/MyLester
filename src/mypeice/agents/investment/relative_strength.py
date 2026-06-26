"""Relative Strength Engine.

Scores per-ticker relative strength on two time horizons (1-day and 5-day)
against the benchmark (QQQ) and the same-session peer basket.  Volume is
direction-aware: high volume on an up day confirms strength; high volume on a
down day signals distribution and is treated as a negative.

"Protected" detection is sector-aware when a style-rotation context is
provided: a ticker is Protected only when its sector is currently Weak (as
classified by StyleRotationEngine) yet the ticker itself is holding flat or
outperforming the benchmark — the classic smart-money-defending-a-name signal.

Without rotation context the engine falls back to peer-relative protected
detection (ticker beating basket by >= 2 ppt on above-average volume).
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

# Import sector membership map for sector-aware classification.
# One-directional: relative_strength → style_rotation, never the reverse.
from mypeice.agents.investment.style_rotation import style_for_ticker

RS_MULTIPLIERS: dict[str, float] = {
    "protected": 1.25,
    "strong":    1.10,
    "neutral":   1.00,
    "weak":      0.80,
    "rejected":  0.50,
}

# ── classification thresholds ─────────────────────────────────────────────────
_LEADER_MIN_SCORE = 57.0       # rs_score >= this → "strong" or "protected"
_LAGGARD_MAX_SCORE = 38.0      # rs_score <= this → "weak"
_REJECTED_MAX_SCORE = 42.0     # rs_score <= this AND distribution volume → "rejected"

# Protected (sector-aware path): sector weak, ticker not crashing with it
_PROTECTED_SECTOR_RS1D_MIN = -1.0     # must beat benchmark by at least -1% (i.e. not collapsing)
_PROTECTED_SECTOR_RS5D_MIN = -1.0     # 5-day RS must also be above -1%

# Protected (fallback path, no rotation context)
_PROTECTED_FALLBACK_RS_BASKET = 2.0   # must beat basket by >= 2 ppt
_PROTECTED_FALLBACK_VOL_RATIO = 1.05  # on at least avg volume

# Rejected requires distribution volume: underperformance must be confirmed
_REJECTED_RS1D_THRESHOLD = -1.5       # rs_1d < this to even consider rejection
_REJECTED_VOL_RATIO_MIN = 1.1         # AND vol_ratio >= this (distribution)
# Multi-day confirmation path (lower vol threshold if persistent)
_REJECTED_RS5D_THRESHOLD = -2.0       # rs_5d < this triggers with lower vol bar
_REJECTED_MULTI_VOL_MIN = 0.9         # vol above 0.9x sufficient when 5d confirms


class RelativeStrengthEngine:
    """Score per-ticker relative strength vs benchmark and sector basket."""

    def __init__(self, price_service: Any, *, benchmark: str = "QQQ") -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()

    def analyze(
        self,
        tickers: list[str],
        *,
        style_rotation: dict[str, Any] | None = None,
        include_5d: bool = True,
        include_21d: bool = False,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        """Score tickers and classify each into protected/strong/neutral/weak/rejected.

        Args:
            tickers: Symbols to score.
            style_rotation: Output of StyleRotationEngine.analyze() — when
                provided, "protected" detection becomes sector-aware.
        """
        as_of = as_of or date.today().isoformat()
        symbols = [t.upper() for t in tickers if t]
        quote_map = _safe_quotes(self.price_service, [self.benchmark, *symbols])
        benchmark_quote = quote_map.get(self.benchmark) or _safe_quote(
            self.price_service,
            self.benchmark,
        )
        benchmark_change_1d = float(benchmark_quote.get("change_pct") or 0.0)
        five_day_cache: dict[str, float | None] = {}
        if include_5d:
            five_day_cache[self.benchmark] = _five_day_return(
                self.price_service,
                self.benchmark,
                as_of,
            )
        benchmark_return_5d = five_day_cache.get(self.benchmark) if include_5d else None

        quotes = {s: quote_map.get(s) or _safe_quote(self.price_service, s) for s in symbols}
        basket_mean_1d = _basket_mean(quotes)

        rows: list[dict[str, Any]] = []
        for symbol in symbols:
            q = quotes[symbol]
            row = _score_ticker(
                symbol,
                q,
                benchmark_change_1d=benchmark_change_1d,
                basket_mean_1d=basket_mean_1d,
                price_service=self.price_service,
                as_of=as_of,
                benchmark_return_5d=benchmark_return_5d,
                style_rotation=style_rotation,
                include_5d=include_5d,
                five_day_cache=five_day_cache,
                include_21d=include_21d,
            )
            rows.append(row)

        rows.sort(key=lambda r: r["rs_score"], reverse=True)

        leaders    = [r for r in rows if r["rs_status"] in ("protected", "strong")]
        laggards   = [r for r in rows if r["rs_status"] in ("weak", "rejected")]
        protected  = [r for r in rows if r["rs_status"] == "protected"]
        rejected   = [r for r in rows if r["rs_status"] == "rejected"]

        return {
            "as_of": as_of,
            "benchmark": self.benchmark,
            "benchmark_change_pct": benchmark_change_1d,
            "benchmark_return_5d": benchmark_return_5d,
            "basket_mean_change_pct": (
                round(basket_mean_1d, 3) if basket_mean_1d is not None else None
            ),
            "leaders": leaders,
            "laggards": laggards,
            "protected_names": protected,
            "rejected_names": rejected,
            "tickers": rows,
        }


# ── internal helpers ──────────────────────────────────────────────────────────

def _safe_quote(price_service: Any, ticker: str) -> dict[str, Any]:
    try:
        return price_service.get_current_price(ticker) or {}
    except Exception:
        return {}


def _safe_quotes(price_service: Any, tickers: list[str]) -> dict[str, dict[str, Any]]:
    if hasattr(price_service, "get_current_prices"):
        try:
            return price_service.get_current_prices(tickers) or {}
        except Exception:
            return {}
    return {}


def _basket_mean(quotes: dict[str, dict[str, Any]]) -> float | None:
    changes = [
        float(q["change_pct"])
        for q in quotes.values()
        if q.get("change_pct") is not None
    ]
    return sum(changes) / len(changes) if changes else None


def _five_day_return(price_service: Any, ticker: str, as_of: str) -> float | None:
    """Return 5-trading-day cumulative return for ticker, or None if unavailable."""
    if not hasattr(price_service, "get_price_range"):
        return None
    try:
        start = (date.fromisoformat(as_of) - timedelta(days=10)).isoformat()
        rows = price_service.get_price_range(ticker, start, as_of)
    except Exception:
        return None
    closes = [float(r["close"]) for r in rows if r.get("close") is not None]
    # Need at least 6 closes to compute 5-day return (close[0] → close[-1])
    if len(closes) < 6:
        return None
    entry = closes[-6]
    exit_ = closes[-1]
    if entry <= 0:
        return None
    return round((exit_ - entry) / entry * 100, 4)


def _twenty_one_day_return(price_service: Any, ticker: str, as_of: str) -> float | None:
    """Return 21-trading-day cumulative return as a decimal fraction (not percent).

    Returns decimal (e.g. 0.12 for +12%) to match the price_features["return_21d"]
    convention used in factor_registry momentum scoring: clamp(50 + return_21d * 120).
    """
    if not hasattr(price_service, "get_price_range"):
        return None
    try:
        start = (date.fromisoformat(as_of) - timedelta(days=35)).isoformat()
        rows = price_service.get_price_range(ticker, start, as_of)
    except Exception:
        return None
    closes = [float(r["close"]) for r in rows if r.get("close") is not None]
    if len(closes) < 22:
        return None
    entry = closes[-22]
    exit_ = closes[-1]
    if entry <= 0:
        return None
    return round((exit_ - entry) / entry, 6)


def _score_ticker(
    symbol: str,
    quote: dict[str, Any],
    *,
    benchmark_change_1d: float,
    basket_mean_1d: float | None,
    price_service: Any,
    as_of: str,
    benchmark_return_5d: float | None,
    style_rotation: dict[str, Any] | None,
    include_5d: bool = True,
    five_day_cache: dict[str, float | None] | None = None,
    include_21d: bool = False,
) -> dict[str, Any]:
    change_1d = float(quote.get("change_pct") or 0.0)
    price = float(quote.get("price") or 0.0)
    high = quote.get("high")
    low = quote.get("low")
    vol = quote.get("volume")
    avg_vol = quote.get("avg_volume_20d")

    # ── factor 1: 1-day RS vs benchmark ──────────────────────────────────────
    rs_1d = round(change_1d - benchmark_change_1d, 4)

    # ── factor 2: 5-day RS vs benchmark ──────────────────────────────────────
    ticker_return_5d = None
    if include_5d:
        cache = five_day_cache if five_day_cache is not None else {}
        if symbol not in cache:
            cache[symbol] = _five_day_return(price_service, symbol, as_of)
        ticker_return_5d = cache[symbol]
    rs_5d: float | None = None
    if ticker_return_5d is not None and benchmark_return_5d is not None:
        rs_5d = round(ticker_return_5d - benchmark_return_5d, 4)

    # ── factor 3: 1-day RS vs peer basket ────────────────────────────────────
    rs_vs_basket = round(
        change_1d - (basket_mean_1d if basket_mean_1d is not None else change_1d),
        4,
    )

    # ── factor 4: direction-aware volume ─────────────────────────────────────
    volume_ratio: float | None = None
    if vol is not None and avg_vol and avg_vol > 0:
        volume_ratio = round(vol / avg_vol, 3)

    # ── factor 5 & 6: intraday quality (optional — zero-weighted if unavailable)
    range_quality: float | None = None
    distance_from_low: float | None = None
    if high is not None and low is not None and price > 0:
        day_range = float(high) - float(low)
        if day_range > 0:
            range_quality = round((price - float(low)) / day_range, 4)
            distance_from_low = round((price - float(low)) / price, 4)

    # ── 21-day return (decimal fraction) for momentum scoring ────────────────
    ticker_return_21d: float | None = None
    if include_21d:
        ticker_return_21d = _twenty_one_day_return(price_service, symbol, as_of)

    rs_score = _compute_rs_score(
        rs_1d=rs_1d,
        rs_5d=rs_5d,
        rs_vs_basket=rs_vs_basket,
        change_1d=change_1d,
        volume_ratio=volume_ratio,
        range_quality=range_quality,
        distance_from_low=distance_from_low,
    )

    rs_status = _classify_status(
        symbol=symbol,
        rs_score=rs_score,
        rs_1d=rs_1d,
        rs_5d=rs_5d,
        rs_vs_basket=rs_vs_basket,
        volume_ratio=volume_ratio,
        style_rotation=style_rotation,
    )

    return {
        "ticker": symbol,
        "change_pct": round(change_1d, 4),
        "rs_1d": rs_1d,
        "rs_5d": rs_5d,
        "rs_vs_basket": rs_vs_basket,
        "ticker_return_5d": ticker_return_5d,
        "ticker_return_21d": ticker_return_21d,
        "volume_ratio": volume_ratio,
        "range_quality": range_quality,
        "distance_from_low": distance_from_low,
        "rs_score": round(rs_score, 2),
        "rs_status": rs_status,
        "rs_multiplier": RS_MULTIPLIERS[rs_status],
        "verdict": _verdict(symbol, rs_1d, rs_5d, rs_vs_basket, rs_status, volume_ratio),
    }


def _compute_rs_score(
    *,
    rs_1d: float,
    rs_5d: float | None,
    rs_vs_basket: float,
    change_1d: float,
    volume_ratio: float | None,
    range_quality: float | None,
    distance_from_low: float | None,
) -> float:
    # Normalise RS values: ±5% maps to 0–100 (50 = neutral).
    rs_1d_norm = max(0.0, min(100.0, 50.0 + rs_1d * 10.0))
    basket_norm = max(0.0, min(100.0, 50.0 + rs_vs_basket * 10.0))

    # Direction-aware volume: high vol on up day = confirmation (+);
    # high vol on down day = distribution (-).
    vol_directional_norm = _vol_directional_norm(change_1d, volume_ratio)

    # Intraday quality — only meaningful when price > low > 0.
    rq_norm = (range_quality * 100.0) if range_quality is not None else None
    dfl_norm = (
        max(0.0, min(100.0, distance_from_low * 1000.0))
        if distance_from_low is not None else None
    )

    has_intraday = rq_norm is not None and dfl_norm is not None

    if rs_5d is not None:
        # Full scoring with multi-day context.
        rs_5d_norm = max(0.0, min(100.0, 50.0 + rs_5d * 5.0))  # ±10% → 0–100
        if has_intraday:
            return (
                rs_5d_norm   * 0.30
                + rs_1d_norm * 0.22
                + basket_norm * 0.14
                + vol_directional_norm * 0.18
                + rq_norm    * 0.08   # type: ignore[operator]
                + dfl_norm   * 0.08   # type: ignore[operator]
            )
        else:
            # Redistribute intraday weights to RS and volume.
            return (
                rs_5d_norm   * 0.35
                + rs_1d_norm * 0.27
                + basket_norm * 0.18
                + vol_directional_norm * 0.20
            )
    else:
        # No multi-day data — heavier weight on today's RS.
        if has_intraday:
            return (
                rs_1d_norm  * 0.38
                + basket_norm * 0.22
                + vol_directional_norm * 0.22
                + rq_norm   * 0.09   # type: ignore[operator]
                + dfl_norm  * 0.09   # type: ignore[operator]
            )
        else:
            return (
                rs_1d_norm  * 0.45
                + basket_norm * 0.28
                + vol_directional_norm * 0.27
            )


def _vol_directional_norm(change_1d: float, volume_ratio: float | None) -> float:
    """Volume score that rewards confirmation and penalises distribution.

    1.0x average volume → 50 (neutral).
    Up day with 2x volume → ~80 (strong confirmation).
    Down day with 2x volume → ~20 (distribution — dangerous).
    """
    if volume_ratio is None:
        return 50.0
    ratio = volume_ratio
    # Base: deviation from 1.0x average, scaled.
    excess = ratio - 1.0          # positive = above avg, negative = below avg
    if change_1d >= 0:
        # Up day: above-average volume is bullish.
        return max(0.0, min(100.0, 50.0 + excess * 30.0))
    else:
        # Down day: above-average volume is bearish (distribution).
        return max(0.0, min(100.0, 50.0 - excess * 30.0))


def _sector_status(symbol: str, style_rotation: dict[str, Any]) -> str | None:
    """Return the rotation status for symbol's sector group, or None."""
    groups = style_rotation.get("groups") if isinstance(style_rotation, dict) else None
    if not groups:
        return None
    sector = style_for_ticker(symbol)
    if sector is None:
        return None
    group = groups.get(sector)
    if not isinstance(group, dict):
        return None
    return str(group.get("status") or "unknown")


def _classify_status(
    *,
    symbol: str,
    rs_score: float,
    rs_1d: float,
    rs_5d: float | None,
    rs_vs_basket: float,
    volume_ratio: float | None,
    style_rotation: dict[str, Any] | None,
) -> str:
    vol = volume_ratio or 0.0

    # ── Protected: sector-aware path ─────────────────────────────────────────
    # Requires rotation context telling us the sector is under pressure.
    if style_rotation:
        sector_st = _sector_status(symbol, style_rotation)
        if sector_st == "weak":
            # Sector is weak but this ticker is holding up.
            rs_1d_ok  = rs_1d >= _PROTECTED_SECTOR_RS1D_MIN
            rs_5d_ok  = rs_5d is None or rs_5d >= _PROTECTED_SECTOR_RS5D_MIN
            vol_ok    = vol >= 0.7  # just not ghost volume
            if rs_1d_ok and rs_5d_ok and vol_ok:
                return "protected"

    # ── Protected: fallback peer-relative path ────────────────────────────────
    if (
        rs_score >= _LEADER_MIN_SCORE
        and rs_vs_basket >= _PROTECTED_FALLBACK_RS_BASKET
        and vol >= _PROTECTED_FALLBACK_VOL_RATIO
    ):
        return "protected"

    # ── Strong ────────────────────────────────────────────────────────────────
    if rs_score >= _LEADER_MIN_SCORE:
        return "strong"

    # ── Rejected: distribution volume confirms underperformance ───────────────
    if rs_1d < _REJECTED_RS1D_THRESHOLD and vol >= _REJECTED_VOL_RATIO_MIN:
        return "rejected"
    # Multi-day confirmation path (lower vol bar when 5d also weak).
    if (
        rs_5d is not None
        and rs_5d < _REJECTED_RS5D_THRESHOLD
        and rs_1d < -1.0
        and rs_vs_basket < -1.0
        and vol >= _REJECTED_MULTI_VOL_MIN
    ):
        return "rejected"

    # ── Weak ──────────────────────────────────────────────────────────────────
    if rs_score <= _LAGGARD_MAX_SCORE:
        return "weak"

    return "neutral"


def _verdict(
    symbol: str,
    rs_1d: float,
    rs_5d: float | None,
    rs_vs_basket: float,
    status: str,
    volume_ratio: float | None,
) -> str:
    vol_note = ""
    if volume_ratio is not None:
        if volume_ratio >= 1.3:
            vol_note = f" {volume_ratio:.1f}x vol confirms."
        elif volume_ratio >= 1.1 and status in ("rejected", "weak"):
            vol_note = f" {volume_ratio:.1f}x vol — distribution."
    five_day = f" 5d RS {rs_5d:+.1f}%." if rs_5d is not None else ""
    if status == "protected":
        return (
            f"{symbol} is being protected inside sector weakness."
            f" Today {rs_1d:+.1f}% vs QQQ.{five_day}{vol_note}"
        )
    if status == "strong":
        return f"{symbol} outperforming benchmark by {rs_1d:+.1f}% today.{five_day}{vol_note}"
    if status == "rejected":
        return (
            f"{symbol} rejected — underperforming {rs_1d:+.1f}% vs QQQ."
            f"{five_day}{vol_note}"
        )
    if status == "weak":
        return f"{symbol} lagging benchmark by {abs(rs_1d):.1f}% today.{five_day}"
    return f"{symbol} tracking inline with market ({rs_1d:+.1f}% vs QQQ).{five_day}"
