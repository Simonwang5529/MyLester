"""Schwab LEVELONE_EQUITIES streaming client + the quote cache it feeds.

Spec: docs/superpowers/specs/2026-08-27-realtime-ticker-scanner-design.md §5.1
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any

from websockets.asyncio.client import connect as ws_connect

logger = logging.getLogger(__name__)

# CONFIRMED LIVE 2026-08-31 against Schwab's own frames: AAPL came back
# 1=316.50 2=316.77 3=316.69 4=2840 5=40 8=39721818 17=510.38 -- bid under
# last under ask, round sizes, cumulative volume, a plausible open. Every id
# below is what this file always guessed it was.
FIELD_MAP: dict[str, str] = {
    "1": "bid",
    "2": "ask",
    "3": "last",
    "4": "bid_size",
    "5": "ask_size",
    "8": "volume",
    "12": "prev_close",
    "17": "open_price",
}

SUBSCRIBE_FIELDS = ",".join(["0", *FIELD_MAP])   # 0 = symbol key, always requested

# CHART_EQUITY speaks a DIFFERENT field map, also read off the wire 2026-08-31:
#   1=sequence 2=open 3=high 4=low 5=close 6=volume 7=chart time (epoch ms)
#   8=chart day (days since epoch)
# MSFT: {"1":569,"2":507.5863,"3":507.6,"4":507.55,"5":507.6,"6":2609,
#        "7":1788208140000,"8":20696} -- 7 decodes to 16:29 ET, 8 to 2026-08-31,
# and low <= open,close <= high on all three probe symbols.
# There is no parser for it yet: handle_message below is quote-shaped, so
# pointing `service` at CHART_EQUITY today files the sequence number as a bid.
# Field 7 is the bar's own clock and must be carried through as `bar_time` in
# tz-aware UTC ISO, or sessions.to_rth_sessions drops the bar on the floor.

DEFAULT_BACKOFF_SECONDS = [1, 2, 5, 10, 30]
LOGIN_ACK_TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: float | None
    ask: float | None
    last: float | None
    bid_size: float | None
    ask_size: float | None
    volume: float | None          # cumulative regular-session volume today
    prev_close: float | None      # prior REGULAR session close
    open_price: float | None      # today's regular-session open
    ts: datetime                  # tz-aware UTC, time of last update


def _as_float(value: Any) -> float | None:
    """None for anything unparseable, so a garbage tick is dropped rather than
    overwriting a good prior value with it."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class QuoteCache:
    """{symbol -> Quote}, written by the stream task and read by the FastAPI
    request thread."""

    def __init__(self) -> None:
        self._quotes: dict[str, Quote] = {}
        # ponytail: one lock for the whole dict. Per-symbol locks only if a
        # profiler ever shows contention -- updates are microseconds of dict work.
        self._lock = Lock()

    def apply(self, symbol: str, fields: dict[str, Any], ts: datetime) -> None:
        """Merge a push into the prior Quote. Schwab sends ONLY the fields that
        changed, so an absent field means "unchanged", never None -- treating it
        as None would silently blank bid/ask on every partial update and corrupt
        every spread reading downstream. Unknown field ids are ignored."""
        updates: dict[str, float] = {}
        for field_id, raw in fields.items():
            attribute = FIELD_MAP.get(str(field_id))
            if attribute is None:
                continue
            value = _as_float(raw)
            if value is not None:
                updates[attribute] = value
        with self._lock:
            prior = self._quotes.get(symbol)
            if prior is None:
                prior = Quote(symbol, None, None, None, None, None, None, None, None, ts)
            self._quotes[symbol] = dataclasses.replace(prior, ts=ts, **updates)

    def get(self, symbol: str) -> Quote | None:
        with self._lock:
            return self._quotes.get(symbol)

    def snapshot(self) -> dict[str, Quote]:
        """A copy -- the caller ranks over it while the stream keeps writing."""
        with self._lock:
            return dict(self._quotes)


class SchwabStreamClient:
    def __init__(
        self,
        broker_client: Any,
        symbols: list[str],
        cache: QuoteCache,
        *,
        chunk_size: int = 250,
        backoff_seconds: list[int] | None = None,
        service: str = "LEVELONE_EQUITIES",
        fields: str | None = None,
    ) -> None:
        # `service` exists so the smoke test can probe CHART_EQUITY -- the 1m
        # bar feed that would replace per-minute polling and is the only way
        # the universe grows past a hundred names. Default is unchanged, so
        # nothing that exists today behaves differently.
        self.service = service
        self._fields = fields or SUBSCRIBE_FIELDS
        self._broker = broker_client
        self._symbols = [s.upper() for s in symbols]
        self._cache = cache
        self._chunk_size = chunk_size
        self._backoff = list(backoff_seconds or DEFAULT_BACKOFF_SECONDS)
        self._request_id = 0
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def streamer_info(self) -> dict[str, Any]:
        """streamerInfo[0] off the trader API. Uses the broker's private
        `_request` because /userPreference is on the trader base, not the
        market-data base that `market_data_request` targets.

        The broker MUST be the 'account' profile. /userPreference is a trader
        scope, so a market-data token returns 401 here -- which is what the
        whole streamer looked like when it "would not log in": both
        LEVELONE_EQUITIES and CHART_EQUITY appeared dead because neither ever
        reached the socket. The LOGIN frame needs the same token, since the
        customer and correl ids returned below are account-scoped."""
        payload = self._broker._request("GET", "/userPreference") or {}
        entries = payload.get("streamerInfo") or []
        if not entries:
            raise RuntimeError("userPreference returned no streamerInfo")
        return entries[0]

    def _next_request_id(self) -> str:
        self._request_id += 1
        return str(self._request_id)

    def login_payload(self, info: dict) -> dict:
        return {
            "requests": [
                {
                    "service": "ADMIN",
                    "command": "LOGIN",
                    "requestid": self._next_request_id(),
                    "SchwabClientCustomerId": info.get("schwabClientCustomerId"),
                    "SchwabClientCorrelId": info.get("schwabClientCorrelId"),
                    "parameters": {
                        "Authorization": self._broker._access_token(),
                        "SchwabClientChannel": info.get("schwabClientChannel"),
                        "SchwabClientFunctionId": info.get("schwabClientFunctionId"),
                    },
                }
            ]
        }

    def subscribe_payloads(self, info: dict) -> list[dict]:
        """One frame per chunk_size symbols: SUBS for the first, ADD for the
        rest. The per-session symbol ceiling is undocumented, so an oversized
        request degrades to "some chunks live" instead of "nothing works".

        SUBS REPLACES the service's subscription; only ADD extends it. Sending
        SUBS for every chunk silently discarded all but the last one, and
        because Schwab answers each chunk "SUBS command succeeded" the loss was
        invisible: 780 symbols subscribed in 4 chunks, all four acknowledged,
        26 symbols delivering. AAPL sat in the first chunk and vanished at 300
        names while arriving fine at 3.
        """
        payloads: list[dict] = []
        for start in range(0, len(self._symbols), self._chunk_size):
            chunk = self._symbols[start : start + self._chunk_size]
            payloads.append(
                {
                    "requests": [
                        {
                            "service": self.service,
                            "command": "SUBS" if start == 0 else "ADD",
                            "requestid": self._next_request_id(),
                            "SchwabClientCustomerId": info.get("schwabClientCustomerId"),
                            "SchwabClientCorrelId": info.get("schwabClientCorrelId"),
                            "parameters": {
                                "keys": ",".join(chunk),
                                "fields": self._fields,
                            },
                        }
                    ]
                }
            )
        return payloads

    def handle_message(self, raw: str) -> None:
        """Parse one frame into the cache. A malformed frame is swallowed: a bad
        frame must never kill the stream."""
        try:
            frame = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("unparseable stream frame dropped")
            return
        if not isinstance(frame, dict):
            return
        # ponytail: local receive time, not the frame's own timestamp. Its unit
        # is unconfirmed offline and a mis-scaled epoch would make every quote
        # read stale and hard-reject the whole universe. Switch once the smoke
        # test shows the real field.
        ts = datetime.now(timezone.utc)
        for block in frame.get("data") or []:
            if not isinstance(block, dict) or block.get("service") != self.service:
                continue
            for row in block.get("content") or []:
                symbol = row.get("key") if isinstance(row, dict) else None
                if symbol:
                    self._cache.apply(str(symbol).upper(), row, ts)
        for block in frame.get("response") or []:
            if isinstance(block, dict) and block.get("command") == "LOGIN":
                code = (block.get("content") or {}).get("code")
                if code not in (0, None):
                    # The dashboard shows stream_connected; a rejected login must
                    # not leave it claiming a live feed.
                    self._connected = False
                    logger.warning("stream LOGIN rejected: %s", block.get("content"))

    async def await_login_ack(self, socket) -> None:
        """Block until Schwab acknowledges ADMIN/LOGIN.

        Schwab processes LOGIN asynchronously. A SUBS sent in the same tick is
        answered "STREAM CONNECTION NOT FOUND - Please login again" (code 20)
        and then "Login Denied" (code 3), the socket closes, and the reconnect
        ladder repeats it forever -- which is exactly what "the streamer will
        not log in" looked like from outside. Sent on its own the very same
        frame returns code 0. So the wait IS the fix; nothing about the
        payload was ever wrong.
        """
        async with asyncio.timeout(LOGIN_ACK_TIMEOUT_SECONDS):
            async for raw in socket:
                try:
                    blocks = (json.loads(raw) or {}).get("response") or []
                except (TypeError, ValueError):
                    blocks = []
                for block in blocks:
                    if isinstance(block, dict) and block.get("command") == "LOGIN":
                        content = block.get("content") or {}
                        if content.get("code") not in (0, None):
                            raise RuntimeError(f"stream LOGIN rejected: {content}")
                        return
                self.handle_message(raw)   # heartbeats and anything else: pump it
        raise RuntimeError("stream closed before the LOGIN ack")

    async def run(self) -> None:
        """Connect, login, subscribe, pump; on any drop reconnect with the
        backoff ladder (last value repeats) and re-send login + ALL subs."""
        attempt = 0
        while True:
            try:
                info = self.streamer_info()
                async with ws_connect(info["streamerSocketUrl"]) as socket:
                    await socket.send(json.dumps(self.login_payload(info)))
                    await self.await_login_ack(socket)
                    for payload in self.subscribe_payloads(info):
                        await socket.send(json.dumps(payload))
                    self._connected = True
                    attempt = 0
                    async for raw in socket:
                        self.handle_message(raw)
            except Exception as exc:   # noqa: BLE001 - any failure is a reconnect
                logger.warning("stream connection lost: %s", exc)
            self._connected = False
            await asyncio.sleep(self._backoff[min(attempt, len(self._backoff) - 1)])
            attempt += 1
