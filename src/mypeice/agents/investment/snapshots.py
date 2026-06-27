"""Portfolio snapshot service — persists daily portfolio values for charting.

Adds a portfolio_snapshots table and provides:
- daily_snapshot(): call at market close each day
- get_history(): return time-series for dashboard chart
- performance_summary(): period returns (1W, 1M, 3M, YTD, all-time)
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.storage import InvestmentStore


class SnapshotService:
    def __init__(
        self,
        store: InvestmentStore | None = None,
        portfolio_service: PortfolioService | None = None,
    ) -> None:
        self.store = store or InvestmentStore()
        self.portfolio_service = portfolio_service
        self._ensure_schema()

    def daily_snapshot(self, refresh_prices: bool = True) -> dict[str, Any]:
        """Take a snapshot of the current portfolio. Call once at market close."""
        if self.portfolio_service is None:
            raise RuntimeError("portfolio_service is required for snapshots.")
        summary = self.portfolio_service.get_portfolio_summary(refresh_prices=refresh_prices)
        today = datetime.now(timezone.utc).date().isoformat()

        with self.store.connect() as conn:
            # upsert — one row per day
            conn.execute(
                """
                INSERT INTO portfolio_snapshots
                    (snapshot_date, total_value, total_cost, total_pnl, total_pnl_pct,
                     positions_json, captured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_date) DO UPDATE SET
                    total_value   = excluded.total_value,
                    total_cost    = excluded.total_cost,
                    total_pnl     = excluded.total_pnl,
                    total_pnl_pct = excluded.total_pnl_pct,
                    positions_json = excluded.positions_json,
                    captured_at   = excluded.captured_at
                """,
                (
                    today,
                    summary["total_value"],
                    summary["total_cost"],
                    summary["total_pnl"],
                    summary["total_pnl_pct"],
                    json.dumps(summary["positions"]),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return {"snapshot_date": today, "total_value": summary["total_value"],
                "total_pnl": summary["total_pnl"]}

    def get_history(self, days: int = 90) -> list[dict[str, Any]]:
        """Return daily snapshots for the last N days, sorted oldest first."""
        cutoff = (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT snapshot_date, total_value, total_cost, total_pnl, total_pnl_pct
                FROM portfolio_snapshots
                WHERE snapshot_date >= ?
                ORDER BY snapshot_date ASC
                """,
                (cutoff,),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    def performance_summary(self) -> dict[str, Any]:
        """Return period returns: 1W, 1M, 3M, YTD, all-time."""
        history = self.get_history(days=400)
        if not history:
            return {"error": "No snapshots yet. Run daily_snapshot() first."}

        today_val = history[-1]["total_value"]
        today_cost = history[-1]["total_cost"]

        def find_value_n_days_ago(n: int) -> float | None:
            cutoff = (datetime.now(timezone.utc).date() - timedelta(days=n)).isoformat()
            prior = [h for h in history if h["snapshot_date"] <= cutoff]
            return prior[-1]["total_value"] if prior else None

        def pct(current: float, prior: float | None) -> float | None:
            if prior is None or prior == 0:
                return None
            return round((current - prior) / prior * 100, 2)

        ytd_start_date = f"{datetime.now(timezone.utc).year}-01-01"
        ytd_snap = next((h for h in history if h["snapshot_date"] >= ytd_start_date), None)
        ytd_prior = ytd_snap["total_value"] if ytd_snap else None

        first_snap = history[0]

        return {
            "current_value": today_val,
            "total_invested": today_cost,
            "unrealized_pnl": round(today_val - today_cost, 2),
            "1W_return_pct": pct(today_val, find_value_n_days_ago(7)),
            "1M_return_pct": pct(today_val, find_value_n_days_ago(30)),
            "3M_return_pct": pct(today_val, find_value_n_days_ago(90)),
            "YTD_return_pct": pct(today_val, ytd_prior),
            "all_time_return_pct": pct(today_val, first_snap["total_value"]),
            "tracking_since": first_snap["snapshot_date"],
        }

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS portfolio_snapshots (
                    snapshot_date  TEXT PRIMARY KEY,
                    total_value    REAL NOT NULL,
                    total_cost     REAL NOT NULL,
                    total_pnl      REAL NOT NULL,
                    total_pnl_pct  REAL NOT NULL,
                    positions_json TEXT NOT NULL DEFAULT '[]',
                    captured_at    TEXT NOT NULL
                )
                """
            )
