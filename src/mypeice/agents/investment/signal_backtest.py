from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median
from typing import Any

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.storage import InvestmentStore

HORIZONS = (1, 3, 5, 20, 60)
MIN_SAMPLE_SIZE_FOR_DECISION = 20


class SignalBacktestService:
    """Validate whether stored news/event signals produced forward alpha."""

    def __init__(
        self,
        store: InvestmentStore | None = None,
        price_provider: PriceService | None = None,
    ) -> None:
        self.store = store or InvestmentStore()
        self.price_provider = price_provider or PriceService()
        self._ensure_schema()

    def run_backtest(
        self,
        benchmark: str = "QQQ",
        min_confidence: float = 0.0,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        events = self._load_event_impacts(
            min_confidence=min_confidence,
            start_date=start_date,
            end_date=end_date,
        )
        created = 0
        skipped: list[dict[str, Any]] = []
        for event in events:
            try:
                result = self._backtest_one(event, benchmark=benchmark.upper())
            except Exception as exc:
                skipped.append(
                    {
                        "event_id": event["event_id"],
                        "ticker": event["ticker"],
                        "reason": str(exc),
                    }
                )
                continue
            if result is None:
                skipped.append(
                    {
                        "event_id": event["event_id"],
                        "ticker": event["ticker"],
                        "reason": "Insufficient forward price data.",
                    }
                )
                continue
            self._save_result(result)
            created += 1

        return {
            "status": "completed",
            "events_processed": len(events),
            "signals_created": created,
            "signals_skipped": len(skipped),
            "benchmark": benchmark.upper(),
            "skipped": skipped[:10],
        }

    def summary(
        self,
        ticker: str | None = None,
        event_type: str | None = None,
        direction: str | None = None,
        horizon: str = "20d",
    ) -> list[dict[str, Any]]:
        horizon_key = _normalize_horizon(horizon)
        rows = self._load_backtest_rows(ticker=ticker, event_type=event_type, direction=direction)
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            grouped[(row["ticker"], row["event_type"], row["direction"])].append(row)
        return [
            self._summarize_group(key, group, horizon_key)
            for key, group in sorted(grouped.items())
        ]

    def ranking(
        self,
        horizon: str = "20d",
        min_sample_size: int = 1,
    ) -> list[dict[str, Any]]:
        rows = self.summary(horizon=horizon)
        filtered = [row for row in rows if row["sample_size"] >= min_sample_size]
        return sorted(
            filtered,
            key=lambda row: (
                row["avg_alpha"] if row["avg_alpha"] is not None else -999,
                row["alpha_win_rate"] if row["alpha_win_rate"] is not None else 0,
            ),
            reverse=True,
        )

    def _backtest_one(
        self,
        event: dict[str, Any],
        benchmark: str,
    ) -> dict[str, Any] | None:
        event_day = date.fromisoformat(str(event["event_date"])[:10])
        end_day = event_day + timedelta(days=max(HORIZONS) + 10)
        ticker_prices = _price_map(
            self.price_provider.get_price_range(
                event["ticker"],
                event_day.isoformat(),
                end_day.isoformat(),
            )
        )
        benchmark_prices = _price_map(
            self.price_provider.get_price_range(
                benchmark,
                event_day.isoformat(),
                end_day.isoformat(),
            )
        )
        entry_date, entry_price = _first_price_on_or_after(ticker_prices, event_day)
        _, benchmark_entry_price = _first_price_on_or_after(benchmark_prices, event_day)
        if entry_price is None or benchmark_entry_price is None:
            return None

        result: dict[str, Any] = {
            "event_id": event["event_id"],
            "ticker": event["ticker"],
            "event_type": event["event_type"],
            "direction": event["direction"],
            "confidence": event["confidence"],
            "source_tier": event["source_tier"],
            "event_time": event["event_date"],
            "benchmark": benchmark,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        complete_horizons = 0
        for horizon in HORIZONS:
            target_day = entry_date + timedelta(days=horizon)
            _, ticker_exit = _first_price_on_or_after(ticker_prices, target_day)
            _, benchmark_exit = _first_price_on_or_after(benchmark_prices, target_day)
            ticker_return = _return_pct(entry_price, ticker_exit)
            benchmark_return = _return_pct(benchmark_entry_price, benchmark_exit)
            alpha = (
                None
                if ticker_return is None or benchmark_return is None
                else round(ticker_return - benchmark_return, 6)
            )
            result[f"return_{horizon}d"] = ticker_return
            result[f"benchmark_return_{horizon}d"] = benchmark_return
            result[f"alpha_{horizon}d"] = alpha
            if alpha is not None:
                complete_horizons += 1
        return result if complete_horizons else None

    def _load_event_impacts(
        self,
        min_confidence: float,
        start_date: str | None,
        end_date: str | None,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT
                me.id AS event_id,
                me.event_date,
                me.event_type,
                me.direction,
                me.confidence,
                me.source,
                me.affected_tickers_json,
                ei.ticker,
                ei.impact_score
            FROM market_events me
            JOIN event_impacts ei ON ei.event_id = me.id
            WHERE 1 = 1
        """
        params: list[Any] = []
        if start_date:
            query += " AND me.event_date >= ?"
            params.append(start_date)
        if end_date:
            query += " AND me.event_date <= ?"
            params.append(end_date)
        query += " ORDER BY me.event_date ASC, me.id ASC"

        with self.store.connect() as conn:
            try:
                rows = conn.execute(query, params).fetchall()
            except Exception:
                return []
        results: list[dict[str, Any]] = []
        for row in rows:
            item = self.store.row_to_dict(row)
            confidence_score = _confidence_to_score(item.get("confidence"))
            if confidence_score < min_confidence:
                continue
            item["confidence"] = confidence_score
            item["source_tier"] = _source_tier(item.get("source"))
            results.append(item)
        return results

    def _save_result(self, result: dict[str, Any]) -> None:
        columns = [
            "event_id",
            "ticker",
            "event_type",
            "direction",
            "confidence",
            "source_tier",
            "event_time",
            "benchmark",
            "return_1d",
            "return_3d",
            "return_5d",
            "return_20d",
            "return_60d",
            "benchmark_return_1d",
            "benchmark_return_3d",
            "benchmark_return_5d",
            "benchmark_return_20d",
            "benchmark_return_60d",
            "alpha_1d",
            "alpha_3d",
            "alpha_5d",
            "alpha_20d",
            "alpha_60d",
            "created_at",
        ]
        placeholders = ", ".join("?" for _ in columns)
        assignments = ", ".join(
            f"{column}=excluded.{column}"
            for column in columns
            if column not in {"event_id", "ticker", "benchmark"}
        )
        with self.store.connect() as conn:
            conn.execute(
                f"""
                INSERT INTO signal_backtests ({", ".join(columns)})
                VALUES ({placeholders})
                ON CONFLICT(event_id, ticker, benchmark) DO UPDATE SET
                    {assignments}
                """,
                [result.get(column) for column in columns],
            )

    def _load_backtest_rows(
        self,
        ticker: str | None,
        event_type: str | None,
        direction: str | None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM signal_backtests WHERE 1 = 1"
        params: list[Any] = []
        if ticker:
            query += " AND ticker = ?"
            params.append(ticker.upper())
        if event_type:
            query += " AND event_type = ?"
            params.append(event_type)
        if direction:
            query += " AND direction = ?"
            params.append(direction.lower())
        with self.store.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self.store.row_to_dict(row) for row in rows]

    @staticmethod
    def _summarize_group(
        key: tuple[str, str, str],
        rows: list[dict[str, Any]],
        horizon_key: str,
    ) -> dict[str, Any]:
        ticker, event_type, direction = key
        returns = _non_null(row.get(f"return_{horizon_key}") for row in rows)
        alphas = _non_null(row.get(f"alpha_{horizon_key}") for row in rows)
        return {
            "ticker": ticker,
            "event_type": event_type,
            "direction": direction,
            "horizon": horizon_key.upper(),
            "sample_size": len(alphas),
            "avg_return": _rounded_mean(returns),
            "median_return": _rounded_median(returns),
            "win_rate": _win_rate(returns),
            "avg_alpha": _rounded_mean(alphas),
            "median_alpha": _rounded_median(alphas),
            "alpha_win_rate": _win_rate(alphas),
            "recommended_use": _recommendation(
                len(alphas),
                _rounded_mean(alphas),
                _win_rate(alphas),
            ),
            "warning": _warning(len(alphas), alphas),
        }

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS signal_backtests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id INTEGER NOT NULL,
                    ticker TEXT NOT NULL,
                    event_type TEXT,
                    direction TEXT,
                    confidence REAL,
                    source_tier TEXT,
                    event_time TEXT NOT NULL,
                    benchmark TEXT NOT NULL DEFAULT 'QQQ',
                    return_1d REAL,
                    return_3d REAL,
                    return_5d REAL,
                    return_20d REAL,
                    return_60d REAL,
                    benchmark_return_1d REAL,
                    benchmark_return_3d REAL,
                    benchmark_return_5d REAL,
                    benchmark_return_20d REAL,
                    benchmark_return_60d REAL,
                    alpha_1d REAL,
                    alpha_3d REAL,
                    alpha_5d REAL,
                    alpha_20d REAL,
                    alpha_60d REAL,
                    created_at TEXT NOT NULL,
                    UNIQUE(event_id, ticker, benchmark)
                )
                """
            )


def _price_map(rows: list[dict[str, Any]]) -> dict[date, float]:
    prices: dict[date, float] = {}
    for row in rows:
        raw_date = row.get("date")
        close = row.get("close") or row.get("Close")
        if raw_date is None or close is None:
            continue
        prices[date.fromisoformat(str(raw_date)[:10])] = float(close)
    return dict(sorted(prices.items()))


def _first_price_on_or_after(prices: dict[date, float], target: date) -> tuple[date, float | None]:
    for price_date, price in prices.items():
        if price_date >= target:
            return price_date, price
    return target, None


def _return_pct(start: float, end: float | None) -> float | None:
    if end is None or start <= 0:
        return None
    return round((end - start) / start, 6)


def _confidence_to_score(value: Any) -> float:
    if isinstance(value, int | float):
        return float(value)
    text = str(value or "").lower()
    if text == "high":
        return 0.9
    if text == "medium":
        return 0.6
    if text == "low":
        return 0.3
    return 0.0


def _source_tier(source: Any) -> str:
    text = str(source or "").lower()
    if any(token in text for token in ("sec", "investor", "nasdaq", "nyse")):
        return "official_or_regulatory"
    if any(token in text for token in ("reuters", "bloomberg", "cnbc", "marketwatch", "wsj")):
        return "major_financial_press"
    if any(token in text for token in ("yahoo", "google", "seeking alpha", "tipranks")):
        return "aggregator_or_secondary"
    return "unknown_or_low_context"


def _normalize_horizon(value: str) -> str:
    text = str(value or "20d").lower().replace("_", "")
    if text in {"1", "1d"}:
        return "1d"
    if text in {"3", "3d"}:
        return "3d"
    if text in {"5", "5d"}:
        return "5d"
    if text in {"20", "20d"}:
        return "20d"
    if text in {"60", "60d"}:
        return "60d"
    raise ValueError("horizon must be one of 1d, 3d, 5d, 20d, 60d.")


def _non_null(values: Any) -> list[float]:
    return [float(value) for value in values if value is not None]


def _rounded_mean(values: list[float]) -> float | None:
    return None if not values else round(mean(values), 6)


def _rounded_median(values: list[float]) -> float | None:
    return None if not values else round(median(values), 6)


def _win_rate(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(1 for value in values if value > 0) / len(values), 4)


def _warning(sample_size: int, alphas: list[float]) -> str:
    if sample_size < MIN_SAMPLE_SIZE_FOR_DECISION:
        return "Small sample size"
    avg_alpha = _rounded_mean(alphas) or 0.0
    if abs(avg_alpha) < 0.002:
        return "Weak signal"
    return ""


def _recommendation(
    sample_size: int,
    avg_alpha: float | None,
    alpha_win_rate: float | None,
) -> str:
    if sample_size < MIN_SAMPLE_SIZE_FOR_DECISION:
        return "observe_only_small_sample"
    if avg_alpha is None or alpha_win_rate is None:
        return "insufficient_data"
    if avg_alpha > 0 and alpha_win_rate > 0.55:
        return "usable_as_supporting_signal"
    return "do_not_trade_from_this_signal"


def encode_tickers(tickers: list[str]) -> str:
    return json.dumps(tickers)
