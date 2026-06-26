from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mypeice.agents.investment.world_model_store import WorldModelStore


_HORIZON_EXPIRE_DAYS: dict[str, int] = {
    "intraday": 1,
    "1-2d": 2,
    "1-2w": 14,
    "1-3m": 90,
}

_HORIZON_HALF_LIFE: dict[str, float] = {
    "intraday": 0.5,
    "1-2d": 2.0,
    "1-2w": 7.0,
    "1-3m": 21.0,
}


def _compute_expires_at(as_of: str, time_horizon: str) -> str:
    days = _HORIZON_EXPIRE_DAYS.get(time_horizon, 2)
    return (date.fromisoformat(as_of) + timedelta(days=days)).isoformat()


def _compute_half_life(time_horizon: str) -> float:
    return _HORIZON_HALF_LIFE.get(time_horizon, 2.0)


class EventLifecycleManager:
    """Manages the lifecycle state of interpreted_events.

    Stale: event's expires_at has passed.
    Invalidated: a newer contradictory event explicitly overwrites this one.
    """

    def __init__(self, wm_store: WorldModelStore) -> None:
        self._store = wm_store

    def mark_stale_events(self, *, as_of: str) -> int:
        """Mark all expired events as stale. Returns count updated."""
        return self._store.bulk_mark_stale(as_of=as_of)

    def invalidate_event(
        self,
        event_id: str,
        *,
        invalidated_by: str,
        as_of: str,
    ) -> None:
        """Mark an event as invalidated by a newer contradictory event."""
        self._store.update_event_lifecycle(
            event_id,
            lifecycle_state="invalidated",
            invalidated_at=as_of,
            invalidated_by_event_id=invalidated_by,
        )
