"""Alpaca client, paper-only by construction. Order lifecycle, nothing else.

Why this exists next to a working Schwab integration: the Monday experiment is
a MATCHED PAIR. The same signal, the same second, the same share count, sent
to a real account and a simulated one -- and the difference between the two
fills is the real cost of execution, measured directly instead of modelled.
Every previous estimate of that cost came from a model (our bar labels, LEAN's
fill engine); this one does not.

Alpaca is the simulated leg because it gives a real order lifecycle -- native
brackets, partial fills, cancels -- against a paper account with no PDT limit.
Its FILLS are still simulated, so it can never answer "what does execution
cost"; it answers "is our execution code correct", which is the other half.

SAFETY IS STRUCTURAL, NOT PROCEDURAL: the constructor refuses any base URL
without "paper" in the host. There is one character between the paper endpoint
and the live one, and a check that lives in a comment is not a check.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

PAPER_HOST_MARKER = "paper"
DEFAULT_TIMEOUT = 20.0


@dataclass(frozen=True)
class AlpacaOrder:
    order_id: str
    symbol: str
    qty: float
    side: str
    status: str
    filled_qty: float
    filled_avg_price: float | None
    submitted_at: str | None
    filled_at: str | None
    raw: dict


class AlpacaPaperClient:
    """Read/write against the PAPER endpoint. Cannot be pointed at live."""

    def __init__(self, *, base_url: str | None = None, key: str | None = None,
                 secret: str | None = None, timeout: float = DEFAULT_TIMEOUT) -> None:
        base = (base_url or os.getenv("ALPACA_BASE_URL") or "").rstrip("/")
        if PAPER_HOST_MARKER not in base:
            raise ValueError(
                f"refusing to start: ALPACA_BASE_URL={base!r} is not a paper "
                f"endpoint. Live trading is not this client's job."
            )
        self.base = base if base.endswith("/v2") else f"{base}/v2"
        self._key = key or os.getenv("ALPACA_API_KEY") or ""
        self._secret = secret or os.getenv("ALPACA_SECRET_KEY") or ""
        if not (self._key and self._secret):
            raise ValueError("ALPACA_API_KEY / ALPACA_SECRET_KEY not set")
        self.timeout = timeout

    @property
    def _headers(self) -> dict[str, str]:
        return {"APCA-API-KEY-ID": self._key,
                "APCA-API-SECRET-KEY": self._secret}

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        with httpx.Client(timeout=self.timeout) as client:
            response = client.request(method, f"{self.base}{path}",
                                      headers=self._headers, **kwargs)
            response.raise_for_status()
            return response.json() if response.content else {}

    # ------------------------------------------------------------- read
    def account(self) -> dict:
        return self._call("GET", "/account")

    def positions(self) -> list[dict]:
        return self._call("GET", "/positions")

    def order(self, order_id: str) -> AlpacaOrder:
        return _to_order(self._call("GET", f"/orders/{order_id}"))

    def orders(self, *, status: str = "all", limit: int = 500) -> list[AlpacaOrder]:
        rows = self._call("GET", "/orders",
                          params={"status": status, "limit": limit})
        return [_to_order(r) for r in rows or []]

    # ------------------------------------------------------------ write
    def order_by_client_id(self, client_order_id: str) -> AlpacaOrder | None:
        """Did the order we could not get an answer about actually land?

        A POST that times out may still have been received, routed and filled.
        Resubmitting is how one signal becomes two positions, so the answer to
        a timeout is to look, never to retry.
        """
        try:
            return _to_order(self._call(
                "GET", "/orders:by_client_order_id",
                params={"client_order_id": client_order_id}))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None             # a real answer: it never landed
            raise

    def bracket_buy(self, symbol: str, qty: int, entry: float, stop: float,
                    client_order_id: str | None = None,
                    limit: float | None = None,
                    target: float | None = None) -> AlpacaOrder:
        """Stop-entry with the protective stop attached AT SUBMISSION.

        The whole order goes in as one object, so the position can never exist
        without its stop. Placing the stop after observing a fill -- which is
        how the LEAN adapter did it -- leaves a window where an adverse bar
        exits at market from a level price has already passed.
        """
        body = {
            "symbol": symbol, "qty": str(int(qty)), "side": "buy",
            "type": "stop", "stop_price": f"{entry:.2f}",
            "time_in_force": "day",
            "order_class": "oto",
            "stop_loss": {"stop_price": f"{stop:.2f}"},
        }
        if target is not None:
            # Both exits attached at submission, so the fixed-2R policy the
            # backtest measures is enforced by the exchange rather than by a
            # process that can die. Omitting `target` leaves the body
            # byte-identical to what the incumbent paired path sends.
            body["order_class"] = "bracket"
            body["take_profit"] = {"limit_price": f"{target:.2f}"}
        if limit is not None:                 # the registered stop-limit arm
            body["type"] = "stop_limit"
            body["limit_price"] = f"{limit:.2f}"
        if client_order_id:
            body["client_order_id"] = client_order_id
        return _to_order(self._call("POST", "/orders", json=body))

    def replace_stop(self, order_id: str, stop: float) -> AlpacaOrder:
        """Move a resting stop. Alpaca replaces by cancel-and-create, so a
        rejection here leaves the position unprotected -- the caller is
        expected to treat a raise as "close it now", not as "try again"."""
        return _to_order(self._call("PATCH", f"/orders/{order_id}",
                                    json={"stop_price": f"{stop:.2f}"}))

    def stop_order_id(self, parent_id: str) -> str | None:
        """The OTO's protective leg, resolved fresh rather than remembered:
        the id we cached at submission is stale the moment a replace happens."""
        legs = self.order(parent_id).raw.get("legs") or []
        return next((str(leg["id"]) for leg in legs if leg.get("type") == "stop"),
                    None)

    def close_position(self, symbol: str) -> None:
        self._call("DELETE", f"/positions/{symbol}")

    def cancel(self, order_id: str) -> None:
        self._call("DELETE", f"/orders/{order_id}")

    def cancel_all(self) -> None:
        self._call("DELETE", "/orders")

    def close_all(self) -> None:
        self._call("DELETE", "/positions", params={"cancel_orders": "true"})


def _to_order(row: dict) -> AlpacaOrder:
    price = row.get("filled_avg_price")
    return AlpacaOrder(
        order_id=str(row.get("id") or ""), symbol=str(row.get("symbol") or ""),
        qty=float(row.get("qty") or 0), side=str(row.get("side") or ""),
        status=str(row.get("status") or ""),
        filled_qty=float(row.get("filled_qty") or 0),
        filled_avg_price=float(price) if price not in (None, "") else None,
        submitted_at=row.get("submitted_at"), filled_at=row.get("filled_at"),
        raw=row,
    )
