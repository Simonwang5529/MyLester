from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot


class PriceSensor:
    def __init__(self, price_service: Any) -> None:
        self.price_service = price_service

    def observe(
        self,
        ticker: str,
        as_of: str | None = None,
        *,
        price_rows: list[dict[str, Any]] | None = None,
    ) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            if price_rows is None:
                start = (date.fromisoformat(today) - timedelta(days=90)).isoformat()
                rows = self.price_service.get_price_range(ticker, start, today)
            else:
                rows = price_rows
            if len(rows) < 5:
                return ProbeSnapshot(
                    probe_name="price_sensor", ticker=ticker, as_of=today,
                    data={}, available=False, error="Insufficient price history",
                )
            return ProbeSnapshot(
                probe_name="price_sensor", ticker=ticker, as_of=today,
                data=_compute_price_data(rows), available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="price_sensor", ticker=ticker, as_of=today,
                data={}, available=False, error=str(exc),
            )


def _compute_price_data(rows: list[dict[str, Any]]) -> dict[str, Any]:
    closes = [float(r["close"]) for r in rows]
    last = closes[-1]

    def _ret(n: int) -> float | None:
        return round(last / closes[-(n + 1)] - 1, 4) if len(closes) >= n + 1 else None

    ma20 = round(sum(closes[-20:]) / 20, 4) if len(closes) >= 20 else None
    ma50 = round(sum(closes[-50:]) / 50, 4) if len(closes) >= 50 else None

    high_20d = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    low_20d = min(closes[-20:]) if len(closes) >= 20 else min(closes)

    dist_to_high = round(last / high_20d - 1, 4) if high_20d else None
    dist_to_low = round(last / low_20d - 1, 4) if low_20d else None

    # breakout: price within 1% of 20d high AND above 20dma
    breakout_state = "neutral"
    if ma20 is not None:
        if dist_to_high is not None and dist_to_high >= -0.01 and last > ma20:
            breakout_state = "breakout"
        elif last < ma20 * 0.97:
            breakout_state = "breakdown"

    # compression: 20d range < 5% of low
    range_pct = (high_20d - low_20d) / low_20d if low_20d else 1.0
    compression_state = "compressed" if range_pct < 0.05 else "normal"

    return {
        "ret_5d": _ret(5),
        "ret_10d": _ret(10),
        "ret_20d": _ret(20),
        "above_20dma": (last > ma20) if ma20 is not None else None,
        "above_50dma": (last > ma50) if ma50 is not None else None,
        "distance_to_20d_high_pct": dist_to_high,
        "distance_to_20d_low_pct": dist_to_low,
        "breakout_state": breakout_state,
        "compression_state": compression_state,
        "last_close": round(last, 4),
        "ma20": ma20,
        "ma50": ma50,
    }
