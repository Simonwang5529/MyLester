from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot


class FlowSensor:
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
                start = (date.fromisoformat(today) - timedelta(days=45)).isoformat()
                rows = self.price_service.get_price_range(ticker, start, today)
            else:
                rows = price_rows
            if len(rows) < 6:
                return ProbeSnapshot(
                    probe_name="flow_sensor", ticker=ticker, as_of=today,
                    data={}, available=False, error="Insufficient data for flow analysis",
                )
            return ProbeSnapshot(
                probe_name="flow_sensor", ticker=ticker, as_of=today,
                data=_compute_flow(rows), available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="flow_sensor", ticker=ticker, as_of=today,
                data={}, available=False, error=str(exc),
            )


def _compute_flow(rows: list[dict[str, Any]]) -> dict[str, Any]:
    closes = [float(r["close"]) for r in rows]
    opens = [float(r.get("open", r["close"])) for r in rows]
    vols = [int(r.get("volume", 0)) for r in rows]

    avg_vol_20d = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else sum(vols[:-1]) / max(1, len(vols) - 1)
    avg_vol_5d = sum(vols[-6:-1]) / 5 if len(vols) >= 6 else avg_vol_20d
    last_vol = vols[-1]

    vol_ratio_1d = round(last_vol / avg_vol_20d, 3) if avg_vol_20d else 1.0
    vol_ratio_5d = round(avg_vol_5d / avg_vol_20d, 3) if avg_vol_20d else 1.0
    vol_accel = round(vol_ratio_1d / vol_ratio_5d, 3) if vol_ratio_5d else 1.0

    price_up = closes[-1] > closes[-2] if len(closes) >= 2 else False
    pv_confirm = price_up and vol_ratio_1d > 1.0

    prev_close = closes[-2] if len(closes) >= 2 else closes[-1]
    gap = round((opens[-1] - prev_close) / prev_close, 4) if prev_close else 0.0

    # Intraday extension: close significantly above open
    intraday_ext = (closes[-1] - opens[-1]) / opens[-1] > 0.02 if opens[-1] else False

    return {
        "volume_ratio_1d": vol_ratio_1d,
        "volume_ratio_5d": vol_ratio_5d,
        "volume_acceleration": vol_accel,
        "price_volume_confirmation": pv_confirm,
        "gap_strength": gap,
        "intraday_extension_risk": intraday_ext,
    }
