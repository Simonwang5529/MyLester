from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Protocol

from mypeice.agents.investment.models import Position
from mypeice.agents.investment.prices import _normalize_ticker
from mypeice.agents.investment.storage import InvestmentStore


class CurrentPriceProvider(Protocol):
    def get_current_price(self, ticker: str) -> dict[str, Any]: ...


class PortfolioService:
    def __init__(
        self,
        store: InvestmentStore | None = None,
        price_provider: CurrentPriceProvider | None = None,
    ) -> None:
        self.store = store or InvestmentStore()
        self.price_provider = price_provider

    def add_position(
        self,
        ticker: str,
        shares: float,
        avg_cost: float,
        buy_date: str,
        sector: str = "Tech",
        position_type: str = "stock",
        notes: str = "",
    ) -> dict[str, Any]:
        """Add shares to a position, computing a weighted average cost.

        If the ticker already exists the new shares are merged in:
            new_avg_cost = (existing_shares * existing_avg_cost + shares * avg_cost)
                           / (existing_shares + shares)

        Pass ``replace=True`` (via ``set_position``) if you need a hard
        override instead of an average (e.g. correcting a data entry error).
        """
        symbol = _normalize_ticker(ticker)
        _require_positive("shares", shares)
        _require_non_negative("avg_cost", avg_cost)
        _parse_iso_date(buy_date)

        with self.store.connect() as conn:
            existing = conn.execute(
                "SELECT shares, avg_cost FROM positions WHERE ticker = ?", (symbol,)
            ).fetchone()

            if existing is None:
                # New position — plain insert
                new_shares = shares
                new_avg_cost = avg_cost
                new_buy_date = buy_date
            else:
                # Existing position — weighted average cost
                old_shares = float(existing["shares"])
                old_avg_cost = float(existing["avg_cost"])
                new_shares = old_shares + shares
                new_avg_cost = (old_shares * old_avg_cost + shares * avg_cost) / new_shares
                # Keep original buy_date (date of first lot)
                new_buy_date = conn.execute(
                    "SELECT buy_date FROM positions WHERE ticker = ?", (symbol,)
                ).fetchone()["buy_date"]

            conn.execute(
                """
                INSERT INTO positions (
                    ticker, shares, avg_cost, buy_date, sector, position_type, notes, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(ticker) DO UPDATE SET
                    shares = excluded.shares,
                    avg_cost = excluded.avg_cost,
                    buy_date = excluded.buy_date,
                    sector = excluded.sector,
                    position_type = excluded.position_type,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (symbol, new_shares, round(new_avg_cost, 6), new_buy_date,
                 sector, position_type, notes),
            )
            row = conn.execute("SELECT * FROM positions WHERE ticker = ?", (symbol,)).fetchone()
        return self.store.row_to_dict(row)

    def set_position(
        self,
        ticker: str,
        shares: float,
        avg_cost: float,
        buy_date: str,
        sector: str = "Tech",
        position_type: str = "stock",
        notes: str = "",
    ) -> dict[str, Any]:
        """Hard-replace a position (overrides shares and avg_cost directly).

        Use this to correct a data entry mistake. For normal buys use
        ``add_position`` so the cost basis is averaged correctly.
        """
        symbol = _normalize_ticker(ticker)
        _require_positive("shares", shares)
        _require_non_negative("avg_cost", avg_cost)
        _parse_iso_date(buy_date)

        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO positions (
                    ticker, shares, avg_cost, buy_date, sector, position_type, notes, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(ticker) DO UPDATE SET
                    shares = excluded.shares,
                    avg_cost = excluded.avg_cost,
                    buy_date = excluded.buy_date,
                    sector = excluded.sector,
                    position_type = excluded.position_type,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (symbol, shares, avg_cost, buy_date, sector, position_type, notes),
            )
            row = conn.execute("SELECT * FROM positions WHERE ticker = ?", (symbol,)).fetchone()
        return self.store.row_to_dict(row)

    def remove_position(self, ticker: str) -> dict[str, Any]:
        symbol = _normalize_ticker(ticker)
        with self.store.connect() as conn:
            row = conn.execute("SELECT * FROM positions WHERE ticker = ?", (symbol,)).fetchone()
            if row is None:
                raise KeyError(f"No position found for {symbol}.")
            conn.execute("DELETE FROM positions WHERE ticker = ?", (symbol,))
        return {"removed": True, "position": self.store.row_to_dict(row)}

    def get_positions(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute("SELECT * FROM positions ORDER BY ticker").fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def get_portfolio(self, refresh_prices: bool = True) -> list[dict[str, Any]]:
        positions = [Position(**_position_kwargs(row)) for row in self.get_positions()]
        quotes: dict[str, dict[str, Any]] = {}
        if refresh_prices and positions and self.price_provider is not None:
            tickers = [position.ticker for position in positions]
            batch_fetch = getattr(self.price_provider, "get_current_prices", None)
            if callable(batch_fetch):
                quotes = batch_fetch(tickers)
        return [
            self._position_with_pnl(
                position,
                refresh_prices=refresh_prices,
                quote=quotes.get(position.ticker),
            )
            for position in positions
        ]

    def get_portfolio_summary(self, refresh_prices: bool = True) -> dict[str, Any]:
        portfolio = self.get_portfolio(refresh_prices=refresh_prices)
        total_cost = sum(float(row["total_cost"]) for row in portfolio)
        total_value = sum(float(row["current_value"]) for row in portfolio)
        positions_with_weights = []
        for row in portfolio:
            current_value = float(row["current_value"])
            weight = 0.0 if total_value <= 0 else current_value / total_value
            enriched = dict(row)
            enriched["weight"] = round(weight, 4)
            enriched["weight_pct"] = round(weight * 100, 2)
            positions_with_weights.append(enriched)
        total_pnl = total_value - total_cost
        pnl_pct = (total_pnl / total_cost * 100) if total_cost else 0.0
        sector_breakdown: dict[str, float] = {}
        for row in positions_with_weights:
            sector_breakdown[row["sector"]] = (
                sector_breakdown.get(row["sector"], 0.0) + row["current_value"]
            )

        top = max(positions_with_weights, key=lambda row: row["pnl_pct"], default=None)
        worst = min(positions_with_weights, key=lambda row: row["pnl_pct"], default=None)
        return {
            "total_cost": round(total_cost, 2),
            "total_value": round(total_value, 2),
            "total_pnl": round(total_pnl, 2),
            "total_pnl_pct": round(pnl_pct, 2),
            "top_performer": None if top is None else top["ticker"],
            "worst_performer": None if worst is None else worst["ticker"],
            "sector_breakdown": {key: round(value, 2) for key, value in sector_breakdown.items()},
            "positions": positions_with_weights,
        }

    def _position_with_pnl(
        self,
        position: Position,
        refresh_prices: bool,
        *,
        quote: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        current_price = position.avg_cost
        price_timestamp = None
        if refresh_prices:
            if self.price_provider is None:
                raise RuntimeError("A price_provider is required when refresh_prices=True.")
            if quote is None:
                quote = self.price_provider.get_current_price(position.ticker)
            current_price = float(quote["price"])
            price_timestamp = quote.get("timestamp")

        total_cost = position.shares * position.avg_cost
        current_value = position.shares * current_price
        unrealized_pnl = current_value - total_cost
        pnl_pct = (unrealized_pnl / total_cost * 100) if total_cost else 0.0
        holding_days = (datetime.now(timezone.utc).date() - _parse_iso_date(position.buy_date)).days
        return {
            "ticker": position.ticker,
            "shares": position.shares,
            "avg_cost": position.avg_cost,
            "buy_date": position.buy_date,
            "sector": position.sector,
            "position_type": position.position_type,
            "notes": position.notes,
            "current_price": round(current_price, 4),
            "price_timestamp": price_timestamp,
            "total_cost": round(total_cost, 2),
            "current_value": round(current_value, 2),
            "unrealized_pnl": round(unrealized_pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "holding_days": max(0, holding_days),
        }


def _position_kwargs(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "ticker": row["ticker"],
        "shares": row["shares"],
        "avg_cost": row["avg_cost"],
        "buy_date": row["buy_date"],
        "sector": row["sector"],
        "position_type": row["position_type"],
        "notes": row["notes"],
    }


def _parse_iso_date(value: str) -> date:
    try:
        return datetime.fromisoformat(value).date()
    except ValueError as exc:
        raise ValueError("buy_date must use YYYY-MM-DD format.") from exc


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive.")


def _require_non_negative(name: str, value: float) -> None:
    if value < 0:
        raise ValueError(f"{name} must be non-negative.")
