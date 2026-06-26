from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.sentiment_models import (
    EntrySignal, PremarketRank, SentimentHarvestRun,
)
from mypeice.agents.investment.storage import InvestmentStore

_TABLE = "sentiment_signals"


class SentimentSignalLog:
    """Append-only SQLite log for Sentiment Harvester runs.

    One row per EntrySignal. Falls back to one row per PremarketRank with
    signal_type='pre_market_only' when no entry signals are available.
    """

    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def save_run(self, run: SentimentHarvestRun) -> None:
        rows = _rows_from_run(run)
        with self.store.connect() as conn:
            conn.executemany(
                f"""
                INSERT OR REPLACE INTO {_TABLE}
                    (id, as_of, generated_at, ticker, signal_type, catalyst_score,
                     emotion_gap, direction, regime_score, trade_allowed, entry_price,
                     or_high, or_low, vwap, position_size_multiplier, mode, executed, raw_json)
                VALUES
                    (:id, :as_of, :generated_at, :ticker, :signal_type, :catalyst_score,
                     :emotion_gap, :direction, :regime_score, :trade_allowed, :entry_price,
                     :or_high, :or_low, :vwap, :position_size_multiplier, :mode, :executed, :raw_json)
                """,
                rows,
            )

    def list_signals(self, days: int = 7) -> list[dict[str, Any]]:
        cutoff = (date.today() - timedelta(days=days)).isoformat()
        with self.store.connect() as conn:
            cur = conn.execute(
                f"SELECT * FROM {_TABLE} WHERE as_of >= ? ORDER BY as_of DESC, ticker ASC",
                (cutoff,),
            )
            return [dict(row) for row in cur.fetchall()]

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {_TABLE} (
                    id TEXT PRIMARY KEY,
                    as_of TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    catalyst_score INTEGER,
                    emotion_gap REAL,
                    direction TEXT,
                    regime_score INTEGER,
                    trade_allowed INTEGER,
                    entry_price REAL,
                    or_high REAL,
                    or_low REAL,
                    vwap REAL,
                    position_size_multiplier REAL,
                    mode TEXT NOT NULL DEFAULT 'signal_only',
                    executed INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT NOT NULL
                )
                """
            )


def _rows_from_run(run: SentimentHarvestRun) -> list[dict[str, Any]]:
    if run.entry_signals:
        return [_entry_signal_row(run, sig) for sig in run.entry_signals]
    return [_premarket_rank_row(run, rank) for rank in run.ranked]


def _entry_signal_row(run: SentimentHarvestRun, sig: EntrySignal) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "ticker": sig.ticker,
        "signal_type": sig.signal_type,
        "entry_price": sig.entry_price,
        "or_high": sig.or_high,
        "or_low": sig.or_low,
        "vwap": sig.vwap,
        "regime_score": run.regime.regime_score,
        "emotion_gap": None,
        "direction": None,
    }
    for div in run.divergences:
        if div.ticker == sig.ticker:
            raw["emotion_gap"] = div.emotion_gap
            raw["direction"] = div.direction
            break
    cat_score = None
    for cat in run.catalysts:
        if cat.ticker == sig.ticker:
            cat_score = cat.catalyst_score
            break
    return {
        "id": f"{run.as_of}_{sig.ticker}_{sig.signal_type}",
        "as_of": run.as_of,
        "generated_at": run.generated_at,
        "ticker": sig.ticker,
        "signal_type": sig.signal_type,
        "catalyst_score": cat_score,
        "emotion_gap": raw["emotion_gap"],
        "direction": raw["direction"],
        "regime_score": run.regime.regime_score,
        "trade_allowed": int(run.regime.trade_allowed),
        "entry_price": sig.entry_price,
        "or_high": sig.or_high,
        "or_low": sig.or_low,
        "vwap": sig.vwap,
        "position_size_multiplier": sig.position_size_multiplier,
        "mode": sig.mode,
        "executed": int(sig.executed),
        "raw_json": json.dumps(raw),
    }


def _premarket_rank_row(run: SentimentHarvestRun, rank: PremarketRank) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "ticker": rank.ticker,
        "signal_type": "pre_market_only",
        "rank": rank.rank,
        "composite_score": rank.composite_score,
        "emotion_gap": rank.emotion_gap,
        "direction": rank.direction,
        "catalyst_score": rank.catalyst_score,
        "regime_score": run.regime.regime_score,
    }
    return {
        "id": f"{run.as_of}_{rank.ticker}_pre_market",
        "as_of": run.as_of,
        "generated_at": run.generated_at,
        "ticker": rank.ticker,
        "signal_type": "pre_market_only",
        "catalyst_score": rank.catalyst_score,
        "emotion_gap": rank.emotion_gap,
        "direction": rank.direction,
        "regime_score": run.regime.regime_score,
        "trade_allowed": int(run.regime.trade_allowed),
        "entry_price": None,
        "or_high": None,
        "or_low": None,
        "vwap": None,
        "position_size_multiplier": run.regime.position_size_multiplier,
        "mode": "signal_only",
        "executed": 0,
        "raw_json": json.dumps(raw),
    }
