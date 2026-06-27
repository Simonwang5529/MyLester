"""Broker Integration Agent.

Syncs brokerage account data into the local SQLite store and reconciles
it with the PortfolioService positions table.

Phase 1: read-only. No order placement.
Phase 1 uses MockBrokerClient by default; swap in SchwabBrokerClient
when OAuth is ready.

Safety rules enforced here:
- No trade execution endpoints exist in this module.
- Sync failure falls back to last local snapshot — never crashes the dashboard.
- Full account numbers are never stored; only the masked account_id_hash.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.brokers.base import BrokerClient
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.storage import InvestmentStore


class BrokerIntegrationAgent:
    def __init__(
        self,
        client: BrokerClient,
        store: InvestmentStore | None = None,
        portfolio_service: PortfolioService | None = None,
    ) -> None:
        self.client = client
        self.store = store or InvestmentStore()
        self.portfolio_service = portfolio_service
        self._ensure_schema()

    # ── Public API ─────────────────────────────────────────────────────────────

    def sync_all(self) -> dict[str, Any]:
        """Run a full sync: accounts → positions → balances → transactions.

        Returns a summary dict. Failures in any sub-step are captured and
        logged but do not prevent other steps from running.
        """
        started_at = datetime.now(timezone.utc).isoformat()
        results: dict[str, Any] = {}

        accounts = self._sync_accounts()
        results["accounts"] = accounts

        if not accounts:
            return self._log_sync("full", "failed", "No accounts found.", started_at, results)

        account_hash = accounts[0]["account_id_hash"]
        results["positions"] = self._sync_positions(account_hash)
        results["balance"] = self._sync_balance(account_hash)
        results["transactions"] = self._sync_transactions(account_hash)

        return self._log_sync("full", "completed", "OK", started_at, results)

    def reconcile_to_portfolio(self) -> dict[str, Any]:
        """Use synced broker positions as source of truth for PortfolioService.

        Preserves existing buy_date for positions already in the local DB.
        Only uses sync date as buy_date for genuinely new positions.
        """
        if self.portfolio_service is None:
            return {"status": "error", "reason": "portfolio_service not set."}

        broker_rows = self.get_positions()
        if not broker_rows:
            with self.store.connect() as conn:
                removed = conn.execute(
                    "DELETE FROM positions WHERE notes = ?",
                    ("synced from broker",),
                ).rowcount
            return {
                "status": "completed",
                "positions_updated": 0,
                "positions_removed": removed,
                "source": self.client.broker_name,
            }

        # Snapshot existing buy_dates BEFORE the loop so re-syncs never corrupt them
        existing_buy_dates: dict[str, str] = {
            p["ticker"]: p["buy_date"]
            for p in self.portfolio_service.get_positions()
        }

        updated = 0
        broker_tickers = set()
        for row in broker_rows:
            ticker = row["ticker"]
            quantity = float(row["quantity"])
            avg_cost = float(row["average_cost"] or 0)
            if quantity <= 0 or avg_cost <= 0:
                continue
            broker_tickers.add(ticker)
            # Preserve original buy_date; only fall back to first_seen_at (or synced_at) for new positions
            buy_date = existing_buy_dates.get(ticker) \
                or (row.get("first_seen_at") or row["synced_at"])[:10]
            self.portfolio_service.set_position(
                ticker=ticker,
                shares=quantity,
                avg_cost=avg_cost,
                buy_date=buy_date,
                notes="synced from broker",
            )
            updated += 1

        removed = 0
        if broker_tickers:
            placeholders = ",".join("?" for _ in broker_tickers)
            with self.store.connect() as conn:
                removed = conn.execute(
                    f"""
                    DELETE FROM positions
                    WHERE notes = ?
                      AND ticker NOT IN ({placeholders})
                    """,
                    ["synced from broker", *sorted(broker_tickers)],
                ).rowcount

        return {
            "status": "completed",
            "positions_updated": updated,
            "positions_removed": removed,
            "source": self.client.broker_name,
        }

    def get_status(self) -> dict[str, Any]:
        """Return connection status and last sync summary."""
        connected = self.client.is_connected()
        last_sync = self._last_sync_record()
        positions = self.get_positions()
        balance = self.get_balance()
        return {
            "broker": self.client.broker_name,
            "connected": connected,
            "read_only": True,
            "trading_disabled": True,
            "last_synced_at": last_sync.get("finished_at") if last_sync else None,
            "positions_count": len(positions),
            "cash_available": balance.get("cash_available") if balance else None,
            "buying_power": balance.get("buying_power") if balance else None,
            "warning": "Read-only mode. Trading is disabled in Phase 1.",
        }

    def get_positions(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM broker_positions ORDER BY ticker"
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    def get_balance(self) -> dict[str, Any] | None:
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM broker_cash_balances ORDER BY synced_at DESC LIMIT 1"
            ).fetchone()
        return self.store.row_to_dict(row) if row else None

    def get_transactions(
        self,
        ticker: str | None = None,
        year: int | None = None,
    ) -> list[dict[str, Any]]:
        conditions = []
        params: list[Any] = []
        if ticker:
            conditions.append("ticker = ?")
            params.append(ticker.upper())
        if year:
            conditions.append("transaction_time LIKE ?")
            params.append(f"{year}%")
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        with self.store.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM broker_transactions {where} ORDER BY transaction_time DESC",
                params,
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── Internal sync steps ────────────────────────────────────────────────────

    def _sync_accounts(self) -> list[dict[str, Any]]:
        try:
            accounts = self.client.get_accounts()
        except Exception:
            return []
        now = datetime.now(timezone.utc).isoformat()
        synced = []
        with self.store.connect() as conn:
            for acct in accounts:
                conn.execute(
                    """
                    INSERT INTO broker_accounts
                        (broker, account_id_hash, account_type, display_name,
                         currency, last_synced_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(broker, account_id_hash) DO UPDATE SET
                        account_type   = excluded.account_type,
                        display_name   = excluded.display_name,
                        last_synced_at = excluded.last_synced_at
                    """,
                    (
                        acct.broker, acct.account_id_hash, acct.account_type,
                        acct.display_name, acct.currency, now, now,
                    ),
                )
                synced.append({"account_id_hash": acct.account_id_hash,
                               "display_name": acct.display_name})
        return synced

    def _sync_positions(self, account_id_hash: str) -> dict[str, Any]:
        try:
            positions = self.client.get_positions(account_id_hash)
        except Exception as exc:
            return {"status": "error", "reason": str(exc)}
        now = datetime.now(timezone.utc).isoformat()
        current_tickers: set[str] = set()
        with self.store.connect() as conn:
            for pos in positions:
                current_tickers.add(pos.ticker)
                conn.execute(
                    """
                    INSERT INTO broker_positions
                        (broker, account_id_hash, ticker, quantity, market_value,
                         average_cost, current_price, unrealized_pnl,
                         unrealized_pnl_pct, asset_type, synced_at, first_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(broker, account_id_hash, ticker) DO UPDATE SET
                        quantity           = excluded.quantity,
                        market_value       = excluded.market_value,
                        average_cost       = excluded.average_cost,
                        current_price      = excluded.current_price,
                        unrealized_pnl     = excluded.unrealized_pnl,
                        unrealized_pnl_pct = excluded.unrealized_pnl_pct,
                        asset_type         = excluded.asset_type,
                        synced_at          = excluded.synced_at
                    """,
                    (
                        pos.broker, pos.account_id_hash, pos.ticker, pos.quantity,
                        pos.market_value, pos.average_cost, pos.current_price,
                        pos.unrealized_pnl, pos.unrealized_pnl_pct,
                        pos.asset_type, now, now,
                    ),
                )
            # Prune positions that no longer exist at the broker
            if current_tickers:
                placeholders = ",".join("?" for _ in current_tickers)
                conn.execute(
                    f"""
                    DELETE FROM broker_positions
                    WHERE broker = ? AND account_id_hash = ?
                      AND ticker NOT IN ({placeholders})
                    """,
                    [self.client.broker_name, account_id_hash, *sorted(current_tickers)],
                )
            else:
                conn.execute(
                    "DELETE FROM broker_positions WHERE broker = ? AND account_id_hash = ?",
                    (self.client.broker_name, account_id_hash),
                )
        return {"status": "ok", "positions_synced": len(positions)}

    def _sync_balance(self, account_id_hash: str) -> dict[str, Any]:
        try:
            balance = self.client.get_balance(account_id_hash)
        except Exception as exc:
            return {"status": "error", "reason": str(exc)}
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO broker_cash_balances
                    (broker, account_id_hash, cash_available, cash_settled,
                     buying_power, margin_buying_power, currency, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker, account_id_hash) DO UPDATE SET
                    cash_available      = excluded.cash_available,
                    cash_settled        = excluded.cash_settled,
                    buying_power        = excluded.buying_power,
                    margin_buying_power = excluded.margin_buying_power,
                    synced_at           = excluded.synced_at
                """,
                (
                    balance.broker, balance.account_id_hash,
                    balance.cash_available, balance.cash_settled,
                    balance.buying_power, balance.margin_buying_power,
                    balance.currency, now,
                ),
            )
        return {
            "status": "ok",
            "cash_available": balance.cash_available,
            "buying_power": balance.buying_power,
        }

    def _sync_transactions(
        self, account_id_hash: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        try:
            transactions = self.client.get_transactions(
                account_id_hash, start_date=start_date, end_date=end_date
            )
        except Exception as exc:
            return {"status": "error", "reason": str(exc)}
        now = datetime.now(timezone.utc).isoformat()
        inserted = 0
        with self.store.connect() as conn:
            for txn in transactions:
                try:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO broker_transactions
                            (broker, account_id_hash, transaction_id, transaction_type,
                             ticker, quantity, price, amount, fees,
                             transaction_time, raw_json, synced_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            txn.broker, txn.account_id_hash, txn.transaction_id,
                            txn.transaction_type, txn.ticker, txn.quantity,
                            txn.price, txn.amount, txn.fees,
                            txn.transaction_time,
                            json.dumps(txn.raw_json), now,
                        ),
                    )
                    inserted += 1
                except Exception:
                    pass  # deduplication — already exists
        return {"status": "ok", "transactions_synced": inserted}

    def _log_sync(
        self,
        sync_type: str,
        status: str,
        message: str,
        started_at: str,
        results: dict[str, Any],
    ) -> dict[str, Any]:
        finished_at = datetime.now(timezone.utc).isoformat()
        records = sum(
            v.get("positions_synced", 0) + v.get("transactions_synced", 0)
            for v in results.values()
            if isinstance(v, dict)
        )
        try:
            with self.store.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO broker_sync_log
                        (broker, sync_type, status, message,
                         started_at, finished_at, records_synced)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.client.broker_name, sync_type, status,
                        message, started_at, finished_at, records,
                    ),
                )
        except Exception:
            pass
        return {
            "broker": self.client.broker_name,
            "status": status,
            "started_at": started_at,
            "finished_at": finished_at,
            "records_synced": records,
            "detail": results,
        }

    def _last_sync_record(self) -> dict[str, Any] | None:
        try:
            with self.store.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM broker_sync_log ORDER BY started_at DESC LIMIT 1"
                ).fetchone()
            return self.store.row_to_dict(row) if row else None
        except Exception:
            return None

    # ── Schema ─────────────────────────────────────────────────────────────────

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS broker_accounts (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    broker           TEXT NOT NULL,
                    account_id_hash  TEXT NOT NULL,
                    account_type     TEXT,
                    display_name     TEXT,
                    currency         TEXT DEFAULT 'USD',
                    is_active        INTEGER DEFAULT 1,
                    last_synced_at   TEXT,
                    created_at       TEXT NOT NULL,
                    UNIQUE(broker, account_id_hash)
                );

                CREATE TABLE IF NOT EXISTS broker_positions (
                    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                    broker             TEXT NOT NULL,
                    account_id_hash    TEXT NOT NULL,
                    ticker             TEXT NOT NULL,
                    quantity           REAL NOT NULL,
                    market_value       REAL,
                    average_cost       REAL,
                    current_price      REAL,
                    unrealized_pnl     REAL,
                    unrealized_pnl_pct REAL,
                    asset_type         TEXT,
                    synced_at          TEXT NOT NULL,
                    first_seen_at      TEXT,
                    UNIQUE(broker, account_id_hash, ticker)
                );

                CREATE TABLE IF NOT EXISTS broker_cash_balances (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    broker              TEXT NOT NULL,
                    account_id_hash     TEXT NOT NULL,
                    cash_available      REAL,
                    cash_settled        REAL,
                    buying_power        REAL,
                    margin_buying_power REAL,
                    currency            TEXT DEFAULT 'USD',
                    synced_at           TEXT NOT NULL,
                    UNIQUE(broker, account_id_hash)
                );

                CREATE TABLE IF NOT EXISTS broker_transactions (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    broker           TEXT NOT NULL,
                    account_id_hash  TEXT NOT NULL,
                    transaction_id   TEXT NOT NULL,
                    transaction_type TEXT,
                    ticker           TEXT,
                    quantity         REAL,
                    price            REAL,
                    amount           REAL,
                    fees             REAL,
                    transaction_time TEXT,
                    raw_json         TEXT,
                    synced_at        TEXT NOT NULL,
                    UNIQUE(broker, account_id_hash, transaction_id)
                );

                CREATE TABLE IF NOT EXISTS broker_sync_log (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    broker          TEXT NOT NULL,
                    sync_type       TEXT NOT NULL,
                    status          TEXT NOT NULL,
                    message         TEXT,
                    started_at      TEXT NOT NULL,
                    finished_at     TEXT,
                    records_synced  INTEGER DEFAULT 0
                );
                """
            )
            # Migration: add first_seen_at to existing databases
            try:
                conn.execute(
                    "ALTER TABLE broker_positions ADD COLUMN first_seen_at TEXT"
                )
            except Exception:
                pass  # column already exists
