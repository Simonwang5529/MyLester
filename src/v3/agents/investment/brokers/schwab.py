from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import logging
import time

import httpx

from v3.agents.investment.brokers.base import (
    BrokerAccount,
    BrokerBalance,
    BrokerPosition,
    BrokerTransaction,
)

AUTH_BASE_URL = "https://api.schwabapi.com/v1/oauth"
DEFAULT_AUTH_TOKEN_URL = f"{AUTH_BASE_URL}/token"
API_BASE_URL = "https://api.schwabapi.com/trader/v1"
MARKET_DATA_BASE_URL = "https://api.schwabapi.com/marketdata/v1"
DEFAULT_ACCOUNT_TOKEN_PATH = Path.home() / ".mypeice" / "schwab_account_tokens.json"
DEFAULT_MARKET_DATA_TOKEN_PATH = Path.home() / ".mypeice" / "schwab_market_data_tokens.json"
DEFAULT_TOKEN_PATH = DEFAULT_ACCOUNT_TOKEN_PATH


logger = logging.getLogger(__name__)

RATE_LIMIT_BACKOFF = (1.0, 2.0, 5.0)


def _retry_after_seconds(response: Any) -> float | None:
    """Retry-After as seconds, or None. Honouring the broker's own number
    beats guessing at it; a malformed header falls back to the ladder."""
    raw = response.headers.get("Retry-After") if hasattr(response, "headers") else None
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except (TypeError, ValueError):
        return None


class SchwabBrokerClient:
    """Read-only Schwab Trader API client.

    This client implements OAuth token exchange/refresh and account reads only.
    It intentionally exposes no order placement methods.
    """

    broker_name = "schwab"

    def __init__(
        self,
        *,
        app_key: str | None = None,
        app_secret: str | None = None,
        callback_url: str | None = None,
        token_path: str | Path | None = None,
        timeout_seconds: float = 12.0,
        profile: str = "account",
    ) -> None:
        self.profile = profile
        prefix = "SCHWAB_MARKET_DATA" if profile == "market_data" else "SCHWAB_ACCOUNT"
        legacy_allowed = os.getenv("SCHWAB_ALLOW_LEGACY_CREDENTIALS", "").lower() in {
            "1",
            "true",
            "yes",
        }
        env_callback = (
            os.getenv(f"{prefix}_CALLBACK_URL")
            or os.getenv("SCHWAB_CALLBACK_URL")
            or "https://127.0.0.1:8000"
        )
        legacy_app_key = os.getenv("SCHWAB_APP_KEY", "") if profile == "market_data" or legacy_allowed else ""
        legacy_app_secret = (
            os.getenv("SCHWAB_APP_SECRET", "") if profile == "market_data" or legacy_allowed else ""
        )
        self.app_key: str = app_key if app_key is not None else (
            os.getenv(f"{prefix}_APP_KEY", "") or legacy_app_key
        )
        self.app_secret: str = app_secret if app_secret is not None else (
            os.getenv(f"{prefix}_APP_SECRET", "") or legacy_app_secret
        )
        self.callback_url: str = callback_url if callback_url is not None else env_callback
        default_token_path = (
            DEFAULT_MARKET_DATA_TOKEN_PATH if profile == "market_data" else DEFAULT_ACCOUNT_TOKEN_PATH
        )
        raw_token_path = (
            token_path
            or os.getenv(f"{prefix}_TOKEN_FILE")
            or os.getenv("SCHWAB_TOKEN_FILE")
            or default_token_path
        )
        self.token_path = Path(raw_token_path)
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return bool(self.app_key and self.app_secret and self.callback_url)

    def is_connected(self) -> bool:
        return self.is_configured() and bool(self._load_tokens().get("refresh_token"))

    def authorization_url(self, state: str = "mypeice") -> str:
        if not self.is_configured():
            raise RuntimeError(
                f"Set {self.profile} Schwab app key, secret, and callback URL first."
            )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.app_key,
                "redirect_uri": self.callback_url,
                "state": state,
            }
        )
        return f"{AUTH_BASE_URL}/authorize?{query}"

    def exchange_code(self, code: str) -> dict[str, Any]:
        payload = self._post_token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.callback_url,
            }
        )
        self._save_tokens(payload)
        return self._public_token_status(payload)

    def refresh_access_token(self) -> dict[str, Any]:
        tokens = self._load_tokens()
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            raise RuntimeError("No Schwab refresh token saved. Run OAuth first.")
        payload = self._post_token(
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            }
        )
        if "refresh_token" not in payload:
            payload["refresh_token"] = refresh_token
        self._save_tokens(payload)
        return self._public_token_status(payload)

    def get_accounts(self) -> list[BrokerAccount]:
        rows = self._request("GET", "/accounts/accountNumbers")
        accounts: list[BrokerAccount] = []
        for row in rows if isinstance(rows, list) else []:
            account_hash = str(row.get("hashValue") or "").strip()
            if not account_hash:
                continue
            accounts.append(
                BrokerAccount(
                    broker=self.broker_name,
                    account_id_hash=account_hash,
                    account_type="brokerage",
                    display_name=f"Schwab {self._masked_account(row.get('accountNumber'))}",
                    currency="USD",
                )
            )
        return accounts

    def get_positions(self, account_id_hash: str) -> list[BrokerPosition]:
        payload = self._request(
            "GET",
            f"/accounts/{account_id_hash}",
            params={"fields": "positions"},
        )
        account = payload.get("securitiesAccount", {}) if isinstance(payload, dict) else {}
        positions: list[BrokerPosition] = []
        for row in account.get("positions", []) or []:
            instrument = row.get("instrument", {}) or {}
            ticker = str(instrument.get("symbol") or "").upper()
            if not ticker:
                continue
            quantity = (
                _safe_float(row.get("longQuantity"))
                or _safe_float(row.get("shortQuantity"))
                or 0.0
            )
            market_value = _safe_float(row.get("marketValue")) or 0.0
            average_cost = _safe_float(row.get("averagePrice"))
            current_price = market_value / quantity if quantity else None
            cost_basis = quantity * average_cost if average_cost is not None else None
            unrealized = market_value - cost_basis if cost_basis is not None else None
            unrealized_pct = (
                unrealized / cost_basis * 100
                if unrealized is not None and cost_basis
                else None
            )
            positions.append(
                BrokerPosition(
                    broker=self.broker_name,
                    account_id_hash=account_id_hash,
                    ticker=ticker,
                    quantity=quantity,
                    market_value=round(market_value, 2),
                    average_cost=average_cost,
                    current_price=None if current_price is None else round(current_price, 4),
                    unrealized_pnl=None if unrealized is None else round(unrealized, 2),
                    unrealized_pnl_pct=None if unrealized_pct is None else round(unrealized_pct, 2),
                    asset_type=str(instrument.get("assetType") or "stock").lower(),
                )
            )
        return positions

    def get_balance(self, account_id_hash: str) -> BrokerBalance:
        payload = self._request("GET", f"/accounts/{account_id_hash}")
        account = payload.get("securitiesAccount", {}) if isinstance(payload, dict) else {}
        current = account.get("currentBalances", {}) or {}
        initial = account.get("initialBalances", {}) or {}
        cash = (
            _safe_float(current.get("cashBalance"))
            or _safe_float(current.get("cashAvailableForTrading"))
            or 0.0
        )
        settled = _safe_float(current.get("settledCash")) or cash
        buying_power = (
            _safe_float(current.get("buyingPower"))
            or _safe_float(current.get("cashAvailableForTrading"))
            or _safe_float(initial.get("cashAvailableForTrading"))
            or cash
        )
        margin_buying_power = _safe_float(current.get("marginBuyingPower")) or 0.0
        return BrokerBalance(
            broker=self.broker_name,
            account_id_hash=account_id_hash,
            cash_available=cash,
            cash_settled=settled,
            buying_power=buying_power,
            margin_buying_power=margin_buying_power,
            currency="USD",
        )

    def get_transactions(
        self,
        account_id_hash: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[BrokerTransaction]:
        end_dt = _parse_dt(end_date) if end_date else datetime.now(timezone.utc)
        start_dt = _parse_dt(start_date) if start_date else end_dt - timedelta(days=30)
        rows = self._request(
            "GET",
            f"/accounts/{account_id_hash}/transactions",
            params={
                "startDate": start_dt.isoformat().replace("+00:00", "Z"),
                "endDate": end_dt.isoformat().replace("+00:00", "Z"),
            },
        )
        transactions: list[BrokerTransaction] = []
        for row in rows if isinstance(rows, list) else []:
            transactions.append(self._parse_transaction(account_id_hash, row))
        return transactions

    def market_data_request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
    ) -> Any:
        """Read-only Schwab Market Data API request for quotes/chains/history."""
        clean_path = path if path.startswith("/") else f"/{path}"
        return self._request_base(method, MARKET_DATA_BASE_URL, clean_path, params=params)

    def price_history(
        self,
        symbol: str,
        *,
        period_type: str = "day",
        period: int = 1,
        frequency_type: str = "minute",
        frequency: int = 5,
        need_extended_hours_data: bool = True,
        need_previous_close: bool = True,
        end_date_ms: int | None = None,
    ) -> Any:
        """Read-only Schwab minute/daily OHLCV history wrapper.

        `end_date_ms` matters intraday: without an explicit endDate Schwab's
        window ends at the PREVIOUS close, which on 2026-08-31 left the live
        runner blind for 79 minutes -- period=3 returned Wed/Thu/Fri and not
        one bar of the session being traded."""
        params = {
            "symbol": symbol.upper().strip(),
            "periodType": period_type,
            "period": str(period),
            "frequencyType": frequency_type,
            "frequency": str(frequency),
            "needExtendedHoursData": str(need_extended_hours_data).lower(),
            "needPreviousClose": str(need_previous_close).lower(),
        }
        if end_date_ms is not None:
            params["endDate"] = str(int(end_date_ms))
        return self.market_data_request("GET", "/pricehistory", params=params)

    def _parse_transaction(
        self,
        account_id_hash: str,
        row: dict[str, Any],
    ) -> BrokerTransaction:
        transfer = (row.get("transferItems") or [{}])[0] or {}
        instrument = transfer.get("instrument", {}) or {}
        ticker = instrument.get("symbol")
        quantity = _safe_float(transfer.get("amount"))
        price = _safe_float(transfer.get("price"))
        fees = _safe_float(row.get("fees")) or 0.0
        amount = _safe_float(row.get("netAmount"))
        if amount is None and quantity is not None and price is not None:
            amount = quantity * price
        return BrokerTransaction(
            broker=self.broker_name,
            account_id_hash=account_id_hash,
            transaction_id=str(row.get("activityId") or row.get("transactionId") or ""),
            transaction_type=str(row.get("type") or row.get("activityType") or "unknown").lower(),
            ticker=None if ticker is None else str(ticker).upper(),
            quantity=quantity,
            price=price,
            amount=amount or 0.0,
            fees=fees,
            transaction_time=str(row.get("time") or row.get("settlementDate") or ""),
            raw_json=row,
        )

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
    ) -> Any:
        return self._request_base(method, API_BASE_URL, path, params=params)

    def _request_base(
        self,
        method: str,
        base_url: str,
        path: str,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        return_response: bool = False,
    ) -> Any:
        """`json_body` and `return_response` exist for the order path, which
        needs a request body and reads the new order's id out of the response
        `Location` header rather than the body. Neither grants any capability
        on its own; the write methods live in a subclass, so this class's
        read-only contract still holds for everything that holds one."""
        token = self._access_token()
        with httpx.Client(timeout=self.timeout_seconds) as client:
            def send(bearer: str) -> Any:
                return client.request(
                    method,
                    f"{base_url}{path}",
                    headers={"Authorization": f"Bearer {bearer}"},
                    params=params,
                    json=json_body,
                )

            response = send(token)
            if response.status_code == 401:
                self.refresh_access_token()
                token = self._access_token()
                response = send(token)
            # 429: respect Retry-After, then a short exponential ladder. A
            # measured probe reached 2,700 requests/minute on a Saturday
            # without a single throttle, but "we could not make it happen" is
            # not "it cannot happen" -- and the scanner polls hundreds of
            # symbols a minute during RTH, where load is nothing like a
            # weekend's. Without this the caller's `except Exception: continue`
            # turns a throttle into silently skipped symbols.
            for attempt, pause in enumerate(RATE_LIMIT_BACKOFF):
                if response.status_code != 429:
                    break
                wait = _retry_after_seconds(response) or pause
                logger.warning(
                    "Schwab 429 on %s (attempt %d/%d); sleeping %.1fs",
                    path, attempt + 1, len(RATE_LIMIT_BACKOFF), wait)
                time.sleep(wait)
                response = send(token)
            response.raise_for_status()
            if return_response:
                return response
            return response.json() if response.content else {}

    def _access_token(self) -> str:
        tokens = self._load_tokens()
        access_token = str(tokens.get("access_token") or "")
        expires_at = _safe_float(tokens.get("expires_at")) or 0.0
        if access_token and datetime.now(timezone.utc).timestamp() < expires_at - 60:
            return access_token
        self.refresh_access_token()
        tokens = self._load_tokens()
        access_token = str(tokens.get("access_token") or "")
        if not access_token:
            raise RuntimeError("Schwab access token unavailable after refresh.")
        return access_token

    def _post_token(self, data: dict[str, str]) -> dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Schwab API credentials are not configured.")
        basic = base64.b64encode(f"{self.app_key}:{self.app_secret}".encode()).decode()
        token_url = os.getenv("SCHWAB_OAUTH_TOKEN_URL", DEFAULT_AUTH_TOKEN_URL).strip()
        if not token_url:
            token_url = DEFAULT_AUTH_TOKEN_URL
        with httpx.Client(timeout=self.timeout_seconds) as client:
            response = client.post(
                token_url,
                data=data,
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            response.raise_for_status()
            return response.json()

    def _load_tokens(self) -> dict[str, Any]:
        try:
            return json.loads(self.token_path.read_text())
        except Exception:
            return {}

    def _save_tokens(self, payload: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).timestamp()
        stored = self._load_tokens()
        stored.update(payload)
        if "expires_in" in payload:
            stored["expires_at"] = now + float(payload["expires_in"])
        stored["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps(stored, indent=2))
        try:
            self.token_path.chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def _public_token_status(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "connected": True,
            "access_token_present": bool(payload.get("access_token")),
            "refresh_token_present": bool(payload.get("refresh_token")),
            "expires_in": payload.get("expires_in"),
            "scope": payload.get("scope"),
        }

    @staticmethod
    def _masked_account(account_number: Any) -> str:
        text = str(account_number or "")
        if len(text) >= 4:
            return f"****{text[-4:]}"
        return "linked account"


def _safe_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _parse_dt(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
