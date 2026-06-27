from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot

_FRESH_HOURS = 24
_RECENT_DAYS = 3


class EventSensor:
    def __init__(self, event_collector: Any) -> None:
        self.event_collector = event_collector

    def observe(self, ticker: str, as_of: str | None = None) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            all_events = self.event_collector.collect_all()
            ticker_events = [
                e for e in all_events
                if e.get("ticker") == ticker or ticker in e.get("affected_tickers", [])
            ]
            data = _summarize(ticker_events, today)
            return ProbeSnapshot(
                probe_name="event_sensor", ticker=ticker,
                as_of=today, data=data, available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="event_sensor", ticker=ticker,
                as_of=today, data={}, available=False, error=str(exc),
            )


def _summarize(events: list[dict[str, Any]], today: str) -> dict[str, Any]:
    now = _reference_time(today)
    freshness = "stale"
    for ev in events:
        pub = ev.get("published", "")
        try:
            pub_dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            age = now - pub_dt
            if age < timedelta(hours=_FRESH_HOURS):
                freshness = "fresh"
                break
            if age < timedelta(days=_RECENT_DAYS) and freshness != "fresh":
                freshness = "recent"
        except Exception:
            pass

    event_types = list({e.get("event_type", "unknown") for e in events})
    quality = min(1.0, len(events) / 5.0) if events else 0.0

    return {
        "active_events": events,
        "event_types": event_types,
        "event_freshness": freshness if events else "stale",
        "event_quality_score": round(quality, 2),
    }


def _reference_time(as_of: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        if "T" not in as_of:
            return datetime.combine(parsed.date(), time.max, tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)
