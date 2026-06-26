from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore


class MarketMemoryService:
    """Append-only memory for market facts, module outputs, and candidates.

    Portfolio snapshots and live signal journals already track some outcomes.
    This service stores the broader world-model evidence so future validation can
    ask: what did the system know, which tickers did it notice, and what did it
    decide at that time?
    """

    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def save_run(
        self,
        *,
        module: str,
        payload: dict[str, Any],
        as_of: str | None = None,
        candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        run_date = as_of or str(payload.get("as_of") or datetime.now(timezone.utc).date().isoformat())
        generated_at = str(payload.get("generated_at") or datetime.now(timezone.utc).isoformat())
        run_id = f"{run_date}_{module}_{_safe_ts(generated_at)}"
        rows = _candidate_rows(
            run_id=run_id,
            as_of=run_date,
            module=module,
            candidates=candidates if candidates is not None else _extract_candidates(payload),
        )
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO market_memory_runs
                    (run_id, as_of, generated_at, module, summary_json, raw_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    run_date,
                    generated_at,
                    module,
                    json.dumps(_summary_for_payload(payload), default=str),
                    json.dumps(payload, default=str),
                ),
            )
            conn.executemany(
                """
                INSERT OR REPLACE INTO market_memory_observations
                    (id, run_id, as_of, generated_at, module, ticker, observation_type,
                     score, action, stage, sector, raw_json)
                VALUES
                    (:id, :run_id, :as_of, :generated_at, :module, :ticker, :observation_type,
                     :score, :action, :stage, :sector, :raw_json)
                """,
                [{**row, "generated_at": generated_at} for row in rows],
            )
        return {
            "run_id": run_id,
            "module": module,
            "as_of": run_date,
            "observations_saved": len(rows),
        }

    def latest_runs(self, *, module: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        capped = max(1, min(200, int(limit)))
        with self.store.connect() as conn:
            if module:
                rows = conn.execute(
                    """
                    SELECT *
                    FROM market_memory_runs
                    WHERE module=?
                    ORDER BY generated_at DESC
                    LIMIT ?
                    """,
                    (module, capped),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT *
                    FROM market_memory_runs
                    ORDER BY generated_at DESC
                    LIMIT ?
                    """,
                    (capped,),
                ).fetchall()
        return [_decode_run(self.store.row_to_dict(row)) for row in rows]

    def ticker_history(
        self,
        ticker: str,
        *,
        days: int = 30,
        module: str | None = None,
    ) -> list[dict[str, Any]]:
        symbol = str(ticker or "").upper()
        anchor = self._latest_observation_as_of(symbol, module=module) or date.today().isoformat()
        cutoff = (date.fromisoformat(anchor) - timedelta(days=max(0, int(days)))).isoformat()
        with self.store.connect() as conn:
            if module:
                rows = conn.execute(
                    """
                    SELECT *
                    FROM market_memory_observations
                    WHERE ticker=? AND as_of>=? AND module=?
                    ORDER BY generated_at DESC
                    """,
                    (symbol, cutoff, module),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT *
                    FROM market_memory_observations
                    WHERE ticker=? AND as_of>=?
                    ORDER BY generated_at DESC
                    """,
                    (symbol, cutoff),
                ).fetchall()
        return [_decode_observation(self.store.row_to_dict(row)) for row in rows]

    def _latest_observation_as_of(self, ticker: str, *, module: str | None = None) -> str | None:
        with self.store.connect() as conn:
            if module:
                row = conn.execute(
                    """
                    SELECT MAX(as_of)
                    FROM market_memory_observations
                    WHERE ticker=? AND module=?
                    """,
                    (ticker, module),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT MAX(as_of)
                    FROM market_memory_observations
                    WHERE ticker=?
                    """,
                    (ticker,),
                ).fetchone()
        return row[0] if row and row[0] else None

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_memory_runs (
                    run_id TEXT PRIMARY KEY,
                    as_of TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    module TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    raw_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_memory_observations (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    module TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    observation_type TEXT NOT NULL,
                    score REAL,
                    action TEXT,
                    stage TEXT,
                    sector TEXT,
                    raw_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_market_memory_observations_ticker
                ON market_memory_observations(ticker, as_of DESC, module)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_market_memory_runs_module
                ON market_memory_runs(module, generated_at DESC)
                """
            )


def _extract_candidates(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in (
        "top_10_emotion_candidates",
        "best_3_opportunities",
        "recommendations",
        "events",
    ):
        value = payload.get(key)
        if isinstance(value, list) and value:
            return [item for item in value if isinstance(item, dict)]
    story_clusters = payload.get("story_clusters")
    if isinstance(story_clusters, list):
        return [item for item in story_clusters if isinstance(item, dict)]
    return []


def _candidate_rows(
    *,
    run_id: str,
    as_of: str,
    module: str,
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(candidates):
        tickers = _tickers_for_item(item)
        if not tickers:
            continue
        for ticker in tickers:
            rows.append(
                {
                    "id": f"{run_id}_{index}_{ticker}",
                    "run_id": run_id,
                    "as_of": as_of,
                    "module": module,
                    "ticker": ticker,
                    "observation_type": _observation_type(module, item),
                    "score": _score_for_item(item),
                    "action": item.get("trade_action") or item.get("action") or item.get("dominant_direction"),
                    "stage": item.get("opportunity_stage") or item.get("stage") or item.get("event_type"),
                    "sector": (item.get("inputs") or {}).get("sector") if isinstance(item.get("inputs"), dict) else item.get("sector"),
                    "raw_json": json.dumps(item, default=str),
                }
            )
    return rows


def _tickers_for_item(item: dict[str, Any]) -> list[str]:
    ticker = item.get("ticker")
    if ticker:
        return [str(ticker).upper()]
    tickers = item.get("affected_tickers") or item.get("tickers")
    if isinstance(tickers, list):
        return [str(t).upper() for t in tickers if t]
    counts = item.get("ticker_counts")
    if isinstance(counts, dict):
        return [str(t).upper() for t in counts]
    return []


def _score_for_item(item: dict[str, Any]) -> float | None:
    for key in ("emotion_score", "cluster_score", "impact_score", "confidence", "score"):
        value = item.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _observation_type(module: str, item: dict[str, Any]) -> str:
    if module == "emotion_hunter":
        return "emotion_candidate"
    if module == "market_story":
        return "world_event"
    return str(item.get("observation_type") or module)


def _summary_for_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "as_of": payload.get("as_of"),
        "objective": payload.get("objective") or payload.get("scope") or payload.get("agent"),
        "top_tickers": [
            item.get("ticker")
            for item in _extract_candidates(payload)[:10]
            if item.get("ticker")
        ],
        "timed_out_tickers": payload.get("timed_out_tickers", []),
        "scan_completed_count": payload.get("scan_completed_count"),
        "scan_requested_count": payload.get("scan_requested_count"),
    }


def _decode_run(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "summary": json.loads(row.pop("summary_json", "{}")),
        "raw": json.loads(row.pop("raw_json", "{}")),
    }


def _decode_observation(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "raw": json.loads(row.pop("raw_json", "{}"))}


def _safe_ts(value: str) -> str:
    return (
        value.replace(":", "")
        .replace("-", "")
        .replace(".", "")
        .replace("+", "")
        .replace("Z", "")
    )
