"""Point-in-time universe and liquidity for the long-horizon lane.

Eligibility is rebuilt as it stood on the as-of date from AV's listing tables,
so a name that had not listed yet is absent and one that has since delisted is
still present on the dates it traded. Screening today's survivors over history
is the bias that turned a −2.84% baseline into +16.43% earlier in this work.

Liquidity is the 20-day median dollar volume rather than a single day's, since
one earnings-day print can carry an otherwise untradeable name over the floor.
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

CACHE = Path(__file__).resolve().parents[5] / "runtime" / "pit_data" / "av_cache"
MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 10_000_000.0
LIQUIDITY_WINDOW = 20


def listing_windows() -> dict[str, tuple[str, str]]:
    """symbol -> (ipo_date, delist_date or a sentinel far future)."""
    out: dict[str, tuple[str, str]] = {}
    for name in ("listing_active_latest.json", "listing_delisted_latest.json"):
        try:
            payload = json.loads((CACHE / name).read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            continue
        for row in payload.get("csv") or []:
            if str(row.get("assetType") or "").lower() != "stock":
                continue
            symbol, ipo = str(row.get("symbol") or ""), str(row.get("ipoDate") or "")
            delist = str(row.get("delistingDate") or "")
            if not symbol or not ipo or ipo == "null":
                continue
            out[symbol] = (ipo, "9999-99-99" if delist in ("", "null", "None") else delist)
    return out


def is_listed(windows: dict[str, tuple[str, str]], symbol: str, as_of: str) -> bool:
    window = windows.get(symbol)
    return bool(window) and window[0] <= as_of < window[1]


def liquidity(symbol: str, as_of: str) -> tuple[float | None, float | None]:
    """(close, 20-day median dollar volume) as of the last bar at or before
    `as_of`. Returns (None, None) rather than partial numbers when the window
    is short, because a five-day median is not the screen that was specified."""
    try:
        series = json.loads(
            (CACHE / f"daily_{symbol}.json").read_text(encoding="utf-8")
        ).get("Time Series (Daily)") or {}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None, None
    days = sorted(d for d in series if d <= as_of)[-LIQUIDITY_WINDOW:]
    if len(days) < LIQUIDITY_WINDOW:
        return None, None
    try:
        close = float(series[days[-1]]["4. close"])
        volumes = [
            float(series[d]["4. close"]) * float(series[d]["6. volume"]) for d in days
        ]
    except (KeyError, TypeError, ValueError):
        return None, None
    return close, statistics.median(volumes)


def build(as_of: str, *, limit: int | None = None) -> list[dict[str, Any]]:
    """Tradable names on `as_of`, most liquid first."""
    windows = listing_windows()
    rows: list[dict[str, Any]] = []
    for path in CACHE.glob("daily_*.json"):
        symbol = path.stem[len("daily_"):]
        if not is_listed(windows, symbol, as_of):
            continue
        close, dollar_volume = liquidity(symbol, as_of)
        if close is None or dollar_volume is None:
            continue
        if close < MIN_PRICE or dollar_volume < MIN_DOLLAR_VOLUME:
            continue
        rows.append({"ticker": symbol, "price": close, "dollar_volume": dollar_volume})
    rows.sort(key=lambda r: -r["dollar_volume"])
    return rows[:limit] if limit else rows
