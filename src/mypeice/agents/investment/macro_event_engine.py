from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore

TRACKED_TICKERS = ("QQQ", "NVDA", "XLE", "XLU", "XLF")
REACTION_HORIZONS = ("5m", "30m", "1d", "5d")
INLINE_MIN_ABS_SURPRISE = 0.02
INLINE_RELATIVE_TOLERANCE = 0.005
MIN_EVENTS_FOR_RISK_LAYER = 100
REQUIRED_VALIDATION_TESTS = (
    "event_shuffle_test",
    "event_placebo_test",
    "regime_segmentation_test",
)
FORBIDDEN_SIGNAL_FIELDS = (
    "buy_signal",
    "macro_regime_score",
    "position_sizing_adjustment",
    "ranking_score_adjustment",
    "risk_off_probability",
    "risk_on_probability",
    "sector_rotation_score",
    "sell_signal",
)


class MacroEventStore:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def save_event(self, event: dict[str, Any]) -> str:
        event_id = str(event["event_id"])
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            columns = _table_columns(conn, "macro_events")
            insert_columns = [
                "event_id",
                "event_type",
                "released_at",
                "actual_value",
                "consensus_value",
                "previous_value",
                "surprise",
                "classification",
                "historical_mapping_json",
                "confidence_json",
                "risk_layer_gate_json",
                "raw_json",
                "created_at",
            ]
            values: dict[str, Any] = {
                "event_id": event_id,
                "event_type": event["event_type"],
                "released_at": event["released_at"],
                "actual_value": float(event["actual_value"]),
                "consensus_value": float(event["consensus_value"]),
                "previous_value": float(event["previous_value"]),
                "surprise": float(event["surprise"]),
                "classification": event["classification"],
                "historical_mapping_json": json.dumps(event["historical_mapping"], sort_keys=True),
                "confidence_json": json.dumps(event["confidence_estimate"], sort_keys=True),
                "risk_layer_gate_json": json.dumps(event["risk_layer_gate"], sort_keys=True),
                "raw_json": json.dumps(event, default=str, sort_keys=True),
                "created_at": now,
            }
            legacy_defaults = {
                "macro_regime_score": 0.0,
                "sector_rotation_score": 0.0,
                "risk_on_probability": 0.0,
                "risk_off_probability": 0.0,
            }
            for column, value in legacy_defaults.items():
                if column in columns:
                    insert_columns.append(column)
                    values[column] = value
            insert_columns = [column for column in insert_columns if column in columns]
            placeholders = ", ".join("?" for _ in insert_columns)
            assignments = ",\n                    ".join(
                f"{column}=excluded.{column}"
                for column in insert_columns
                if column not in {"event_id", "created_at"}
            )
            conn.execute(
                f"""
                INSERT INTO macro_events ({", ".join(insert_columns)})
                VALUES ({placeholders})
                ON CONFLICT(event_id) DO UPDATE SET
                    {assignments}
                """,
                tuple(values[column] for column in insert_columns),
            )
        return event_id

    def event_count(self) -> int:
        with self.store.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS count FROM macro_events").fetchone()
        return int(row["count"] or 0)

    def validation_status(self) -> dict[str, bool]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT test_name, passed
                FROM macro_event_validation_tests
                WHERE test_name IN (?, ?, ?)
                """,
                REQUIRED_VALIDATION_TESTS,
            ).fetchall()
        status = {name: False for name in REQUIRED_VALIDATION_TESTS}
        for row in rows:
            status[str(row["test_name"])] = bool(row["passed"])
        return status

    def record_validation_test(self, *, test_name: str, passed: bool) -> None:
        if test_name not in REQUIRED_VALIDATION_TESTS:
            raise ValueError(f"unsupported macro validation test: {test_name!r}")
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO macro_event_validation_tests (test_name, passed, recorded_at)
                VALUES (?, ?, ?)
                ON CONFLICT(test_name) DO UPDATE SET
                    passed=excluded.passed,
                    recorded_at=excluded.recorded_at
                """,
                (test_name, int(bool(passed)), now),
            )

    def risk_layer_gate(self) -> dict[str, Any]:
        event_count = self.event_count()
        validation = self.validation_status()
        eligible = event_count >= MIN_EVENTS_FOR_RISK_LAYER and all(validation.values())
        return {
            "eligible": eligible,
            "event_count": event_count,
            "requirements": {
                "min_event_count": MIN_EVENTS_FOR_RISK_LAYER,
                **validation,
            },
            "forbidden_until_unlocked": sorted(FORBIDDEN_SIGNAL_FIELDS),
        }

    def record_market_reaction(
        self,
        *,
        event_id: str,
        ticker: str,
        horizon: str,
        return_pct: float,
        benchmark_return_pct: float | None = None,
    ) -> None:
        horizon_key = str(horizon)
        if horizon_key not in REACTION_HORIZONS:
            raise ValueError(f"unsupported macro reaction horizon: {horizon!r}")
        symbol = str(ticker).upper()
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO macro_market_reactions (
                    event_id, ticker, horizon, return_pct, benchmark_return_pct, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id, ticker, horizon) DO UPDATE SET
                    return_pct=excluded.return_pct,
                    benchmark_return_pct=excluded.benchmark_return_pct,
                    recorded_at=excluded.recorded_at
                """,
                (
                    event_id,
                    symbol,
                    horizon_key,
                    float(return_pct),
                    None if benchmark_return_pct is None else float(benchmark_return_pct),
                    now,
                ),
            )

    def market_reactions(self, *, event_id: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT event_id, ticker, horizon, return_pct, benchmark_return_pct, recorded_at
                FROM macro_market_reactions
                WHERE event_id = ?
                ORDER BY ticker, CASE horizon
                    WHEN '5m' THEN 1
                    WHEN '30m' THEN 2
                    WHEN '1d' THEN 3
                    WHEN '5d' THEN 4
                    ELSE 99
                END
                """,
                (event_id,),
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def historical_mapping(
        self,
        *,
        event_type: str,
        classification: str,
        tickers: tuple[str, ...] = TRACKED_TICKERS,
        horizon: str = "5d",
        exclude_event_id: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        mapping: dict[str, dict[str, Any]] = {
            ticker: {"sample_count": 0, "avg_return_pct": None, "horizon": horizon}
            for ticker in tickers
        }
        placeholders = ", ".join("?" for _ in tickers)
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT r.ticker, COUNT(*) AS sample_count, AVG(r.return_pct) AS avg_return_pct
                FROM macro_market_reactions r
                JOIN macro_events e ON e.event_id = r.event_id
                WHERE e.event_type = ?
                  AND e.classification = ?
                  AND r.horizon = ?
                  AND (? IS NULL OR e.event_id != ?)
                  AND r.ticker IN ({placeholders})
                GROUP BY r.ticker
                """,
                (
                    event_type.upper(),
                    classification,
                    horizon,
                    exclude_event_id,
                    exclude_event_id,
                    *tickers,
                ),
            ).fetchall()
        for row in rows:
            ticker = str(row["ticker"]).upper()
            mapping[ticker] = {
                "sample_count": int(row["sample_count"] or 0),
                "avg_return_pct": _round(row["avg_return_pct"]),
                "horizon": horizon,
            }
        return mapping

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS macro_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    released_at TEXT NOT NULL,
                    actual_value REAL NOT NULL,
                    consensus_value REAL NOT NULL,
                    previous_value REAL NOT NULL,
                    surprise REAL NOT NULL,
                    classification TEXT NOT NULL,
                    historical_mapping_json TEXT NOT NULL,
                    confidence_json TEXT NOT NULL DEFAULT '{}',
                    risk_layer_gate_json TEXT NOT NULL DEFAULT '{}',
                    raw_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            _ensure_columns(
                conn,
                "macro_events",
                {
                    "confidence_json": "TEXT NOT NULL DEFAULT '{}'",
                    "risk_layer_gate_json": "TEXT NOT NULL DEFAULT '{}'",
                },
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_macro_events_type_class_time
                ON macro_events(event_type, classification, released_at)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS macro_market_reactions (
                    event_id TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    horizon TEXT NOT NULL,
                    return_pct REAL NOT NULL,
                    benchmark_return_pct REAL,
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (event_id, ticker, horizon),
                    FOREIGN KEY (event_id) REFERENCES macro_events(event_id)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_macro_reactions_ticker_horizon
                ON macro_market_reactions(ticker, horizon)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS macro_event_validation_tests (
                    test_name TEXT PRIMARY KEY,
                    passed INTEGER NOT NULL DEFAULT 0,
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )


class MacroEventEngine:
    def __init__(self, *, store: MacroEventStore | None = None) -> None:
        self.store = store or MacroEventStore()

    def interpret_release(
        self,
        *,
        event_type: str,
        actual_value: float,
        consensus_value: float,
        previous_value: float,
        released_at: str | None = None,
    ) -> dict[str, Any]:
        normalized_event_type = str(event_type or "").strip().upper()
        if normalized_event_type not in {"CPI", "PPI", "NFP", "FOMC"}:
            raise ValueError(f"unsupported macro event type: {event_type!r}")
        released_at = released_at or datetime.now(timezone.utc).isoformat()
        actual = float(actual_value)
        consensus = float(consensus_value)
        previous = float(previous_value)
        surprise = _round(actual - consensus)
        classification = classify_surprise(actual=actual, consensus=consensus)
        event_id = _event_id(
            event_type=normalized_event_type,
            released_at=released_at,
            actual=actual,
            consensus=consensus,
            previous=previous,
        )
        mapping = self.store.historical_mapping(
            event_type=normalized_event_type,
            classification=classification,
            exclude_event_id=event_id,
        )
        historical_mapping = _historical_lookup(mapping)
        confidence_estimate = _confidence_estimate(historical_mapping)
        gate_before_save = self.store.risk_layer_gate()
        projected_gate = dict(gate_before_save)
        projected_gate["event_count"] = max(int(gate_before_save["event_count"]), 0)
        event = {
            "event_id": event_id,
            "event_type": normalized_event_type,
            "released_at": released_at,
            "actual_value": actual,
            "consensus_value": consensus,
            "previous_value": previous,
            "surprise": surprise,
            "classification": classification,
            "historical_mapping": historical_mapping,
            "confidence_estimate": confidence_estimate,
            "risk_layer_gate": projected_gate,
            "risk_layer_eligible": False,
            "engine_stage": "event_research_only",
            "tracked_tickers": list(TRACKED_TICKERS),
            "reaction_horizons": list(REACTION_HORIZONS),
            "training_status": "storage_and_research_only",
        }
        self.store.save_event(event)
        event["risk_layer_gate"] = self.store.risk_layer_gate()
        return event

    def record_market_reactions(
        self,
        *,
        event_id: str,
        reactions: dict[str, dict[str, float]],
        benchmark_reactions: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        saved = 0
        benchmark_reactions = benchmark_reactions or {}
        for ticker, by_horizon in reactions.items():
            for horizon in REACTION_HORIZONS:
                if horizon not in by_horizon:
                    continue
                self.store.record_market_reaction(
                    event_id=event_id,
                    ticker=ticker,
                    horizon=horizon,
                    return_pct=float(by_horizon[horizon]),
                    benchmark_return_pct=benchmark_reactions.get(horizon),
                )
                saved += 1
        return {
            "event_id": event_id,
            "saved": saved,
            "required_horizons": list(REACTION_HORIZONS),
        }


def classify_surprise(*, actual: float, consensus: float) -> str:
    surprise = float(actual) - float(consensus)
    tolerance = max(abs(float(consensus)) * INLINE_RELATIVE_TOLERANCE, INLINE_MIN_ABS_SURPRISE)
    if abs(surprise) <= tolerance:
        return "inline"
    if surprise > 0:
        return "hotter_than_expected"
    return "cooler_than_expected"


def _historical_lookup(historical: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for ticker in TRACKED_TICKERS:
        row = historical.get(ticker, {})
        sample_count = int(row.get("sample_count") or 0)
        historical_avg = row.get("avg_return_pct")
        lookup[ticker] = {
            "sample_count": sample_count,
            "avg_return_pct": historical_avg,
            "horizon": row.get("horizon") or "5d",
            "source": "history" if sample_count else "insufficient_history",
        }
    return lookup


def _confidence_estimate(historical_mapping: dict[str, dict[str, Any]]) -> dict[str, Any]:
    event_count = max(
        int((row or {}).get("sample_count") or 0) for row in historical_mapping.values()
    )
    coverage = sum(1 for row in historical_mapping.values() if int(row["sample_count"]) > 0)
    confidence = min(1.0, event_count / MIN_EVENTS_FOR_RISK_LAYER)
    if coverage < len(TRACKED_TICKERS):
        confidence *= coverage / len(TRACKED_TICKERS)
    return {
        "confidence": _round(confidence),
        "event_count": event_count,
        "ticker_coverage": coverage,
        "required_event_count": MIN_EVENTS_FOR_RISK_LAYER,
        "status": "insufficient" if event_count < MIN_EVENTS_FOR_RISK_LAYER else "sample_size_met",
    }


def _event_id(
    *,
    event_type: str,
    released_at: str,
    actual: float,
    consensus: float,
    previous: float,
) -> str:
    raw = f"{event_type}|{released_at}|{actual}|{consensus}|{previous}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _round(value: Any) -> float:
    return round(float(value), 6)


def _table_columns(conn: Any, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row["name"]) for row in rows}


def _ensure_columns(conn: Any, table: str, columns: dict[str, str]) -> None:
    existing = _table_columns(conn, table)
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
