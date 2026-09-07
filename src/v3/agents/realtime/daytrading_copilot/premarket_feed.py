"""Batched premarket quote snapshot for Engine 1 (the 09:00 ET gap scan).

Engine 1 does not need streaming: it runs a handful of times before the open,
over the whole universe at once. One batched /quotes call per chunk is both
simpler and cheaper than holding a socket for it.

The premarket price is the one field here that is NOT verifiable offline.
Schwab's quote payload carries a regular-session `lastPrice` and, during
extended hours, a separate extended block; which one is populated before 09:30
has never been exercised in this repo. `parse_quotes` therefore prefers an
explicit extended-hours print, falls back to the regular last, and records
which it used in `is_extended` so a whole scan built on stale regular-session
prices is visible rather than silently wrong.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_CHUNK = 250   # /quotes takes symbols in the query string; keep the URL sane

_EXTENDED_BLOCKS = ("extended", "extendedMarket")
_LAST_KEYS = ("lastPrice", "mark", "lastPriceInDouble")
_PREV_CLOSE_KEYS = ("closePrice", "previousClose", "closePriceInDouble")


@dataclass(frozen=True)
class PremarketQuote:
    symbol: str
    last: float
    prev_close: float
    is_extended: bool   # False => the price is a stale regular-session print


def _first_float(block: dict[str, Any] | None, keys: tuple[str, ...]) -> float | None:
    if not isinstance(block, dict):
        return None
    for key in keys:
        value = block.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return None


def parse_quotes(payload: dict[str, Any]) -> dict[str, PremarketQuote]:
    """{symbol: PremarketQuote} from a raw Schwab /quotes response.

    A symbol missing either price is dropped rather than defaulted: a gap
    computed against a fabricated previous close is worse than no row at all.
    """
    out: dict[str, PremarketQuote] = {}
    for symbol, row in (payload or {}).items():
        if not isinstance(row, dict):
            continue
        quote = row.get("quote") if isinstance(row.get("quote"), dict) else row
        extended = next(
            (row[key] for key in _EXTENDED_BLOCKS if isinstance(row.get(key), dict)), None
        )
        extended_last = _first_float(extended, _LAST_KEYS)
        last = extended_last if extended_last is not None else _first_float(quote, _LAST_KEYS)
        prev_close = _first_float(quote, _PREV_CLOSE_KEYS)
        if last is None or prev_close is None:
            continue
        out[symbol.upper()] = PremarketQuote(
            symbol=symbol.upper(),
            last=last,
            prev_close=prev_close,
            is_extended=extended_last is not None,
        )
    return out


def fetch_quotes(
    client: Any, symbols: list[str], *, chunk_size: int = DEFAULT_CHUNK
) -> dict[str, PremarketQuote]:
    """Batched snapshot over the whole universe.

    A failed chunk is skipped rather than aborting the scan -- losing 250 of
    6000 names still leaves a usable gap list, while raising would leave the
    trader with nothing minutes before the open.
    """
    out: dict[str, PremarketQuote] = {}
    for start in range(0, len(symbols), chunk_size):
        chunk = [s.upper() for s in symbols[start:start + chunk_size]]
        try:
            payload = client.market_data_request(
                "GET", "/quotes", params={"symbols": ",".join(chunk), "fields": "quote"}
            )
        except Exception:
            continue
        out.update(parse_quotes(payload))
    return out
