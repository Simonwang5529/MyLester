"""Daily universe build for the real-time scanner (spec §5.2).

Everything here is a SLOW-MOVING fact — market cap, float, ADV, ATR, the RVOL
baseline. They are refreshed once (~08:00 ET) and cached to
`runtime/daytrading_copilot/universe_YYYY-MM-DD.json`; pulling any of them per
tick would spend a vendor quota on a number that cannot have changed.

Typical market-wide run (the seed file stays supported for a narrower one). Note
the two config arguments: the screens take the flat `universe:` sub-block, the
trend layer takes the WHOLE file and indexes `["trend"]` itself.

    symbols = market_symbols()
    survivors, funnel = screen_market(symbols, yfinance_bulk_daily,
                                      yfinance_fundamentals, cfg["universe"],
                                      trend_config=cfg)
    entries = build_universe(survivors, yfinance_fundamentals, yfinance_bars,
                             cfg["universe"], trend_config=cfg)
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from . import trend as trend_mod

log = logging.getLogger(__name__)

BAR_MINUTES = 5          # intraday bar size the RVOL baseline is bucketed on
_ATR_PERIOD = 14
_ADV_SESSIONS = 20
_EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class UniverseEntry:
    symbol: str
    market_cap: float
    float_shares: float
    adv_20d: float                     # 20-session average daily volume (shares)
    atr14: float                       # daily ATR(14) in dollars (Wilder)
    prev_close: float                  # prior regular-session close
    rvol_baseline: dict[int, float]    # minutes-since-open -> median CUMULATIVE volume
    # None means the build ran without a trend_config at all, NOT "downtrend" --
    # defaulted so every pre-trend construction site keeps working.
    daily_trend: trend_mod.DailyTrend | None = None


def atr14(daily_bars: list[dict[str, Any]]) -> float | None:
    """Wilder's ATR(14) in dollars. Needs 15 bars, not 14: the first bar only
    supplies the prior close for the first true range. Returns None rather than
    a short-window guess — ATR% is a hard reject downstream, so a fabricated
    value would silently admit or exclude a name."""
    if len(daily_bars) < _ATR_PERIOD + 1:
        return None
    true_ranges: list[float] = []
    for prev, bar in zip(daily_bars, daily_bars[1:]):
        high, low, prev_close = bar.get("high"), bar.get("low"), prev.get("close")
        if high is None or low is None or prev_close is None:
            return None
        true_ranges.append(
            max(high - low, abs(high - prev_close), abs(low - prev_close))
        )
    atr = sum(true_ranges[:_ATR_PERIOD]) / _ATR_PERIOD
    for true_range in true_ranges[_ATR_PERIOD:]:
        atr = (atr * (_ATR_PERIOD - 1) + true_range) / _ATR_PERIOD
    return atr


def rvol_baseline(sessions: list[list[dict[str, Any]]]) -> dict[int, float]:
    """minutes-since-open (5, 10, ... 390) -> median across sessions of that
    session's CUMULATIVE volume up to that mark.

    Cumulative, not per-bar: the scanner divides the live day's running total by
    this, so a per-bar baseline would read ~78x hot by the close. Sessions of
    unequal length simply contribute to fewer marks.

    # ponytail: the mark is the bar's position (5, 10, ...), which assumes
    # contiguous 5-minute regular-session bars starting at the open — what
    # `yfinance_bars` requests. A vendor gap would shift that session's later
    # marks by one bar; upgrade path is to key off each bar's timestamp.
    """
    per_mark: dict[int, list[float]] = {}
    for bars in sessions:
        running = 0.0
        for index, bar in enumerate(bars):
            volume = bar.get("volume")
            if volume is None:
                break       # the rest of this session's running total is unknowable
            running += float(volume)
            per_mark.setdefault((index + 1) * BAR_MINUTES, []).append(running)
    return {mark: median(values) for mark, values in sorted(per_mark.items())}


def passes_screens(
    symbol: str,
    price: float | None,
    market_cap: float | None,
    float_shares: float | None,
    adv_20d: float | None,
    config: dict[str, Any],
) -> bool:
    """Static daily screens, all thresholds from the YAML `universe:` block.

    A missing datum is a reject, never a default: defaulting a fundamental would
    admit exactly the illiquid names the screens exist to keep out. `symbol` is
    unused by the thresholds — it stays in the frozen signature so a caller can
    name the reject.
    """
    if price is None or market_cap is None or float_shares is None or adv_20d is None:
        return False
    return (
        config["min_price"] <= price <= config["max_price"]
        and market_cap > config["min_market_cap"]
        and float_shares > config["min_float"]
        and adv_20d > config["min_adv"]
    )


def _adv_20d(daily_bars: list[dict[str, Any]]) -> float | None:
    """None unless a full 20 sessions are present — an ADV averaged over 6 bars
    is a different statistic wearing the same name, and it is a screen input."""
    volumes = [
        bar["volume"] for bar in daily_bars[-_ADV_SESSIONS:]
        if bar.get("volume") is not None
    ]
    if len(volumes) < _ADV_SESSIONS:
        return None
    return sum(volumes) / _ADV_SESSIONS


def _closes(daily_bars: list[dict[str, Any]]) -> list[float]:
    """Closes oldest-first, the only input the trend MAs need. A bar with no
    close is dropped rather than defaulted — a fabricated print would bend the
    average it is fed into. Same call `trend.intraday_trend` makes on its bars."""
    return [bar["close"] for bar in daily_bars if bar.get("close") is not None]


def _require_uptrend(trend_config: dict[str, Any] | None) -> bool:
    """The direction filter is opt-in twice over: no `trend_config` at all (the
    default, which is what every caller written before the trend layer passes)
    and an explicit `require_daily_uptrend: false` both mean "do not filter".

    `trend_config` is the WHOLE parsed YAML, not the flat `universe:` block the
    screens take — the two dicts are not interchangeable and mixing them is a
    KeyError that only fires on the live path.
    """
    return bool(trend_config and trend_config["trend"]["require_daily_uptrend"])


def screen_market(
    symbols: list[str],
    bulk_bars_fn: Callable[[list[str]], dict[str, list[dict[str, Any]]]],
    fundamentals_fn: Callable[[str], dict[str, Any]],
    config: dict[str, Any],
    trend_config: dict[str, Any] | None = None,
) -> tuple[list[str], dict[str, int]]:
    """Two-stage screen over the whole market -> (survivors, funnel counts).

    The split exists because the two halves of the screen cost three orders of
    magnitude apart. Stage 1 (price band, ADV, daily uptrend) needs only daily
    bars, which arrive ~400 symbols per request; stage 2 (market cap, float)
    needs one `.info` round trip EACH, so running it on ~6,200 names would be
    hours of sequential HTTP. Stage 2 therefore sees only stage-1 survivors.

    The uptrend filter lives in stage 1 for that reason and no other: the closes
    it needs are already in hand, so it costs nothing here and it SHRINKS what
    stage 2 has to pay for. Run after stage 2 it would be the same filter for a
    few hundred wasted `.info` round trips.

    The funnel is returned, not just logged: a silently empty universe is the
    failure mode here, and the counts say which stage ate the pool. `not_uptrend`
    appears only when the filter actually ran, so an absent key reads as "not
    filtered on direction" rather than "nothing was in a downtrend".
    """
    funnel = {"seeded": len(symbols), "after_liquidity": 0, "after_fundamentals": 0}

    bars_by_symbol = bulk_bars_fn(symbols)
    liquid: list[str] = []
    for symbol in symbols:
        bars = bars_by_symbol.get(symbol) or []
        adv = _adv_20d(bars)
        price = bars[-1].get("close") if bars else None
        if price is None or adv is None:
            continue
        if config["min_price"] <= price <= config["max_price"] and adv > config["min_adv"]:
            liquid.append(symbol)
    funnel["after_liquidity"] = len(liquid)

    if _require_uptrend(trend_config):
        # bars_by_symbol[symbol] is safe: a symbol without bars has no price and
        # never reached `liquid`.
        uptrending = [
            symbol for symbol in liquid
            if trend_mod.daily_trend(
                _closes(bars_by_symbol[symbol]), trend_config
            ).is_uptrend
        ]
        funnel["not_uptrend"] = len(liquid) - len(uptrending)
        liquid = uptrending

    survivors: list[str] = []
    for symbol in liquid:
        try:
            fundamentals = fundamentals_fn(symbol)
        except Exception as exc:       # noqa: BLE001 - one .info failure is not a build failure
            log.warning("universe screen skipped %s (%s)", symbol, exc)
            continue
        market_cap = fundamentals.get("market_cap")
        float_shares = fundamentals.get("float_shares")
        if market_cap is None or float_shares is None:
            continue
        if market_cap > config["min_market_cap"] and float_shares > config["min_float"]:
            survivors.append(symbol)
    funnel["after_fundamentals"] = len(survivors)

    log.info("universe funnel: %s", funnel)
    return survivors, funnel


def build_universe(
    seed_symbols: list[str],
    fundamentals_fn: Callable[[str], dict[str, Any]],
    bars_fn: Callable[[str], dict[str, Any]],
    config: dict[str, Any],
    trend_config: dict[str, Any] | None = None,
) -> list[UniverseEntry]:
    """The once-a-day build. Both fetchers are injected so tests never reach a
    vendor, and so screens can run BEFORE bars are pulled — a rejected symbol
    should not cost a bar download.

    One symbol's vendor failure drops that symbol, not the build: an 800-name
    build that died on the first delisted ticker would leave the scanner with no
    universe at all for the session.

    The trend verdict is recomputed here rather than carried over from
    `screen_market`: this is also the seed-file path, which skips stage 1
    entirely, and the pool must be uptrend-filtered either way.
    """
    entries: list[UniverseEntry] = []
    for symbol in seed_symbols:
        try:
            fundamentals = fundamentals_fn(symbol)
            if not passes_screens(
                symbol,
                fundamentals.get("price"),
                fundamentals.get("market_cap"),
                fundamentals.get("float_shares"),
                fundamentals.get("adv_20d"),
                config,
            ):
                continue
            prev_close = fundamentals.get("prev_close")
            if prev_close is None:
                continue
            bars = bars_fn(symbol)
            daily = bars.get("daily") or []
            atr = atr14(daily)
            if atr is None:
                continue
            trend = (
                trend_mod.daily_trend(_closes(daily), trend_config)
                if trend_config else None
            )
            if trend is not None and not trend.is_uptrend and _require_uptrend(trend_config):
                continue
            entries.append(
                UniverseEntry(
                    symbol=symbol,
                    market_cap=float(fundamentals["market_cap"]),
                    float_shares=float(fundamentals["float_shares"]),
                    adv_20d=float(fundamentals["adv_20d"]),
                    atr14=atr,
                    prev_close=float(prev_close),
                    rvol_baseline=rvol_baseline(bars.get("sessions") or []),
                    daily_trend=trend,
                )
            )
        except Exception as exc:       # noqa: BLE001 - one bad symbol must not kill the build
            log.warning("universe build skipped %s (%s)", symbol, exc)
    return entries


def save_universe(path: str | Path, entries: list[UniverseEntry]) -> None:
    """Cache convention is `<cache_dir>/universe_YYYY-MM-DD.json`; the caller
    owns the filename so the build date stays the caller's clock, not ours."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps([asdict(entry) for entry in entries], indent=2))


def load_universe_cache(path: str | Path) -> list[UniverseEntry] | None:
    """None (not an exception) when the cache is missing or corrupt, so the
    caller can fall back to rebuilding.

    JSON stringifies dict keys, so `rvol_baseline`'s minute marks are cast back
    to int here. Left as strings every scanner lookup would miss and every
    symbol would read as 'no baseline' — silently, with no error anywhere.

    `daily_trend` is a nested dataclass, which `asdict` flattens to a plain dict
    on the way out and nothing rebuilds on the way in. Rebuilt explicitly: left
    to the default the pool would quietly stop carrying its trend evidence the
    moment it was served from cache instead of freshly built. A row predating
    the trend layer has no such key at all and is treated as a stale cache
    (None -> the caller rebuilds), not as a pool with no trend.
    """
    try:
        rows = json.loads(Path(path).read_text())
        return [
            UniverseEntry(
                symbol=row["symbol"],
                market_cap=float(row["market_cap"]),
                float_shares=float(row["float_shares"]),
                adv_20d=float(row["adv_20d"]),
                atr14=float(row["atr14"]),
                prev_close=float(row["prev_close"]),
                rvol_baseline={
                    int(mark): float(volume)
                    for mark, volume in row["rvol_baseline"].items()
                },
                daily_trend=(
                    trend_mod.DailyTrend(**row["daily_trend"])
                    if row["daily_trend"] is not None else None
                ),
            )
            for row in rows
        ]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


# --- real-data adapters -----------------------------------------------------
# Kept apart from the pure logic above so the tests inject fakes and never
# import yfinance, httpx, or the price stack at all.


def market_symbols(
    http_get: Callable[[str], str] | None = None,
    cache_path: str | Path | None = None,
) -> list[str]:
    """~6,200 US common stocks from the NASDAQ Trader symbol directories.

    Reuses the full-market lane's fetcher, which already excludes ETFs,
    warrants, rights, units, preferreds, dotted share classes and test issues —
    the product spec's exclusion list, already written and already exercised
    daily — and already falls back to its own cache when a directory fetch
    fails. Imported lazily: that module pulls in the whole price stack, and
    importing `universe_builder` must stay cheap and network-free.
    """
    from v3.agents.investment.sip_fullmarket_scan import (
        DEFAULT_SYMBOLS_CACHE_PATH,
        fetch_us_common_stock_symbols,
    )

    symbols, source = fetch_us_common_stock_symbols(
        http_get=http_get,
        cache_path=Path(cache_path) if cache_path else DEFAULT_SYMBOLS_CACHE_PATH,
    )
    log.info("market universe: %d symbols (source=%s)", len(symbols), source)
    return symbols


def yfinance_bulk_daily(
    symbols: list[str], *, calendar_days: int = 120
) -> dict[str, list[dict[str, Any]]]:
    """Default `bulk_bars_fn` — stage 1's entire data source, one batched sweep.

    Delegates to the full-market lane's downloader, which already chunks at 400,
    pauses for Yahoo's rate limiter, retries what the limiter ate, drops
    bad-tick series, and carries the `threads=False` fd-leak guard (yfinance's
    per-ticker threads leak curl sessions and tz-cache sqlite handles; that
    exhausted the scheduler's fd table live, EBADF 2026-07-29 —
    sip_fullmarket_scan.py:178). 120 calendar days comfortably covers ATR's 15
    sessions and ADV's 20.
    """
    from v3.agents.investment.sip_fullmarket_scan import batch_daily_bars

    end = date.today() + timedelta(days=1)
    bars, _sanity_dropped = batch_daily_bars(
        symbols,
        start=(end - timedelta(days=calendar_days)).isoformat(),
        end=end.isoformat(),
    )
    return bars


def yfinance_fundamentals(symbol: str) -> dict[str, Any]:
    """Default `fundamentals_fn` (stage 2, and `build_universe`'s screen).
    Absent fields come back None so the caller drops the symbol instead of
    screening a made-up number.

    # ponytail: adv_20d here is yfinance's `averageVolume` (3-month mean), not
    # 20 sessions. It rides along free with the .info call cap and float already
    # require, and stage 1 has already screened ADV off real 20-session bars, so
    # this one only re-clears a floor already cleared. Upgrade path: pass the
    # stage-1 bars through and use `_adv_20d` here too.
    """
    import yfinance as yf  # type: ignore[import-untyped]

    info = yf.Ticker(symbol).info or {}
    return {
        "price": info.get("currentPrice") or info.get("regularMarketPrice"),
        "market_cap": info.get("marketCap"),
        "float_shares": info.get("floatShares"),
        "adv_20d": info.get("averageVolume"),
        "prev_close": info.get("previousClose"),
    }


def yfinance_bars(symbol: str, *, lookback_days: int = 5) -> dict[str, Any]:
    """Default per-symbol `bars_fn`: daily bars for ATR, plus the trailing
    intraday sessions for the RVOL baseline. `lookback_days` is the YAML
    `rvol_lookback_days` knob — bind it with functools.partial."""
    return {
        "daily": yfinance_bulk_daily([symbol]).get(symbol, []),
        "sessions": _intraday_sessions(symbol, lookback_days),
    }


def _intraday_sessions(symbol: str, lookback_days: int) -> list[list[dict[str, Any]]]:
    """Trailing regular-session 5-minute bars, grouped by session. threads=False
    for the same fd-leak reason as the bulk sweep."""
    import yfinance as yf  # type: ignore[import-untyped]

    frame = yf.download(
        symbol, period=f"{lookback_days + 5}d", interval=f"{BAR_MINUTES}m",
        auto_adjust=True, threads=False, progress=False,
    )
    if frame is None or frame.empty:
        return []
    if frame.columns.nlevels > 1:       # a 1-symbol download can still come back MultiIndexed
        frame = frame.droplevel(1, axis=1)
    by_day: dict[Any, list[dict[str, Any]]] = {}
    for row in frame.itertuples():
        by_day.setdefault(row.Index.date(), []).append({"volume": float(row.Volume)})
    # Today's half-finished session would make the baseline partly self-referential.
    today = datetime.now(_EASTERN).date()
    return [by_day[day] for day in sorted(by_day) if day != today][-lookback_days:]
