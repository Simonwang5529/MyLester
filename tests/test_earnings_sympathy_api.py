from __future__ import annotations

from fastapi.testclient import TestClient

from mypeice.api import main


class StubPortfolioService:
    def get_positions(self) -> list[dict]:
        return [{"ticker": "NVDA"}, {"ticker": "QQQ"}]


class StubAlphaRadar:
    def __init__(self) -> None:
        self.universe: list[str] | None = None

    def get_explosive_candidates(self, universe: list[str] | None = None) -> list[dict]:
        self.universe = universe
        return [{"ticker": "MRVL", "source": "stub"}]


def test_earnings_sympathy_endpoint_maps_source_to_peers(monkeypatch) -> None:
    monkeypatch.setattr(main, "portfolio_service", StubPortfolioService())
    client = TestClient(main.app)

    resp = client.get("/trading-desk/earnings-sympathy/avgo")

    assert resp.status_code == 200
    body = resp.json()
    tickers = [item["ticker"] for item in body["sympathy_candidates"]]
    assert body["source_ticker"] == "AVGO"
    assert "MRVL" in tickers
    assert "ANET" in tickers
    assert any(item["ticker"] == "NVDA" and item["existing_exposure"] for item in body["sympathy_candidates"])


def test_explosive_radar_accepts_source_event_ticker(monkeypatch) -> None:
    stub = StubAlphaRadar()
    monkeypatch.setenv("TRADING_DESK_AI_ENABLED", "1")
    monkeypatch.setattr(main, "alpha_radar_service", stub)
    monkeypatch.setattr(main, "_td_watchlist", [])
    client = TestClient(main.app)

    resp = client.get("/trading-desk/alpha-radar/explosive?source_ticker=AVGO")

    assert resp.status_code == 200
    assert resp.json()[0]["ticker"] == "MRVL"
    assert stub.universe is not None
    assert "MRVL" in stub.universe
    assert "ANET" in stub.universe


def test_explosive_radar_disabled_by_default(monkeypatch) -> None:
    stub = StubAlphaRadar()
    monkeypatch.delenv("TRADING_DESK_AI_ENABLED", raising=False)
    monkeypatch.setattr(main, "alpha_radar_service", stub)
    client = TestClient(main.app)

    resp = client.get("/trading-desk/alpha-radar/explosive?source_ticker=AVGO")

    assert resp.status_code == 200
    assert resp.json() == []
    assert stub.universe is None
