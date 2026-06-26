"""Mock broker client for testing and Phase 1 development.

Returns deterministic data — no network calls, no OAuth. The default mock
profile represents a first-buy account so the dashboard does not invent
holdings when no real broker is connected.

Usage:
    from mypeice.agents.investment.brokers.mock import MockBrokerClient
    client = MockBrokerClient()
"""
from __future__ import annotations

import os

from mypeice.agents.investment.brokers.base import (
    BrokerAccount,
    BrokerBalance,
    BrokerPosition,
    BrokerTransaction,
)

_ACCOUNT_HASH = "SCHWAB-MOCK-XXXX"  # masked — never a real account number

# Simon's real holdings loaded in Step 15
_SEEDED_POSITIONS: list[dict[str, str | float]] = [
    {"ticker": "QQQ",  "quantity": 30, "avg_cost": 661.00, "asset_type": "etf"},
    {"ticker": "NVDA", "quantity": 31, "avg_cost": 209.00, "asset_type": "stock"},
    {"ticker": "MSFT", "quantity": 15, "avg_cost": 424.00, "asset_type": "stock"},
    {"ticker": "GOOGL","quantity": 10, "avg_cost": 349.00, "asset_type": "stock"},
]

_FIRST_BUY_CASH = 40_000.00
_SEEDED_CASH = 1_250.32


class MockBrokerClient:
    """Deterministic mock of a Schwab read-only account."""

    broker_name = "schwab-mock"

    def __init__(
        self,
        current_prices: dict[str, float] | None = None,
        *,
        profile: str | None = None,
        cash: float | None = None,
    ) -> None:
        """
        current_prices: optional {ticker: price} override for testing.
        If omitted, uses avg_cost as current price (no gain/loss in mock).
        """
        self._prices = current_prices or {}
        self.profile = (profile or os.getenv("MYPEICE_MOCK_BROKER_PROFILE")
                        or "first_buy").lower()
        if cash is not None:
            self.cash = float(cash)
        elif self.profile == "seeded":
            self.cash = _SEEDED_CASH
        elif env_cash := os.getenv("MYPEICE_MOCK_CASH"):
            self.cash = float(env_cash)
        else:
            self.cash = _FIRST_BUY_CASH

    @property
    def _positions(self) -> list[dict[str, str | float]]:
        if self.profile == "seeded":
            return _SEEDED_POSITIONS
        return []

    def is_connected(self) -> bool:
        return True

    def get_accounts(self) -> list[BrokerAccount]:
        return [
            BrokerAccount(
                broker=self.broker_name,
                account_id_hash=_ACCOUNT_HASH,
                account_type="individual",
                display_name="Schwab Individual (Mock)",
                currency="USD",
            )
        ]

    def get_positions(self, account_id_hash: str) -> list[BrokerPosition]:
        positions = []
        for p in self._positions:
            ticker = str(p["ticker"])
            quantity = float(p["quantity"])
            avg_cost = float(p["avg_cost"])
            asset_type = str(p["asset_type"])
            current_price = self._prices.get(ticker, avg_cost)
            market_value = quantity * current_price
            cost_basis = quantity * avg_cost
            unrealized_pnl = market_value - cost_basis
            unrealized_pnl_pct = (
                unrealized_pnl / cost_basis * 100 if cost_basis else 0.0
            )
            positions.append(
                BrokerPosition(
                    broker=self.broker_name,
                    account_id_hash=account_id_hash,
                    ticker=ticker,
                    quantity=quantity,
                    market_value=round(market_value, 2),
                    average_cost=avg_cost,
                    current_price=round(current_price, 4),
                    unrealized_pnl=round(unrealized_pnl, 2),
                    unrealized_pnl_pct=round(unrealized_pnl_pct, 2),
                    asset_type=asset_type,
                )
            )
        return positions

    def get_balance(self, account_id_hash: str) -> BrokerBalance:
        return BrokerBalance(
            broker=self.broker_name,
            account_id_hash=account_id_hash,
            cash_available=self.cash,
            cash_settled=self.cash,
            buying_power=self.cash,
            margin_buying_power=0.0,
            currency="USD",
        )

    def get_transactions(
        self,
        account_id_hash: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[BrokerTransaction]:
        """Return deterministic seeded buy transactions when that profile is active."""
        buys = [
            BrokerTransaction(
                broker=self.broker_name,
                account_id_hash=account_id_hash,
                transaction_id=f"MOCK-BUY-{str(p['ticker'])}",
                transaction_type="buy",
                ticker=str(p["ticker"]),
                quantity=float(p["quantity"]),
                price=float(p["avg_cost"]),
                amount=-(float(p["quantity"]) * float(p["avg_cost"])),
                fees=0.0,
                transaction_time="2026-04-29T09:30:00+00:00",
            )
            for p in self._positions
        ]
        return buys
