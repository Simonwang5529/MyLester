"""Trade recording service — writes buy/sell history to the trades table.

This turns the trades table from dead schema into a live ledger that:
- records every position add / sell
- feeds the NRA tax summary with real numbers (not manual estimates)
- tracks realized P&L history
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.constants import SEC_FEE_RATE
from mypeice.agents.investment.storage import InvestmentStore


class TradeService:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    id         TEXT PRIMARY KEY,
                    ticker     TEXT NOT NULL,
                    action     TEXT NOT NULL CHECK(action IN ('buy', 'sell', 'dividend')),
                    shares     REAL NOT NULL CHECK(shares > 0),
                    price      REAL NOT NULL CHECK(price >= 0),
                    trade_date TEXT NOT NULL,
                    fees       REAL NOT NULL DEFAULT 0,
                    notes      TEXT NOT NULL DEFAULT ''
                )
                """
            )

    # ── Record trades ──────────────────────────────────────────────────────────

    def record_buy(
        self,
        ticker: str,
        shares: float,
        price: float,
        trade_date: str | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        return self._record("buy", ticker, shares, price, fees=0.0,
                            trade_date=trade_date, notes=notes)

    def record_sell(
        self,
        ticker: str,
        shares: float,
        price: float,
        trade_date: str | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        sale_value = shares * price
        sec_fee = round(sale_value * SEC_FEE_RATE, 6)
        return self._record("sell", ticker, shares, price, fees=sec_fee,
                            trade_date=trade_date, notes=notes)

    def _record(
        self,
        action: str,
        ticker: str,
        shares: float,
        price: float,
        fees: float,
        trade_date: str | None,
        notes: str,
    ) -> dict[str, Any]:
        trade_id = str(uuid.uuid4())
        date_str = trade_date or datetime.now(timezone.utc).date().isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO trades (id, ticker, action, shares, price, trade_date, fees, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (trade_id, ticker.upper(), action, shares, price, date_str, fees, notes),
            )
        return {
            "trade_id": trade_id, "ticker": ticker.upper(), "action": action,
            "shares": shares, "price": price, "fees": fees,
            "trade_date": date_str, "notes": notes,
            "total_value": round(shares * price, 2),
        }

    # ── Query ──────────────────────────────────────────────────────────────────

    def get_trades(
        self,
        ticker: str | None = None,
        action: str | None = None,
        year: int | None = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if ticker:
            conditions.append("ticker = ?")
            params.append(ticker.upper())
        if action:
            conditions.append("action = ?")
            params.append(action)
        if year:
            conditions.append("trade_date LIKE ?")
            params.append(f"{year}%")
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        with self.store.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM trades {where} ORDER BY trade_date DESC", params
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    def realized_pnl_summary(self, year: int | None = None) -> dict[str, Any]:
        """Pair buys and sells (FIFO) to calculate realized gains/losses.

        Sells are filtered to the requested year; buys are always fetched
        for all time so that shares bought in a prior year have a correct
        cost basis when sold in the current year.
        """
        sells = self.get_trades(action="sell", year=year)
        buys = self.get_trades(action="buy")  # all-time — year filter must not apply here

        # Build FIFO buy queue per ticker
        buy_queues: dict[str, list[dict[str, Any]]] = {}
        for buy in sorted(buys, key=lambda r: r["trade_date"]):
            ticker = buy["ticker"]
            buy_queues.setdefault(ticker, []).append(
                {"shares": buy["shares"], "price": buy["price"]}
            )

        realized: list[dict[str, Any]] = []
        total_gains = 0.0
        total_losses = 0.0

        for sell in sells:
            ticker = sell["ticker"]
            shares_to_match = sell["shares"]
            sell_price = sell["price"]
            queue = buy_queues.get(ticker, [])
            cost_basis = 0.0
            while shares_to_match > 0 and queue:
                lot = queue[0]
                matched = min(shares_to_match, lot["shares"])
                cost_basis += matched * lot["price"]
                lot["shares"] -= matched
                shares_to_match -= matched
                if lot["shares"] <= 0:
                    queue.pop(0)
            proceeds = sell["shares"] * sell_price - sell["fees"]
            pnl = proceeds - cost_basis
            if pnl >= 0:
                total_gains += pnl
            else:
                total_losses += pnl
            realized.append({
                "ticker": ticker,
                "shares": sell["shares"],
                "sell_price": sell_price,
                "cost_basis": round(cost_basis, 2),
                "proceeds": round(proceeds, 2),
                "pnl": round(pnl, 2),
                "trade_date": sell["trade_date"],
            })

        return {
            "year": year,
            "realized_trades": realized,
            "total_realized_gains": round(total_gains, 2),
            "total_realized_losses": round(total_losses, 2),
            "net_realized_pnl": round(total_gains + total_losses, 2),
            "note": "NRA capital gains are generally 0% US federal tax if <183 days present.",
        }

    def dividend_summary(self, year: int | None = None) -> dict[str, Any]:
        """Sum dividend-type trades for NRA withholding calculation."""
        divs = self.get_trades(action="dividend", year=year)
        total = sum(float(d["price"]) * float(d["shares"]) for d in divs)
        withheld = round(total * 0.10, 2)   # China treaty 10%
        return {
            "year": year,
            "gross_dividends": round(total, 2),
            "withholding_rate": 0.10,
            "estimated_withheld": withheld,
            "net_dividends": round(total - withheld, 2),
        }
