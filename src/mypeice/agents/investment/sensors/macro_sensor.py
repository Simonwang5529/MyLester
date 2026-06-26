from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.earnings import (
    FED_MEETING_DATES_2026,
    CPI_RELEASE_DATES_2026,
)
from mypeice.agents.investment.state_models import ProbeSnapshot
from mypeice.agents.investment.weekly_plan import classify_market_regime

_QQQ_LOOKBACK_DAYS = 270


class MacroSensor:
    def __init__(
        self,
        price_service: Any,
        earnings_service: Any | None = None,
    ) -> None:
        self.price_service = price_service
        self.earnings_service = earnings_service

    def observe(self, as_of: str | None = None) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        ticker = "QQQ"
        try:
            start = (date.fromisoformat(today) - timedelta(days=_QQQ_LOOKBACK_DAYS)).isoformat()
            rows = self.price_service.get_price_range(ticker, start, today)
            regime_info = classify_market_regime(rows)
            macro_regime = regime_info.get("state", "neutral")

            today_date = date.fromisoformat(today)
            days_to_fomc = _days_until_next(FED_MEETING_DATES_2026, today_date)
            days_to_cpi = _days_until_next(CPI_RELEASE_DATES_2026, today_date)

            risk_on_score = {"risk_on": 1.0, "cautious": 0.5, "defensive": 0.0}.get(
                macro_regime, 0.5
            )
            return ProbeSnapshot(
                probe_name="macro_sensor", ticker=ticker, as_of=today,
                data={
                    "macro_regime": macro_regime,
                    "days_to_fomc": days_to_fomc,
                    "days_to_cpi": days_to_cpi,
                    "risk_on_score": risk_on_score,
                    "yield_headwind_flag": macro_regime == "defensive",
                },
                available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="macro_sensor", ticker=ticker, as_of=today,
                data={}, available=False, error=str(exc),
            )


def _days_until_next(date_strs: list[str], today: date) -> int | None:
    future = [
        (date.fromisoformat(d) - today).days
        for d in date_strs
        if date.fromisoformat(d) >= today
    ]
    return min(future) if future else None
