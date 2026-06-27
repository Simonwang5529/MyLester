"""CSV export service for portfolio positions and trade history.

Outputs are formatted for readability and Schwab reconciliation.
No third-party dependencies — uses stdlib csv module only.
"""
from __future__ import annotations

import csv
import io
from typing import Any

from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.trades import TradeService


class ExportService:
    def __init__(
        self,
        portfolio_service: PortfolioService,
        trade_service: TradeService,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.trade_service = trade_service

    # ── Portfolio ──────────────────────────────────────────────────────────────

    def portfolio_csv(self, refresh_prices: bool = True) -> str:
        """Return current positions as a CSV string with live P&L columns."""
        rows = self.portfolio_service.get_portfolio(refresh_prices=refresh_prices)
        fields = [
            "ticker",
            "shares",
            "avg_cost",
            "buy_date",
            "sector",
            "position_type",
            "current_price",
            "total_cost",
            "current_value",
            "unrealized_pnl",
            "pnl_pct",
            "holding_days",
            "notes",
        ]
        return _to_csv(rows, fields)

    # ── Trade history ──────────────────────────────────────────────────────────

    def trades_csv(self, ticker: str | None = None, year: int | None = None) -> str:
        """Return trade ledger as a CSV string, optionally filtered."""
        rows = self.trade_service.get_trades(ticker=ticker, year=year)
        fields = [
            "trade_id",
            "ticker",
            "action",
            "shares",
            "price",
            "fees",
            "trade_date",
            "notes",
        ]
        # Add computed total_value column
        for row in rows:
            row.setdefault("total_value", round(float(row["shares"]) * float(row["price"]), 2))
        fields.append("total_value")
        return _to_csv(rows, fields)

    # ── Realized P&L ──────────────────────────────────────────────────────────

    def realized_pnl_csv(self, year: int | None = None) -> str:
        """Return FIFO realized P&L report as a CSV string."""
        summary = self.trade_service.realized_pnl_summary(year=year)
        rows: list[dict[str, Any]] = summary["realized_trades"]
        if not rows:
            return "ticker,shares,sell_price,cost_basis,proceeds,pnl,trade_date\n"
        fields = ["ticker", "shares", "sell_price", "cost_basis", "proceeds", "pnl", "trade_date"]
        return _to_csv(rows, fields)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _to_csv(rows: list[dict[str, Any]], fields: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()
