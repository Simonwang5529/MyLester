"""Abstract broker client interface.

All broker adapters (Schwab, Fidelity, mock, etc.) must implement this.
Phase 1 is read-only: no trade execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class BrokerAccount:
    broker: str
    account_id_hash: str          # masked — never store full account number
    account_type: str             # "individual", "ira", etc.
    display_name: str
    currency: str = "USD"


@dataclass
class BrokerPosition:
    broker: str
    account_id_hash: str
    ticker: str
    quantity: float
    market_value: float
    average_cost: float | None
    current_price: float | None
    unrealized_pnl: float | None
    unrealized_pnl_pct: float | None
    asset_type: str = "stock"     # "stock", "etf", "option", "cash"


@dataclass
class BrokerBalance:
    broker: str
    account_id_hash: str
    cash_available: float
    cash_settled: float
    buying_power: float
    margin_buying_power: float = 0.0
    currency: str = "USD"


@dataclass
class BrokerTransaction:
    broker: str
    account_id_hash: str
    transaction_id: str
    transaction_type: str         # "buy", "sell", "dividend", "deposit", "withdrawal"
    ticker: str | None
    quantity: float | None
    price: float | None
    amount: float                 # total dollar value (negative = outflow)
    fees: float
    transaction_time: str         # ISO 8601
    raw_json: dict[str, Any] = field(default_factory=dict)


class BrokerClient(Protocol):
    """Read-only broker client interface. Phase 1: no order placement."""

    @property
    def broker_name(self) -> str: ...

    def is_connected(self) -> bool: ...

    def get_accounts(self) -> list[BrokerAccount]: ...

    def get_positions(self, account_id_hash: str) -> list[BrokerPosition]: ...

    def get_balance(self, account_id_hash: str) -> BrokerBalance: ...

    def get_transactions(
        self,
        account_id_hash: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[BrokerTransaction]: ...
