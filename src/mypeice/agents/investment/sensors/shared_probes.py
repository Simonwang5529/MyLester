from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.sensors.flow_sensor import FlowSensor
from mypeice.agents.investment.sensors.price_sensor import PriceSensor
from mypeice.agents.investment.state_models import ProbeSnapshot

_PROBE_LOOKBACK_DAYS = 90


def fetch_shared_price_rows(
    price_service: Any,
    ticker: str,
    *,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    today = as_of or datetime.now(timezone.utc).date().isoformat()
    start = (date.fromisoformat(today) - timedelta(days=_PROBE_LOOKBACK_DAYS)).isoformat()
    return price_service.get_price_range(ticker, start, today)


def observe_price_and_flow(
    price_service: Any,
    ticker: str,
    *,
    as_of: str | None = None,
    price_rows: list[dict[str, Any]] | None = None,
) -> tuple[ProbeSnapshot, ProbeSnapshot]:
    today = as_of or datetime.now(timezone.utc).date().isoformat()
    rows = (
        price_rows
        if price_rows is not None
        else fetch_shared_price_rows(price_service, ticker, as_of=today)
    )
    price_sensor = PriceSensor(price_service)
    flow_sensor = FlowSensor(price_service)
    return (
        price_sensor.observe(ticker, as_of=today, price_rows=rows),
        flow_sensor.observe(ticker, as_of=today, price_rows=rows),
    )
