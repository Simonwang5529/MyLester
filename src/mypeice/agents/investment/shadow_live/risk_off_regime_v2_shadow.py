"""Shadow-only v2 risk regime classifier.

This layer enriches the daily report with a three-state regime view. The hard
RISK_OFF state follows the composite entry-pause signal: long-term QQQ/200DMA or
short-term bad-tape risk-off.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Mapping, Sequence

from .realtime_signal_logger import write_json

__all__ = ["compute_risk_off_regime_v2_shadow"]


def compute_risk_off_regime_v2_shadow(
    *,
    cfg: Any,
    as_of: datetime,
    qqq_state: Mapping[str, Any] | None = None,
    pool_closes: Mapping[str, Sequence[float]] | None = None,
    vix_warning: bool | None = None,
    cache_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Return a shadow-only RISK_ON / RISK_WARNING / RISK_OFF state."""
    qqq = dict(qqq_state or {})
    warnings: list[str] = []
    pool50 = _pool_above_ma_pct(pool_closes, ma_days=50)
    pool200 = _pool_above_ma_pct(pool_closes, ma_days=200)
    if pool50 is None and pool200 is None:
        warnings.append("pool_breadth_unavailable")

    state = "RISK_ON"
    action = "normal"
    if bool(qqq.get("risk_off")):
        state = "RISK_OFF"
        action = "pause_entries"
    else:
        if pool50 is not None and pool50 <= float(getattr(cfg, "risk_warning_pool_above_50dma_pct", 0.50)):
            warnings.append("pool_breadth_50dma_weak")
        if pool200 is not None and pool200 < float(getattr(cfg, "risk_warning_pool_above_200dma_pct", 0.45)):
            warnings.append("pool_breadth_200dma_weak")
        qqq_last = _float_or_none(qqq.get("last_close"))
        qqq_sma200 = _float_or_none(qqq.get("sma200"))
        if qqq_last is not None and qqq_sma200 is not None and qqq_sma200 > 0:
            distance = qqq_last / qqq_sma200 - 1.0
            if 0 <= distance <= float(getattr(cfg, "risk_warning_qqq_sma200_buffer_pct", 0.02)):
                warnings.append("qqq_near_200dma")
        if vix_warning is True:
            warnings.append("vix_warning")
        if any(item != "pool_breadth_unavailable" for item in warnings):
            state = "RISK_WARNING"
            action = "warn_only"

    result = {
        "date": as_of.date().isoformat(),
        "state": state,
        "action": action,
        "primary_signal": qqq.get("source") or getattr(cfg, "risk_off_signal", "qqq_200dma"),
        "qqq_risk_off": bool(qqq.get("risk_off", False)),
        "qqq_long_term_risk_off": bool(qqq.get("long_term_risk_off", qqq.get("risk_off", False))),
        "qqq_short_term_risk_off": bool(qqq.get("short_term_risk_off", False)),
        "qqq_short_term_risk_state": qqq.get("short_term_risk_state"),
        "qqq_short_term_reasons": qqq.get("short_term_reasons") or [],
        "qqq_last_close": qqq.get("last_close"),
        "qqq_sma200": qqq.get("sma200"),
        "qqq_sma20": qqq.get("sma20"),
        "qqq_return_3d": qqq.get("return_3d"),
        "pool_above_50dma_pct": pool50,
        "pool_above_200dma_pct": pool200,
        "vix_warning": bool(vix_warning) if vix_warning is not None else None,
        "warnings": warnings,
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "shadow_only": True,
    }
    if cache_dir is not None:
        write_json(Path(cache_dir) / "risk_off_regime_v2_shadow.json", result)
    return result


def _pool_above_ma_pct(pool_closes: Mapping[str, Sequence[float]] | None, *, ma_days: int) -> float | None:
    if not pool_closes:
        return None
    total = 0
    above = 0
    for series in pool_closes.values():
        values = [_float_or_none(value) for value in series]
        closes = [float(value) for value in values if value is not None]
        if len(closes) < ma_days:
            continue
        total += 1
        avg = mean(closes[-ma_days:])
        if avg > 0 and closes[-1] > avg:
            above += 1
    if total <= 0:
        return None
    return round(above / total, 6)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
