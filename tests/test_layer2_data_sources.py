from __future__ import annotations

from typing import Any

import httpx

from mypeice.agents.investment.layer2_data_sources import (
    AlphaVantageLayer2Provider,
    SchwabLayer2Provider,
)
from mypeice.agents.investment.market_interpretation_engine import MarketInterpretationEngine


class StubSchwabClient:
    def is_connected(self) -> bool:
        return True

    def market_data_request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if path.startswith("/quotes"):
            return {"AVGO": {"quote": {"lastPrice": 500.0}}}
        if path == "/chains":
            return {
                "callExpDateMap": {
                    "2026-06-05:2": {
                        "500.0": [
                            {
                                "symbol": "AVGO_CALL",
                                "strikePrice": 500,
                                "bid": 20,
                                "ask": 22,
                                "totalVolume": 300,
                            }
                        ]
                    }
                },
                "putExpDateMap": {
                    "2026-06-05:2": {
                        "500.0": [
                            {
                                "symbol": "AVGO_PUT",
                                "strikePrice": 500,
                                "bid": 19,
                                "ask": 21,
                                "totalVolume": 150,
                            }
                        ]
                    }
                },
            }
        if path == "/pricehistory":
            return {
                "symbol": params["symbol"] if params else "AVGO",
                "previousClose": 100,
                "candles": [
                    {
                        "datetime": 1780482600000,
                        "open": 101,
                        "high": 102,
                        "low": 100,
                        "close": 101.5,
                        "volume": 1000,
                    },
                    {
                        "datetime": 1780482900000,
                        "open": 101.5,
                        "high": 103,
                        "low": 101,
                        "close": 102.5,
                        "volume": 1500,
                    },
                ],
            }
        return {}


def test_schwab_provider_computes_expected_move_from_atm_straddle() -> None:
    provider = SchwabLayer2Provider(StubSchwabClient())

    result = provider.options("AVGO", as_of="2026-06-03")

    assert result is not None
    assert result["expected_move"] == 41
    assert result["expected_move_pct"] == 8.2
    assert result["put_call_ratio"] == 0.5
    assert result["expiration"] == "2026-06-05"


def test_schwab_provider_returns_normalized_intraday_bars() -> None:
    provider = SchwabLayer2Provider(StubSchwabClient())

    rows = provider.intraday_bars("AVGO", frequency=5)

    assert len(rows) == 2
    assert rows[0]["ticker"] == "AVGO"
    assert rows[0]["frequency_min"] == 5
    assert rows[0]["previous_close"] == 100.0
    assert rows[0]["bar_time"].endswith("+00:00")


def test_market_interpretation_engine_uses_layer2_data_provider() -> None:
    class Provider:
        def consensus(self, ticker: str, *, as_of: str | None = None) -> dict:
            return {"expectation_level": "extreme"}

        def options(self, ticker: str, *, as_of: str | None = None) -> dict:
            return {"expected_move_pct": 8.5}

        def flow(self, ticker: str, *, as_of: str | None = None) -> dict:
            return {"put_call_ratio": 0.5}

    engine = MarketInterpretationEngine(data_provider=Provider())

    result = engine.interpret_ticker(
        "AVGO",
        as_of="2026-06-03",
        events=[{"event_type": "earnings", "direction": "bullish", "affected_tickers": ["AVGO"]}],
    )

    assert result["expectation"] == "extreme"
    assert result["expected_move_pct"] == 8.5
    assert result["positioning"] == "bullish"
    assert result["inputs_used"]["has_consensus"] is True


def test_alpha_vantage_provider_parses_calendar_and_earnings(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        if params["function"] == "EARNINGS_CALENDAR":
            return httpx.Response(
                200,
                text=(
                    "symbol,name,reportDate,fiscalDateEnding,estimate,currency\n"
                    "AVGO,Broadcom,2026-06-04,2026-05-03,2.40,USD\n"
                ),
            )
        return httpx.Response(
            200,
            json={
                "quarterlyEarnings": [
                    {
                        "fiscalDateEnding": "2026-02-01",
                        "reportedEPS": "2.20",
                        "estimatedEPS": "2.10",
                        "surprisePercentage": "4.76",
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    original_client = httpx.Client

    def client_factory(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = transport
        return original_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", client_factory)
    provider = AlphaVantageLayer2Provider(api_key="demo")

    result = provider.consensus("AVGO", as_of="2026-06-03")

    assert result is not None
    assert result["provider"] == "alpha_vantage"
    assert result["eps_estimate"] == 2.4
    assert result["earnings_date"] == "2026-06-04"
