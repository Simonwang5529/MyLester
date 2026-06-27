from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.api import main


class StubMarketInterpretationEngine:
    def __init__(self) -> None:
        self.args = None

    def interpret_ticker(self, ticker: str, *, as_of: str | None = None) -> dict:
        self.args = (ticker, as_of)
        return {
            "ticker": ticker.upper(),
            "as_of": as_of,
            "layer": "market_interpretation",
            "market_view": "stub view",
        }


def test_market_interpretation_endpoint(monkeypatch) -> None:
    engine = StubMarketInterpretationEngine()
    monkeypatch.setattr(main, "market_interpretation_engine", engine)
    client = TestClient(main.app)

    resp = client.get("/investment/market-interpretation/avgo?as_of=2026-06-03")

    assert resp.status_code == 200
    assert resp.json()["layer"] == "market_interpretation"
    assert resp.json()["ticker"] == "AVGO"
    assert engine.args == ("avgo", "2026-06-03")
