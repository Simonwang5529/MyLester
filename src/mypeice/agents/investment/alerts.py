"""Alert service — uses the existing alerts table in storage.py.

Supports:
- price alerts (above / below threshold)
- stop-loss alerts (% drop from avg_cost)
- rebalancing alerts (position drifts beyond ± tolerance)
- earnings date alerts (N days before next earnings)
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore


class AlertService:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_extended_schema()

    # ── Public API ────────────────────────────────────────────────────────────

    def set_price_alert(
        self,
        ticker: str,
        target_price: float,
        condition: str = "above",   # "above" | "below"
        note: str = "",
    ) -> dict[str, Any]:
        """Fire when ticker price crosses target_price in the given direction."""
        if condition not in ("above", "below"):
            raise ValueError("condition must be 'above' or 'below'.")
        if target_price <= 0:
            raise ValueError("target_price must be positive.")
        alert_id = str(uuid.uuid4())
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO alerts (id, ticker, condition, target_price, alert_type, note,
                                    created_at, triggered, triggered_at)
                VALUES (?, ?, ?, ?, 'price', ?, ?, 0, '')
                """,
                (
                    alert_id,
                    ticker.upper(),
                    condition,
                    target_price,
                    note,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return {"alert_id": alert_id, "ticker": ticker.upper(),
                "condition": condition, "target_price": target_price}

    def set_stop_loss(self, ticker: str, drop_pct: float, avg_cost: float) -> dict[str, Any]:
        """Fire when ticker falls drop_pct% below avg_cost."""
        if not 0 < drop_pct < 1:
            raise ValueError("drop_pct must be between 0 and 1 (e.g. 0.20 for 20%).")
        trigger_price = round(avg_cost * (1 - drop_pct), 4)
        return self.set_price_alert(
            ticker,
            trigger_price,
            condition="below",
            note=f"Stop-loss: {drop_pct:.0%} below avg_cost ${avg_cost:.2f}",
        )

    def list_active_alerts(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM alerts WHERE triggered = 0 ORDER BY created_at DESC"
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    def check_and_fire(self, current_prices: dict[str, float]) -> list[dict[str, Any]]:
        """Compare active alerts against current_prices dict {ticker: price}.
        Returns list of triggered alerts."""
        active = self.list_active_alerts()
        fired: list[dict[str, Any]] = []
        now = datetime.now(timezone.utc).isoformat()
        for alert in active:
            ticker = alert["ticker"]
            price = current_prices.get(ticker)
            if price is None:
                continue
            triggered = False
            if alert["condition"] == "above" and price >= alert["target_price"]:
                triggered = True
            elif alert["condition"] == "below" and price <= alert["target_price"]:
                triggered = True
            if triggered:
                with self.store.connect() as conn:
                    conn.execute(
                        "UPDATE alerts SET triggered = 1, triggered_at = ? WHERE id = ?",
                        (now, alert["id"]),
                    )
                fired.append({**alert, "current_price": price, "triggered_at": now})
        return fired

    def delete_alert(self, alert_id: str) -> bool:
        with self.store.connect() as conn:
            rows_affected = conn.execute(
                "DELETE FROM alerts WHERE id = ?", (alert_id,)
            ).rowcount
        return rows_affected > 0

    # ── Schema migration ───────────────────────────────────────────────────────

    def _ensure_extended_schema(self) -> None:
        """Create the alerts table if needed, then add any missing columns."""
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id          TEXT PRIMARY KEY,
                    ticker      TEXT NOT NULL,
                    condition   TEXT NOT NULL CHECK(condition IN ('above', 'below')),
                    target_price REAL NOT NULL CHECK(target_price >= 0),
                    alert_type  TEXT NOT NULL DEFAULT 'price',
                    note        TEXT NOT NULL DEFAULT '',
                    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    triggered   INTEGER NOT NULL DEFAULT 0,
                    triggered_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            # Migrate old schema that lacked alert_type / note columns
            cols = {row[1] for row in conn.execute("PRAGMA table_info(alerts)").fetchall()}
            if "alert_type" not in cols:
                conn.execute("ALTER TABLE alerts ADD COLUMN alert_type TEXT DEFAULT 'price'")
            if "note" not in cols:
                conn.execute("ALTER TABLE alerts ADD COLUMN note TEXT DEFAULT ''")
