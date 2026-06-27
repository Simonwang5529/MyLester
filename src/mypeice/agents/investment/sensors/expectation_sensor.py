from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot

_PRE_EVENT_WINDOW_DAYS = 21     # within 21 days of earnings = pre-event window
_POST_EARNINGS_DRIFT_DAYS = 10  # within 10 days after earnings = drift window


class ExpectationSensor:
    def __init__(self, earnings_service: Any) -> None:
        self.earnings_service = earnings_service

    def observe(self, ticker: str, as_of: str | None = None) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            data = _compute(ticker, self.earnings_service)
            return ProbeSnapshot(
                probe_name="expectation_sensor", ticker=ticker,
                as_of=today, data=data, available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="expectation_sensor", ticker=ticker,
                as_of=today, data={}, available=False, error=str(exc),
            )


def _compute(ticker: str, earnings_svc: Any) -> dict[str, Any]:
    result = earnings_svc.get_earnings_date(ticker)
    days_until: int | None = result.get("days_until")
    days_since: int | None = result.get("days_since_last_earnings")

    pre_window = (
        days_until is not None
        and 0 < days_until <= _PRE_EVENT_WINDOW_DAYS
    )
    post_window = (
        days_since is not None
        and 0 <= days_since <= _POST_EARNINGS_DRIFT_DAYS
    )

    if pre_window:
        event_type = "earnings"
        pressure = "building" if days_until <= 7 else "neutral"
        anticipation_score = 0.8 if days_until <= 7 else 0.5
    elif post_window:
        event_type = None
        pressure = "neutral"
        anticipation_score = 0.3
    else:
        event_type = None
        pressure = "neutral"
        anticipation_score = 0.0

    return {
        "pre_event_window_active": pre_window,
        "days_to_key_event": days_until if pre_window else None,
        "days_since_last_earnings": days_since if post_window else None,
        "historical_runup_pattern": "no_pattern",
        "post_earnings_drift_window": post_window,
        "post_earnings_drift_active": post_window,
        "buyback_support_active": False,
        "expectation_pressure": pressure,
        "event_type": event_type,
        "anticipation_score": round(anticipation_score, 2),
    }
