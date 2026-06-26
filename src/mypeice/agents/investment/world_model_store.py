from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore


def _ticker_json_match_clause(tickers: list[str]) -> tuple[str, list[str]]:
    upper = [str(ticker).upper() for ticker in tickers if str(ticker or "").strip()]
    if not upper:
        return "1 = 0", []
    placeholders = ", ".join("?" for _ in upper)
    clause = f"""
        EXISTS (
            SELECT 1
            FROM json_each(affected_tickers) AS ticker_match
            WHERE upper(ticker_match.value) IN ({placeholders})
        )
    """
    return clause, upper


def _decode_event_row(row: Any, store: InvestmentStore) -> dict[str, Any]:
    decoded = store.row_to_dict(row)
    decoded["affected_tickers"] = json.loads(decoded["affected_tickers"])
    decoded["invalidators"] = json.loads(decoded["invalidators"])
    return decoded


class WorldModelStore:
    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    # ── price bars ────────────────────────────────────────────────────────────

    def upsert_bars(
        self,
        ticker: str,
        rows: list[dict[str, Any]],
        provider: str = "yfinance",
        feed: str = "delayed",
    ) -> int:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            before = conn.total_changes
            conn.executemany(
                """
                INSERT OR IGNORE INTO price_bars_cache
                    (ticker, bar_time, open, high, low, close, volume, provider, feed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (symbol, r["bar_time"][:19], float(r["open"]), float(r["high"]),
                     float(r["low"]), float(r["close"]), int(r.get("volume", 0)),
                     provider, feed)
                    for r in rows
                ],
            )
            inserted = conn.total_changes - before
            conn.executemany(
                """
                INSERT OR IGNORE INTO price_bars_30m
                    (ticker, bar_time, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (symbol, r["bar_time"][:19], float(r["open"]), float(r["high"]),
                     float(r["low"]), float(r["close"]), int(r.get("volume", 0)))
                    for r in rows
                ],
            )
            return inserted

    def latest_bar_time(self, ticker: str) -> str | None:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT MAX(bar_time) FROM price_bars_cache WHERE ticker=?",
                (symbol,),
            ).fetchone()
        return row[0] if row and row[0] else None

    def get_bars(self, ticker: str, from_time: str, to_time: str) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT ticker, bar_time, open, high, low, close, volume
                FROM price_bars_cache
                WHERE ticker=? AND bar_time>=? AND bar_time<=?
                ORDER BY bar_time
                """,
                (symbol, from_time[:19], to_time[:19]),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── news_log ──────────────────────────────────────────────────────────────

    def save_news(self, events: list[dict[str, Any]]) -> int:
        saved = 0
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            for ev in events:
                ticker = str(ev.get("ticker") or "").upper()
                published_at = str(ev.get("published_at") or ev.get("published") or "")
                title = str(ev.get("title") or "")
                source = str(ev.get("source") or "")
                sentiment = str(ev.get("direction") or ev.get("sentiment") or "neutral")
                news_id = hashlib.sha256(
                    f"{ticker}|{title}|{published_at}".encode()
                ).hexdigest()[:16]
                before = conn.total_changes
                conn.execute(
                    """
                    INSERT OR IGNORE INTO news_log
                        (id, ticker, published_at, source, title, sentiment, raw_json, saved_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (news_id, ticker, published_at, source, title, sentiment,
                     json.dumps(ev, default=str), now),
                )
                saved += conn.total_changes - before
                conn.execute(
                    """
                    INSERT OR IGNORE INTO raw_observations
                        (id, source_type, ticker, published_at, source, title,
                         tickers_mentioned, sentiment, raw_json, saved_at)
                    VALUES (?, 'news', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        news_id, ticker, published_at, source, title,
                        json.dumps([ticker] if ticker else []),
                        sentiment, json.dumps(ev, default=str), now,
                    ),
                )
        return saved

    def get_news(self, ticker: str, *, limit: int = 50) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, ticker, published_at, source, title, sentiment, saved_at
                FROM news_log
                WHERE ticker=?
                ORDER BY published_at DESC
                LIMIT ?
                """,
                (symbol, limit),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── raw_observations ──────────────────────────────────────────────────────

    def save_observation(
        self,
        *,
        source_type: str,
        ticker: str,
        published_at: str,
        source: str,
        title: str,
        url: str,
        author: str,
        raw_text: str,
        summary: str,
        tickers_mentioned: list[str],
        credibility_score: float,
        sentiment: str,
        raw_json: dict[str, Any],
    ) -> str:
        symbol = ticker.upper()
        obs_id = hashlib.sha256(
            f"{symbol}|{title}|{published_at}|{source_type}".encode()
        ).hexdigest()[:16]
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO raw_observations
                    (id, source_type, ticker, published_at, source, title, url, author,
                     raw_text, summary, tickers_mentioned, credibility_score, sentiment,
                     raw_json, saved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obs_id, source_type, symbol, published_at, source, title,
                    url, author, raw_text, summary,
                    json.dumps([t.upper() for t in tickers_mentioned]),
                    float(credibility_score), sentiment,
                    json.dumps(raw_json, default=str), now,
                ),
            )
        return obs_id

    def get_observations(
        self,
        ticker: str,
        *,
        source_type: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        symbol = ticker.upper()
        with self.store.connect() as conn:
            if source_type:
                rows = conn.execute(
                    """
                    SELECT id, source_type, ticker, published_at, source, title,
                           url, author, summary, tickers_mentioned, credibility_score,
                           sentiment, saved_at
                    FROM raw_observations
                    WHERE ticker=? AND source_type=?
                    ORDER BY published_at DESC LIMIT ?
                    """,
                    (symbol, source_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, source_type, ticker, published_at, source, title,
                           url, author, summary, tickers_mentioned, credibility_score,
                           sentiment, saved_at
                    FROM raw_observations
                    WHERE ticker=?
                    ORDER BY published_at DESC LIMIT ?
                    """,
                    (symbol, limit),
                ).fetchall()
        result = []
        for r in rows:
            row = self.store.row_to_dict(r)
            row["tickers_mentioned"] = json.loads(row["tickers_mentioned"])
            result.append(row)
        return result

    def get_observations_for_tickers(
        self,
        tickers: list[str],
        *,
        limit: int = 50,
    ) -> dict[str, list[dict[str, Any]]]:
        symbols = list(dict.fromkeys(str(ticker).upper() for ticker in tickers if ticker))
        if not symbols:
            return {}
        placeholders = ", ".join("?" for _ in symbols)
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, source_type, ticker, published_at, source, title,
                       url, author, summary, tickers_mentioned, credibility_score,
                       sentiment, saved_at
                FROM (
                    SELECT id, source_type, ticker, published_at, source, title,
                           url, author, summary, tickers_mentioned, credibility_score,
                           sentiment, saved_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY ticker ORDER BY published_at DESC
                           ) AS row_num
                    FROM raw_observations
                    WHERE ticker IN ({placeholders})
                )
                WHERE row_num <= ?
                ORDER BY ticker, published_at DESC
                """,
                (*symbols, max(1, limit)),
            ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in symbols}
        for row in rows:
            decoded = self.store.row_to_dict(row)
            decoded.pop("row_num", None)
            decoded["tickers_mentioned"] = json.loads(decoded["tickers_mentioned"])
            symbol = str(decoded.get("ticker") or "").upper()
            if symbol in grouped:
                grouped[symbol].append(decoded)
        return grouped

    # ── interpreted_events ────────────────────────────────────────────────────

    def save_interpreted_event(
        self,
        *,
        as_of: str,
        event_type: str,
        affected_tickers: list[str],
        direction: str,
        confidence: str,
        time_horizon: str,
        money_type: str,
        expected_mechanism: str,
        invalidators: list[str],
        source_title: str,
        source_url: str,
        raw_json: dict[str, Any],
        event_family: str = "corporate",
        event_subtype: str = "",
        materiality_tier: str = "tier2",
        market_channel: str = "price",
    ) -> tuple[str, bool]:
        """Save an interpreted event and return ``(event_id, was_inserted)``.

        ``was_inserted`` is ``True`` when a new row was written and ``False``
        when the row already existed (INSERT OR IGNORE no-op).
        """
        from mypeice.agents.investment.event_lifecycle import _compute_expires_at, _compute_half_life  # lazy import to avoid circular
        affected_tickers = [t.upper() for t in affected_tickers]  # normalize before key computation
        # Dedup key: one interpretation per (tickers, event_type, date, direction).
        # Two different news articles producing the same classification on the same day
        # are treated as the same signal — the first write wins via INSERT OR IGNORE.
        key = f"{','.join(sorted(affected_tickers))}|{event_type}|{as_of}|{direction}"
        event_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        created_at = datetime.now(timezone.utc).isoformat()
        expires_at = _compute_expires_at(as_of, time_horizon)
        half_life = _compute_half_life(time_horizon)
        with self.store.connect() as conn:
            before = conn.total_changes
            conn.execute(
                """
                INSERT OR IGNORE INTO interpreted_events
                    (id, as_of, created_at, event_type, affected_tickers,
                     direction, confidence, time_horizon, money_type,
                     expected_mechanism, invalidators, source_title, source_url,
                     raw_json, lifecycle_state, expires_at, half_life_days,
                     event_family, event_subtype, materiality_tier, market_channel)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'fresh', ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id, as_of, created_at, event_type,
                    json.dumps(sorted(affected_tickers)),
                    direction, confidence, time_horizon, money_type,
                    expected_mechanism, json.dumps(invalidators),
                    source_title, source_url, json.dumps(raw_json, default=str),
                    expires_at, half_life,
                    event_family, event_subtype, materiality_tier, market_channel,
                ),
            )
            was_inserted = conn.total_changes > before
        return event_id, was_inserted

    def get_events_for_tickers(
        self,
        tickers: list[str],
        *,
        as_of: str,
        days_back: int = 3,
    ) -> list[dict[str, Any]]:
        since = (date.fromisoformat(as_of) - timedelta(days=days_back)).isoformat()
        ticker_clause, ticker_params = _ticker_json_match_clause(tickers)
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url,
                       lifecycle_state, expires_at, half_life_days,
                       invalidated_at, invalidated_by_event_id,
                       event_family, event_subtype, materiality_tier, market_channel
                FROM interpreted_events
                WHERE as_of >= ? AND as_of <= ?
                  AND {ticker_clause}
                ORDER BY as_of DESC, created_at DESC
                """,
                (since, as_of, *ticker_params),
            ).fetchall()
        return [_decode_event_row(r, self.store) for r in rows]

    def latest_event_as_of_for_tickers(self, tickers: list[str]) -> str | None:
        ticker_clause, ticker_params = _ticker_json_match_clause(tickers)
        with self.store.connect() as conn:
            row = conn.execute(
                f"""
                SELECT MAX(as_of)
                FROM interpreted_events
                WHERE {ticker_clause}
                """,
                ticker_params,
            ).fetchone()
        return row[0] if row and row[0] else None

    def get_events_for_date(self, as_of: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url,
                       lifecycle_state, expires_at, half_life_days,
                       invalidated_at, invalidated_by_event_id,
                       event_family, event_subtype, materiality_tier, market_channel
                FROM interpreted_events
                WHERE as_of = ?
                ORDER BY created_at DESC
                """,
                (as_of,),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d["affected_tickers"])
            d["invalidators"] = json.loads(d["invalidators"])
            result.append(d)
        return result

    def get_recent_interpreted_events(
        self,
        *,
        days: int = 3,
        as_of: str | None = None,
        active_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Return recent interpreted events across all tickers for candidate discovery."""
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        since = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
        lifecycle_filter = (
            "AND lifecycle_state NOT IN ('stale', 'invalidated')"
            if active_only
            else ""
        )
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url,
                       lifecycle_state, expires_at, half_life_days,
                       invalidated_at, invalidated_by_event_id,
                       event_family, event_subtype, materiality_tier, market_channel
                FROM interpreted_events
                WHERE as_of >= ? AND as_of <= ?
                  {lifecycle_filter}
                ORDER BY as_of DESC, created_at DESC
                """,
                (since, today),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d["affected_tickers"])
            d["invalidators"] = json.loads(d["invalidators"])
            result.append(d)
        return result

    def get_active_events_for_tickers(
        self,
        tickers: list[str],
        *,
        as_of: str,
        days_back: int = 7,
    ) -> list[dict[str, Any]]:
        """Return only fresh/active (non-stale, non-invalidated) events."""
        since = (date.fromisoformat(as_of) - timedelta(days=days_back)).isoformat()
        ticker_clause, ticker_params = _ticker_json_match_clause(tickers)
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, as_of, created_at, event_type, affected_tickers,
                       direction, confidence, time_horizon, money_type,
                       expected_mechanism, invalidators, source_title, source_url,
                       lifecycle_state, expires_at, half_life_days,
                       invalidated_at, invalidated_by_event_id,
                       event_family, event_subtype, materiality_tier, market_channel
                FROM interpreted_events
                WHERE as_of >= ? AND as_of <= ?
                  AND lifecycle_state NOT IN ('stale', 'invalidated')
                  AND {ticker_clause}
                ORDER BY as_of DESC, created_at DESC
                """,
                (since, as_of, *ticker_params),
            ).fetchall()
        return [_decode_event_row(r, self.store) for r in rows]

    def get_expired_event_ids(self, *, as_of: str) -> list[str]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id FROM interpreted_events
                WHERE expires_at < ? AND lifecycle_state = 'fresh'
                """,
                (as_of,),
            ).fetchall()
        return [r[0] for r in rows]

    def bulk_mark_stale(self, *, as_of: str) -> int:
        with self.store.connect() as conn:
            before = conn.total_changes
            conn.execute(
                """
                UPDATE interpreted_events
                SET lifecycle_state = 'stale'
                WHERE expires_at < ? AND lifecycle_state = 'fresh'
                """,
                (as_of,),
            )
            return conn.total_changes - before

    def update_event_lifecycle(
        self,
        event_id: str,
        *,
        lifecycle_state: str,
        invalidated_at: str | None = None,
        invalidated_by_event_id: str | None = None,
    ) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                UPDATE interpreted_events
                SET lifecycle_state = ?,
                    invalidated_at = ?,
                    invalidated_by_event_id = ?
                WHERE id = ?
                """,
                (lifecycle_state, invalidated_at, invalidated_by_event_id, event_id),
            )

    # ── sympathy_edges ────────────────────────────────────────────────────────

    def save_sympathy_edge(
        self,
        *,
        source_ticker: str,
        affected_ticker: str,
        mechanism: str,
        confidence: float,
        as_of: str,
        directness_score: float,
        themes: list[str],
        read_through: str,
        source_event_id: str | None,
    ) -> str:
        key = f"{source_ticker.upper()}|{affected_ticker.upper()}|{mechanism}|{as_of}"
        edge_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO sympathy_edges
                    (id, source_ticker, affected_ticker, mechanism, confidence,
                     directness_score, themes_json, read_through,
                     source_event_id, as_of, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edge_id, source_ticker.upper(), affected_ticker.upper(),
                    mechanism, float(confidence), float(directness_score),
                    json.dumps(themes), read_through, source_event_id, as_of, now,
                ),
            )
        return edge_id

    def get_sympathy_edges(
        self,
        source_ticker: str,
        *,
        as_of: str,
        days_back: int = 3,
    ) -> list[dict[str, Any]]:
        since = (date.fromisoformat(as_of) - timedelta(days=days_back)).isoformat()
        symbol = source_ticker.upper()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, source_ticker, affected_ticker, mechanism, confidence,
                       directness_score, themes_json, read_through,
                       source_event_id, as_of
                FROM sympathy_edges
                WHERE source_ticker=? AND as_of >= ? AND as_of <= ?
                ORDER BY directness_score DESC
                """,
                (symbol, since, as_of),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["themes"] = json.loads(d.pop("themes_json"))
            result.append(d)
        return result

    # ── world_model_analysis ──────────────────────────────────────────────────

    def save_analysis(
        self,
        *,
        ticker: str,
        as_of: str,
        stage: str,
        confidence: float,
        decision: str,
        dominant_drivers: list[str],
        probes: dict[str, Any],
        holding_horizon: str,
        portfolio_role: str,
        interpreted_event_ids: list[str] | None = None,
        evidence_strength: str = "insufficient",
        missing_probes: list[str] | None = None,
        contra_evidence: list[str] | None = None,
        allowed_action: str = "validate_first",
    ) -> str:
        self._ensure_world_model_analysis_columns()
        run_at = datetime.now(timezone.utc).isoformat()
        ts = (
            run_at.replace(":", "")
            .replace("-", "")
            .replace(".", "")
            .replace("+", "")
            .replace("Z", "")
        )[9:15]
        analysis_id = f"{as_of}_{ts}_{ticker.upper()}"
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO world_model_analysis
                    (id, as_of, run_at, ticker, stage, confidence, decision,
                     dominant_drivers_json, probes_json, holding_horizon, portfolio_role,
                     interpreted_event_ids_json, evidence_strength,
                     missing_probes_ep_json, contra_evidence_json, allowed_action)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id, as_of, run_at, ticker.upper(), stage,
                    float(confidence), decision,
                    json.dumps(dominant_drivers, default=str),
                    json.dumps(probes, default=str),
                    holding_horizon, portfolio_role,
                    json.dumps(interpreted_event_ids or []),
                    evidence_strength,
                    json.dumps(missing_probes or []),
                    json.dumps(contra_evidence or []),
                    allowed_action,
                ),
            )
        return analysis_id

    def get_analyses_for_date(self, as_of: str) -> list[dict[str, Any]]:
        self._ensure_world_model_analysis_columns()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, run_at, ticker, stage, confidence, decision,
                       dominant_drivers_json, probes_json, holding_horizon, portfolio_role,
                       interpreted_event_ids_json, evidence_strength,
                       missing_probes_ep_json, contra_evidence_json, allowed_action
                FROM world_model_analysis
                WHERE as_of=?
                ORDER BY run_at DESC
                """,
                (as_of,),
            ).fetchall()
        return [_decode_analysis(self.store.row_to_dict(r)) for r in rows]

    def get_unscored_analyses(self, *, before_date: str) -> list[dict[str, Any]]:
        self._ensure_world_model_analysis_columns()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.as_of, a.run_at, a.ticker, a.stage, a.confidence,
                       a.decision, a.dominant_drivers_json, a.probes_json,
                       a.holding_horizon, a.portfolio_role, a.interpreted_event_ids_json,
                       a.evidence_strength, a.missing_probes_ep_json,
                       a.contra_evidence_json, a.allowed_action
                FROM world_model_analysis a
                LEFT JOIN stage_outcomes o ON o.analysis_id = a.id
                WHERE a.as_of < ? AND o.id IS NULL
                ORDER BY a.as_of DESC
                """,
                (before_date,),
            ).fetchall()
        return [_decode_analysis(self.store.row_to_dict(r)) for r in rows]

    # ── stage_outcomes ────────────────────────────────────────────────────────

    def save_outcome(
        self,
        *,
        analysis_id: str,
        evaluated_at: str,
        stage_then: str,
        stage_now: str,
        outcome: str,
        delta_price_pct: float,
        notes: str,
        event_judgment_correct: bool | None = None,
        pnl_if_acted: float | None = None,
        invalidator_triggered: bool | None = None,
    ) -> None:
        outcome_id = f"{analysis_id}_eval_{evaluated_at}"
        ejc = (1 if event_judgment_correct else 0) if event_judgment_correct is not None else None
        it = (1 if invalidator_triggered else 0) if invalidator_triggered is not None else None
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stage_outcomes
                    (id, analysis_id, evaluated_at, stage_then, stage_now,
                     outcome, delta_price_pct, notes,
                     event_judgment_correct, pnl_if_acted, invalidator_triggered)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (outcome_id, analysis_id, evaluated_at, stage_then, stage_now,
                 outcome, float(delta_price_pct), notes, ejc, pnl_if_acted, it),
            )

    def get_recent_outcomes(self, *, days: int = 30) -> list[dict[str, Any]]:
        return self.get_recent_outcomes_at_as_of(
            days=days,
            as_of=self._latest_outcome_evaluated_at(),
        )

    def get_recent_outcomes_at_as_of(
        self,
        *,
        days: int = 30,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            if as_of:
                rows = conn.execute(
                    """
                    SELECT o.id, o.analysis_id, o.evaluated_at, o.stage_then,
                           o.stage_now, o.outcome, o.delta_price_pct, o.notes,
                           o.event_judgment_correct, o.pnl_if_acted, o.invalidator_triggered,
                           a.ticker, a.as_of, a.decision, a.confidence,
                           a.probes_json
                    FROM stage_outcomes o
                    JOIN world_model_analysis a ON a.id = o.analysis_id
                    WHERE o.evaluated_at >= date(?, ?)
                      AND o.evaluated_at <= ?
                    ORDER BY o.evaluated_at DESC
                    """,
                    (as_of, f"-{days} days", as_of),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT o.id, o.analysis_id, o.evaluated_at, o.stage_then,
                           o.stage_now, o.outcome, o.delta_price_pct, o.notes,
                           o.event_judgment_correct, o.pnl_if_acted, o.invalidator_triggered,
                           a.ticker, a.as_of, a.decision, a.confidence,
                           a.probes_json
                    FROM stage_outcomes o
                    JOIN world_model_analysis a ON a.id = o.analysis_id
                    WHERE o.evaluated_at >= date('now', ?)
                    ORDER BY o.evaluated_at DESC
                    """,
                    (f"-{days} days",),
                ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    def _latest_outcome_evaluated_at(self) -> str | None:
        with self.store.connect() as conn:
            row = conn.execute("SELECT MAX(evaluated_at) FROM stage_outcomes").fetchone()
        return row[0] if row and row[0] else None

    # ── compressed_facts ──────────────────────────────────────────────────────

    def save_compressed_fact(
        self,
        *,
        as_of: str,
        fact_type: str,
        title: str,
        summary: str,
        affected_tickers: list[str],
        evidence_event_ids: list[str],
        evidence_observation_ids: list[str],
        price_evidence: dict[str, Any],
        confidence: str,
        materiality: str,
        market_channel: str,
        direction: str = "neutral",
    ) -> str:
        key = f"{as_of}|{fact_type}|{title}"
        fact_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        created_at = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO compressed_facts
                    (id, as_of, fact_type, title, summary,
                     affected_tickers_json, evidence_event_ids_json,
                     evidence_obs_ids_json, price_evidence_json,
                     confidence, materiality, market_channel, direction, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id, as_of, fact_type, title, summary,
                    json.dumps([t.upper() for t in affected_tickers]),
                    json.dumps(evidence_event_ids),
                    json.dumps(evidence_observation_ids),
                    json.dumps(price_evidence),
                    confidence, materiality, market_channel, direction, created_at,
                ),
            )
        return fact_id

    def get_compressed_facts_for_date(self, as_of: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, fact_type, title, summary,
                       affected_tickers_json, evidence_event_ids_json,
                       evidence_obs_ids_json, price_evidence_json,
                       confidence, materiality, market_channel, direction, created_at
                FROM compressed_facts
                WHERE as_of = ?
                ORDER BY
                    CASE materiality
                        WHEN 'high' THEN 3
                        WHEN 'medium' THEN 2
                        WHEN 'low' THEN 1
                        ELSE 0
                    END DESC,
                    created_at DESC
                """,
                (as_of,),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d.pop("affected_tickers_json"))
            d["evidence_event_ids"] = json.loads(d.pop("evidence_event_ids_json"))
            d["evidence_observation_ids"] = json.loads(d.pop("evidence_obs_ids_json"))
            d["price_evidence"] = json.loads(d.pop("price_evidence_json"))
            result.append(d)
        return result

    def get_compressed_facts_range(
        self, *, from_date: str, to_date: str
    ) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, fact_type, title, summary,
                       affected_tickers_json, evidence_event_ids_json,
                       evidence_obs_ids_json, price_evidence_json,
                       confidence, materiality, market_channel, direction, created_at
                FROM compressed_facts
                WHERE as_of >= ? AND as_of <= ?
                ORDER BY as_of DESC,
                    CASE materiality
                        WHEN 'high' THEN 3
                        WHEN 'medium' THEN 2
                        WHEN 'low' THEN 1
                        ELSE 0
                    END DESC
                """,
                (from_date, to_date),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d.pop("affected_tickers_json"))
            d["evidence_event_ids"] = json.loads(d.pop("evidence_event_ids_json"))
            d["evidence_observation_ids"] = json.loads(d.pop("evidence_obs_ids_json"))
            d["price_evidence"] = json.loads(d.pop("price_evidence_json"))
            result.append(d)
        return result

    # ── rs_snapshots ──────────────────────────────────────────────────────────

    def save_rs_snapshots(
        self,
        as_of: str,
        benchmark: str,
        rows: list[dict[str, Any]],
    ) -> int:
        created_at = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            before = conn.total_changes
            for row in rows:
                ticker = str(row["ticker"]).upper()
                snap_id = hashlib.sha256(
                    f"{as_of}|{benchmark}|{ticker}".encode()
                ).hexdigest()[:16]
                conn.execute(
                    """
                    INSERT OR REPLACE INTO rs_snapshots
                        (id, as_of, benchmark, ticker, change_pct,
                         rs_1d, rs_5d, rs_score, rs_status, rank, percentile, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snap_id, as_of, benchmark.upper(), ticker,
                        float(row.get("change_pct") or 0.0),
                        float(row.get("rs_1d") or 0.0),
                        row.get("rs_5d"),
                        float(row.get("rs_score") or 50.0),
                        str(row.get("rs_status") or "neutral"),
                        int(row.get("rank") or 0),
                        float(row.get("percentile") or 50.0),
                        created_at,
                    ),
                )
            return conn.total_changes - before

    def get_rs_snapshots_for_date(
        self, as_of: str, *, benchmark: str = "QQQ"
    ) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, benchmark, ticker, change_pct,
                       rs_1d, rs_5d, rs_score, rs_status, rank, percentile
                FROM rs_snapshots
                WHERE as_of = ? AND benchmark = ?
                ORDER BY rank ASC
                """,
                (as_of, benchmark.upper()),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── schema ────────────────────────────────────────────────────────────────

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS price_bars_30m (
                    ticker   TEXT NOT NULL,
                    bar_time TEXT NOT NULL,
                    open     REAL NOT NULL,
                    high     REAL NOT NULL,
                    low      REAL NOT NULL,
                    close    REAL NOT NULL,
                    volume   INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (ticker, bar_time)
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_price_bars_ticker_time
                ON price_bars_30m(ticker, bar_time DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS news_log (
                    id           TEXT PRIMARY KEY,
                    ticker       TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    source       TEXT NOT NULL DEFAULT '',
                    title        TEXT NOT NULL,
                    sentiment    TEXT NOT NULL DEFAULT 'neutral',
                    raw_json     TEXT NOT NULL DEFAULT '{}',
                    saved_at     TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_news_log_ticker
                ON news_log(ticker, published_at DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS world_model_analysis (
                    id                    TEXT PRIMARY KEY,
                    as_of                 TEXT NOT NULL,
                    run_at                TEXT NOT NULL,
                    ticker                TEXT NOT NULL,
                    stage                 TEXT NOT NULL,
                    confidence            REAL NOT NULL DEFAULT 0.0,
                    decision              TEXT NOT NULL DEFAULT '',
                    dominant_drivers_json TEXT NOT NULL DEFAULT '[]',
                    probes_json           TEXT NOT NULL DEFAULT '{}',
                    holding_horizon       TEXT NOT NULL DEFAULT 'not_held',
                    portfolio_role        TEXT NOT NULL DEFAULT 'candidate',
                    interpreted_event_ids_json TEXT NOT NULL DEFAULT '[]',
                    evidence_strength      TEXT NOT NULL DEFAULT 'insufficient',
                    missing_probes_ep_json TEXT NOT NULL DEFAULT '[]',
                    contra_evidence_json   TEXT NOT NULL DEFAULT '[]',
                    allowed_action         TEXT NOT NULL DEFAULT 'validate_first'
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_wm_analysis_ticker_date
                ON world_model_analysis(ticker, as_of DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS stage_outcomes (
                    id              TEXT PRIMARY KEY,
                    analysis_id     TEXT NOT NULL,
                    evaluated_at    TEXT NOT NULL,
                    stage_then      TEXT NOT NULL,
                    stage_now       TEXT NOT NULL,
                    outcome         TEXT NOT NULL,
                    delta_price_pct REAL NOT NULL DEFAULT 0.0,
                    notes           TEXT NOT NULL DEFAULT '',
                    event_judgment_correct INTEGER,
                    pnl_if_acted           REAL,
                    invalidator_triggered  INTEGER
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_stage_outcomes_date
                ON stage_outcomes(evaluated_at DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS interpreted_events (
                    id                 TEXT PRIMARY KEY,
                    as_of              TEXT NOT NULL,
                    created_at         TEXT NOT NULL,
                    event_type         TEXT NOT NULL,
                    affected_tickers   TEXT NOT NULL DEFAULT '[]',
                    direction          TEXT NOT NULL DEFAULT 'neutral',
                    confidence         TEXT NOT NULL DEFAULT 'low',
                    time_horizon       TEXT NOT NULL DEFAULT '1-2w',
                    money_type         TEXT NOT NULL DEFAULT 'unknown',
                    expected_mechanism TEXT NOT NULL DEFAULT '',
                    invalidators       TEXT NOT NULL DEFAULT '[]',
                    source_title       TEXT NOT NULL DEFAULT '',
                    source_url         TEXT NOT NULL DEFAULT '',
                    raw_json           TEXT NOT NULL DEFAULT '{}',
                    lifecycle_state         TEXT NOT NULL DEFAULT 'fresh',
                    expires_at              TEXT,
                    half_life_days          REAL NOT NULL DEFAULT 2.0,
                    invalidated_at          TEXT,
                    invalidated_by_event_id TEXT,
                    event_family    TEXT NOT NULL DEFAULT 'corporate',
                    event_subtype   TEXT NOT NULL DEFAULT '',
                    materiality_tier TEXT NOT NULL DEFAULT 'tier2',
                    market_channel  TEXT NOT NULL DEFAULT 'price'
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_interp_events_as_of
                ON interpreted_events(as_of DESC)
            """)
            # Migrate: add lifecycle columns to interpreted_events
            for col_def in [
                "lifecycle_state TEXT NOT NULL DEFAULT 'fresh'",
                "expires_at TEXT",
                "half_life_days REAL NOT NULL DEFAULT 2.0",
                "invalidated_at TEXT",
                "invalidated_by_event_id TEXT",
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE interpreted_events ADD COLUMN {col_def}"
                    )
                except Exception:
                    pass  # column already exists
            for col_def in [
                "event_family TEXT NOT NULL DEFAULT 'corporate'",
                "event_subtype TEXT NOT NULL DEFAULT ''",
                "materiality_tier TEXT NOT NULL DEFAULT 'tier2'",
                "market_channel TEXT NOT NULL DEFAULT 'price'",
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE interpreted_events ADD COLUMN {col_def}"
                    )
                except Exception:
                    pass
            conn.execute("""
                CREATE TABLE IF NOT EXISTS raw_observations (
                    id                  TEXT PRIMARY KEY,
                    source_type         TEXT NOT NULL DEFAULT 'news',
                    ticker              TEXT NOT NULL DEFAULT '',
                    published_at        TEXT NOT NULL,
                    source              TEXT NOT NULL DEFAULT '',
                    title               TEXT NOT NULL DEFAULT '',
                    url                 TEXT NOT NULL DEFAULT '',
                    author              TEXT NOT NULL DEFAULT '',
                    raw_text            TEXT NOT NULL DEFAULT '',
                    summary             TEXT NOT NULL DEFAULT '',
                    tickers_mentioned   TEXT NOT NULL DEFAULT '[]',
                    credibility_score   REAL NOT NULL DEFAULT 0.5,
                    sentiment           TEXT NOT NULL DEFAULT 'neutral',
                    raw_json            TEXT NOT NULL DEFAULT '{}',
                    saved_at            TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_raw_obs_ticker
                ON raw_observations(ticker, published_at DESC)
            """)
            conn.execute("""
                INSERT OR IGNORE INTO raw_observations
                    (id, source_type, ticker, published_at, source, title,
                     sentiment, raw_json, saved_at)
                SELECT id, 'news', ticker, published_at, source, title,
                       sentiment, raw_json, saved_at
                FROM news_log
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS price_bars_cache (
                    ticker    TEXT NOT NULL,
                    bar_time  TEXT NOT NULL,
                    open      REAL NOT NULL,
                    high      REAL NOT NULL,
                    low       REAL NOT NULL,
                    close     REAL NOT NULL,
                    volume    INTEGER NOT NULL DEFAULT 0,
                    provider  TEXT NOT NULL DEFAULT 'yfinance',
                    feed      TEXT NOT NULL DEFAULT 'delayed',
                    PRIMARY KEY (ticker, bar_time)
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_price_bars_cache_ticker_time
                ON price_bars_cache(ticker, bar_time DESC)
            """)
            conn.execute("""
                INSERT OR IGNORE INTO price_bars_cache
                    (ticker, bar_time, open, high, low, close, volume)
                SELECT ticker, bar_time, open, high, low, close, volume
                FROM price_bars_30m
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sympathy_edges (
                    id               TEXT PRIMARY KEY,
                    source_ticker    TEXT NOT NULL,
                    affected_ticker  TEXT NOT NULL,
                    mechanism        TEXT NOT NULL DEFAULT '',
                    confidence       REAL NOT NULL DEFAULT 0.5,
                    directness_score REAL NOT NULL DEFAULT 0.5,
                    themes_json      TEXT NOT NULL DEFAULT '[]',
                    read_through     TEXT NOT NULL DEFAULT '',
                    source_event_id  TEXT,
                    as_of            TEXT NOT NULL,
                    created_at       TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_sympathy_edges_source_date
                ON sympathy_edges(source_ticker, as_of DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS compressed_facts (
                    id                       TEXT PRIMARY KEY,
                    as_of                    TEXT NOT NULL,
                    fact_type                TEXT NOT NULL,
                    title                    TEXT NOT NULL,
                    summary                  TEXT NOT NULL DEFAULT '',
                    affected_tickers_json    TEXT NOT NULL DEFAULT '[]',
                    evidence_event_ids_json  TEXT NOT NULL DEFAULT '[]',
                    evidence_obs_ids_json    TEXT NOT NULL DEFAULT '[]',
                    price_evidence_json      TEXT NOT NULL DEFAULT '{}',
                    confidence               TEXT NOT NULL DEFAULT 'low',
                    materiality              TEXT NOT NULL DEFAULT 'low',
                    market_channel           TEXT NOT NULL DEFAULT 'price',
                    direction                TEXT NOT NULL DEFAULT 'neutral',
                    created_at               TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_compressed_facts_as_of
                ON compressed_facts(as_of DESC)
            """)
            try:
                conn.execute(
                    "ALTER TABLE compressed_facts ADD COLUMN direction TEXT NOT NULL DEFAULT 'neutral'"
                )
            except Exception:
                pass
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rs_snapshots (
                    id          TEXT PRIMARY KEY,
                    as_of       TEXT NOT NULL,
                    benchmark   TEXT NOT NULL DEFAULT 'QQQ',
                    ticker      TEXT NOT NULL,
                    change_pct  REAL NOT NULL DEFAULT 0.0,
                    rs_1d       REAL NOT NULL DEFAULT 0.0,
                    rs_5d       REAL,
                    rs_score    REAL NOT NULL DEFAULT 50.0,
                    rs_status   TEXT NOT NULL DEFAULT 'neutral',
                    rank        INTEGER NOT NULL DEFAULT 0,
                    percentile  REAL NOT NULL DEFAULT 50.0,
                    created_at  TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_rs_snapshots_date
                ON rs_snapshots(as_of DESC, ticker)
            """)
            # Migrate: add interpreted_event_ids_json if not present
            self._ensure_world_model_analysis_columns(conn)
            # Migrate: add expanded outcome columns if not present
            for col_def in [
                "event_judgment_correct INTEGER",
                "pnl_if_acted REAL",
                "invalidator_triggered INTEGER",
            ]:
                try:
                    conn.execute(f"ALTER TABLE stage_outcomes ADD COLUMN {col_def}")
                except Exception:
                    pass

    def _ensure_world_model_analysis_columns(self, conn: Any | None = None) -> None:
        if conn is not None:
            _ensure_world_model_analysis_columns(conn)
            return
        with self.store.connect() as owned_conn:
            _ensure_world_model_analysis_columns(owned_conn)


def _decode_analysis(row: dict[str, Any]) -> dict[str, Any]:
    dd_json = row.pop("dominant_drivers_json", "[]")
    p_json = row.pop("probes_json", "{}")
    ei_json = row.pop("interpreted_event_ids_json", "[]")
    mp_json = row.pop("missing_probes_ep_json", "[]")
    ce_json = row.pop("contra_evidence_json", "[]")
    return {
        **row,
        "dominant_drivers": json.loads(dd_json),
        "probes": json.loads(p_json),
        "interpreted_event_ids": json.loads(ei_json),
        "missing_probes": json.loads(mp_json),
        "contra_evidence": json.loads(ce_json),
    }


def _ensure_world_model_analysis_columns(conn: Any) -> None:
    existing = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(world_model_analysis)").fetchall()
    }
    for name, col_def in {
        "interpreted_event_ids_json": "interpreted_event_ids_json TEXT NOT NULL DEFAULT '[]'",
        "evidence_strength": "evidence_strength TEXT NOT NULL DEFAULT 'insufficient'",
        "missing_probes_ep_json": "missing_probes_ep_json TEXT NOT NULL DEFAULT '[]'",
        "contra_evidence_json": "contra_evidence_json TEXT NOT NULL DEFAULT '[]'",
        "allowed_action": "allowed_action TEXT NOT NULL DEFAULT 'validate_first'",
    }.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE world_model_analysis ADD COLUMN {col_def}")
