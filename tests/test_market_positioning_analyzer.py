from __future__ import annotations

from datetime import date, timedelta

from mypeice.agents.investment.market_positioning_analyzer import MarketPositioningAnalyzer

FORBIDDEN_FIELDS = {
    "buy_signal",
    "sell_signal",
    "ranking_score_adjustment",
    "position_sizing_adjustment",
    "portfolio_construction_command",
    "risk_layer_command",
}


class StubPriceProvider:
    def __init__(self) -> None:
        self.series = {
            "SPY": _series(100, 0.15),
            "QQQ": _series(100, 0.05),
            "IWM": _series(90, -0.05),
            "SMH": _series(100, -0.1),
            "XLK": _series(100, 0.1),
            "XLU": _series(100, 0.25),
            "XLF": _series(100, 0.0),
            "XLE": _series(100, 0.2),
            "XLV": _series(100, 0.18),
            "TLT": _series(100, -0.15),
            "NVDA": _series(100, 0.4),
            "AMD": _series(100, -0.05),
            "MRVL": _series(100, -0.2),
            "AVGO": _series(100, 0.3),
            "MSFT": _series(100, 0.08),
            "GOOGL": _series(100, 0.07),
            "META": _series(100, 0.06),
            "^TNX": _series(40, 0.2),
            "UUP": _series(30, 0.1),
            "^VIX": _series(15, 0.4),
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str):
        return self.series[ticker.upper()]


def test_market_positioning_analyzer_outputs_analysis_only_schema() -> None:
    result = MarketPositioningAnalyzer(price_provider=StubPriceProvider()).analyze()

    assert result["module"] == "market_positioning_analyzer_v0"
    assert result["analysis_only"] is True
    assert result["trade_permission"] is False
    assert result["event_sensitivity"] in {"high", "medium", "low"}
    assert result["returns"]["QQQ"]["1D"] < result["returns"]["SPY"]["1D"]
    assert result["relative_strength"]["QQQ_minus_SPY"] < 0
    assert result["relative_strength"]["SMH_minus_QQQ"] < 0
    assert result["breadth_proxy"]["above_5d_ma_pct"] < 100
    assert result["defensive_rotation_score"] > 0
    assert result["ai_selective_strength_score"] > 0
    assert result["rate_sensitivity_score"]["label"] in {"rate_pressure", "rate_relief", "mixed"}
    assert result["key_evidence"]
    assert FORBIDDEN_FIELDS.isdisjoint(result)


def _series(start: float, daily_change: float) -> list[dict]:
    first_day = date(2026, 5, 1)
    rows = []
    for idx in range(30):
        close = start + (idx * daily_change)
        rows.append(
            {
                "date": (first_day + timedelta(days=idx)).isoformat(),
                "open": round(close - daily_change / 2, 4),
                "high": round(close + 0.5, 4),
                "low": round(close - 0.5, 4),
                "close": round(close, 4),
                "volume": 1_000_000,
            }
        )
    return rows
