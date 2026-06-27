from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

from mypeice.agents.investment.agent_advice_ledger import DEFAULT_ADVICE_DB_PATH
from mypeice.agents.investment.thesis_engine.models import ThesisSnapshot


class ThesisStore:
    """Idempotent persistence for thesis snapshots in the advice audit DB."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_db_path = os.getenv("MYPEICE_AGENT_ADVICE_DB")
        self.db_path = Path(db_path or env_db_path or DEFAULT_ADVICE_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save(self, snapshot: ThesisSnapshot) -> dict[str, Any]:
        payload = snapshot.model_dump(mode="json")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO thesis_snapshots (
                    thesis_id, as_of, generated_at, ticker, horizon,
                    portfolio_role, composite_score, confidence,
                    recommendation, event_ids_json, thesis_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(thesis_id) DO UPDATE SET
                    generated_at=excluded.generated_at,
                    portfolio_role=excluded.portfolio_role,
                    composite_score=excluded.composite_score,
                    confidence=excluded.confidence,
                    recommendation=excluded.recommendation,
                    event_ids_json=excluded.event_ids_json,
                    thesis_json=excluded.thesis_json
                """,
                (
                    snapshot.thesis_id,
                    str(snapshot.as_of),
                    snapshot.generated_at.isoformat(),
                    snapshot.ticker,
                    snapshot.horizon,
                    snapshot.portfolio_role,
                    snapshot.thesis.composite_score,
                    snapshot.thesis.confidence,
                    snapshot.thesis.recommendation,
                    json.dumps(snapshot.events.persisted_event_ids),
                    json.dumps(payload, default=str),
                ),
            )
        return {"status": "saved", "thesis_id": snapshot.thesis_id, "db_path": str(self.db_path)}

    def get(self, thesis_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT thesis_json FROM thesis_snapshots WHERE thesis_id=?",
                (thesis_id,),
            ).fetchone()
        return json.loads(row["thesis_json"]) if row else None

    def latest(self, *, ticker: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self.connect() as conn:
            if ticker:
                rows = conn.execute(
                    """
                    SELECT thesis_json FROM thesis_snapshots
                    WHERE ticker=?
                    ORDER BY as_of DESC, generated_at DESC
                    LIMIT ?
                    """,
                    (ticker.upper(), safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT thesis_json FROM thesis_snapshots
                    ORDER BY as_of DESC, generated_at DESC, ticker ASC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [json.loads(row["thesis_json"]) for row in rows]

    def _migrate(self) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS thesis_snapshots (
                    thesis_id        TEXT PRIMARY KEY,
                    as_of            TEXT NOT NULL,
                    generated_at     TEXT NOT NULL,
                    ticker           TEXT NOT NULL,
                    horizon          TEXT NOT NULL,
                    portfolio_role   TEXT NOT NULL,
                    composite_score  REAL NOT NULL,
                    confidence       REAL NOT NULL,
                    recommendation   TEXT NOT NULL,
                    event_ids_json   TEXT NOT NULL DEFAULT '[]',
                    thesis_json      TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_thesis_snapshots_ticker_as_of
                ON thesis_snapshots(ticker, as_of DESC)
                """
            )
