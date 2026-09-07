from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

DEFAULT_DB_PATH = Path.home() / ".mypeice" / "investment_agent.sqlite3"


class InvestmentStore:
    """Small SQLite store for local portfolio state."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_db_path = os.getenv("MYPEICE_INVESTMENT_DB")
        self.db_path = Path(db_path or env_db_path or DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        db_str = str(self.db_path)
        try:
            conn = sqlite3.connect(db_str, timeout=30)
        except sqlite3.OperationalError as exc:
            raise sqlite3.OperationalError(
                f"unable to open database file: {db_str!r} — {exc}"
            ) from exc
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _migrate(self) -> None:
        """Create only the core positions table.

        trades  → owned by TradeService   (trades.py)
        alerts  → owned by AlertService   (alerts.py)
        snapshots → owned by SnapshotService (snapshots.py)

        Each service calls CREATE TABLE IF NOT EXISTS on first use,
        so they are created lazily rather than polluting the base schema.
        """
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    ticker TEXT PRIMARY KEY,
                    shares REAL NOT NULL CHECK(shares > 0),
                    avg_cost REAL NOT NULL CHECK(avg_cost >= 0),
                    buy_date TEXT NOT NULL,
                    sector TEXT NOT NULL DEFAULT 'Tech',
                    position_type TEXT NOT NULL DEFAULT 'stock',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    @staticmethod
    def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {key: row[key] for key in row.keys()}
