from __future__ import annotations

import pytest

from mypeice.agents.investment.market_regime import (
    RISK_ON,
    NEUTRAL,
    RISK_OFF,
    derive_market_regime,
)


@pytest.mark.parametrize(
    "qqq_change_pct,qqq_vs_sma20_pct,expected",
    [
        # Risk On: QQQ up on day AND above SMA20
        (0.5, 1.0, RISK_ON),
        (0.0, 0.0, RISK_ON),   # exactly at boundary → Risk On
        # Risk Off: QQQ down > 1% on the day
        (-1.1, 1.0, RISK_OFF),
        # Risk Off: QQQ more than 2% below SMA20
        (0.5, -2.1, RISK_OFF),
        # Neutral: flat or slight down, near SMA
        (-0.5, 0.5, NEUTRAL),
        (-0.9, -1.9, NEUTRAL),
    ],
)
def test_derive_market_regime(
    qqq_change_pct: float,
    qqq_vs_sma20_pct: float,
    expected: str,
) -> None:
    assert derive_market_regime(qqq_change_pct, qqq_vs_sma20_pct) == expected
