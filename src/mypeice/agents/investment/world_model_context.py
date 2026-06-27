from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.world_model_store import WorldModelStore


class WorldModelContextProvider:
    """Read-only memory context for decision agents.

    This turns the world-model database into a compact prompt/input object:
    recent interpreted events, raw observations, and prior outcome quality for
    the same ticker. It intentionally does not make trade decisions.
    """

    def __init__(self, wm_store: WorldModelStore) -> None:
        self._store = wm_store

    def ticker_context(
        self,
        ticker: str,
        *,
        as_of: str | None = None,
        days_back: int = 7,
        observation_limit: int = 5,
        outcome_days: int = 60,
    ) -> dict[str, Any]:
        symbol = ticker.upper()
        date_str = as_of or datetime.now(timezone.utc).date().isoformat()
        events = self._store.get_events_for_tickers(
            [symbol],
            as_of=date_str,
            days_back=max(0, days_back),
        )
        observations = self._store.get_observations(
            symbol,
            limit=max(1, observation_limit),
        )
        outcomes = [
            row for row in self._store.get_recent_outcomes(days=max(1, outcome_days))
            if str(row.get("ticker") or "").upper() == symbol
        ]
        return {
            "ticker": symbol,
            "as_of": date_str,
            "recent_events": events,
            "recent_observations": observations,
            "event_track_record": _event_track_record(outcomes),
            "recent_failed_patterns": _recent_failed_patterns(outcomes),
            "memory_signal": _memory_signal(events, outcomes),
        }

    def bulk_context(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
        days_back: int = 7,
        observation_limit: int = 5,
        outcome_days: int = 60,
    ) -> dict[str, dict[str, Any]]:
        symbols = list(dict.fromkeys(ticker.upper() for ticker in tickers if ticker))
        if not symbols:
            return {}

        date_str = as_of or datetime.now(timezone.utc).date().isoformat()
        all_events = self._store.get_events_for_tickers(
            symbols,
            as_of=date_str,
            days_back=max(0, days_back),
        )
        all_outcomes = self._store.get_recent_outcomes(days=max(1, outcome_days))
        outcomes_by_ticker: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in symbols}
        for row in all_outcomes:
            symbol = str(row.get("ticker") or "").upper()
            if symbol in outcomes_by_ticker:
                outcomes_by_ticker[symbol].append(row)

        events_by_ticker: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in symbols}
        symbol_set = set(symbols)
        for event in all_events:
            for affected in event.get("affected_tickers") or []:
                symbol = str(affected).upper()
                if symbol in symbol_set:
                    events_by_ticker[symbol].append(event)

        observations_by_ticker = self._store.get_observations_for_tickers(
            symbols,
            limit=max(1, observation_limit),
        )

        return {
            symbol: {
                "ticker": symbol,
                "as_of": date_str,
                "recent_events": events_by_ticker[symbol],
                "recent_observations": observations_by_ticker.get(symbol, []),
                "event_track_record": _event_track_record(outcomes_by_ticker[symbol]),
                "recent_failed_patterns": _recent_failed_patterns(outcomes_by_ticker[symbol]),
                "memory_signal": _memory_signal(
                    events_by_ticker[symbol],
                    outcomes_by_ticker[symbol],
                ),
            }
            for symbol in symbols
        }


def _event_track_record(outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    if not outcomes:
        return {
            "sample_size": 0,
            "confirmed_rate": None,
            "event_judgment_accuracy": None,
            "avg_pnl_if_acted": None,
        }
    confirmed = sum(1 for row in outcomes if row.get("outcome") == "confirmed")
    judged = [
        row for row in outcomes
        if row.get("event_judgment_correct") is not None
    ]
    pnl_values = [
        float(row["pnl_if_acted"])
        for row in outcomes
        if row.get("pnl_if_acted") is not None
    ]
    accuracy = None
    if judged:
        accuracy = round(
            sum(1 for row in judged if bool(row.get("event_judgment_correct")))
            / len(judged),
            3,
        )
    return {
        "sample_size": len(outcomes),
        "confirmed_rate": round(confirmed / len(outcomes), 3),
        "event_judgment_accuracy": accuracy,
        "avg_pnl_if_acted": (
            round(sum(pnl_values) / len(pnl_values), 3)
            if pnl_values else None
        ),
    }


def _recent_failed_patterns(outcomes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failed = [
        row for row in outcomes
        if row.get("outcome") == "invalidated"
        or row.get("event_judgment_correct") == 0
        or row.get("invalidator_triggered") == 1
    ]
    counts = Counter(str(row.get("stage_then") or "unknown") for row in failed)
    return [
        {"stage_then": stage, "count": count}
        for stage, count in counts.most_common(3)
    ]


def _memory_signal(
    events: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
) -> dict[str, Any]:
    if not events and not outcomes:
        return {
            "stance": "no_memory",
            "reason": "No recent interpreted events or evaluated outcomes for this ticker.",
        }
    latest_event = events[0] if events else {}
    track = _event_track_record(outcomes)
    accuracy = track.get("event_judgment_accuracy")
    if accuracy is not None and accuracy < 0.4:
        return {
            "stance": "skeptical",
            "reason": "Recent event judgments for this ticker have weak follow-through.",
            "latest_event_type": latest_event.get("event_type"),
        }
    if events:
        return {
            "stance": "use_recent_events",
            "reason": "Recent interpreted events are available and should be considered.",
            "latest_event_type": latest_event.get("event_type"),
            "latest_direction": latest_event.get("direction"),
            "latest_money_type": latest_event.get("money_type"),
        }
    return {
        "stance": "use_outcome_history",
        "reason": "No fresh event, but prior outcome history is available.",
    }
