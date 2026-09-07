from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

DEFAULT_HYPOTHESIS_DB_PATH = Path.home() / ".mypeice" / "hypothesis_tracker.sqlite3"

VALID_STATUSES = {"active", "confirmed", "invalidated", "expired"}


class HypothesisTracker:
    """Owns hypotheses and their evaluation outcomes in a dedicated SQLite DB."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_path = os.getenv("MYPEICE_HYPOTHESIS_DB")
        self.db_path = Path(db_path or env_path or DEFAULT_HYPOTHESIS_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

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

    # ── hypotheses ────────────────────────────────────────────────────────────

    def create_hypothesis(
        self,
        *,
        as_of: str,
        title: str,
        thesis: str,
        affected_tickers: list[str],
        linked_fact_ids: list[str],
        linked_event_ids: list[str],
        evidence: dict[str, Any],
        expected_window_days: int,
        expected_direction: str,
        confidence: str,
        invalidators: list[str],
        created_by: str,
    ) -> str:
        key = f"{as_of}|{title}"
        hyp_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO hypotheses
                    (id, as_of, title, thesis, affected_tickers_json,
                     linked_fact_ids_json, linked_event_ids_json,
                     evidence_json, expected_window_days, expected_direction,
                     confidence, invalidators_json, status, created_by,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (
                    hyp_id, as_of, title, thesis,
                    json.dumps([t.upper() for t in affected_tickers]),
                    json.dumps(linked_fact_ids),
                    json.dumps(linked_event_ids),
                    json.dumps(evidence),
                    int(expected_window_days),
                    expected_direction,
                    confidence,
                    json.dumps(invalidators),
                    created_by, now, now,
                ),
            )
        return hyp_id

    def get_active_hypotheses(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM hypotheses
                WHERE status = 'active'
                ORDER BY as_of DESC, created_at DESC
                """
            ).fetchall()
        return [_decode_hypothesis(dict(r)) for r in rows]

    def list_hypotheses(
        self,
        *,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM hypotheses WHERE status=? ORDER BY as_of DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM hypotheses ORDER BY as_of DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [_decode_hypothesis(dict(r)) for r in rows]

    def get_hypothesis(self, hyp_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hyp_id,)
            ).fetchone()
        return _decode_hypothesis(dict(row)) if row else None

    def update_hypothesis_status(
        self, hyp_id: str, *, status: str
    ) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"status must be one of {VALID_STATUSES}, got {status!r}")
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE hypotheses SET status=?, updated_at=? WHERE id=?",
                (status, now, hyp_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"Hypothesis not found: {hyp_id!r}")

    # ── hypothesis_outcomes ───────────────────────────────────────────────────

    def save_hypothesis_outcome(
        self,
        *,
        hypothesis_id: str,
        evaluated_at: str,
        horizon_days: int,
        result: str,
        price_evidence: dict[str, Any],
        rs_evidence: dict[str, Any],
        invalidator_triggered: bool,
        conclusion: str,
    ) -> str:
        outcome_id = hashlib.sha256(
            f"{hypothesis_id}|{evaluated_at}|{horizon_days}".encode()
        ).hexdigest()[:16]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO hypothesis_outcomes
                    (id, hypothesis_id, evaluated_at, horizon_days, result,
                     price_evidence_json, rs_evidence_json,
                     invalidator_triggered, conclusion)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    outcome_id, hypothesis_id, evaluated_at, int(horizon_days),
                    result,
                    json.dumps(price_evidence),
                    json.dumps(rs_evidence),
                    1 if invalidator_triggered else 0,
                    conclusion,
                ),
            )
        return outcome_id

    def get_outcomes_for_hypothesis(
        self, hyp_id: str
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, hypothesis_id, evaluated_at, horizon_days, result,
                       price_evidence_json, rs_evidence_json,
                       invalidator_triggered, conclusion
                FROM hypothesis_outcomes
                WHERE hypothesis_id=?
                ORDER BY evaluated_at DESC
                """,
                (hyp_id,),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["price_evidence"] = json.loads(d.pop("price_evidence_json"))
            d["rs_evidence"] = json.loads(d.pop("rs_evidence_json"))
            d["invalidator_triggered"] = bool(d["invalidator_triggered"])
            result.append(d)
        return result

    def get_unevaluated_hypotheses(
        self, *, horizon_days: int, before_date: str
    ) -> list[dict[str, Any]]:
        """Return active hypotheses whose window has elapsed but lack an outcome for horizon_days."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT h.* FROM hypotheses h
                WHERE h.status = 'active'
                  AND date(h.as_of, '+' || ? || ' days') <= ?
                  AND h.id NOT IN (
                      SELECT hypothesis_id FROM hypothesis_outcomes
                      WHERE horizon_days = ? AND result != 'pending'
                  )
                ORDER BY h.as_of ASC
                """,
                (horizon_days, before_date, horizon_days),
            ).fetchall()
        return [_decode_hypothesis(dict(r)) for r in rows]

    # ── schema ────────────────────────────────────────────────────────────────

    def _ensure_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hypotheses (
                    id                    TEXT PRIMARY KEY,
                    as_of                 TEXT NOT NULL,
                    title                 TEXT NOT NULL,
                    thesis                TEXT NOT NULL DEFAULT '',
                    affected_tickers_json TEXT NOT NULL DEFAULT '[]',
                    linked_fact_ids_json  TEXT NOT NULL DEFAULT '[]',
                    linked_event_ids_json TEXT NOT NULL DEFAULT '[]',
                    evidence_json         TEXT NOT NULL DEFAULT '{}',
                    expected_window_days  INTEGER NOT NULL DEFAULT 5,
                    expected_direction    TEXT NOT NULL DEFAULT 'outperform',
                    confidence            TEXT NOT NULL DEFAULT 'low',
                    invalidators_json     TEXT NOT NULL DEFAULT '[]',
                    status                TEXT NOT NULL DEFAULT 'active',
                    created_by            TEXT NOT NULL DEFAULT '',
                    created_at            TEXT NOT NULL,
                    updated_at            TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_hypotheses_status_date
                ON hypotheses(status, as_of DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hypothesis_outcomes (
                    id                  TEXT PRIMARY KEY,
                    hypothesis_id       TEXT NOT NULL,
                    evaluated_at        TEXT NOT NULL,
                    horizon_days        INTEGER NOT NULL DEFAULT 5,
                    result              TEXT NOT NULL DEFAULT 'pending',
                    price_evidence_json TEXT NOT NULL DEFAULT '{}',
                    rs_evidence_json    TEXT NOT NULL DEFAULT '{}',
                    invalidator_triggered INTEGER NOT NULL DEFAULT 0,
                    conclusion          TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_hypothesis_outcomes_hyp_id
                ON hypothesis_outcomes(hypothesis_id)
            """)


# ── helpers ───────────────────────────────────────────────────────────────────

def _decode_hypothesis(d: dict[str, Any]) -> dict[str, Any]:
    d["affected_tickers"] = json.loads(d.pop("affected_tickers_json", "[]"))
    d["linked_fact_ids"] = json.loads(d.pop("linked_fact_ids_json", "[]"))
    d["linked_event_ids"] = json.loads(d.pop("linked_event_ids_json", "[]"))
    d["evidence"] = json.loads(d.pop("evidence_json", "{}"))
    d["invalidators"] = json.loads(d.pop("invalidators_json", "[]"))
    return d
