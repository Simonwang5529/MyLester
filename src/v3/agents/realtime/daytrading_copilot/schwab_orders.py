"""The Schwab write side, deliberately NOT on SchwabBrokerClient.

That class documents itself as read-only and a dozen call sites hold one --
Phase 13, the v3 app, the swing lanes. Giving it `place_order` would change
the contract for every one of them to serve a single experiment. This subclass
keeps the capability where it is used and nowhere else.

`ensure_market_data_only` is unaffected either way: every one of its call sites
is handed a `SchwabMarketDataAdapter`, a facade that forwards three read
methods and no writes, so the guard never sees a client at all. Verified.

Schwab's shape for "buy stop with a protective stop attached" is TRIGGER with
a child strategy: the child is submitted with the parent and only becomes live
when the parent fills. That is the same guarantee Alpaca's OTO gives -- the
position cannot exist without its stop -- which is what makes the two legs
comparable, and what the LEAN adapter got wrong by placing the stop after
observing a fill.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from v3.agents.investment.brokers.schwab import API_BASE_URL, SchwabBrokerClient


def stop_entry_with_stop(symbol: str, qty: int, entry: float,
                         stop: float) -> dict[str, Any]:
    """Buy-stop at `entry`, protective sell-stop at `stop`, one submission."""
    def leg(instruction: str) -> dict[str, Any]:
        return {"instruction": instruction, "quantity": int(qty),
                "instrument": {"symbol": symbol.upper(), "assetType": "EQUITY"}}
    return {
        "orderStrategyType": "TRIGGER",
        "session": "NORMAL", "duration": "DAY",
        "orderType": "STOP", "stopPrice": f"{entry:.2f}",
        "orderLegCollection": [leg("BUY")],
        "childOrderStrategies": [{
            "orderStrategyType": "SINGLE",
            "session": "NORMAL", "duration": "DAY",
            "orderType": "STOP", "stopPrice": f"{stop:.2f}",
            "orderLegCollection": [leg("SELL")],
        }],
    }


def stop_limit_entry_with_stop(symbol: str, qty: int, entry: float,
                               limit: float, stop: float) -> dict[str, Any]:
    """The A/B arm: triggers at `entry` but will not pay above `limit`.

    Same TRIGGER shape, same protective child; only the parent's type changes.
    Registered in docs/daytrading_stoplimit_registration_20260830.md -- the
    tape says a capped entry keeps 97% of the tail while deleting every >2R
    loss, and the one thing the tape cannot price (whether the retrace
    actually fills US) is exactly what this arm exists to measure live.
    """
    body = stop_entry_with_stop(symbol, qty, entry, stop)
    body["orderType"] = "STOP_LIMIT"
    body["price"] = f"{limit:.2f}"
    return body


def stop_sell(symbol: str, qty: int, stop: float) -> dict[str, Any]:
    """A standalone protective stop -- what the attached child becomes once the
    entry fills, and the body a replace has to send in full."""
    return {
        "orderStrategyType": "SINGLE",
        "session": "NORMAL", "duration": "DAY",
        "orderType": "STOP", "stopPrice": f"{stop:.2f}",
        "orderLegCollection": [{"instruction": "SELL", "quantity": int(qty),
                                "instrument": {"symbol": symbol.upper(),
                                               "assetType": "EQUITY"}}],
    }


def market_sell(symbol: str, qty: int) -> dict[str, Any]:
    """The 15:50 flatten. Nothing clever: out is out."""
    return {
        "orderStrategyType": "SINGLE",
        "session": "NORMAL", "duration": "DAY", "orderType": "MARKET",
        "orderLegCollection": [{"instruction": "SELL", "quantity": int(qty),
                                "instrument": {"symbol": symbol.upper(),
                                               "assetType": "EQUITY"}}],
    }


class SchwabOrderClient(SchwabBrokerClient):
    """Read everything the parent reads, plus place / read / cancel orders."""

    def preview_order(self, account_hash: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate an order against the live account WITHOUT submitting it."""
        return self._request_base("POST", API_BASE_URL,
                                  f"/accounts/{account_hash}/previewOrder",
                                  json_body=body)

    def place_order(self, account_hash: str, body: dict[str, Any]) -> str:
        """Submit, and return the order id Schwab puts in the Location header.

        The body of a successful order POST is empty; the id only exists in
        that header, and without it there is nothing to cancel or reconcile.
        """
        response = self._request_base("POST", API_BASE_URL,
                                      f"/accounts/{account_hash}/orders",
                                      json_body=body, return_response=True)
        return str(response.headers.get("Location", "")).rstrip("/").rsplit("/", 1)[-1]

    def recent_orders(self, account_hash: str, *, minutes: int = 5) -> list[dict]:
        """Orders entered in the last few minutes, for resolving an ambiguous
        submission.

        Schwab has no client order id -- `clientOrderId`, `tag` and
        `userSpecifiedOrderId` are all rejected with 400 (verified
        2026-08-29). So idempotency here cannot be a key we supply; it has to
        be a read-back, matched on symbol, side and quantity within a window.
        """
        now = datetime.now(timezone.utc)
        stamp = "%Y-%m-%dT%H:%M:%S.000Z"
        return self._request_base(
            "GET", API_BASE_URL, f"/accounts/{account_hash}/orders",
            params={"fromEnteredTime": (now - timedelta(minutes=minutes)).strftime(stamp),
                    "toEnteredTime": now.strftime(stamp)}) or []

    def find_recent(self, account_hash: str, symbol: str, qty: int) -> str | None:
        """The order id of a matching order entered just now, if one exists."""
        for order in self.recent_orders(account_hash):
            legs = order.get("orderLegCollection") or [{}]
            instrument = legs[0].get("instrument") or {}
            if (str(instrument.get("symbol", "")).upper() == symbol.upper()
                    and legs[0].get("instruction") == "BUY"
                    and float(order.get("quantity") or 0) == float(qty)
                    and order.get("status") not in {"REJECTED", "CANCELED"}):
                return str(order.get("orderId"))
        return None

    def get_order(self, account_hash: str, order_id: str) -> dict[str, Any]:
        return self._request_base("GET", API_BASE_URL,
                                  f"/accounts/{account_hash}/orders/{order_id}")

    def replace_order(self, account_hash: str, order_id: str,
                      body: dict[str, Any]) -> str:
        """Schwab replaces by cancelling the old order and creating a new one.
        A rejected replacement therefore leaves nothing behind, which is why
        every caller here treats a raise as "close the position", not "retry"."""
        response = self._request_base("PUT", API_BASE_URL,
                                      f"/accounts/{account_hash}/orders/{order_id}",
                                      json_body=body, return_response=True)
        return str(response.headers.get("Location", "")).rstrip("/").rsplit("/", 1)[-1]

    def stop_order_id(self, account_hash: str, parent_id: str) -> str | None:
        """The TRIGGER's child stop, resolved from the live parent."""
        children = self.get_order(account_hash, parent_id).get("childOrderStrategies") or []
        for child in children:
            if child.get("orderId"):
                return str(child["orderId"])
        return None

    def cancel_order(self, account_hash: str, order_id: str) -> None:
        self._request_base("DELETE", API_BASE_URL,
                           f"/accounts/{account_hash}/orders/{order_id}")
