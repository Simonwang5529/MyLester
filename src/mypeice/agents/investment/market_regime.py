from __future__ import annotations

RISK_ON = "Risk On"
NEUTRAL = "Neutral"
RISK_OFF = "Risk Off"

_RISK_OFF_DAY_CHANGE = -1.0    # QQQ down more than 1% on the day
_RISK_OFF_SMA20_GAP = -2.0     # QQQ more than 2% below its 20-day SMA


def derive_market_regime(
    qqq_change_pct: float,
    qqq_vs_sma20_pct: float,
) -> str:
    """Derive market regime from QQQ day change and distance from 20-day SMA.

    qqq_vs_sma20_pct: (current_price - sma20) / sma20 * 100
    """
    if qqq_change_pct < _RISK_OFF_DAY_CHANGE or qqq_vs_sma20_pct < _RISK_OFF_SMA20_GAP:
        return RISK_OFF
    if qqq_change_pct >= 0.0 and qqq_vs_sma20_pct >= 0.0:
        return RISK_ON
    return NEUTRAL
