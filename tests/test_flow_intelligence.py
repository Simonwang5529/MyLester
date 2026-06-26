from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from mypeice.agents.investment.flow_intelligence import FlowIntelligenceEngine

ET = ZoneInfo("America/New_York")


class StubPriceService:
    def __init__(
        self,
        quotes: dict[str, dict[str, Any]],
        rows: dict[str, list[dict[str, Any]]],
    ) -> None:
        self.quotes = quotes
        self.rows = rows

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        return self.quotes.get(str(ticker).upper(), _quote(str(ticker).upper(), 0.0))

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        return {str(t).upper(): self.get_current_price(str(t).upper()) for t in tickers}

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        return self.rows.get(str(ticker).upper(), _rows([100.0] * 30))


class StubIntradayProvider:
    def __init__(self, rows_by_ticker: dict[str, list[dict[str, Any]]]) -> None:
        self.rows_by_ticker = rows_by_ticker
        self.calls: list[tuple[str, int]] = []

    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        symbol = str(ticker).upper()
        self.calls.append((symbol, frequency))
        return self.rows_by_ticker.get(symbol, [])


class StubWorldModelContext:
    def __init__(self, context: dict[str, dict[str, Any]]) -> None:
        self.context = context

    def bulk_context(self, tickers: list[str], *, as_of: str | None = None) -> dict[str, dict[str, Any]]:
        return {str(t).upper(): self.context.get(str(t).upper(), {}) for t in tickers}


def test_fie_scores_tactical_accumulation_without_touching_alpha_ranking() -> None:
    price_service = StubPriceService(
        quotes={
            "QQQ": _quote("QQQ", 0.3),
            "SPY": _quote("SPY", 0.1),
            "XLK": _quote("XLK", 1.2, volume=2_000_000),
            "CRDO": _quote("CRDO", 3.2, volume=2_800_000),
            "ALAB": _quote("ALAB", 2.1, volume=2_200_000),
        },
        rows={
            "QQQ": _rows([100 + i * 0.15 for i in range(30)]),
            "SPY": _rows([100 + i * 0.10 for i in range(30)]),
            "XLK": _rows([100 + i * 0.35 for i in range(30)], volumes=[1_000_000] * 29 + [2_000_000]),
            "CRDO": _rows([100 + i * 0.90 for i in range(29)] + [130], volumes=[1_000_000] * 29 + [2_800_000]),
            "ALAB": _rows([100 + i * 0.70 for i in range(30)], volumes=[1_000_000] * 29 + [2_200_000]),
        },
    )
    intraday = StubIntradayProvider({
        "CRDO": [
            _bar(9, 30, 101, 101.5, 100.5, 101.2, 120_000, expected=150_000),
            _bar(9, 31, 101.2, 101.8, 101.0, 101.6, 130_000, expected=180_000),
            _bar(9, 32, 101.6, 102.2, 101.4, 102.0, 145_000, expected=215_000),
            _bar(9, 33, 102.0, 102.8, 101.9, 102.6, 170_000, expected=260_000),
            _bar(9, 34, 102.6, 103.4, 102.4, 103.1, 210_000, expected=315_000),
            _bar(9, 35, 103.1, 104.5, 103.0, 104.2, 280_000, expected=390_000),
        ],
        "QQQ": [
            _bar(9, 30, 100, 100.2, 99.9, 100.0, 500_000, expected=600_000),
            _bar(9, 31, 100.0, 100.2, 99.9, 100.05, 520_000, expected=650_000),
            _bar(9, 32, 100.05, 100.2, 99.95, 100.08, 530_000, expected=700_000),
            _bar(9, 33, 100.08, 100.25, 100.0, 100.1, 540_000, expected=750_000),
            _bar(9, 34, 100.1, 100.3, 100.02, 100.12, 550_000, expected=800_000),
            _bar(9, 35, 100.12, 100.35, 100.05, 100.2, 560_000, expected=850_000),
        ],
        "SPY": [
            _bar(9, 30, 100, 100.1, 99.9, 100.0, 400_000, expected=500_000),
            _bar(9, 31, 100.0, 100.1, 99.9, 100.02, 410_000, expected=540_000),
            _bar(9, 32, 100.02, 100.12, 99.95, 100.04, 420_000, expected=580_000),
            _bar(9, 33, 100.04, 100.16, 100.0, 100.05, 430_000, expected=620_000),
            _bar(9, 34, 100.05, 100.17, 100.0, 100.07, 440_000, expected=660_000),
            _bar(9, 35, 100.07, 100.2, 100.02, 100.1, 450_000, expected=700_000),
        ],
        "XLK": [
            _bar(9, 30, 100, 100.4, 99.9, 100.3, 100_000, expected=130_000),
            _bar(9, 31, 100.3, 100.6, 100.1, 100.5, 110_000, expected=155_000),
            _bar(9, 32, 100.5, 100.8, 100.3, 100.7, 120_000, expected=180_000),
            _bar(9, 33, 100.7, 101.0, 100.6, 100.9, 130_000, expected=210_000),
            _bar(9, 34, 100.9, 101.2, 100.8, 101.0, 145_000, expected=245_000),
            _bar(9, 35, 101.0, 101.4, 100.9, 101.3, 165_000, expected=285_000),
        ],
    })
    world_model = StubWorldModelContext({
        "CRDO": {
            "recent_events": [
                {
                    "id": "evt-1",
                    "event_type": "product_announcement",
                    "direction": "bullish",
                    "materiality_tier": "tier2",
                    "affected_tickers": ["CRDO"],
                }
            ],
            "memory_signal": {"stance": "use_recent_events"},
        }
    })

    result = FlowIntelligenceEngine(
        price_service,
        intraday_provider=intraday,
        world_model_context_provider=world_model,
    ).analyze_many(["CRDO", "ALAB"], as_of="2026-06-03", now=datetime(2026, 6, 3, 10, 5, tzinfo=ET))

    assert result["mode"] == "standalone_not_production_ranking"
    assert result["phase"] == "phase1_1min_flow"
    assert result["data_frequency_min"] == 1
    assert result["refresh_interval_seconds"] == 60
    assert "Do not merge into production ranking" in result["validation_gate"]
    assert ("CRDO", 1) in intraday.calls
    assert ("SPY", 1) in intraday.calls
    assert ("QQQ", 1) in intraday.calls
    assert ("XLK", 1) in intraday.calls
    crdo = next(row for row in result["opportunities"] if row["ticker"] == "CRDO")
    assert crdo["score"] >= 70
    assert crdo["status"] in {"SETUP", "ENTRY_ALLOWED"}
    assert crdo["flow"]["flow_status"] == "ACCUMULATION"
    assert crdo["flow"]["data_frequency_min"] == 1
    assert crdo["flow"]["refresh_interval_seconds"] == 60
    assert crdo["flow"]["rs_spy"] is not None
    assert crdo["flow"]["rs_qqq"] is not None
    assert crdo["flow"]["rs_sector"] is not None
    assert crdo["flow"]["relative_volume"] is not None
    assert crdo["flow"]["volume_acceleration"]["status"] in {
        "accelerating_participation",
        "stable",
        "decelerating",
    }
    assert crdo["flow"]["volume_acceleration"]["slope_5m"] is not None
    assert crdo["structure"]["vwap"] is not None
    assert crdo["phase1_intraday"]["frequency_min"] == 1
    assert crdo["phase1_intraday"]["sector_etf"] == "XLK"
    assert "SPY" in crdo["phase1_intraday"]["synchronized_symbols"]
    assert "QQQ" in crdo["phase1_intraday"]["synchronized_symbols"]
    assert "XLK" in crdo["phase1_intraday"]["synchronized_symbols"]
    assert crdo["phase1_intraday"]["distance_from_vwap_pct"] is not None
    assert crdo["sector_rotation"]["sector_name"] == "AI Growth"
    assert crdo["catalyst"]["catalyst_strength"] > 50
    assert crdo["llm_explanation_input"]["flow_score"] == crdo["flow"]["flow_score"]


def test_fie_blocks_chasing_when_price_is_extended_above_vwap() -> None:
    price_service = StubPriceService(
        quotes={
            "QQQ": _quote("QQQ", 0.0),
            "SPY": _quote("SPY", 0.0),
            "XLK": _quote("XLK", 0.5),
            "NVDA": _quote("NVDA", 7.0, volume=4_000_000),
        },
        rows={
            "QQQ": _rows([100 + i * 0.05 for i in range(30)]),
            "SPY": _rows([100 + i * 0.05 for i in range(30)]),
            "XLK": _rows([100 + i * 0.10 for i in range(30)]),
            "NVDA": _rows([100 + i * 0.80 for i in range(29)] + [140], volumes=[1_000_000] * 29 + [4_000_000]),
        },
    )
    intraday = StubIntradayProvider({
        "NVDA": [
            _bar(9, 30, 100, 101, 99, 100, 100_000, expected=100_000),
            _bar(10, 0, 100, 101, 99, 108, 500_000, expected=300_000),
        ],
        "QQQ": [_bar(9, 30, 100, 100.2, 99.8, 100.0, 1_000_000, expected=1_000_000)],
        "SPY": [_bar(9, 30, 100, 100.2, 99.8, 100.0, 900_000, expected=900_000)],
        "XLK": [_bar(9, 30, 100, 100.2, 99.8, 100.0, 300_000, expected=300_000)],
    })

    result = FlowIntelligenceEngine(price_service, intraday_provider=intraday).analyze_many(
        ["NVDA"],
        as_of="2026-06-03",
        now=datetime(2026, 6, 3, 10, 5, tzinfo=ET),
    )

    nvda = result["opportunities"][0]
    assert nvda["risk"]["risk_level"] == "HIGH"
    assert "extended_vs_vwap" in nvda["risk"]["reasons"]
    assert nvda["status"] == "EXTENDED_RISK"


def _quote(
    ticker: str,
    change_pct: float,
    *,
    price: float = 100.0,
    volume: int = 1_200_000,
) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "price": price,
        "change_pct": change_pct,
        "volume": volume,
        "high": price * 1.03,
        "low": price * 0.98,
        "open_price": price * 0.99,
        "avg_volume_20d": 1_000_000,
    }


def _rows(closes: list[float], *, volumes: list[int] | None = None) -> list[dict[str, Any]]:
    vols = volumes or [1_000_000] * len(closes)
    return [
        {
            "date": f"2026-05-{(idx % 28) + 1:02d}",
            "open": close * 0.99,
            "high": close * 1.01,
            "low": close * 0.98,
            "close": close,
            "volume": vols[idx],
        }
        for idx, close in enumerate(closes)
    ]


def _bar(
    hour: int,
    minute: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: int,
    *,
    expected: int,
) -> dict[str, Any]:
    return {
        "bar_time": datetime(2026, 6, 3, hour, minute, tzinfo=ET).astimezone(timezone.utc).isoformat(),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "previous_close": 100,
        "expected_volume_for_time": expected,
        "provider": "test",
    }
