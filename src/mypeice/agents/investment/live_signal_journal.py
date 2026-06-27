"""Live signal journal for paper-validation.

Stores today's price/volume candidates together with the news, SEC, earnings,
and macro context visible at capture time. Forward outcomes can be filled later
without rewriting the original as-of evidence.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.event_collector import EventCollector
from mypeice.agents.investment.gem_backtest import GemBacktestService
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.storage import InvestmentStore

HORIZONS = (1, 5, 20, 60)


class LiveSignalJournalService:
    """Append-only paper-validation log for live investment signals."""

    def __init__(
        self,
        *,
        store: InvestmentStore | None = None,
        price_provider: PriceService | None = None,
        gem_service: GemBacktestService | None = None,
        collector: EventCollector | None = None,
    ) -> None:
        self.store = store or InvestmentStore()
        self.price_provider = price_provider or PriceService()
        self.gem_service = gem_service or GemBacktestService(price_provider=self.price_provider)
        self.collector = collector or EventCollector(store=self.store)
        self.classifier = EventClassifier()
        self._ensure_schema()

    def capture(
        self,
        *,
        top_n: int = 5,
        lookback_days: int = 126,
        context_limit: int = 8,
        exclude_owned: bool = True,
        universe: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Capture current price candidates plus same-time external context."""
        signal_date = datetime.now(timezone.utc).date().isoformat()
        generated_at = datetime.now(timezone.utc).isoformat()
        excluded = self._owned_tickers() if exclude_owned else set()
        gem_result = self.gem_service.get_current_candidates(
            universe=universe,
            top_n=top_n,
            lookback_days=lookback_days,
            excluded_tickers=excluded,
        )

        raw_events = self.collector.collect_all()
        classified_events = self.classifier.classify_many(raw_events)
        saved = []
        for candidate in gem_result.get("candidates", []):
            ticker = str(candidate.get("ticker") or "").upper()
            if not ticker:
                continue
            context = _context_for_ticker(ticker, classified_events, limit=context_limit)
            row = _journal_row(
                signal_date=signal_date,
                generated_at=generated_at,
                ticker=ticker,
                signal_type="price_volume_momentum",
                candidate=candidate,
                context=context,
            )
            self._save_row(row)
            saved.append(row)

        return {
            "agent": "live_signal_journal",
            "signal_date": signal_date,
            "generated_at": generated_at,
            "signals_captured": len(saved),
            "candidate_count": len(gem_result.get("candidates", [])),
            "context_events_scanned": len(classified_events),
            "coverage_report": getattr(self.collector, "coverage_report", {}),
            "signals": saved,
            "note": (
                "Signals are captured as-of now for paper validation. "
                "Forward outcomes are empty until update_outcomes() has enough price history."
            ),
        }

    def update_outcomes(self, *, benchmark: str = "QQQ") -> dict[str, Any]:
        """Fill forward returns/alpha for captured signals when prices are available."""
        rows = self._load_rows_for_outcome_update()
        updated = 0
        skipped: list[dict[str, Any]] = []
        for row in rows:
            try:
                result = self._outcome_for_row(row, benchmark=benchmark.upper())
            except Exception as exc:
                skipped.append({"signal_id": row["signal_id"], "reason": str(exc)})
                continue
            if result is None:
                skipped.append({
                    "signal_id": row["signal_id"],
                    "reason": "Insufficient forward price data.",
                })
                continue
            self._save_outcome(row["signal_id"], result)
            updated += 1
        return {
            "status": "completed",
            "signals_checked": len(rows),
            "signals_updated": updated,
            "signals_skipped": len(skipped),
            "benchmark": benchmark.upper(),
            "skipped": skipped[:10],
        }

    def latest(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM live_signal_journal
                ORDER BY signal_date DESC, generated_at DESC, score DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [_decode_row(self.store.row_to_dict(row)) for row in rows]

    def _owned_tickers(self) -> set[str]:
        try:
            with self.store.connect() as conn:
                rows = conn.execute("SELECT ticker FROM positions").fetchall()
            return {str(row["ticker"]).upper() for row in rows}
        except Exception:
            return set()

    def _load_rows_for_outcome_update(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM live_signal_journal
                WHERE alpha_60d IS NULL
                ORDER BY signal_date ASC, ticker ASC
                """
            ).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    def _outcome_for_row(self, row: dict[str, Any], *, benchmark: str) -> dict[str, Any] | None:
        signal_day = date.fromisoformat(str(row["signal_date"])[:10])
        end_day = signal_day + timedelta(days=max(HORIZONS) + 10)
        ticker_prices = _price_map(
            self.price_provider.get_price_range(
                row["ticker"],
                signal_day.isoformat(),
                end_day.isoformat(),
            )
        )
        benchmark_prices = _price_map(
            self.price_provider.get_price_range(
                benchmark,
                signal_day.isoformat(),
                end_day.isoformat(),
            )
        )
        _, entry = _first_price_on_or_after(ticker_prices, signal_day)
        _, benchmark_entry = _first_price_on_or_after(benchmark_prices, signal_day)
        if entry is None or benchmark_entry is None:
            return None

        result: dict[str, Any] = {
            "benchmark": benchmark,
            "outcome_updated_at": datetime.now(timezone.utc).isoformat(),
        }
        complete = 0
        for horizon in HORIZONS:
            target = signal_day + timedelta(days=horizon)
            _, exit_price = _first_price_on_or_after(ticker_prices, target)
            _, benchmark_exit = _first_price_on_or_after(benchmark_prices, target)
            ticker_return = _return_pct(entry, exit_price)
            benchmark_return = _return_pct(benchmark_entry, benchmark_exit)
            alpha = (
                None
                if ticker_return is None or benchmark_return is None
                else round(ticker_return - benchmark_return, 6)
            )
            result[f"return_{horizon}d"] = ticker_return
            result[f"benchmark_return_{horizon}d"] = benchmark_return
            result[f"alpha_{horizon}d"] = alpha
            if alpha is not None:
                complete += 1
        return result if complete else None

    def _save_row(self, row: dict[str, Any]) -> None:
        columns = [
            "signal_id",
            "signal_date",
            "generated_at",
            "ticker",
            "signal_type",
            "score",
            "price_signal_json",
            "context_json",
            "context_event_count",
            "news_event_count",
            "sec_event_count",
            "earnings_days_delta",
        ]
        placeholders = ", ".join("?" for _ in columns)
        assignments = ", ".join(
            f"{column}=excluded.{column}" for column in columns if column != "signal_id"
        )
        with self.store.connect() as conn:
            conn.execute(
                f"""
                INSERT INTO live_signal_journal ({", ".join(columns)})
                VALUES ({placeholders})
                ON CONFLICT(signal_id) DO UPDATE SET {assignments}
                """,
                [row.get(column) for column in columns],
            )

    def _save_outcome(self, signal_id: str, result: dict[str, Any]) -> None:
        columns = [
            "benchmark",
            "return_1d",
            "return_5d",
            "return_20d",
            "return_60d",
            "benchmark_return_1d",
            "benchmark_return_5d",
            "benchmark_return_20d",
            "benchmark_return_60d",
            "alpha_1d",
            "alpha_5d",
            "alpha_20d",
            "alpha_60d",
            "outcome_updated_at",
        ]
        assignments = ", ".join(f"{column}=?" for column in columns)
        with self.store.connect() as conn:
            conn.execute(
                f"UPDATE live_signal_journal SET {assignments} WHERE signal_id=?",
                [result.get(column) for column in columns] + [signal_id],
            )

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS live_signal_journal (
                    signal_id             TEXT PRIMARY KEY,
                    signal_date           TEXT NOT NULL,
                    generated_at          TEXT NOT NULL,
                    ticker                TEXT NOT NULL,
                    signal_type           TEXT NOT NULL,
                    score                 REAL,
                    price_signal_json     TEXT NOT NULL DEFAULT '{}',
                    context_json          TEXT NOT NULL DEFAULT '[]',
                    context_event_count   INTEGER NOT NULL DEFAULT 0,
                    news_event_count      INTEGER NOT NULL DEFAULT 0,
                    sec_event_count       INTEGER NOT NULL DEFAULT 0,
                    earnings_days_delta   INTEGER,
                    benchmark             TEXT NOT NULL DEFAULT 'QQQ',
                    return_1d             REAL,
                    return_5d             REAL,
                    return_20d            REAL,
                    return_60d            REAL,
                    benchmark_return_1d   REAL,
                    benchmark_return_5d   REAL,
                    benchmark_return_20d  REAL,
                    benchmark_return_60d  REAL,
                    alpha_1d              REAL,
                    alpha_5d              REAL,
                    alpha_20d             REAL,
                    alpha_60d             REAL,
                    outcome_updated_at    TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_live_signal_journal_date_ticker
                ON live_signal_journal(signal_date, ticker)
                """
            )


def _journal_row(
    *,
    signal_date: str,
    generated_at: str,
    ticker: str,
    signal_type: str,
    candidate: dict[str, Any],
    context: list[dict[str, Any]],
) -> dict[str, Any]:
    sources = [str(item.get("collection_source") or "") for item in context]
    earnings_deltas = [
        int(item["earnings_days_delta"])
        for item in context
        if item.get("earnings_days_delta") is not None
    ]
    return {
        "signal_id": f"{signal_date}:{ticker}:{signal_type}",
        "signal_date": signal_date,
        "generated_at": generated_at,
        "ticker": ticker,
        "signal_type": signal_type,
        "score": candidate.get("score"),
        "price_signal_json": json.dumps(candidate),
        "context_json": json.dumps(context),
        "context_event_count": len(context),
        "news_event_count": sum(1 for source in sources if "rss" in source),
        "sec_event_count": sum(1 for source in sources if source.startswith("edgar")),
        "earnings_days_delta": min(earnings_deltas, key=abs) if earnings_deltas else None,
    }


def _context_for_ticker(
    ticker: str,
    events: list[dict[str, Any]],
    *,
    limit: int,
) -> list[dict[str, Any]]:
    matches = []
    for event in events:
        affected = {str(t).upper() for t in event.get("affected_tickers") or []}
        primary = str(event.get("primary_ticker") or "").upper()
        if ticker == primary or ticker in affected:
            matches.append(_compact_context_event(event))
    matches.sort(
        key=lambda row: (row.get("impact_score") or 0, row.get("published_at") or ""),
        reverse=True,
    )
    return matches[:limit]


def _compact_context_event(event: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "title",
        "source",
        "url",
        "published_at",
        "collection_source",
        "event_type",
        "direction",
        "confidence",
        "impact_score",
        "primary_ticker",
        "affected_tickers",
        "sector_theme",
        "earnings_days_delta",
        "filing_date",
        "sec_form",
        "sec_items",
    ]
    return {key: event.get(key) for key in keys if event.get(key) is not None}


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["price_signal_json"] = json.loads(row.get("price_signal_json") or "{}")
    row["context_json"] = json.loads(row.get("context_json") or "[]")
    return row


def _price_map(rows: list[dict[str, Any]]) -> dict[date, float]:
    out = {}
    for row in rows:
        try:
            out[date.fromisoformat(str(row["date"])[:10])] = float(row["close"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _first_price_on_or_after(
    prices: dict[date, float],
    start: date,
) -> tuple[date | None, float | None]:
    for delta in range(6):
        day = start + timedelta(days=delta)
        if day in prices:
            return day, prices[day]
    return None, None


def _return_pct(start: float | None, end: float | None) -> float | None:
    if start is None or end is None or start <= 0:
        return None
    return round((end - start) / start, 6)
